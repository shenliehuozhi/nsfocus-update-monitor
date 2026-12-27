"""Legacy text-error patterns shared by the log bridge and the fallback scanner.

结构化事件上报迁移完成后，这些关键词只用于兜底：
- ``logger._LegacyErrorBridge`` 在日志写入时识别未迁移的第三方/通用文本，
  追加 ``[EVT:bridge_*]`` 标记并立即走 event_reporter 上报（5 分钟按上下文去重）；
- ``log_scanner`` 保留 30 分钟轮询，仅兜底未经过 Python logging 的原始 stderr
  文本，以及 audit.log 的登录失败统计（按需求不做改造）。
"""

import re

# Keyword patterns grouped by error type
ERROR_PATTERNS = {
    'DB错误': [
        re.compile(r'database is lock', re.IGNORECASE),
        re.compile(r'OperationalError', re.IGNORECASE),
        re.compile(r'database is closed', re.IGNORECASE),
        re.compile(r'UNIQUE constraint failed', re.IGNORECASE),
        re.compile(r'FOREIGN KEY constraint failed', re.IGNORECASE),
    ],
    '网络错误': [
        re.compile(r'Connection refused', re.IGNORECASE),
        re.compile(r'Connection timeout', re.IGNORECASE),
        re.compile(r'Read timeout', re.IGNORECASE),
        re.compile(r'HTTP 5\d{2}', re.IGNORECASE),
    ],
    '认证错误': [
        re.compile(r'Session expired', re.IGNORECASE),
        re.compile(r'Login failed', re.IGNORECASE),
        re.compile(r'登录失败', re.IGNORECASE),
        re.compile(r'authentication failed', re.IGNORECASE),
        # 邮箱凭据失效：email.py 的日志文案是 "SMTP auth failed: <code> <server msg>"，
        # 服务商返回体措辞不一（163/Microsoft/Gmail/腾讯企业邮各不相同），
        # 故按各家实际返回串逐条匹配，避免只靠 authentication failed 漏报。
        re.compile(r'SMTP auth failed', re.IGNORECASE),
        re.compile(r'SMTPAuthenticationError', re.IGNORECASE),
        re.compile(r'authentication unsuccessful', re.IGNORECASE),
        re.compile(r'Username and Password not accepted', re.IGNORECASE),
        re.compile(r'Login error', re.IGNORECASE),
        re.compile(r'密码不正确|用户名密码', re.IGNORECASE),
    ],
    '登录失败': [
        # audit_log: login_failed entries written by auth routes
        re.compile(r'login_failed', re.IGNORECASE),
    ],
    '采集错误': [
        re.compile(r'collection failed', re.IGNORECASE),
        re.compile(r'fetch error', re.IGNORECASE),
        re.compile(r'download failed', re.IGNORECASE),
    ],
    '系统错误': [
        re.compile(r'disk full', re.IGNORECASE),
        re.compile(r'No space left', re.IGNORECASE),
        re.compile(r'Permission denied', re.IGNORECASE),
        re.compile(r'MemoryError', re.IGNORECASE),
    ],
    'Python异常': [
        re.compile(r'Exception', re.IGNORECASE),
        re.compile(r'Traceback', re.IGNORECASE),
    ],
}

# 写入时桥接处理的类别：
# - DB错误 / Python异常：由 Flask errorhandler 实时上报（app.py _handle_uncaught）
# - 登录失败：来自 audit.log 的审计行，不走 monitor.* logger
BRIDGE_PATTERNS = {
    k: v for k, v in ERROR_PATTERNS.items()
    if k not in ('DB错误', 'Python异常', '登录失败')
}

BRIDGE_CODES = {
    '网络错误': 'net',
    '系统错误': 'sys',
    '认证错误': 'auth',
    '采集错误': 'collect',
}

# NVD 是外部依赖，单条 CVE 的超时/5xx/限流已由 cve_meta 自己退避重试，
# 不应再生成「网络错误」日志事件；调度层真正的 sync failed 仍会进入扫描。
IGNORED_LINE_PATTERNS = (
    re.compile(r'monitor\.cve_meta: \[CVE-META\] .* fetch failed:'),
    re.compile(r'monitor\.cve_meta: \[CVE-META\] NVD rate limited'),
    # 业务侧已通过 src.core.event_reporter 结构化上报，不再按文本重复识别
    re.compile(r'\[EVT:[a-z0-9_]+\]'),
)


def is_ignored_line(line: str) -> bool:
    return any(p.search(line) for p in IGNORED_LINE_PATTERNS)
