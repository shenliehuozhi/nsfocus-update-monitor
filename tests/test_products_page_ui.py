"""产品页：包类型刷新日志展示 + 启用后包类型为空自动刷新。"""

from tests.frontend_source import WEB, js_source

CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')


def test_float_log_body_keeps_single_class_attr():
    """重复 class 属性会让 .log-body 丢失，refresh-pkg 日志永远写不进去。"""
    src = js_source()
    assert '<div class="json-pre" ${bodyAttrs}></div>' not in src
    assert "const cls = `json-pre${bodyClass ? ' ' + bodyClass : ''}`;" in src
    assert '<div id="${logId}-body" class="${cls}"></div>' in src
    assert "win.querySelector('.log-body')" in src


def test_float_log_wraps_long_lines():
    assert '.float-log .json-pre{white-space:pre-wrap' in CSS


def test_enabling_product_without_package_type_triggers_refresh():
    src = js_source()
    assert 'const needPkg=active&&prod&&!fmtPkgTypes(prod.package_type);' in src
    assert 'if(needPkg)refreshPkgType(id);' in src
    assert '包类型为空，正在自动刷新' in src


def test_batch_enable_warns_about_empty_package_types():
    assert '个包类型为空，请在该行点「刷新包类型」' in js_source()


def _js(name):
    return (WEB / 'static' / 'js' / name).read_text(encoding='utf-8')


def test_product_page_uses_tabs_search_sort_and_contextual_batch_bar():
    hist = _js('history.js')
    # 状态分段筛选替代旧下拉 + 静态统计数字
    assert 'id="prod-tabs"' in hist and 'role="tablist"' in hist
    assert 'id="prod-filter"' not in hist
    assert 'id="prod-search"' in hist and 'id="prod-sort"' in hist
    # 批量按钮收进上下文条，未选中时隐藏
    assert 'id="prod-batchbar"' in hist and 'prod-batchbar hidden' in hist
    assert 'data-on-click="prodClearSelection"' in hist
    # 旧编号列/独立入口 URL 列已移除，URL 收进产品单元格第二行
    assert 'data-label="#"' not in _js('products.js')
    assert 'class="prod-url"' in _js('products.js')
    assert '入口URL</th>' not in hist


def test_product_row_uses_switch_chips_and_inline_actions():
    prod = _js('products.js')
    start = prod.index('function _renderProductRows(prods){')
    end = prod.index('function filterProducts(resetPage=true){')
    row = prod[start:end]
    assert 'role="switch"' in row and 'class="prod-switch"' in row
    assert 'aria-checked="${active}"' in row
    assert 'prod-pkg-chip' in prod and 'function _prodPkgChips' in prod
    # 操作列空间充足：编辑/刷新/复制/删除直接外露为图标按钮，不再收进 ⋯ 菜单
    assert 'class="prod-ops"' in row and 'class="prod-act-btn' in row
    for fn in ('editProduct', 'refreshPkgType', 'prodCopyEntry', 'delProduct'):
        assert f'data-on-click="{fn}"' in row, fn
    assert 'prod-menu-btn' not in prod and 'function prodMenuToggle' not in prod
    assert 'function prodCopyEntry' in prod
    # 行内不再保留旧 emoji 图标按钮
    assert '✏️' not in row and '🔄' not in row
    # 异常行有高亮与行内重试
    assert 'prod-row-err' in row and 'class="prod-retry"' in row
    assert 'data-on-click="refreshPkgType"' in row


def test_product_checkbox_reveals_on_hover_and_selection():
    """表头全选常显以便发现批量功能；行内复选框默认隐藏，悬停/聚焦/已选/有选中项时才显示。"""
    assert '.tbl-prod .prod-check-cell input{opacity:0' in CSS
    assert '.prod-table-wrap.is-selecting .prod-check-cell input' in CSS
    assert '.tbl-prod #prod-sel-all{opacity:1}' in CSS
    assert "@media (hover:none){.tbl-prod .prod-check-cell input{opacity:1}}" in CSS
    acc = _js('account.js')
    assert "wrap.classList.toggle('is-selecting',n>0);" in acc


def test_confirm_dialogs_use_semantic_tone_and_svg_icon():
    core = _js('core.js')
    assert 'tone-${toneCls}' in core and "isWarning ? 'danger' : 'primary'" in core
    assert '/^[a-z0-9_-]+$/i.test(String(iconName' in core
    # 启用=绿色勾、禁用=蓝色暂停；不再是红色按钮 + 错误图标
    acc = _js('account.js')
    assert "active?'check':'pause'" in acc and "active?'success':'primary'" in acc
    assert '.confirm-btn-ok{background:var(--primary);color:#fff}' in CSS
    assert '.confirm-box.tone-success .confirm-btn-ok{background:var(--success)}' in CSS
    assert '.confirm-box.tone-danger .confirm-btn-ok{background:var(--danger)}' in CSS
    assert '.confirm-box.tone-warn .confirm-btn-ok{background:var(--warn)}' in CSS


