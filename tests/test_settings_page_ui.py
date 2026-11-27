"""系统配置页分区卡片网格回归。

配置页与仪表盘统一使用 .cfg-grid 双列卡片：保存按钮只在页头，
各分区标题右侧保留生效时机提示，避免改回单列长表单。
"""
from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')


def test_settings_page_uses_section_card_grid():
    source = js_source()
    assert '<div class="cfg-grid">' in source
    # 9 个分区：开关/采集/存储/静默/高级/邮件限流/联系信息/系统事件/外部观测接入
    assert source.count('<div class="cfg-section">') == 9
    assert '.cfg-grid{display:grid;grid-template-columns:1fr 1fr' in CSS
    assert '@media (max-width:900px){.cfg-grid{grid-template-columns:1fr}}' in CSS


def test_settings_save_button_only_in_header():
    source = js_source()
    assert "data-on-click=\"${isCollecting?'forceStopAndSave':'saveSettings'}\"" in source
    # 页头之外不再保留整行宽的底部保存按钮
    assert '<button class="btn btn-primary" data-on-click="${isCollecting?' not in source


def test_settings_section_titles_keep_effect_hints():
    source = js_source()
    # 统一口径：要么「即时生效」，要么「保存后生效」，不允许分区缺标
    assert source.count('保存后生效') >= 7
    assert '>即时生效</span>' in source
    assert 'cfg-effect">即时生效<' in source
    assert '三项全填才展示' in source


def test_settings_header_sticky_and_dirty_indicator():
    source = js_source()
    # 长表单滚动时保存按钮仍可见，并提示未保存修改
    assert 'card-hd settings-hd items-center' in source
    assert 'id="settings-save-state"' in source
    assert '_settingsMarkDirty' in source
    assert '_settingsSaved' in source
    assert '.card-hd.settings-hd{position:sticky' in CSS


def test_settings_tooltip_uses_body_overlay():
    source = js_source()
    # 长文案提示改走 core.js 追加到 body 的固定浮窗，避免 CSS 伪元素撑宽文档
    assert "closest('.pill-tip,.tp,[data-tip]')" in source
    assert '.tp::after' not in CSS


def test_settings_page_exposes_prometheus_scrape_address():
    source = js_source()
    assert '🔌 外部观测接入' in source
    assert 'prometheusScrapeUrl()' in source
    assert 'copyPrometheusUrl()' in source
    assert "'/api/metrics?format=prometheus&hours=24'" in source
    assert 'MONITOR_METRICS_TOKEN' in source


def test_settings_page_drops_dead_rollback_confirm():
    source = js_source()
    assert 'cfg-rollback' not in source
    assert '回退确认次数' not in source
    assert 'rollback_confirm:' not in source
