"""订阅规则「+ 添加路径」/ 客户「+ 添加产品」链路径选择器 UI 回归。

选择器统一复用共享 product 路径选择器（path_picker.js）的弹层与 .pp-* 层级树视觉：
产品分组 → 版本 / 系列分支 → 叶子路径行，分支默认收起、点击标题展开/收起，
支持筛选、多选、精确 / 含子级匹配。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / 'src' / 'web' / 'static' / 'js'
CHAIN = (JS_DIR / 'chain_picker.js').read_text(encoding='utf-8')
PAGES = (JS_DIR / 'pages.js').read_text(encoding='utf-8')
CSS = (ROOT / 'src' / 'web' / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')
INDEX = (ROOT / 'src' / 'web' / 'templates' / 'index.html').read_text(encoding='utf-8')


def test_chain_picker_loaded_after_shared_picker():
    assert INDEX.index('/static/js/path_picker.js') < INDEX.index('/static/js/chain_picker.js')
    assert INDEX.index('/static/js/chain_picker.js') < INDEX.index('/static/js/rsas_picker.js')


def test_chain_picker_reuses_shared_modal_shell_and_tree():
    for needle in (
        'async function openChainSelectorModal',
        "modal.className = 'rd-picker-overlay'",
        'class="rd-picker-modal pp-modal pp-chain-modal"',
        'class="rd-picker-hd"',
        '选择订阅路径',
        '筛选产品或路径…',
        'class="pp-top"',
        'pp-filter',
        'pp-group', 'pp-gbody', 'pp-prod-arrow', 'pp-tree', 'pp-branch', 'pp-branch-hd',
        'pp-bsub', 'pp-row', 'pp-ico', 'pp-url', 'pp-chain-right', 'pp-chain-sel', 'pp-chain-ft',
        'cp-pick', 'cp-branch-arrow', 'cp-all-row', 'data-cp-chain=', 'data-cp-kind="leaf"', 'data-cp-kind="subtree"',
        'data-cp-search=', 'data-cp-bkey=', '_cpCleanSegs', '_cpBuildProductTree', '_cpNodeHtml',
        '_cpShellLabel', 'cp-shell-tag', 'cp-lvl', 'cp-depth', 'data-cp-depth=',
        '_cpApplyFilter', '_cpApplyExpand', '_cpApplyBranches', '_cpRevealSelected', '_cpToggleBranch', '_cpPick', '_cpSyncSelection',
        'renderChainSelList', 'confirmChainSelection', 'removeChainCond',
    ):
        assert needle in CHAIN, needle
    # 原始 chain 前缀语义与父子冲突检测保持不变
    assert 'window._chainSelConfirm = opt.onConfirm || null;' in CHAIN
    assert 'window._chainSelPlain = !!opt.plain;' in CHAIN
    assert 'renderChainSelList(chains, window._chainSelPlain)' in CHAIN
    assert 'if (cb) cb(chains);' in CHAIN
    assert '可多选；点击分支标题展开/收起' in CHAIN
    assert '点击分支「含子级」或「整个产品」匹配其下全部路径' in CHAIN
    assert 'JSON.stringify(chain.slice(0, existing.chain.length)) === existKey' in CHAIN
    assert 'chainWarnBadge' in CHAIN and 'isChainStale' in CHAIN
    assert 'Escape' in CHAIN and '_ppLeafMeta' in CHAIN
    # 分支默认收起（.pp-bsub hidden），点击分支标题切换展开，含子级选取走 .cp-pick
    assert '<div class="pp-bsub hidden">' in CHAIN
    assert "const brHd = ev.target.closest('.pp-branch-hd.cp-opt');" in CHAIN
    assert "if (brHd) { ev.preventDefault(); _cpToggleBranch(brHd); return; }" in CHAIN
    assert "const pickEl = ev.target.closest('.cp-pick');" in CHAIN


def test_legacy_chain_tree_removed_from_pages():
    for legacy in ('buildChainSelectTree', 'csTreeNodeClick', 'csTreeToggleById',
                   'split-body', 'modal-card-860-col', 'tree-toggle'):
        assert legacy not in CHAIN, legacy
    assert 'function openChainSelectorModal' not in PAGES
    assert 'buildChainSelectTree' not in PAGES
    assert 'function openRuleChainSelector' in PAGES
    assert 'openChainSelectorModal(chains)' in PAGES
    assert "openChainSelectorModal([], {" in PAGES
    assert 'plain:true' in PAGES and "title:'选择客户产品'" in PAGES


def test_chain_picker_styles_reuse_pp_visuals():
    for needle in (
        '.pp-chain-modal{width:980px;max-width:96vw}',
        '.pp-chain-body{display:flex;flex:1;min-height:0;overflow:hidden}',
        '.pp-chain-left{flex:1;min-width:0;overflow-y:auto',
        '.pp-chain-right{flex:0 0 300px',
        '.cp-sel-item{',
        '.pp-branch-hd.cp-opt{cursor:pointer',
        '.cp-branch-arrow{',
        '.cp-branch-arrow.open{transform:rotate(90deg)}',
        '.pp-row.cp-opt.is-sel{border-color:var(--primary);background:var(--primary-light)}',
        '.cp-pick-sel{display:none}',
        '.cp-opt.is-sel .cp-pick-sel{display:inline}',
        '.cp-tree .pp-bsub{margin-left:16px;padding-left:22px;border-left:2px solid var(--primary-light);gap:6px}',
        '.cp-tree .pp-branch-hd.cp-opt{position:relative;background:var(--gray-bg)',
        '.cp-lvl{',
        '.cp-shell-tag{',
    ):
        assert needle in CSS, needle


def test_chain_picker_hierarchy_guides_and_shell_dividers():
    for needle in (
        "const lvText = depth === 0 ? '一级' : depth === 1 ? '二级' : '三级';",
        '<span class="cp-lvl">${lvText}</span>',
        'class="pp-branch cp-depth${depth}"',
        'class="pp-row cp-opt cp-depth${depth}',
        'data-cp-depth="${depth}"',
        "shell: String(chain[1] || '')",
        'const shellLabel = _cpShellLabel(shell, prodName);',
        '<div class="cp-shell-tag" data-cp-shell="${escHtml(shell)}">',
        "if (s.indexOf('信息技术应用创新') >= 0) return '信息技术应用创新系列';",
        "return rest || '标准升级包列表';",
        "grp.querySelectorAll('.cp-shell-tag').forEach(tag =>",
    ):
        assert needle in CHAIN, needle
