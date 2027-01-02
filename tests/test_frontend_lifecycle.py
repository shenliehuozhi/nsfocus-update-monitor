"""前端生命周期/网络门禁：401、定时器、导航竞态、裸 fetch、CSS 自引用。

2026-11-11 审计发现四类“不会报错但会静默变坏”的问题：
- token 过期后 api() 只回 {code:401}，页面空白且不跳登录；
- 登出/切页只停了 3 个定时器，事件头 30s 轮询等继续打 401；
- 慢请求返回后直接覆盖 #app，用户已切走的页面被写成旧页；
- 11 处裸 fetch 绕开统一错误处理。

这里把它们钉成静态门禁，避免改动时回退。
"""
import re

from tests.frontend_source import ROOT, WEB, js_source, script_paths

CORE = (WEB / 'static/js/core.js').read_text(encoding='utf-8')


def test_api_handles_401_but_not_login_failure():
    assert 'r.status===401' in CORE
    # 登录接口的 401 是“密码错误”，不能触发“登录已过期”并清 token
    assert "path!=='/auth/login'" in CORE
    assert 'function _handleUnauthorized' in CORE
    handle = CORE[CORE.index('function _handleUnauthorized'):CORE.index('function api(')]
    assert '_clearAllTimers()' in handle
    assert 'localStorage.removeItem' in handle
    assert 'renderLogin()' in handle
    # 并发请求只提示一次
    assert '_authExpired' in handle


def test_logout_and_navigation_clear_timers():
    logout = CORE[CORE.index('function logout()'):]
    assert '_clearAllTimers();_currentPage=null;' in logout

    clear_all = CORE[CORE.index('function _clearAllTimers'):CORE.index('function logout()')]
    for marker in ('window._eventsCenterModalTimer',
                   '_collectPollTimer', '_collectBannerPollTimer', '_singleCollTimer',
                   'window._discTimer', '_banTimer', 'stopProductsPolls', '_stopBgRotation'):
        assert marker in clear_all, f'登出未清理 {marker}'

    page_timers = CORE[CORE.index('function _clearPageTimers'):CORE.index('function _clearAllTimers')]
    for marker in ('_logTimer', 'window._obsTimer', 'closeCveModal'):
        assert marker in page_timers, f'切页未清理 {marker}'

    show = CORE[CORE.index('function showPage('):]
    assert '_clearPageTimers(_currentPage)' in show
    assert '_navSeq++' in show
    # 全局 tooltip 挂在 body 上，切页时行已移除、mouseout 不会触发，必须主动收起
    assert '_hideTip();' in show
    assert "closest('.pill-tip,.tp,[data-tip]')" in CORE
    assert '_showTip(t)' in CORE
    # 页面渲染异常不能静默：async 页面函数的 rejection 要转成用户可见提示
    assert 'function _pageRenderError(' in CORE
    assert '_pageRenderError(n,' in show


def test_data_page_bootstraps_requests_in_one_parallel_batch():
    """首屏 4 个独立请求必须同一批并发发出，不能再串行等一个往返。"""
    data = (WEB / 'static/js/data.js').read_text(encoding='utf-8')
    start = data.index('async function dataPage')
    boot = data[start:data.index('const t0 = performance.now()', start)]
    assert boot.count('await Promise.all') == 1
    for endpoint in ("'/latest/snapshots'", "'/settings/config'",
                     "'/settings/scheduler'", "'/system/collect/progress'"):
        assert endpoint in boot, endpoint


def test_products_polling_has_cancel_hook():
    products = (WEB / 'static/js/products.js').read_text(encoding='utf-8')
    assert 'function stopProductsPolls' in products
    # 发现/刷新/确认三处轮询都要能取消
    assert products.count('_productsPollCleanup=()=>') == 3
    assert 'pollSSEAbort.abort()' in products


