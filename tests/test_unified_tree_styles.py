"""产品管理包类型树与采集数据产品树统一复用共享 .pp-* 层级路径视觉。"""
from tests.frontend_source import WEB, js_source

JS = js_source()
PRODUCTS = (WEB / 'static' / 'js' / 'products.js').read_text(encoding='utf-8')
DATA = (WEB / 'static' / 'js' / 'data.js').read_text(encoding='utf-8')
CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')


def test_pkgtype_tree_uses_shared_pp_visuals():
    """包类型设置弹窗的目录树复用 chain_picker 的清洗层级与 .pp-* 折叠分支。"""
    for needle in (
        'function _prodCleanSegs(chain, prodName)',
        'function _prodCleanChainTree(paths, prodName)',
        'function _prodNameCleanChildren(node)',
        'function buildTreeHtml(pt, MAP)',
        'function ptTreeToggle(el, ev)',
        "typeof _cpCleanSegs === 'function'",
        "typeof _ppLeafMeta === 'function'",
        'class="pp-tree pt-tree"',
        'class="pp-branch-hd lv${lv} pt-br-hd"',
        'class="cp-branch-arrow"',
        'class="pp-bsub hidden"',
        'class="pp-row pt-row"',
        'class="pp-ico ${meta.cls}"',
        'class="pp-name"',
        'data-on-click="ptTreeToggle"',
        'data-on-keydown="ptTreeToggle"',
    ):
        assert needle in PRODUCTS, needle
    assert '.list-box-320' not in PRODUCTS
    assert '<div class="pt-list">' in PRODUCTS
    assert '点击分支标题展开/收起' in PRODUCTS
    for needle in (
        '.pt-list{border:1px solid var(--border)',
        '.pt-tree{gap:4px}',
        '.pt-tree .pp-branch-hd:hover',
        '.cp-branch-arrow.open{transform:rotate(90deg)}',
    ):
        assert needle in CSS, needle


def test_pkgtype_diff_tree_reuses_new_renderer():
    """差异确认弹窗的目录树同样走 buildTreeHtml，默认收起。"""
    assert 'buildTreeHtml(discPt, MAP)' in PRODUCTS
    assert 'id="pt-type-list"' in PRODUCTS
    assert '.pt-list-sm{max-height:260px}' in CSS


def test_data_tree_uses_shared_pp_visuals_and_keeps_raw_chain():
    """采集数据左侧产品树用清洗后的层级展示，但点击仍按原始 chain 前缀筛选。"""
    for needle in (
        'const root = _prodCleanChainTree(validPaths, alias || \'\');',
        'pp-dt-branch lv\' + Math.min(depth + 1, 3)',
        'pp-dt-leaf',
        'class="cp-branch-lead"',
        'class="pp-ico ${meta.cls}"',
        "data-on-click=\"treeToggleById\" data-stop data-args='${_dataArgs(childDivId, '$el')}'",
        'const chainJson = JSON.stringify(node.__chain || []).replace(/"/g, \'&quot;\');',
        "const childDivId = hasChildren ? ('tcd_' + sid + '_' + (childUid++)) : null;",
        'data-pathid="${escHtml(nodePathId)}"',
    ):
        assert needle in PRODUCTS, needle
    for needle in (
        '.data-left .tree-node.pp-dt-branch{',
        '.data-left .tree-node.pp-dt-leaf{',
        '.data-left .tree-node.pp-dt-leaf .pp-ico{',
        '.data-left .tree-node.tree-node-selected{',
    ):
        assert needle in CSS, needle
    # 节点仍保留原始 chain 末段作为 verHint / pkgHint，对齐 snap 字段
    assert "const childPkgNames = Object.values(node.__children || {})" in PRODUCTS
    assert "c.__chain || []).slice(-1)[0]" in PRODUCTS


def test_data_tree_arrow_sync_supports_both_toggle_classes():
    """数据页展开父级/搜索定位时同步更新两种箭头符号。"""
    assert DATA.count("'.tree-arrow, .tree-toggle'") >= 2
    assert 'arrow.innerHTML = isHidden ? \'&#9660;\' : \'&#9658;\';' in DATA
