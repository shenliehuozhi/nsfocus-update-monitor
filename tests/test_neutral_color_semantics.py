"""订阅规则/全站配色语义回归：彩色只留给异常，分类信息与开关统一中性/主色。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / 'src/web/static/css/app.css').read_text(encoding='utf-8')
DATA_JS = (ROOT / 'src/web/static/js/data.js').read_text(encoding='utf-8')
PAGES_JS = (ROOT / 'src/web/static/js/pages.js').read_text(encoding='utf-8')


def _section(src, start, end):
    return src[src.index(start):src.index(end, src.index(start))]


def test_channel_type_chip_is_neutral_across_all_types():
    sec = _section(DATA_JS, 'const CH_TYPE_STYLE = {', 'const CH_TYPE_CN')
    assert '#dc2626' not in sec and '#0ca678' not in sec
    assert '#1d4ed8' not in sec and '#5b21b6' not in sec
    assert "{icon:'M'}" in sec and "{icon:'FS'}" in sec
    assert "{icon:'GW'}" in sec and "{icon:'DT'}" in sec
    css_sec = _section(CSS, '/* 渠道类型 chip:', '/* 通知渠道列表：')
    assert '.ch-type-email,.ch-type-wecom,.ch-type-dingtalk,.ch-type-feishu,.ch-type-apprise,.ch-type-default{background:var(--gray-bg)' in css_sec
    assert '.ch-type-icon{display:inline-flex' in css_sec
    assert 'background:#64748b;color:#fff' in css_sec
    assert '#dc2626' not in css_sec and '#0ca678' not in css_sec
    assert '#5b21b6' not in css_sec and '#1d4ed8' not in css_sec


def test_template_column_does_not_repeat_channel_chip():
    sec = _section(PAGES_JS, 'function renderRuleTemplateSummary(', 'function getChannelById(')
    assert 'chTypeChip(' not in sec
    assert 'info.html' in sec
    assert '「通知对象」列已显示渠道类型' in sec


def test_template_badges_and_match_badges_are_monochrome():
    sec = _section(CSS, '/* 订阅规则：模板/匹配标记', '/* 订阅规则 · 通知对象')
    assert '.tpl-badge-a,.tpl-badge-b,.tpl-badge-c,.tpl-badge-d{background:var(--gray-bg)' in sec
    assert '#fef9c3' not in sec and '#f3e8ff' not in sec
    assert '#92400e' not in sec and '#6b21a8' not in sec
    assert '.match-leaf,.match-sub{background:var(--gray-bg);color:var(--gray-muted)}' in sec


def test_condition_and_hit_cells_are_plain():
    sec = _section(CSS, '.rule-cond-chip{display:inline-flex', '.rule-pushset{')
    assert '.rule-cond-chip{' in sec and 'border:1px solid var(--border)' in sec
    assert '.rule-cond-all{' in sec and 'color:var(--gray-muted)' in sec
    assert '.rule-cond-node{' in sec and 'color:var(--text)' in sec
    assert '.rule-hit-pkg{display:inline-flex;align-items:center;color:var(--text)' in sec
    assert 'var(--success-light)' not in sec
    assert '.rule-hit-pkg.is-warn{' in sec
    assert '.rule-cond-chip.is-stale{border-color:var(--danger-border)' in sec
    assert '.rule-valid.is-expired{' in CSS


def test_switches_use_primary_blue_sitewide():
    assert '/* 全站启用开关统一主色蓝' in CSS
    assert '.prod-switch[aria-checked="true"],.ch-switch[aria-checked="true"]{background:var(--primary);border-color:var(--primary)}' in CSS
    assert 'var(--success)' not in CSS[CSS.index('.prod-switch,.ch-switch{'):CSS.index('.prod-pkg-btn{')]


def test_tpl_meta_has_no_hardcoded_colors():
    sec = _section(PAGES_JS, 'const TPL_META={', 'function tplBadgeHtml(')
    assert 'bg:' not in sec and 'fg:' not in sec
