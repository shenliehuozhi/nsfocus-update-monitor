"""前端拆分后的静态门禁。

背景：index.html 曾是 9899 行单文件（内联 CSS + 8600 行脚本），
2026-11-11 的表头垃圾文本就是「语法正确、运行才暴露」的典型。
拆分后这里守住几件容易在后续改动中悄悄退化的事：
- 不允许再把可执行脚本塞回 HTML；
- script 顺序固定（经典脚本，跨文件共享全局作用域）；
- 不许出现跨文件 const/let 重声明（浏览器会直接 SyntaxError，整页白屏）；
- 不许出现重复的顶层 function 声明（后加载的定义会静默覆盖前一份）；
- 模板里不许再写内联 on*（CSP），事件统一走 data-on-* 委托且动作函数必须存在；
- data-args 必须是 _dataArgs() 或 JSON 字面量（不能再用 escAttr 二次转义）；
- 每个文件都能被解析（本机 esprima，CI 用 node --check）。
"""
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

import pytest

from tests.frontend_source import INDEX_HTML, WEB, js_source, script_paths

EXPECTED_ORDER = [
    'core.js', 'data.js', 'data_compare.js', 'data_push.js', 'pages.js', 'history.js',
    'products.js', 'log_viewer.js', 'collection.js', 'events_center.js', 'observability.js',
    'account.js', 'path_picker.js', 'chain_picker.js', 'rsas_picker.js', 'tools.js', 'bootstrap.js',
]
MAX_HTML_LINES = 80
MAX_JS_LINES = 3000

JS_KEYWORDS = {
    'if', 'for', 'while', 'switch', 'return', 'typeof', 'new', 'function',
    'catch', 'async', 'await', 'var', 'let', 'const', 'do', 'else', 'delete',
    'void', 'in', 'of', 'instanceof', 'throw', 'try', 'yield',
}
BROWSER_GLOBALS = {
    'this', 'event', 'alert', 'confirm', 'prompt', 'parseInt', 'parseFloat',
    'Number', 'String', 'Boolean', 'JSON', 'Object', 'Array', 'Math', 'Date',
    'encodeURIComponent', 'decodeURIComponent', 'setTimeout', 'setInterval',
    'clearInterval', 'clearTimeout', 'isNaN', 'isFinite', 'fetch', 'URL',
    'Blob', 'FileReader', 'Image', 'RegExp', 'Promise', 'Error', 'Map', 'Set',
    'Intl', 'structuredClone', 'requestAnimationFrame', 'getComputedStyle',
}


def test_index_has_no_inline_executable_script():
    html = INDEX_HTML.read_text(encoding='utf-8')
    inline = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>', html, re.S)
    assert not inline, '可执行脚本必须放在 static/js，index.html 只保留 <script src>'


def test_css_is_external():
    html = INDEX_HTML.read_text(encoding='utf-8')
    assert '<style' not in html
    assert '<link rel="stylesheet" href="/static/css/app.css">' in html
    assert (WEB / 'static/css/app.css').stat().st_size > 0


def test_script_assets_exist_and_keep_load_order():
    paths = script_paths()
    assert [p.name for p in paths] == EXPECTED_ORDER
    for path in paths:
        assert path.stat().st_size > 0, f'{path.name} 为空'


def test_bundles_stay_split():
    html_lines = len(INDEX_HTML.read_text(encoding='utf-8').splitlines())
    assert html_lines < MAX_HTML_LINES, f'index.html 又长回 {html_lines} 行'
    for path in script_paths():
        n = len(path.read_text(encoding='utf-8').splitlines())
        assert n < MAX_JS_LINES, f'{path.name} 已 {n} 行，请拆到 3000 行以内'


def test_no_cross_file_lexical_redeclaration():
    """const/let 在经典脚本间共享词法环境，重声明会让整页脚本停止执行。"""
    seen = defaultdict(list)
    for path in script_paths():
        src = path.read_text(encoding='utf-8')
        for m in re.finditer(r'^(?:const|let|var)\s+([A-Za-z_$][\w$]*)', src, re.M):
            seen[m.group(1)].append(path.name)
    dup = {k: v for k, v in seen.items() if len(set(v)) > 1}
    assert not dup, f'跨文件重复声明: {dup}'


