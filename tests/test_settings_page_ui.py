"""系统配置页 UI 回归：开关总览 + 参数分区、sticky 保存条与状态标签。"""
from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')
INDEX = (WEB / 'templates' / 'index.html').read_text(encoding='utf-8')


def _settings_source() -> str:
    src = js_source()
    start = src.index('async function settings(){')
    end = src.index('// 自动发现 banner', start)
    return src[start:end]


def test_settings_two_column_ordered_layout():
    fn = _settings_source()
    # 必须把模板写入 #app，否则点击「系统配置」后页面无反应
    assert "document.getElementById('app').innerHTML=`<div class=\"card settings-card\">" in fn
    assert '<div class="cfg-grid">' in fn
    assert fn.count('<div class="cfg-col">') == 2
    assert "${icon('zap')}即时生效开关" in fn
    assert "${icon('settings')}保存后生效开关" in fn
    assert "${icon('activity')}采集设置" in fn
    assert "${icon('database')}存储与保留" in fn
    assert "${icon('refresh')}探测与预检" in fn
    assert "${icon('pause')}静默与频率" in fn
    assert "${icon('users')}通知联系信息" in fn
    assert '<div class="cfg-switches">' in fn
    assert 'class="cfg-section cfg-switch-group is-instant"' in fn
    assert 'class="cfg-switch-grid"' in fn
    assert '.cfg-col' in CSS
    assert '.cfg-grid{display:grid!important' in CSS
    assert '.cfg-switches{' in CSS
    assert '.cfg-switch-group{' in CSS
    assert '.cfg-switch-grid{' in CSS


def test_settings_sticky_save_bar_and_dirty_state():
    fn = _settings_source()
    assert '<div class="settings-save-bar" id="settings-save-bar">' in fn
    assert 'id="settings-save-state"' in fn
    assert "document.getElementById('settings-save-bar')?.classList.add('is-dirty')" in fn
    assert "document.getElementById('settings-save-bar')?.classList.remove('is-dirty')" in fn
    assert '修改后点击右侧按钮保存' in fn
    assert '.settings-save-bar{position:sticky' in CSS
    assert 'settings-save-state is-dirty' in fn


def test_settings_replaces_emoji_and_repeats_no_save_hint():
    fn = _settings_source()
    for emoji in ('🔶', '📡', '💾', '🔇', '⏰', '📧', '📤', '🔔', '🔌', '🔧', '🔒', '✏️'):
        assert emoji not in fn, emoji
    assert '<span class="ml-auto fw400 fs115 text-muted">保存后生效</span>' not in fn
    assert fn.count('保存后生效') <= 1
    assert '${icon(\'key\')}<span>Web 访问来源白名单</span>' in fn
    assert 'API 仅限本机' not in fn
    assert 'API 访问来源白名单' not in fn
    assert '${icon(\'pause\')}<span>维护模式</span>' in fn
    assert '${icon(\'edit\')} 编辑' in fn
    assert 'symbol id="i-eye"' in INDEX and 'symbol id="i-expand"' in INDEX


def test_settings_toggle_rows_and_status_chips():
    fn = _settings_source()
    assert fn.count('class="cfg-flag') >= 8
    assert 'cfg-toggle-row' not in fn
    assert 'class="cfg-flag-copy"' in fn and 'class="cfg-flag-title"' in fn
    assert 'class="cfg-stats"' in fn
    assert '上次备份' in fn and '备份占用' in fn and '磁盘剩余' in fn
    assert '.cfg-switch-grid{' in CSS
    assert '.cfg-flag{justify-content:space-between' in CSS
    assert '.cfg-stats{' in CSS and '.cfg-stat{' in CSS


def test_settings_hides_external_observability_section():
    fn = _settings_source()
    src = js_source()
    assert '外部观测接入' not in fn
    assert 'Prometheus 抓取' not in fn
    assert 'promScrapeUrl' not in fn
    assert 'prometheusScrapeUrl' not in src
    assert 'copyPrometheusUrl' not in src
    assert '.obs-code' not in CSS


def test_settings_web_allowlist_ui():
    fn = _settings_source()
    src = js_source()
    # 白名单配置收进弹窗，主页面只保留一行紧凑开关 + 状态摘要
    assert 'id="cfg-weballow-row"' in fn
    assert 'data-list="${escAttr(cfg.web_allowlist||\'\')}"' in fn
    assert 'id="cfg-weballow"' in fn
    assert 'data-on-change="_toggleWebAllowlist"' in fn
    assert 'data-on-click="openWebAllowlistModal"' in fn
    assert '_webAllowlistSummary(cfg.web_allowlist_enabled, cfg.web_allowlist)' in fn
    assert 'id="web-allowlist-box"' not in fn
    assert 'id="cfg-web-allowlist"' not in fn
    assert 'async function _toggleWebAllowlist(el){' in src
    assert 'async function openWebAllowlistModal(){' in src
    assert 'function _webAllowlistSummary(' in src
    assert 'function fillCurrentRemoteIp(){' in src
    assert 'id="cfg-web-allowlist"' in src
    assert 'data-on-click="fillCurrentRemoteIp"' in src
    assert 'current_remote_ip' in src
    assert 'window._webAllowlistDraft' in src
    assert 'window._webAllowlistDraft=el.value' in src
    assert '_toggleApiAllowlist' not in src
    assert 'saveWebAllowlist' not in src
    assert 'api_localhost_only:' not in src
    assert '.cfg-allowlist-edit{' in CSS
    assert '.wl-modal-body{' in CSS
    assert '本机回环始终放行' in src
    assert '页面、静态资源与全部接口' in src


def test_settings_all_switches_centralized_in_overview():
    fn = _settings_source()
    switches = fn[fn.index('<div class="cfg-switches">'):fn.index('<div class="cfg-grid">')]
    params = fn[fn.index('<div class="cfg-grid">'):]
    all_ids = [
        'cfg-maintenance', 'cfg-weballow', 'cfg-scheduler-enabled',
        'cfg-attach-cache-enabled', 'cfg-quiet-enabled',
        'cfg-heartbeat-enabled', 'cfg-channel-health', 'cfg-release-watch',
        'cfg-event-enabled',
    ]
    assert len(all_ids) == 9
    for sid in all_ids:
        assert f'id="{sid}"' in switches, sid
        assert f'id="{sid}"' not in params, sid
    assert switches.count('class="toggle-switch"') == 9
    assert 'class="toggle-switch"' not in params
    # 联动目标（条件参数区）仍在下方参数卡片中
    for pid in ('attach-cache-opts', 'quiet-times', 'heartbeat-interval-row', 'event-config-area'):
        assert f'id="{pid}"' in params, pid


def test_settings_dirty_only_for_save_switches():
    fn = _settings_source()
    assert "t.closest('.cfg-switch-group.is-instant')" in fn
    assert "t.id==='cfg-scheduler-enabled'" in fn
    # 保存后生效的开关拨动后应提示未保存
    assert "t.closest('.cfg-flag')" not in fn
