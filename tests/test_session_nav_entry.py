"""会话凭证导航与入口回归：导航改名换位、异常角标、仪表盘直达与页内说明。"""
from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')
INDEX = (WEB / 'templates' / 'index.html').read_text(encoding='utf-8')
CORE = (WEB / 'static' / 'js' / 'core.js').read_text(encoding='utf-8')
PAGES = js_source()
OBS = (WEB / 'static' / 'js' / 'observability.js').read_text(encoding='utf-8')


def _sessions_source() -> str:
    start = PAGES.index('async function sessions(){')
    end = PAGES.index('// ── Channels ──', start)
    return PAGES[start:end]


def test_nav_renamed_and_moved_next_to_data():
    assert 'data-page="sessions">Session管理' in INDEX
    assert 'data-page="sessions">Session<' not in INDEX
    assert '会话凭证' not in INDEX
    assert '${icon(\'key\')}Session管理 ' in _sessions_source()
    assert 'id="nav-session-badge"' in INDEX
    pages = [line.split('data-page="')[1].split('"')[0] for line in INDEX.splitlines() if 'data-page="' in line]
    assert pages.index('sessions') == pages.index('data') + 1
    assert pages.index('sessions') > pages.index('customers')
    assert pages.index('channels') < pages.index('sessions')


def test_session_nav_badge_from_pool_status():
    assert 'function updateSessionNavBadge(pool)' in PAGES
    assert '_sessionAlertCount=(alert>0||noCollect)?(alert>0?alert:\'!\'):0;' in PAGES
    assert "(pool.expired||0)+(pool.active_but_expired||0)" in PAGES
    assert '!pool.active_collect' in PAGES
    assert 'async function refreshSessionNavBadge()' in PAGES
    assert "api('/sessions')" in PAGES
    assert 'badge.classList.add(\'show\')' in PAGES
    assert 'badge.classList.remove(\'show\')' in PAGES
    # 移动端红点同时覆盖待确认与会话异常
    assert 'if(window._pendingDiscResult||_sessionAlertCount){tb.classList.add(\'show\');}' in PAGES
    # 切页全局探针 + 60s 周期刷新，不切页也能发现凭证失效
    assert "if(typeof refreshSessionNavBadge==='function')refreshSessionNavBadge();" in CORE
    assert 'window._sessionBadgeTimer=setInterval(' in CORE
    assert '},60000);' in CORE
    # 页面渲染后直接用本次 pool 同步角标，避免多一次请求
    assert 'updateSessionNavBadge(pool);' in _sessions_source()


def test_obs_session_card_direct_entry():
    fn = OBS[OBS.index('function _obsSessionCard(sess){'):OBS.index('function _obsCustomersCard(){')]
    assert '🔑 Session管理状态' in fn
    assert 'data-on-click="showPage"' in fn
    assert "${_dataArgs('sessions')}" in fn
    assert '>去处理</button>' in fn
    assert '会话凭证' not in fn


def test_session_page_inline_legend_and_heartbeat_panel():
    fn = _sessions_source()
    assert 'id="sesHbPanel"' in fn
    assert 'id="hbModal"' not in fn
    assert 'class="ses-legend"' in fn
    assert '访问过虚拟化上传页面' in fn
    assert '302跳转/凭证失效' in fn
    assert '点击在页内展开心跳历史' in fn
    hb = PAGES[PAGES.index('async function showHbHistory(sid){'):PAGES.index('// ── Channels ──')]
    assert "document.getElementById('sesHbPanel')" in hb
    assert 'class="ses-hb-panel"' in hb
    assert 'overlay-998' not in hb
    assert '.ses-legend{' in CSS
    assert '.ses-hb-panel{' in CSS