def test_no_duplicate_top_level_functions():
    """顶层同名 function 会被后加载的定义静默覆盖，前一份成为死代码。

    只匹配行首 0-1 个空格的 function（本仓库顶层函数最多缩进 1 格，
    嵌套函数至少缩进 2 格），因此跨文件和单文件内的重复都能抓到。
    """
    seen = defaultdict(list)
    for path in script_paths():
        src = path.read_text(encoding='utf-8')
        for m in re.finditer(
                r'(?m)^ ?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(', src):
            line = src.count('\n', 0, m.start()) + 1
            seen[m.group(1)].append(f'{path.name}:{line}')
    dup = {k: v for k, v in seen.items() if len(v) > 1}
    assert not dup, f'重复的顶层函数声明: {dup}'


def _defined_names(paths=None) -> set[str]:
    names = set()
    for path in script_paths() if paths is None else paths:
        src = path.read_text(encoding='utf-8')
        names |= set(re.findall(
            r'(?<![\w$.])(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(', src))
        names |= set(re.findall(
            r'(?<![\w$.])(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=', src))
        names |= set(re.findall(r'\bwindow\.([A-Za-z_$][\w$]*)\s*=', src))
    return names


INLINE_HANDLER = re.compile(
    r'\bon(?:click|change|input|keydown|keyup|submit|blur|focus|'
    r'mouse\w+|dblclick|contextmenu|load|error)="')
DATA_ON = re.compile(r'data-on-([a-z]+)="([^"]*)"')
DATA_ARGS = re.compile(r"data-args='([^']*)'")
DISPATCH_TYPES = {'click', 'change', 'input', 'keydown'}


def test_no_inline_event_handlers():
    """CSP script-src 'self' 会拦截内联属性；属性既可能在 HTML，也可能在 JS 模板里。"""
    hits = []
    for path in script_paths() + [INDEX_HTML]:
        for m in INLINE_HANDLER.finditer(path.read_text(encoding='utf-8')):
            line = path.read_text(encoding='utf-8').count('\n', 0, m.start()) + 1
            hits.append(f'{path.name}:{line}')
    assert not hits, f'仍有内联事件属性，请改用 data-on-*: {hits}'


def _data_on_names(source: str) -> tuple[set[str], set[str]]:
    names, types = set(), set()
    for m in DATA_ON.finditer(source):
        types.add(m.group(1))
        value = m.group(2)
        if value.startswith('${'):
            names |= set(re.findall(r"'([A-Za-z_$][\w$]*)'", value))
        else:
            names.add(value)
    return names, types


def test_data_on_handlers_are_defined():
    source = js_source() + '\n' + INDEX_HTML.read_text(encoding='utf-8')
    names, types = _data_on_names(source)
    assert len(names) > 150, f'只扫到 {len(names)} 个 data-on 处理器，正则可能失效了'
    assert types <= DISPATCH_TYPES, f'委托未监听的类型: {types - DISPATCH_TYPES}'
    defined = _defined_names()
    missing = sorted(n for n in names if n not in defined)
    assert not missing, f'data-on 动作找不到定义: {missing}'


def test_data_args_are_escaped_once():
    source = js_source()
    assert 'escAttr(JSON.stringify' not in source, \
        'data-args 的 JSON 必须用 _dataArgs()/escHtml，escAttr 会破坏 JSON.parse'
    assert 'function _dataArgs(' in source, '缺少 _dataArgs() 辅助函数'
    bad = []
    for m in DATA_ARGS.finditer(source):
        value = m.group(1)
        if value.startswith('${_dataArgs(') or value.startswith('['):
            continue
        bad.append(f'{source.count(chr(10), 0, m.start()) + 1}: {value[:60]}')
    assert not bad, f'data-args 不是 _dataArgs()/JSON 字面量: {bad}'


# 占位符只有写成字符串才会被 _actArg() 解析；裸标识符在模板求值时就抛 ReferenceError
BARE_ARG_PLACEHOLDER = re.compile(r'[\s(,]\$(?:el|value|checked|event)\b')


