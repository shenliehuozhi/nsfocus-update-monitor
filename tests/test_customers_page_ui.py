"""客户管理页 UI 回归：推送筛选/搜索/排序、主副行、版本芯片、成功率徽标、行内图标操作。"""
from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')


def _customers_source() -> str:
    src = js_source()
    start = src.index('// ── Customers ──')
    end = src.index('function _assetLabel(a)')
    return src[start:end]


def _modal_source() -> str:
    src = js_source()
    start = src.index('function openCModal(')
    end = src.index('function esc(s){')
    return src[start:end]


def test_customer_page_has_tabs_search_and_sort():
    fn = _customers_source()
    assert 'id="cust-tabs"' in fn and 'role="tablist"' in fn
    assert 'id="cust-search"' in fn and 'id="cust-sort"' in fn
    assert 'class="prod-toolbar"' in fn and 'class="prod-tabs"' in fn
    assert "CUST_TABS=[['all','全部'],['pushed','有推送'],['none','无推送'],['error','推送异常']]" in fn
    assert 'function custSetFilter(key)' in fn
    assert 'function filterCustomers()' in fn
    assert 'function custResetFilters()' in fn
    assert "data-on-click=\"_gotoHistoryDays\"" in fn


def test_customer_row_merges_name_company_and_drops_id_column():
    fn = _customers_source()
    assert '<th class="w50">ID</th>' not in fn
    assert 'cust-name-cell' in fn and 'class="cust-comp"' in fn
    # 名称=公司时不重复显示副标题
    assert 'const sub=co&&co!==name?' in fn


def test_customer_products_render_as_chips_with_overflow():
    fn = _customers_source()
    assert 'function _custVerChips(c)' in fn
    assert 'class="cust-ver-chip"' in fn
    assert 'const max=2;' in fn
    assert 'is-more' in fn and '+${rows.length-max}' in fn
    assert 'is-empty' in fn
    assert 'data-tip="${escHtml(full)}"' in fn


def test_customer_push_cell_uses_rate_badge_and_failure_count():
    fn = _customers_source()
    assert 'function _custPushInfo(cid)' in fn
    assert 'cust-rate is-${i.state}' in fn
    assert 'cust-push-cnt' in fn
    assert 'cust-push-fail' in fn
    assert 'cust-push-none' in fn
    assert "failed>0?(rate>=80?'warn':'danger'):'ok'" in fn
    # 旧的灰字 "近30天无推送" / "N 次 · X%" 拼串已替换
    assert '近30天无推送</span>' not in fn
    assert "次 · ${rate}%" not in fn


def test_customer_attachment_and_ops_are_lightweight():
    fn = _customers_source()
    assert 'cust-att-chip' in fn and 'cust-att-default' in fn
    assert '>默认<' in fn
    # 操作列改为与产品管理一致的 28px 图标按钮，不再每行放实心红删除按钮
    assert 'class="prod-ops"' in fn and 'prod-act-btn' in fn
    assert 'btn btn-danger btn-xs' not in fn
    for fn_name in ('openSvcReport', 'openCModal', '_gotoHistoryDays', 'delC'):
        assert f'data-on-click="{fn_name}"' in fn, fn_name
    assert "icon('file')" in fn and "icon('edit')" in fn and "icon('history')" in fn and "icon('trash')" in fn


def test_customer_email_copy_button_and_helper():
    fn = _customers_source()
    assert 'class="prod-act-btn cust-copy"' in fn
    assert 'data-on-click="custCopyEmail"' in fn
    assert 'function custCopyEmail(email)' in fn
    assert "toast(ok?'已复制邮箱':'复制失败，请手动复制'" in fn
    assert '.cust-mail:hover .cust-copy,.cust-mail:focus-within .cust-copy{opacity:1}' in CSS
    assert '@media (hover:none){.cust-copy{opacity:1}}' in CSS


def test_delete_confirm_mentions_customer_name():
    src = js_source()
    assert 'async function delC(id, name){' in src
    assert '删除客户「${escHtml(name)}」？' in src


def test_customer_modal_removes_empty_form_column():
    m = _modal_source()
    assert '<div class="form-group"></div>' not in m
    assert '0 = 使用全局设置；最高 100 MB，超过上限的包不附附件、仅提供下载链接' in m


def test_customer_styles_and_mobile_card_layout():
    assert '.cust-rate.is-ok{background:var(--success-light);color:var(--success-text)}' in CSS
    assert '.cust-rate.is-warn{background:var(--warn-light);color:var(--warn-text)}' in CSS
    assert '.cust-rate.is-danger{background:var(--danger-light);color:var(--danger-text)}' in CSS
    assert '.cust-ver-chip.is-more' in CSS and '.cust-ver-chip.is-empty' in CSS
    assert '@media (min-width:769px){.tbl-scroll>table.tbl-cust{min-width:900px}}' in CSS
    # 移动端首个数据行不能被 thead 隐藏规则误伤
    assert '.rule-tbl thead,.tbl-cust thead{display:none}' in CSS
    assert '.rule-tbl tr:first-child' not in CSS
    assert '.tbl-cust td.cust-ops-cell{display:flex;justify-content:flex-end' in CSS
