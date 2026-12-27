"""日志查看器与事件联动前端静态约束。"""
from tests.frontend_source import WEB, js_source


def test_log_viewer_supports_grouping_search_incremental_and_structured_views():
    src = (WEB / 'static/js/log_viewer.js').read_text(encoding='utf-8')
    for marker in (
        'label="活跃日志"', 'label="轮转备份"',
        'id="logSearch"', 'id="logExclude"',
        'since_inclusive', 'sinceTs: _logLastTs',
        'function _logAccessTable(', 'function _logHeartbeatTable(', 'function _logAuditTable(',
        'function logDownload(', 'function logCopyView(', 'function logToggleFullscreen(',
        'function logToggleWrap(', 'function logFont(',
        '/system/logs/download?',
        'auto_restore_at', 'seconds_remaining',
        'function _logOverlap(', 'id="logNewHint"',
    ):
        assert marker in src, f'log_viewer.js 缺少: {marker}'
    # 不允许裸 fetch / 内联 on*
    assert 'fetch(' not in src
    # 结构化视图和下载必须走同一套筛选条件
    assert 'function logSearchNow(' in src and 'data-on-keydown="logSearchNow"' in src
    # 轮转文件分组、老入口兼容
    assert 'async function logs()' in src and 'async function openLogsPage(file, opts)' in src
    assert 'function fetchLogTail(opts' in src


def test_log_viewer_parses_legacy_audit_and_heartbeat_rows():
    """旧版无 [LEVEL] / 带 UTC 的审计与心跳日志也要能进结构化表格。"""
    src = (WEB / 'static/js/log_viewer.js').read_text(encoding='utf-8')
    hb = src[src.index('function _logHeartbeatTable('):src.index('function _logAuditTable(')]
    audit = src[src.index('function _logAuditTable('):src.index('function _logRenderTable(')]
    # 旧格式 audit: 2026-05-29T11:40:24 - [LOGIN] username=admin / 2026-12-27 09:54:22 - [login_failed] ...
    assert r'[T ](\d{2}:\d{2}:\d{2})\s+-\s+' in audit
    assert 'const mo = line.match(reOld);' in audit
    # 旧格式 heartbeat: 2026-06-11 23:14:52 UTC | sid=14 | collect | ...
    assert r'(?:\s+UTC)?' in hb
    assert 'line.match(reNew) || line.match(reOld)' in hb
    # 扫描上限提示区分“0 匹配”和“已匹配但更早可能还有”
    assert '更早日志可能还有匹配' in src
    # 控制字符（历史崩溃残留 NUL）不应原样渲染
    assert r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]' in src


def test_log_viewer_formats_standard_log_lines():
    """app.log / log_scanner.log 默认格式化阅读视图，并可切换原文视图。"""
    src = (WEB / 'static/js/log_viewer.js').read_text(encoding='utf-8')
    css = (WEB / 'static/css/app.css').read_text(encoding='utf-8')
    for marker in (
        'const LOG_FMT_RE =', 'function _logSupportsFormat(',
        'function _logFmtLineHtml(', 'function _logUseFormattedView(',
        'log-fmt-ts', 'log-fmt-lv-', 'log-fmt-mod', 'log-fmt-msg',
        'log-fmt-raw', '\u2728 格式化视图', '\U0001f4c4 原文视图',
        "base === 'app.log' || base === 'log_scanner.log'",
        'log-fmt-wrap',
    ):
        assert marker in src, f'log_viewer.js 缺少格式化视图标记: {marker}'
    # 格式化视图同样支持 [EVT:]、关键字高亮、转义与超长行折叠
    fmt = src[src.index('function _logFmtLineHtml('):src.index('function _logLinesHtmlFromRaw(')]
    assert '_logLineContentHtml(' in fmt and 'logExpandLine' in fmt and 'escLogLine(' in fmt
    # 样式：四列对齐 + 级别色条 + 窄屏适配
    for cls in ('.log-line.log-fmt{', '.log-fmt-lv-info{', '.log-fmt-lv-warn{', '.log-fmt-lv-err{', '.log-fmt-msg{', '.log-line.log-fmt-err{'):
        assert cls in css, f'app.css 缺少格式化视图样式: {cls}'
    # 增量追加与全量渲染共用同一分发函数
    assert 'box.insertAdjacentHTML(\'beforeend\', _logLinesHtml(fresh, start, f.q))' in src
    assert 'box.innerHTML = _logLinesHtml(_logLines, 0, f.q);' in src


def test_events_center_has_search_type_filter_timer_and_log_jump():
    src = (WEB / 'static/js/events_center.js').read_text(encoding='utf-8')
    for marker in (
        'id="${scope}Type"', 'id="${scope}Q"',
        'data-on-click="eventsSearch"', 'function eventsSearch(scope)',
        "if(typeFilter) params.set('event_type', typeFilter);",
        "if(q) params.set('q', q);",
        '_syncEventTypeOptions(scope, data.event_types, typeFilter)',
        'async function openEventLog(file, context)',
        "data-on-click=\"openEventLog\" data-stop",
        '查看对应日志',
    ):
        assert marker in src, f'events_center.js 缺少: {marker}'


def test_core_clears_event_page_and_debug_timers():
    core = (WEB / 'static/js/core.js').read_text(encoding='utf-8')
    block = core[core.index('function _clearPageTimers'):core.index('function _clearAllTimers')]
    assert '_stopDebugTimer' in block
    assert '_stopEventsPageTimer' in block
    js_source()  # 所有脚本仍可被静态读取
