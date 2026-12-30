"""推送历史页 UI 回归：工具条统一、同包投递合并、单行截断与状态徽标。"""
from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')
MODEL = (WEB.parent / 'models' / 'subscription.py').read_text(encoding='utf-8')


def _history_source() -> str:
    src = js_source()
    start = src.index('function _histAttachBadge(d){')
    end = src.index('// 翻页: 只改 page, 保留当前过滤条件', start)
    return src[start:end]


def test_history_toolbar_and_result_filter():
    fn = _history_source()
    assert "const status=_q.get('status')||'';" in fn
    assert "if(status==='failed') list=list.filter(h=>_deliveryRows(h).length);" in fn
    assert '<div class="hist-toolbar">' in fn
    assert '<div class="hist-tabs" role="tablist"' in fn
    assert "data-on-click=\"histSetFilter\" data-args='${_dataArgs('status', v)}'" in fn
    assert '全部' in fn and '仅失败' in fn
    assert 'data-on-click="histResetFilter"' in fn
    assert 'data-on-click="history" data-tip="刷新列表"' in fn
    assert 'class="btn btn-xs btn-outline hist-clear-btn"' in fn
    assert '✅ 成功' not in fn and '❌ 失败' not in fn
    assert '📤 重推' not in fn and '📎' not in fn
    assert '${deliveryCount} 条投递' in fn


def test_history_groups_deliveries_and_truncates_cells():
    fn = _history_source()
    assert 'rowspan="${span}"' in fn
    assert 'class="hist-cell"><span class="hist-ell"' in fn
    assert 'class="hist-file"><span class="hist-file-txt"' in fn
    assert 'function _histUrgencyBadge(u){' in fn
    assert 'escHtml(u||\'normal\')' in fn
    assert '${_histUrgencyBadge(h.urgency)}' in fn
    assert 'class="hist-status ${ok?\'is-ok\':\'is-err\'}"' in fn
    assert 'data-on-click="resendTargeted"' in fn
    assert "icon('refresh')" in fn
    assert 'botTypes.has(chType)' in fn
    assert '群机器人渠道无个人收件人' in fn
    assert '.hist-att' in CSS and "icon('file')" in fn and "icon('alert')" in fn


def test_history_styles_and_resend_busy_state():
    assert '.hist-tbl{table-layout:fixed;min-width:1472px' in CSS
    assert '.hist-toolbar{' in CSS
    assert '.hist-status.is-ok{' in CSS and '.hist-status.is-err{' in CSS
    assert '.hist-urg.is-crit{' in CSS and '.hist-ell{' in CSS
    assert '.hist-clear-btn{' in CSS
    assert '.prod-act-btn.is-busy .ico{animation:histSpin' in CSS
    src = js_source()
    assert "classList.add('is-busy')" in src
    assert "b.innerHTML = icon('refresh');" in src


def test_history_shows_subscription_rule_name():
    fn = _history_source()
    # 后端补齐 rule_id / rule_name，前端按 id 映射兜底
    assert 'dl.rule_id, sr.name as rule_name' in MODEL
    assert 'LEFT JOIN subscription_rules sr ON dl.rule_id = sr.id' in MODEL
    assert 'const ruleNameById=new Map' in fn
    assert 'd.rule_name||(ruleId?ruleNameById.get(String(ruleId)):\'\')' in fn
    assert '<th class="w152">订阅规则</th>' in fn
    assert 'class="hist-rule-cell"' in fn
    assert 'class="hist-rule-link"' in fn
    assert 'data-on-click="histSetFilter"' in fn
    assert 'colspan="11"' in fn
    assert '.hist-rule-link{' in CSS