def test_async_pages_check_navigation_generation():
    pages = {
        'history.js': ['async function history', 'async function settings', 'async function products'],
        'data.js': ['async function dataPage'],
        'log_viewer.js': ['async function logs'],
        'pages.js': ['async function sessions', 'async function channels',
                     'async function customers', 'async function subscriptions'],
    }
    for filename, funcs in pages.items():
        text = (WEB / 'static/js' / filename).read_text(encoding='utf-8')
        for fn in funcs:
            start = text.index(fn)
            body = text[start:]
            # 函数体到下一个顶层 function/async function 为止
            nxt = re.search(r'\n(?:async )?function ', body[1:])
            body = body[:nxt.start() + 1] if nxt else body
            assert 'const _seq=_navSeq;' in body, f'{filename} {fn} 未记录导航代际'
            assert 'navStale(_seq)' in body, f'{filename} {fn} 写入 #app 前未校验代际'


def test_raw_fetch_is_allowlisted():
    # 只允许：api() 自身、SSE 流、导出文本/blob 响应
    allowed = {'core.js': 1, 'products.js': 1, 'tools.js': 3}
    for path in script_paths():
        count = len(re.findall(r'\bfetch\(', path.read_text(encoding='utf-8')))
        assert count == allowed.get(path.name, 0), (
            f'{path.name} 有 {count} 处裸 fetch，未走 api()；'
            '新增特殊响应请同步更新本测试的 allowlist'
        )


def test_auth_uses_httponly_cookie_and_csrf():
    # 登录凭证不再写入 localStorage（唯一保留读取是升级前旧标签页的迁移副本）
    assert "localStorage.setItem('token'" not in js_source()
    assert "X-CSRF-Token" in CORE and 'nsm_csrf' in CORE
    assert "credentials:'same-origin'" in CORE

    # 登出要通知服务端清 Cookie；刷新后先问 /auth/me（凭证在 Cookie 里，T 为 null）
    logout = CORE[CORE.index('function logout()'):]
    assert "api('/auth/logout',{method:'POST'})" in logout
    bootstrap = (WEB / 'static/js/bootstrap.js').read_text(encoding='utf-8')
    assert "api('/auth/me')" in bootstrap

    # 例外里的裸 fetch 也不能再手拼 Bearer；CSRF 头由 _authHeaders() 统一提供
    for name in ('products.js', 'tools.js'):
        text = (WEB / 'static/js' / name).read_text(encoding='utf-8')
        assert 'Bearer ' not in text, f'{name} 仍在手工拼 Bearer'


def test_css_has_no_self_referential_custom_properties():
    css = (WEB / 'static/css/app.css').read_text(encoding='utf-8')
    root = css[:css.index('}')]
    bad = re.findall(r'(--[\w-]+)\s*:\s*var\(\1\)', root)
    assert not bad, f'CSS 变量自引用（解析为无效值）: {bad}'

