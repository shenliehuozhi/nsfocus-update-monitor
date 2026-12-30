"""其他工具：IPS/WAF 规则库 Diff 与 CVE 漏洞搜索复用同一套产品选择器 UI。

统一范围：弹层标题/说明、产品名筛选框、产品卡片+规则库路径树、叶节点「选取」按钮、
底部操作栏。避免两处各自维护一套样式导致交互再次分叉。
"""
from pathlib import Path

TOOLS = (Path(__file__).resolve().parents[1] / 'src' / 'web' / 'static' / 'js'
         / 'tools.js').read_text(encoding='utf-8')


def _section(start, end):
    return TOOLS[TOOLS.index(start):TOOLS.index(end)]


def test_diff_and_cve_pickers_share_modal_shell_and_controls():
    diff = _section('async function toolDiffOpenPicker', 'function toolDiffSelectPathByUrl')
    cve = _section('async function tcsOpenPicker', 'async function _tcsLiveSearch')
    for fn in (diff, cve):
        assert 'class="rd-picker-modal"' in fn
        assert 'class="rd-picker-hd"' in fn
        assert 'placeholder="筛选产品名…"' in fn
        assert 'rd-picker-product' in fn
        assert 'rd-picker-select-btn' in fn
        assert '✅ 选取' in fn
        assert 'rd-picker-bd flex items-center gap8' not in fn
        assert 'flex items-center gap8' in fn  # 底部操作栏
    assert 'id="rdPickerFilter"' in diff
    assert 'id="tcsPickerFilter"' in cve


def test_diff_picker_supports_product_filter_and_keeps_tree_selection():
    diff = _section('async function toolDiffOpenPicker', 'function toolDiffSelectPathByUrl')
    assert 'data-rd-name=' in diff
    assert 'rdPickerFilter' in diff
    assert 'toolDiffSelectPathByUrl(expectedKind, url, chainStr)' in diff
    assert 'toolDiffToggleProduct' in diff