def test_data_args_placeholders_are_strings():
    """裸写 $el/$value/$checked 会让页面函数在写 #app 前抛错，表现为导航点击无反应。"""
    bad = []
    for path in script_paths():
        src = path.read_text(encoding='utf-8')
        for m in BARE_ARG_PLACEHOLDER.finditer(src):
            bad.append(f'{path.name}:{src.count(chr(10), 0, m.start()) + 1}: {m.group(0).strip()}')
    assert not bad, f'data-args 占位符必须写成字符串（如 "$el"）: {bad}'


STYLE_PROP_ASSIGN = re.compile(r"\.style\s*=\s*['\"]")


def test_no_style_property_assignment():
    """el.style = '...' 静默无效（style 是只读对象），必须写 el.style.cssText。"""
    bad = []
    for path in script_paths():
        src = path.read_text(encoding='utf-8')
        for m in STYLE_PROP_ASSIGN.finditer(src):
            bad.append(f'{path.name}:{src.count(chr(10), 0, m.start()) + 1}')
    assert not bad, f'请改用 .style.cssText = ...: {bad}'


# 属性名后紧跟 = 与引号；排除 el.style=... 的 CSSOM 赋值（前面有 .）
INLINE_STYLE = re.compile(r'''(?<![.\w-])style\s*=\s*["']''')
DATA_CSS = re.compile(r'''\bdata-css\s*=\s*["']''')
DATA_CSS_MAX = 0  # 机制已移除：动态宽度用 data-pct + _applyPctBars，新代码写 CSS 类


def test_no_inline_style_attributes():
    """CSP style-src 'self' 会拦截内联 style 属性；动态宽度走 CSSOM。"""
    hits = []
    for path in script_paths() + [INDEX_HTML]:
        text = path.read_text(encoding='utf-8')
        for m in INLINE_STYLE.finditer(text):
            hits.append(f'{path.name}:{text.count(chr(10), 0, m.start()) + 1}')
    assert not hits, f'仍有内联 style 属性，请改用 CSS 类: {hits}'


def test_data_css_usage_only_shrinks():
    source = js_source() + '\n' + INDEX_HTML.read_text(encoding='utf-8')
    n = len(DATA_CSS.findall(source))
    assert n <= DATA_CSS_MAX, (
        f'data-css 从 {DATA_CSS_MAX} 涨到 {n}：新代码请写 CSS 类，'
        'data-css 只用于历史模板且只减不增'
    )


def test_data_css_mechanism_removed():
    source = js_source()
    assert 'data-css' not in source, 'data-css 机制已移除，动态宽度用 data-pct + _applyPctBars'
    assert '_applyDataCss' not in source, 'data-css 应用器与监听器应已删除'
    assert 'function _applyPctBars(' in source, '缺少动态宽度应用函数'
    assert "querySelectorAll('[data-pct]')" in source


def test_no_runtime_style_injection():
    source = js_source()
    for bad in (
        "createElement('style')", 'createElement("style")',
        "setAttribute('style'", 'setAttribute("style"',
        '.insertRule(', 'adoptedStyleSheets',
    ):
        assert bad not in source, f'CSP style-src 禁止运行时注入样式: {bad}'


def test_bootstrap_dependencies_defined_before_it_runs():
    """bootstrap.js 里的 init 会立即执行，调用的函数必须在更早的文件里。"""
    paths = script_paths()
    # bootstrap 立即请求 /auth/me，响应可能在下一个 script 执行前就回来，所以它必须最后加载
    assert paths[-1].name == 'bootstrap.js'
    earlier = _defined_names(paths[:-1])
    calls = set(re.findall(r'(?<![.\w$])([A-Za-z_$][\w$]*)\s*\(',
                           paths[-1].read_text(encoding='utf-8')))
    missing = sorted(c for c in calls
                     if c not in earlier and c not in JS_KEYWORDS | BROWSER_GLOBALS)
    assert not missing, f'bootstrap 立即调用了未加载的函数: {missing}'