def test_progress_banners_terminal_and_disc_guard():
    """采集/发现/单产品进度条：终态必须收尾、失败不能报绿、横幅不能复活或叠加。"""
    coll = (WEB / 'static/js/collection.js').read_text(encoding='utf-8')
    hist = (WEB / 'static/js/history.js').read_text(encoding='utf-8')
    data = (WEB / 'static/js/data.js').read_text(encoding='utf-8')
    prods = (WEB / 'static/js/products.js').read_text(encoding='utf-8')
    pages = (WEB / 'static/js/pages.js').read_text(encoding='utf-8')
    sched = (ROOT / 'src/core/scheduler.py').read_text(encoding='utf-8')
    # 终态立即停轮询并解锁，隐藏定时器只排一次
    assert '_collectRunning = false;' in coll[coll.index('function _finishCollectBannerPoll'):coll.index('function _scheduleCollectBannerHide')]
    assert '_finishCollectBannerPoll();' in coll
    assert coll.count('_scheduleCollectBannerHide()') == 2
    assert 'if (p.is_single)' in coll and '_singleBannerDismissed' in coll
    # 失败终态不能显示绿色完成
    assert "❌ 采集失败" in hist and "⚠️ 采集完成（含异常）" in hist
    assert 'function _collectBannerHasError' in hist
    assert 'function collectPhaseLabel' in hist
    # 发现横幅：尊重用户隐藏、防定时器叠加、状态丢失时收尾
    assert 'function _checkDiscBanner(fromNav)' in hist
    assert 'if(window._discBannerHidden) return;' in hist
    assert 'window._discBannerHidden=true;' in hist
    assert 'if(!s.data || !s.data.phase)' in hist
    assert 'window._discModalTimer=setInterval' in hist
    assert "if(id==='disc'&&window._discModalTimer)" in hist
    assert "'cancelled':'⏹ 已取消'" in pages
    # 单产品横幅：百分比与全局一致、不回退、终态停轮询
    assert "'collecting':25,'detecting':50,'notifying':75" in coll
    assert 'Math.max(prev, _singlePhasePct(state.phase))' in coll
    assert "clearInterval(_singleCollTimer); _singleCollTimer = null;" in coll
    # 采集数据页顶部进度由全局轮询统一驱动
    assert 'id="dataCollectProgress"' in data and 'function _updateDataProgress' in data
    assert '_updateDataProgress(p)' in coll
    # 应用发现结果英文阶段串与单产品互斥标记
    assert '^updating_pkg ' in prods
    assert "'is_single': False" in sched and "_progress['is_single'] = True" in sched
    assert "_progress['phase'] = 'error'" in sched
    assert "_emit('collecting')" in sched and "product='Starting...'" not in sched


def test_no_redundant_discover_status_requests():
    """切页不应为侧边栏导航链接误触发发现状态请求，未登录时也不发请求。"""
    hist = (WEB / 'static/js/history.js').read_text(encoding='utf-8')
    check = hist[hist.index('function _checkDiscBanner(fromNav){'):hist.index('function _hideDiscBanner()')]
    assert 'if(!U) return;' in check
    assert "document.querySelector('[data-page=\"products\"]')" not in check
    assert "document.getElementById('disc-area')" in check
    show = CORE[CORE.index('function showPage('):]
    assert 'window._lastNavProbe' in show
    assert '_navProbeNow-window._lastNavProbe>4000' in show
    assert '_collectRunning||window._pendingDiscResult' in show


def test_nav_switch_renders_skeleton_before_async_pages():
    """v41：切菜单必须立即刷新内容区为加载骨架。

    8 个页面函数（sessions/channels/subscriptions/customers/history/settings/
    products/logs）在首个 await 接口之后才写 DOM；不先渲染骨架的话，接口慢或
    失败时旧页面会一直停留，看起来像「切了菜单没反应」。
    """
    show = CORE[CORE.index('function showPage('):CORE.index('function typeCN(')]
    # 骨架在调用页面函数之前写入，且带可识别的 id 供错误兜底使用
    assert 'id="pageSkeleton"' in show
    sk = show.index('id="pageSkeleton"')
    call = show.index('const p=pages[n]();')
    assert sk < call
    assert "document.getElementById('app').innerHTML" in show[:call]

    # 渲染失败时骨架要被替换成错误卡片+重试入口，而不是永远「正在加载」
    err = CORE[CORE.index('function _pageRenderError('):CORE.index('function typeCN(')]
    assert "document.getElementById('pageSkeleton')" in err
    assert "sk.removeAttribute('id')" in err
    assert "data-on-click=\"_retryPage\"" in err
    assert 'function _retryPage(p){showPage(p);}' in CORE


def test_async_pages_render_skeleton_guard_keeps_stale_write_out():
    """v41：骨架兜底不能破坏代际守卫——迟到的旧页面渲染仍不得覆盖新页面。"""
    show = CORE[CORE.index('function showPage('):CORE.index('function typeCN(')]
    # 骨架写入位置必须在 _navSeq++ 之后（代际已更新，旧渲染会被 navStale 拦截）
    assert show.index('_navSeq++') < show.index('id="pageSkeleton"')
