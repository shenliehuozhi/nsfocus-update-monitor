"""事件与日志页 UI 回归：状态/操作拆分、展开箭头、tab 与紧凑徽标。"""
from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')


def _events_source() -> str:
    src = js_source()
    start = src.index('const EVT_STATE_TABS=[')
    end = src.index('function _eventsFooterHtml(scope){', start)
    return src[start:end]


def _row_source() -> str:
    src = js_source()
    start = src.index('const EVT_SEV_CN=')
    end = src.index('// 表格行的展开/收起', start)
    return src[start:end]


def test_events_state_tabs_and_default_unread():
    fn = _events_source()
    assert "['', '全部'" in fn and "['open', '未读'" in fn
    assert "['acked', '已读未解决'" in fn and "['resolved', '已解决'" in fn
    assert 'function eventsSetState(scope, state)' in fn
    assert 'id="${scope}Tabs"' in fn
    assert 'id="${scope}State" class="hidden"' in fn
    assert '_eventsToolbarHtml(EVENTS_SCOPE_PAGE, \'open\')' in js_source()
    assert '🔴 CRITICAL' not in fn and '🔄 刷新' not in fn
    assert 'data-on-click="eventsReload"' in fn and "icon('refresh')" in fn
    assert 'data-on-click="eventsClearSearch"' in fn
    assert '.evt-tabs{' in CSS and '.evt-state.is-unread{' in CSS


def test_events_row_separates_status_and_actions():
    fn = _row_source()
    assert '<col class="w108">' in js_source()
    assert '<th class="evt-th ta-right">操作</th>' in js_source()
    assert 'const EVT_SEV_CN={CRITICAL:\'严重\',ERROR:\'错误\',WARNING:\'警告\',INFO:\'信息\'};' in fn
    assert '<i class="sev-dot"></i>' in fn
    assert 'class="evt-state is-unread"' in fn
    assert 'class="evt-state is-acked"' in fn
    assert 'class="evt-state is-resolved"' in fn
    assert 'class="prod-ops"' in fn
    assert "icon('eye')" in fn and "icon('check')" in fn
    assert 'class="evt-chevron"' in fn
    assert '<tr class="evt-row${isAlert?' in fn
    assert 'data-on-click="toggleEventsTableRow"' in fn
    assert 'colspan="8"' in fn
    assert 'class="hidden detail-row evt-detail-row"' in fn
    assert '.evt-title-inner{' in CSS and '.evt-detail-row td,' in CSS
    assert 'rowEl.closest(\'tr.evt-row\')?.classList.toggle(\'is-open\')' in js_source()


def test_logs_page_toolbar_icons_and_unread_note():
    src = js_source()
    start = src.index('async function logs(){')
    end = src.index('function _stopEventsPageTimer(){', start)
    fn = src[start:end]
    assert '未读 = 未确认且未解决' in fn
    assert 'id="logsEventsNote"' in fn and 'data-tip=' in fn
    assert "icon('list')} 表格视图" in fn
    assert "icon('download')} 当前视图" in fn
    assert "icon('copy')} 复制视图" in fn
    assert "icon('expand')} 全屏" in fn
    assert '⊞ 表格视图' not in fn and '⬇ 下载' not in fn and '📋 复制' not in fn and '⛶ 全屏' not in fn
    assert 'icon(\'file\')' in src and 'icon(\'list\')' in src