def test_show_page_table_resolves_before_bootstrap_runs():
    """showPage 的页面表是裸标识符字面量，缺一个就 ReferenceError，整页白屏。

    2026-11-13 回归：tools.js 曾排在 bootstrap.js 之后，/auth/me 立即返回时
    showPage('observability') 读到了尚未定义的 toolsPage。
    """
    core = (WEB / 'static/js/core.js').read_text(encoding='utf-8')
    table = re.search(r'const pages=\{([^}]+)\}', core)
    assert table, 'core.js 的 showPage 页面表不见了'
    names = {part.split(':')[-1].strip() for part in table.group(1).split(',')}
    missing = sorted(n for n in names if n not in _defined_names(script_paths()[:-1]))
    assert not missing, f'页面表引用了 bootstrap 之前未定义的函数: {missing}'


def _es2017_compatible(src: str) -> str:
    """esprima 4 只到 ES2017；仅用于语法解析，不改运行代码。"""
    src = src.replace('?.', '.').replace('??', '||')
    return re.sub(r'catch\s*\{', 'catch(e){', src)


def test_js_parses_with_esprima():
    esprima = pytest.importorskip('esprima')
    for path in script_paths():
        try:
            esprima.parseScript(_es2017_compatible(path.read_text(encoding='utf-8')))
        except Exception as e:
            pytest.fail(f'{path.name} 语法错误: {e}')


def test_tree_children_not_force_hidden_by_css():
    """树展开时只移除 .hidden；CSS 里再写无条件 .tree-children{display:none} 会把它永久藏住。

    2026-11-11 回归：data-css 重构把树节点从内联 style.display 改成 .hidden 后，
    遗留的 .tree-children{display:none} 依然生效，订阅「添加路径」和采集产品树
    都只能看到根节点。
    """
    css = (WEB / 'static/css/app.css').read_text(encoding='utf-8')
    forced = re.findall(r'\.tree-children\s*\{[^}]*display\s*:\s*none', css)
    assert not forced, (
        '.tree-children 不能再有无条件 display:none；折叠统一交给 .hidden，'
        '否则展开后节点仍然不可见'
    )


def test_tree_child_container_ids_use_unique_counter():
    """容器 id 不能由节点名转义生成：中文名会被压成下划线，同层不同分支撞 id。"""
    for name in ('products.js',):
        src = (WEB / 'static/js' / name).read_text(encoding='utf-8')
        assert "name.replace(/\\W/g, '_')" not in src, \
            f'{name} 仍在用节点名生成树容器 id，中文名会撞 id'
        assert re.search(
            r"childDivId\s*=\s*hasChildren\s*\?\s*\('(?:tcd|cst)_'\s*\+\s*sid\s*\+\s*'_'\s*\+\s*\(childUid\+\+\)",
            src), f'{name} 的树容器 id 应使用递增序号保证唯一'
    # 订阅链选择器已迁到 chain_picker.js，树节点用 data-cp-chain 表达，不再生成 DOM 容器 id
    pages_src = (WEB / 'static/js' / 'pages.js').read_text(encoding='utf-8')
    assert "name.replace(/\\W/g, '_')" not in pages_src
    assert 'buildChainSelectTree' not in pages_src


def _node_binary():
    found = shutil.which('node')
    if found:
        return found
    for cand in ('/usr/local/bin/node', '/usr/bin/node'):
        if Path(cand).exists():
            return cand
    return None


def test_js_parses_with_node():
    node = _node_binary()
    if not node:
        pytest.skip('找不到 node，CI 上会由 node --check 覆盖')
    for path in script_paths():
        r = subprocess.run([node, '--check', str(path)],
                           capture_output=True, text=True)
        assert r.returncode == 0, f'{path.name} 语法错误:\n{r.stderr}'


def test_tooltips_use_shared_overlay_not_native_title():
    """原生 title 提示框由浏览器绘制且样式不可控，统一走 core.js 浮窗。"""
    source = js_source()
    assert 'title="' not in source
    assert 'title="' not in INDEX_HTML.read_text(encoding='utf-8')
    assert "closest('.pill-tip,.tp,[data-tip]')" in source
    assert '.title=' not in source
