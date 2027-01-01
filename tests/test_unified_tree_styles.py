"""产品管理包类型树与采集数据产品树统一复用共享 .pp-* 层级路径视觉（保留完整原始路径）。"""
from tests.frontend_source import WEB

PRODUCTS = (WEB / 'static' / 'js' / 'products.js').read_text(encoding='utf-8')
DATA = (WEB / 'static' / 'js' / 'data.js').read_text(encoding='utf-8')
CSS = (WEB / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')


def test_pkgtype_tree_uses_shared_pp_visuals_on_full_path():
    """包类型设置弹窗保留采集到的完整原始 chain，只升级 .pp-* 折叠分支视觉。"""
    # 绝不调用 chain_picker 的路径清洗（去产品名/列表壳层）
    assert '_cpCleanSegs' not in PRODUCTS
    assert '_prodCleanChainTree' not in PRODUCTS
    assert 'const label = MAP[name] || name;' in PRODUCTS
    assert 'if (idx === chain.length - 1) { node._isPkg = true; node._types = p.types || []; node._url = p.url || \'\'; }' in PRODUCTS
    for needle in (
        'function buildTreeHtml(pt, MAP)',
        'function ptTreeToggle(el, ev)',
        "typeof _ppLeafMeta === 'function'",
        'class="pp-tree pt-tree"',
        'class="pp-branch-hd lv${lv} pt-br-hd"',
        'class="cp-branch-arrow"',
        'class="pp-bsub hidden"',
        'class="pp-row pt-row"',
        'class="pp-ico ${meta.cls}"',
        'class="pp-name" data-tip="${escHtml(label)}"',
        'data-on-click="ptTreeToggle"',
        'data-on-keydown="ptTreeToggle"',
    ):
        assert needle in PRODUCTS, needle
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


def test_data_tree_uses_shared_pp_visuals_and_keeps_full_chain():
    """采集数据左侧产品树完整保留原 chain 与筛选语义，只升级视觉。"""
    assert 'const chain = p.chain || [];' in PRODUCTS
    assert 'if (chain.length < 2) return;' in PRODUCTS
    assert 'node.__chain = accChain.concat([name]);' in PRODUCTS
    # 原有产品名唯一根节点跳过逻辑保持不变
    assert 'Skip the top-level product name node if it\'s the only child' in PRODUCTS
    for needle in (
        'pp-dt-branch lv\' + Math.min(depth + 1, 3)',
        'pp-dt-leaf',
        'class="cp-branch-lead"',
        'class="pp-ico ${meta.cls}"',
        'const arrow = hasChildren',
        "data-on-click=\"treeToggleById\" data-stop data-args='${_dataArgs(childDivId, '$el')}'",
        'const chainJson = JSON.stringify(node.__chain || []).replace(/"/g, \'&quot;\');',
        "const childDivId = hasChildren ? ('tcd_' + sid + '_' + (childUid++)) : null;",
        'data-pathid="${escHtml(nodePathId)}"',
        "leaf-hint-eol\" data-tip=\"疑似停更：已 ${days} 天未发布（预期约 ${expect} 天）\">${icon('alert')}",
        "leaf-hint-overdue\" data-tip=\"超期：已 ${days} 天未发布（预期约 ${expect} 天）\">${icon('history')}",
        "leaf-hint-empty\" data-tip=\"未采到数据：已观察 ${days} 天\">${icon('info')}",
    ):
        assert needle in PRODUCTS, needle
    for needle in (
        '.data-left .tree-node.pp-dt-branch{',
        '.data-left .tree-node.pp-dt-leaf{',
        '.data-left .tree-node.pp-dt-leaf .pp-ico{',
        '.data-left .tree-node.pp-dt-branch .pp-bdot{display:none}',
        '.data-left .tree-row .leaf-hint .ico{',
        '.data-left .tree-node.tree-node-selected{',
    ):
        assert needle in CSS, needle


def test_data_tree_arrow_sync_supports_both_toggle_classes():
    """数据页展开父级/搜索定位时同步更新两种箭头符号。"""
    assert DATA.count("'.tree-arrow, .tree-toggle'") >= 2
    assert 'arrow.innerHTML = isHidden ? \'&#9662;\' : \'&#9656;\';' in DATA
