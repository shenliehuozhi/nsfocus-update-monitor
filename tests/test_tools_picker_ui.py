"""其他工具：IDPS/WAF 规则库 Diff、CVE 漏洞搜索、RSAS/WVSS 升级包下载
共用同一套产品路径选择器（path_picker.js）。

统一设计：弹层标题/说明、筛选框、产品分组 + 层级路径树（产品 → 版本/系列分支 →
路径类型行）、行内「选取」按钮、底部操作栏；各工具只提供产品清单加载、路径过滤、
产品勾选（CVE）与选中回调，避免各自维护一套样式导致交互再次分叉。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / 'src' / 'web' / 'static' / 'js'
TOOLS = (JS_DIR / 'tools.js').read_text(encoding='utf-8')
SHARED = (JS_DIR / 'path_picker.js').read_text(encoding='utf-8')
RSAS_PICKER = (JS_DIR / 'rsas_picker.js').read_text(encoding='utf-8')
INDEX = (ROOT / 'src' / 'web' / 'templates' / 'index.html').read_text(encoding='utf-8')


def _section(src, start, end):
    return src[src.index(start):src.index(end)]


def test_shared_picker_is_loaded_before_tool_scripts():
    assert INDEX.index('/static/js/path_picker.js') < INDEX.index('/static/js/rsas_picker.js')
    assert INDEX.index('/static/js/path_picker.js') < INDEX.index('/static/js/tools.js')
    # 共享弹层结构 + 层级树 + 筛选 + 键盘 / Escape
    for needle in (
        'async function ppOpen', 'class="rd-picker-modal pp-modal', '筛选产品或路径…',
        'pp-group', 'pp-tree', 'pp-branch', 'pp-bsub', 'pp-row', 'pp-pick', 'pp-ft',
        '_ppPathCtx', '_ppCtxPaths', '_ppBuildTree', '_ppTreeHtml', '_ppRowHtml', '_ppFullUrl',
        '当前', 'data-search=', 'Escape', 'pp-prod-cb', 'onProductCheck',
    ):
        assert needle in SHARED, needle
    # 不再依赖采集数据页的多级嵌套树组件
    for legacy in ('buildDataTreeHtml', 'rd-picker-product', 'rd-picker-select-btn', '✅ 选取'):
        assert legacy not in SHARED


def test_diff_picker_reuses_shared_picker():
    diff = _section(TOOLS, 'async function toolDiffOpenPicker', 'function toolDiffSelectPathByUrl')
    assert 'ppOpen({' in diff
    assert "overlayId: 'rdPickerOverlay'" in diff
    assert "filterId: 'rdPickerFilter'" in diff
    assert "listId: 'rdPickerList'" in diff
    assert 'pathsOf:' in diff and 'ppIsRulePath' in diff
    assert 'badgeHtml' in diff and 'paths' in diff
    assert 'toolDiffSelectPathByUrl(expectedKind, url, chainStr)' in diff
    assert 'collapsibleProducts' not in diff  # 产品数少，全部展开
    for legacy in ('buildDataTreeHtml', 'rd-picker-product', 'toolDiffToggleProduct', 'rd-picker-select-btn'):
        assert legacy not in diff
    # 仅产品名筛选升级为产品或路径筛选；旧的展开/折叠辅助函数已删
    assert 'toolDiffToggleProduct' not in TOOLS
    assert 'function toolDiffSelectPath(' not in TOOLS


def test_cve_picker_reuses_shared_picker_with_product_checkbox():
    cve = _section(TOOLS, 'async function tcsOpenPicker', 'async function _tcsLiveSearch')
    assert 'ppOpen({' in cve
    assert "overlayId: 'tcsPickerOverlay'" in cve
    assert "filterId: 'tcsPickerFilter'" in cve
    assert "listId: 'tcsPickerList'" in cve
    assert 'collapsibleProducts: true' in cve
    assert 'checkbox:' in cve and 'checked:' in cve
    assert 'onProductCheck:' in cve and '_tcsLiveSearch(overlay)' in cve
    assert 'footerButtonsHtml' in cve and 'tcsPickerClear' in cve and 'tcsPickerApply' in cve
    assert 'pathsOf:' in cve and 'ppIsRulePath' in cve
    assert 'onPick:' in cve and 'tcsPickerSelectPath' in cve
    for legacy in ('buildDataTreeHtml', 'rd-picker-product', 'rd-picker-select-btn', 'tcs-picker-cb'):
        assert legacy not in cve
    assert '.pp-prod-cb' in TOOLS  # 清空按钮同步取消勾选


def test_rsas_picker_reuses_shared_picker():
    assert 'ppOpen({' in RSAS_PICKER
    for needle in ("overlayId: 'rsasPickerOverlay'", "filterId: 'rsasPickerFilter'",
                   "listId: 'rsasPickerList'", 'pathsOf:', '_RSAS_PATH_LABEL_RE',
                   'rsasSelectPathByUrl'):
        assert needle in RSAS_PICKER, needle
    assert 'buildDataTreeHtml' not in RSAS_PICKER
