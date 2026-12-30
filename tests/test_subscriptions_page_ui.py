"""订阅规则页 UI 回归：状态开关、筛选/搜索/排序、条件摘要 chip、命中徽标、推送模板合并列与行内图标操作。"""
from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')


def _subs_source() -> str:
    src = js_source()
    start = src.index('let _rulePushStats=null;')
    end = src.index('function _gotoRuleHistoryDays(days,rid){')
    return src[start:end]


def _page_source() -> str:
    src = js_source()
    start = src.index('async function subscriptions(keepState){')
    end = src.index('// 订阅规则命中统计')
    return src[start:end]


def _tpl_source() -> str:
    src = js_source()
    start = src.index('function renderRuleTemplateSummary(r,channels){')
    end = src.index('function getChannelById(cid){')
    return src[start:end]


def test_subscription_page_has_toolbar_tabs_search_and_sort():
    page = _page_source()
    assert 'id="rule-tabs"' in page and 'role="tablist"' in page
    assert 'id="rule-search"' in page and 'id="rule-sort"' in page
    assert 'class="prod-toolbar"' in page and 'class="prod-tabs"' in page
    src = js_source()
    assert "const RULE_TABS=[['all','全部'],['enabled','启用'],['disabled','已停用'],['nomatch','未命中']];" in src
    assert 'function ruleSetFilter(key)' in src
    assert 'function filterRules()' in src
    assert 'function ruleResetFilters()' in src
    for opt in ('命中包数 多→少', '最近命中 新→旧', '名称 A→Z'):
        assert opt in page


def test_rule_columns_merged_and_id_removed():
    page = _page_source()
    assert '<th class="w44">ID</th>' not in page
    assert '<th class="rule-status-cell">状态</th>' in page
    assert '<th class="rule-name-cell">规则</th>' in page
    assert '<th class="rule-cust-cell">客户 / 邮箱</th>' in page
    assert '<th class="rule-notify-cell">通知对象</th>' in page
    assert '<th class="rule-cond-cell">订阅条件</th>' in page
    assert '<th class="rule-hit-cell"' in page
    assert '<th class="rule-pushset-cell"' in page
    assert '<th class="rule-ops-cell">操作</th>' in page
    # 旧的独立「推送」「通知模板」「有效期」列已合并
    assert '<th class="w52">推送</th>' not in page
    assert '<th class="w96">通知模板</th>' not in page
    assert '<th class="w86">有效期</th>' not in page
    assert '推送与模板' in page


def test_rule_status_uses_switch_and_actions_are_icons():
    src = js_source()
    assert 'class="prod-switch" role="switch" aria-checked=' in src
    assert 'data-on-click="toggleRule"' in src
    subs = _subs_source()
    assert 'rule-off-chip' not in subs
    assert '📢' not in subs
    assert 'rule-rb' in subs and "icon('refresh')" in subs
    assert 'class="prod-ops"' in subs and 'prod-act-btn' in subs
    assert 'btn btn-danger btn-xs' not in subs
    assert "icon('edit')" in subs and "icon('trash')" in subs
    assert 'data-on-click="openRModal"' in subs and 'data-on-click="delRule"' in subs


def test_rule_conditions_are_summary_chips_with_overflow():
    src = js_source()
    assert 'function _ruleCondChip(c)' in src
    assert 'rule-cond-prod' in src and 'rule-cond-node' in src
    assert 'rule-cond-chip' in src
    assert 'const max=2;' in src
    assert '+${chains.length-max}' in src
    assert 'is-more' in src and 'is-stale' in src
    # 完整路径与匹配方式放在 tooltip，不在 chip 里平铺
    assert "arr.join(' › ')" in src
    assert "匹配方式: ${isLeaf?'精确到该节点':'含子节点'}" in src


def test_rule_hit_cell_uses_pill_and_clickable_hint():
    src = js_source()
    assert 'function _ruleMatchInfo(rid)' in src
    assert 'rule-hit-btn' in src
    assert 'rule-hit-pkg' in src and 'rule-hit-age' in src
    assert 'rule-hit-none' in src and '近30天未命中' in src
    assert 'data-on-click="_gotoRuleHistoryDays"' in src
    assert 'class="pointer"' not in src[src.index('function _rulePushCell(rid){'):src.index('function _gotoRuleHistoryDays')]


def test_rule_notify_column_is_summary_only():
    src = js_source()
    assert 'function _ruleNotifyMerged(rule)' in src
    assert 'rule-notify-line' in src and 'rule-notify-chip' in src and 'rule-notify-rc' in src
    assert '等${recips.length}人' in src
    assert '收件人: ${recips.join' in src
    # 不再把客户名拼在收件人后面
    assert 'custTag' not in src


def test_rule_template_and_validity_merged():
    tpl = _tpl_source()
    assert 'rule-tpl-line' in tpl and 'rule-tpl-lines' in tpl
    # 推送与模板列不再重复显示渠道类型胶囊,只留模板与「邮件 HTML」等中性文字
    assert 'chTypeChip(chType)' not in tpl
    assert 'info.html' in tpl
    assert 'rule-tpl-more' in tpl
    src = js_source()
    assert 'function _rulePushSetCell(r,channels)' in src
    assert 'rule-digest-chip' in src
    assert 'class="rule-valid-empty">长期' in src
    assert 'rule-valid is-expired' in src and '已过期' in src


def test_delete_confirm_mentions_rule_name():
    src = js_source()
    assert 'async function delRule(id, name){' in src
    assert '删除订阅规则「${escHtml(name)}」？' in src


def test_rule_css_switch_badges_and_mobile():
    # 停用行不再整行降透明度
    assert '.rule-row-off td:not(.rule-status-cell)' not in CSS
    assert '.rule-cond-chip{' in CSS
    assert '.rule-cond-chip.is-more{' in CSS
    assert '.rule-hit-pkg{' in CSS
    assert '.rule-hit-none{' in CSS
    assert '.rule-valid.is-expired{' in CSS
    assert '.rule-tpl-line{' in CSS
    assert '.rule-tbl .rule-ops-cell{width:7%' in CSS
    # 移动端首行误隐藏问题修复
    assert '.rule-tbl thead,.rule-tbl tr:first-child,.tbl-cust thead{display:none}' not in CSS
    assert '.rule-tbl thead,.tbl-cust thead{display:none}' in CSS
