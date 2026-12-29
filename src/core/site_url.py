"""绿盟更新站基础地址（站点域名）统一配置。

整个监控扫描链条（采集、发现、心跳、站点探测、规则 Diff、通知链接、前端链接）
统一从这里取基础地址，默认 https://update.nsfocus.com。

取值优先级：
  1. 环境变量 MONITOR_SITE_BASE_URL（部署级覆盖，适合容器/服务配置）
  2. system_settings.vendor_base_url（「系统配置 → 站点域名」页面设置）
  3. 默认 https://update.nsfocus.com

结果按 2 秒 TTL 缓存，避免采集循环内高频查询 DB；保存配置后调用
invalidate_site_base_cache() 立即失效。
"""

import hashlib
import os
import threading
import time
from urllib.parse import urlparse

DEFAULT_BASE_URL = 'https://update.nsfocus.com'
SETTING_KEY = 'vendor_base_url'
_TTL_SECONDS = 2.0

_cache = {'value': None, 'expires': 0.0}
_lock = threading.Lock()


def normalize_base_url(raw) -> str:
    """规范化站点基础地址；空串返回 ''，非法值返回 ''。

    允许省略协议（补 https://），保留可选端口与路径前缀，去掉末尾斜杠。
    """
    s = str(raw or '').strip()
    if not s:
        return ''
    if '://' not in s:
        s = 'https://' + s
    try:
        p = urlparse(s)
    except Exception:
        return ''
    if p.scheme not in ('http', 'https') or not p.netloc:
        return ''
    if any(ch.isspace() for ch in s):
        return ''
    path = p.path.rstrip('/')
    return f'{p.scheme}://{p.netloc}{path}'


def _read_db_setting() -> str:
    try:
        from src.models.database import query
        rows = query("SELECT value FROM system_settings WHERE key = ?", (SETTING_KEY,))
        if rows and rows[0].get('value'):
            return rows[0]['value']
    except Exception:
        pass
    return ''


def get_base_url(force: bool = False) -> str:
    now = time.monotonic()
    if not force:
        with _lock:
            if _cache['value'] is not None and now < _cache['expires']:
                return _cache['value']
    env_val = normalize_base_url(os.getenv('MONITOR_SITE_BASE_URL', ''))
    value = env_val or normalize_base_url(_read_db_setting()) or DEFAULT_BASE_URL
    with _lock:
        _cache['value'] = value
        _cache['expires'] = now + _TTL_SECONDS
    return value


def invalidate_site_base_cache():
    with _lock:
        _cache['value'] = None
        _cache['expires'] = 0.0


def get_site_url() -> str:
    return get_base_url() + '/'


def get_host() -> str:
    p = urlparse(get_base_url())
    return p.netloc or 'update.nsfocus.com'


def join_url(path: str) -> str:
    """把相对路径拼到当前站点基础地址上；已是绝对 URL 原样返回。"""
    if not path:
        return get_base_url()
    if path.startswith('//') or path.startswith('http://') or path.startswith('https://'):
        return path
    base = get_base_url()
    if path.startswith('/'):
        return f'{base}{path}'
    return f'{base}/{path}'


def rewrite_stored_urls(old_base: str, new_base: str) -> dict:
    """站点域名变更后迁移 DB 中带旧域名的绝对 URL 与快照 path_id。

    - snapshots.source_url / path_id：path_id = md5(full_url)[:12]，
      必须随域名同步重算，否则新采集的包会被当成"新文件"重复入库/推送。
    - release_watch_state.url：保留已学习的发布节奏记录。
    - path_eol_marks.url：保留人工标记。
    """
    result = {'snapshots': 0, 'release_watch_state': 0, 'path_eol_marks': 0, 'skipped': 0}
    if not old_base or not new_base or old_base == new_base:
        return result
    from src.models.database import query, execute

    old_prefix = old_base + '/'

    def _rebase(u: str) -> str:
        return new_base + u[len(old_base):]

    rows = query("SELECT id, source_url FROM snapshots WHERE source_url LIKE ?", (old_prefix + '%',))
    for r in rows:
        new_url = _rebase(r['source_url'])
        new_pid = hashlib.md5(new_url.encode()).hexdigest()[:12]
        try:
            execute("UPDATE snapshots SET source_url = ?, path_id = ? WHERE id = ?",
                    (new_url, new_pid, r['id']))
            result['snapshots'] += 1
        except Exception:
            # 极端情况：新域名下已存在同唯一键记录，跳过避免覆盖
            result['skipped'] += 1

    for table in ('release_watch_state', 'path_eol_marks'):
        try:
            rows = query(f"SELECT id, url FROM {table} WHERE url LIKE ?", (old_prefix + '%',))
        except Exception:
            continue
        for r in rows:
            try:
                execute(f"UPDATE {table} SET url = ? WHERE id = ?", (_rebase(r['url']), r['id']))
                result[table] += 1
            except Exception:
                result['skipped'] += 1

    # 站点不可用/恢复事件的 source_url 同步迁移，便于后续自动恢复匹配
    try:
        rows = query("SELECT id, source_url FROM system_event_log WHERE source_url LIKE ?",
                     (old_prefix + '%',))
        result['system_event_log'] = 0
        for r in rows:
            try:
                execute("UPDATE system_event_log SET source_url = ? WHERE id = ?",
                        (_rebase(r['source_url']), r['id']))
                result['system_event_log'] += 1
            except Exception:
                result['skipped'] += 1
    except Exception:
        pass
    return result