def test_pkg_change_modal_explains_path_level_diff():
    """包类型集合未变但路径变化时，必须说清差异在哪，而不是自相矛盾的一句话。"""
    prod = _js('products.js')
    for s in ('目录路径检测到变化', '包类型与目录检测到变化', 'pkg-diff-box',
              'pathModified', '采集模式检测到变化', '本次采集结果与当前确认配置一致'):
        assert s in prod, s


def test_collect_feed_adds_download_button_and_avoids_horizontal_clip():
    data = _js('data.js')
    assert 'feed-act-dl' in data
    assert "encodeURIComponent(String(r.download_id))" in data
    assert '_drEl.scrollLeft = 0;' in data
    # 上下文条不随表格横向滚动；列宽可收缩，不再把第一列挤出视口
    assert '.data-right-wrap{display:flex;flex-direction:column;flex:1;min-width:0;' in CSS
    assert 'overflow:visible}' in CSS
    assert '.feed-c-act{flex:0 0 146px;width:146px}' in CSS
    assert '.feed-act-dl{' in CSS


def test_product_filters_cover_pending_and_error_states():
    prod = _js('products.js')
    assert "['pending','待确认']" in prod
    assert "['error','采集异常']" in prod
    assert "if(f==='pending')return !!p.package_type_changed;" in prod
    assert "if(f==='error')return !!p.is_active&&p.health_status==='error';" in prod
    assert 'function _renderProdTabs' in prod and 'function prodSetFilter' in prod


def test_product_payload_exposes_package_type_changed():
    from src.web.routes.system_routes import _product_safe
    changed = _product_safe({'id': 1, 'name': 'WAF', 'package_type_changed': 1})
    assert changed['package_type_changed'] == 1
    unchanged = _product_safe({'id': 2, 'name': 'IPS'})
    assert unchanged['package_type_changed'] == 0


def test_product_helpers_counts_sort_and_chips(tmp_path):
    """用 node 加载 products.js 验证纯函数：计数、排序、包类型芯片。"""
    import shutil
    import subprocess
    node = shutil.which('node')
    if not node:
        import pytest
        pytest.skip('找不到 node')
    src = (WEB / 'static' / 'js' / 'products.js').read_text(encoding='utf-8')
    script = r"""
const vm = require('vm');
const src = require('fs').readFileSync(process.argv[2], 'utf8');
const ctx = {
  window: { innerWidth: 1280 }, document: {}, console, Date, Math, String, JSON, Array, Object, parseInt, isNaN,
};
ctx.globalThis = ctx;
ctx._parseServerMs = t => {
  if (!t) return null;
  const s = String(t).trim().replace(/\.\d+/, '');
  const naive = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$/.test(s);
  const ms = Date.parse(naive ? s.replace(' ', 'T') + 'Z' : s.replace(' ', 'T'));
  return isNaN(ms) ? null : ms;
};
ctx.fmtTZ = (t, full) => String(t || '');
ctx.escHtml = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
ctx._dataArgs = (...a) => JSON.stringify(a);
ctx.icon = n => '<svg data-i="' + n + '"></svg>';
ctx.fmtPkgTypes = v => {
  if (!v) return '';
  const j = JSON.parse(v);
  const map = {sys: '系统', rule: '规则', engine: '引擎'};
  return (j.types || []).map(t => {
    const n = (j.paths || []).filter(p => (p.types || []).includes(t)).length;
    return (map[t] || t) + '(' + n + ')';
  }).join(', ');
};
vm.createContext(ctx);
vm.runInContext(src, ctx);
const assert = require('assert');
const c = ctx._prodCounts([
  {is_active: true, health_status: 'ok'},
  {is_active: false},
  {is_active: true, health_status: 'error', package_type_changed: 1},
]);
assert.deepStrictEqual(JSON.parse(JSON.stringify(c)), {all: 3, enabled: 2, disabled: 1, pending: 1, error: 1});
const sorted = ctx._prodSortList([{id: 1, name: 'B'}, {id: 2, name: 'A'}], 'name_asc').map(x => x.name);
assert.deepStrictEqual(sorted, ['A', 'B']);
const chips = ctx._prodPkgChips({
  package_type: JSON.stringify({types: ['sys', 'rule', 'engine'], paths: [{types: ['sys']}, {types: ['sys', 'rule', 'engine']}]}),
  package_type_changed: 1,
});
assert(chips.includes('系统') && chips.includes('+1') && chips.includes('待确认'));
const empty = ctx._prodPkgChips({package_type: '', package_type_changed: 0});
assert(empty.includes('未设置'));
console.log('ok');
"""
    script_path = tmp_path / 'prod_helpers.js'
    script_path.write_text(script, encoding='utf-8')
    result = subprocess.run([node, str(script_path), str(WEB / 'static' / 'js' / 'products.js')],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert 'ok' in result.stdout
