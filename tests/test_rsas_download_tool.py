"""其他工具：RSAS 漏洞库下载 —— 包分类/基线解析 + 页面 & 接口约束。

覆盖：
1. 合集包 / 增量包 / 全量包 / 未标注 分类与适用基线提取；
2. 相对下载地址补全、去重与汇总统计；
3. 选择产品路径按钮与输入框的位置统一（IDPS / WAF Diff、CVE 搜索、RSAS 下载）；
4. RSAS picker 与既有 picker 共用同一套 rd-picker 弹层结构；
5. /api/tools/rsas/packages 蓝图注册、路径校验仅放行 RSAS 产品路径。
"""
import json
from pathlib import Path

from src.core.rsas_packages import (
    base_matches,
    build_roadmap,
    classify_kind,
    classify_kind_detail,
    clean_description,
    dedupe_packages,
    extract_base_version,
    extract_download_id,
    extract_package_type,
    extract_wvss_base,
    extract_wvss_version,
    infer_sequential_bases,
    is_target_path,
    is_wvss,
    is_wvss_standard_plugin_path,
    normalize_download_url,
    normalize_package,
    plan_upgrade_route,
    strip_arch_suffix,
    summarize_packages,
    version_key,
)

ROOT = Path(__file__).resolve().parents[1]
JS_DIR = ROOT / 'src' / 'web' / 'static' / 'js'
TOOLS = (JS_DIR / 'tools.js').read_text(encoding='utf-8')
PICKER = (JS_DIR / 'rsas_picker.js').read_text(encoding='utf-8')
SHARED_PICKER = (JS_DIR / 'path_picker.js').read_text(encoding='utf-8')
ROUTES_INIT = (ROOT / 'src' / 'web' / 'routes' / '__init__.py').read_text(encoding='utf-8')


def _section(start, end):
    return TOOLS[TOOLS.index(start):TOOLS.index(end)]


# ── 1. 包类型识别 ─────────────────────────────────────────────

def test_classify_kind_distinguishes_bundle_incremental_full_other():
    assert classify_kind('本升级包为系统插件升级包，支持的系统插件版本为V6.0R02F01.4717。升级包为增量升级包') == 'incremental'
    assert classify_kind('升级包为合集升级包，该升级包是个合集升级包，包含 rsas-vulsys-V6.0R02F01.4601.dat至rsas-vulsys-V6.0R02F01.4625.dat') == 'bundle'
    assert classify_kind('该升级包是全量包，包含配置核查模板的全部变动') == 'full'
    assert classify_kind('本升级包为系统升级包，基于安装的系统版本为V6.0R04F04') == 'other'
    assert classify_kind('') == 'other'
    # 同时出现时合集优先（合集包覆盖范围内的增量描述不应误判为增量包）
    assert classify_kind('合集升级包，包含增量升级包所需内容') == 'bundle'
    # 早期历史包描述只写「新增插件 N 个...」，按增量包推断并标记
    assert classify_kind_detail('新增插件700个。其中微软 116个，其他584个。') == ('incremental', True)
    assert classify_kind_detail('新增插件1个：ELASTICSEARCH远程代码执行漏洞(CVE-2014-3120)【原理扫描】') == ('incremental', True)
    assert classify_kind_detail('升级包为增量升级包') == ('incremental', False)
    assert classify_kind_detail('本升级包为系统升级包，基于安装的系统版本为V6.0R04F04') == ('other', False)


def test_clean_description_removes_header_and_notes():
    desc = (
        '本升级包为系统插件升级包，支持的系统插件版本为V6.0R02F01.4717。'
        '升级包为增量升级包，升级后系统版本不变，系统插件版本变更为V6.0R02F01.4718。\n'
        '金蝶云星空 SubmitTask 反序列化远程代码执行漏洞【原理扫描】\n'
        'MongoDB Ops Manager密码重置漏洞（CVE-2026-155101）【原理扫描】\n'
        '注意事项：\n1. 本升级包升级完成后自动重启引擎生效。'
    )
    out = clean_description(desc)
    assert '本升级包为' not in out and '注意事项' not in out
    assert '金蝶云星空' in out and 'CVE-2026-155101' in out
    assert clean_description('新增插件700个。其中微软 116个，其他584个。') == '新增插件700个。其中微软 116个，其他584个。'
    assert len(clean_description('新增插件1个。' + '漏洞描述' * 80, limit=50)) <= 51


def test_extract_base_version_and_package_type():
    desc = '本升级包为web插件升级包，支持的web插件版本为V6.0R02F00.4216。升级包为增量升级包'
    assert extract_base_version(desc) == 'V6.0R02F00.4216'
    assert extract_package_type(desc) == 'web插件升级包'
    # 带「及以上版本」时只保留版本号本身
    assert extract_base_version('本升级包为资产指纹升级包，支持的系统版本为V6.0R04F02及以上版本。') == 'V6.0R04F02'
    # 合集包的基线可能是通配写法
    assert extract_base_version('支持的系统插件版本为V6.0R02F01.45*。升级包为合集升级包') == 'V6.0R02F01.45*'
    assert extract_base_version('无版本描述') == ''
    assert extract_package_type('无类型描述') == ''


# ── 2. 下载地址归一化 & 汇总 ──────────────────────────────────

def test_normalize_download_url_and_id():
    page = 'https://update.nsfocus.com/update/listRsasDetail/v/vulsys2'
    assert normalize_download_url('/update/downloads/id/199461', page) == 'https://update.nsfocus.com/update/downloads/id/199461'
    assert normalize_download_url('https://update.nsfocus.com/update/downloadsVm/id/199461', page) == 'https://update.nsfocus.com/update/downloadsVm/id/199461'
    assert normalize_download_url('', page) == ''
    assert extract_download_id('/update/downloads/id/199461') == '199461'
    assert extract_download_id('/update/downloadsVm/id/199461') == '199461'
    assert extract_download_id('') == ''


def test_normalize_package_and_summary():
    raw = {
        'package_version': 'V6.0R02F01.4600',
        'file_name': 'rsas-vulsys-V6.0R02F01.4600.dat',
        'md5_hash': 'abc123',
        'file_size_raw': '12.3M',
        'published_at': '2026-01-02T03:04:05',
        'description_raw': '本升级包为系统插件升级包，支持的系统插件版本为V6.0R02F01.45*。升级包为合集升级包',
        'download_url': '/update/downloads/id/123456',
    }
    p = normalize_package(raw, 'https://update.nsfocus.com/update/listRsasDetail/v/vulsys2')
    assert p['kind'] == 'bundle'
    assert p['kind_label'] == '合集包'
    assert p['base_version'] == 'V6.0R02F01.45*'
    assert p['package_type'] == '系统插件升级包'
    assert p['download_url'] == 'https://update.nsfocus.com/update/downloads/id/123456'
    assert p['download_id'] == '123456'
    assert p['published_at'] == '2026-01-02 03:04:05'

    # 按所选产品路径补全包类型 + 清洗描述 + 早期增量包标记
    legacy = normalize_package(
        {'file_name': 'rsas-vulsys-6.0.0.1.dat', 'package_version': '6.0.0.1',
         'description_raw': '新增插件700个。其中微软 116个，其他584个。'},
        'https://update.nsfocus.com/update/listRsasDetail/v/vulsys', '系统插件升级包',
    )
    assert legacy['kind'] == 'incremental' and legacy['kind_inferred'] is True
    assert legacy['path_type'] == '系统插件升级包' and legacy['package_type'] == '系统插件升级包'
    assert legacy['description'] == '新增插件700个。其中微软 116个，其他584个。'
    assert legacy['description_short'] == legacy['description']

    # 重复（同文件 + 同链接）去重、缺文件名丢弃
    dup = dedupe_packages([p, dict(p), {'file_name': '', 'download_url': 'x'}])
    assert len(dup) == 1 and dup[0]['file_name'] == 'rsas-vulsys-V6.0R02F01.4600.dat'

    summary = summarize_packages([
        p,
        normalize_package({**raw, 'description_raw': '升级包为增量升级包'}),
        normalize_package({**raw, 'description_raw': '该升级包是全量包'}),
        normalize_package({**raw, 'description_raw': '无标注'}),
    ])
    assert summary == {'total': 4, 'bundle': 1, 'incremental': 1, 'full': 1, 'other': 1}


# ── 3. 选择产品路径按钮位置统一 ───────────────────────────────

def test_picker_button_position_consistent_across_tools():
    diff = _section('async function _toolDiffOpenImpl', 'function rdToast')
    cve = _section('async function toolCveSearchOpen', 'function _tcsRenderScope')
    rsas = _section('async function toolRsasDownloadOpen', 'function rsasRenderEmpty')
    # 三个工具统一为：输入框 → 「选择产品路径」按钮 → 主操作按钮
    assert diff.index('id="rdUrl"') < diff.index('id="rdPickerBtn"') < diff.index('id="rdFetchBtn"')
    assert cve.index('id="tcsQ"') < cve.index('data-on-click="tcsOpenPicker"')
    assert rsas.index('id="rsasUrl"') < rsas.index('id="rsasPickerBtn"') < rsas.index('id="rsasFetchBtn"')


# ── 4. RSAS 工具页面与 picker 结构 ────────────────────────────

def test_rsas_tool_entry_and_picker_share_modal_shell():
    home = _section('async function toolsPage', '// ── Rule Diff 子页')
    assert 'toolRsasDownloadOpen' in home
    assert 'RSAS / WVSS 漏洞库下载' in home

    # 弹层与层级树在共享 path_picker.js 中维护，RSAS 只保留专属配置（rsas_picker.js）
    picker = SHARED_PICKER
    assert 'class="rd-picker-modal pp-modal' in picker
    assert 'class="rd-picker-hd"' in picker
    assert '筛选产品或路径…' in picker
    assert 'pp-group' in picker
    assert 'pp-row' in picker
    assert 'pp-ft' in picker                        # 底部操作栏
    assert 'pp-tree' in picker and 'pp-branch' in picker and 'pp-bsub' in picker
    assert 'pp-branch-hd' in picker and 'pp-prod-cb' in picker
    html = (ROOT / 'src' / 'web' / 'templates' / 'index.html').read_text(encoding='utf-8')
    assert '/static/js/path_picker.js' in html and '/static/js/rsas_picker.js' in html
    # 不再使用旧版多级路径树组件与旧按钮样式
    for legacy in ('buildDataTreeHtml', 'rd-picker-product', 'rd-picker-select-btn', '✅ 选取'):
        assert legacy not in picker
    # 路径上下文精简 / 多分支整理 / 路径树构建 / 叶子行渲染 / 归一 URL 辅助函数
    helpers = SHARED_PICKER[:SHARED_PICKER.index('async function ppOpen')]
    for needle in ('_ppPathCtx', '_ppCtxPaths', '_ppBuildTree', '_ppTreeHtml', '_ppRowHtml',
                   '_ppLeafMeta', '_ppFullUrl', 'ppPathsOf', 'ppIsRulePath',
                   '信息技术应用创新系列', 'data-search=', 'pp-row', 'pp-pick',
                   'pp-cur', 'pp-branch', 'pp-bsub'):
        assert needle in helpers, needle
    # RSAS 配置：白名单、路径过滤、选中回调
    for needle in ('ppOpen(', "overlayId: 'rsasPickerOverlay'", "filterId: 'rsasPickerFilter'",
                   "_RSAS_PATH_LABEL_RE", "_RSAS_WHITELIST", 'rsasSelectPathByUrl', '_rsasPickerPaths'):
        assert needle in PICKER, needle


def test_rsas_download_ui_marks_kinds_and_copies_links():
    rsas = _section('async function toolRsasDownloadOpen', 'function rsasSelectPathByUrl')
    for needle in (
        '合集包', '增量包', '全量包', '未标注',
        'rsasKindChips', 'rsasToggleAll', 'rsasCopySelectedLinks',
        'rsasExportCsv', 'rsasOpenGuide', 'rsasCopyLink',
    ):
        assert needle in rsas
    # 选中路径后的入库/拉取入口由 tools.js 提供，picker 在 rsas_picker.js 中调用它
    assert 'function rsasSelectPathByUrl(' in TOOLS and 'rsasSelectPathByUrl(' in PICKER
    # 行渲染里标注类型徽章 + 下载链接
    rows = _section('function rsasRenderRows', 'function rsasUpdateSelUI')
    assert 'rsas-kind' in rows
    assert 'download_url' in rows and '下载' in rows
    # 界面不再提供浏览器批量下载按钮/函数
    for legacy in ('rsasBatchDownload', 'rsasDownloadRoute', '_rsasDownloadSequential',
                   'rsasBatchBtn', 'rsasRouteDlBtn', '批量下载已选', '批量下载本路线'):
        assert legacy not in TOOLS
    # 复制链接时提示用下载工具批量下载
    copy_section = _section('function rsasCopySelectedLinks', 'function rsasExportCsv')
    assert '下载工具' in copy_section
    route_copy = _section('function rsasCopyRouteLinks', '// ── 升级包下载指引')
    assert '按升级顺序排列' in route_copy and '下载工具' in route_copy


def test_rsas_picker_only_shows_supported_rsas_wvss_paths():
    picker = PICKER
    assert "_RSAS_WHITELIST = new Set(['远程安全评估系统(RSAS)', 'WEB应用漏洞扫描系统(WVSS)'])" in TOOLS
    assert 'RSASM' not in _section('// ── RSAS / WVSS 漏洞库下载', 'async function toolRsasDownloadOpen')
    assert '_RSAS_PATH_LABEL_RE' in picker
    assert 'pathsOf:' in picker and '_rsasPickerPaths' in picker
    assert '系统插件 / Web 插件升级包' in picker
    assert 'V6.0 插件升级包与海光 HHA 插件升级包V6' in picker
    # 只展示插件升级包路径：WVSS 系统升级包 / 特殊升级包 / 定制包均不纳入白名单
    for bad in ('特殊升级包', 'WVSS V6.0特殊升级包', '系统升级包V6', 'WVSS V6.0系统升级包'):
        assert bad not in _section('const _RSAS_PATH_LABEL_RE', 'const _RSAS_KIND_META')


def test_rsas_roadmap_ui_present():
    rsas = _section('async function toolRsasDownloadOpen', 'function rsasSelectPathByUrl')
    for needle in (
        '升级路线图', 'rsasSwitchView', 'rsasRenderRoadmap',
        'rsasRenderRoute', '_rsasPlanRoute',
        'rsasCopyRouteLinks', 'rsasOpenGuide', 'rsasRouteStart', 'rsasTimeline',
        'rsasRail', 'rsas-detail', '版本演进主线', 'rsas-hist-scroll',
        'rsasUseAsStart', 'rsasSelectStop', 'rsasToggleRun',
        'rsasToggleSpur', 'rsasToggleYear', 'rsasToggleAllYears',
        '_rsasShortV', '_rsasGroups', '_rsasRouteSegments',
        '复制本路线链接后，粘贴到下载工具',
    ):
        assert needle in rsas
    # 旧版「平铺卡片时间线 + 纵向步骤列表」样式不应再出现
    for legacy in ('rsas-ms-card', 'rsas-timeline', 'rsas-steps', 'rsas-step-no'):
        assert legacy not in rsas


def test_rsas_guide_lists_order_urls_and_applicable_versions():
    guide = _section('// ── 升级包下载指引', 'function rsasSelectPathByUrl')
    for needle in (
        '_rsasGuideData', '_rsasGuideMarkdown', '_rsasGuideHtml',
        'rsasOpenGuide', 'rsasCopyGuide', 'rsasDownloadGuide',
        'flowNodes', 'rsas-guide-flow', 'rsas-guide-node',
        '一、升级路径', '二、下载与升级步骤', '三、按升级顺序下载清单', '四、下载明细',
        '升级路径不可用',
        '适用版本（基线）', '下载路径', '下载与升级步骤',
        'MD5', '下载工具', '目标版本', '当前版本',
        '升级包描述', '_rsasPathType', 'path_type', 'description_short',
        '_rsasGuideMd5Lines', '_rsasGuidePs1', 'rsasCopyGuideBlock', 'rsasDownloadMd5',
        '复制清单表格', '复制 md5sum', '下载 MD5SUMS.txt', '下载 Windows 校验脚本',
        'MD5 批量校验', 'md5sum -c MD5SUMS.txt', '纯下载链接',
    ):
        assert needle in guide
    assert '（推断）' not in guide
    assert '全部升级包清单' not in guide and 'allRows' not in guide
    assert '| 序号 | 类型 | 升级包描述 | 版本号 |' in guide
    assert '<th>序号</th><th>类型</th><th>升级包描述</th>' in guide
    # 「四、下载明细」中的清单为表格，不再使用逐行纯文本
    assert '| 序号 | 文件名 | MD5 | 下载路径 |' in guide
    assert '<th>序号</th><th>文件名</th><th>MD5</th><th>下载路径</th>' in guide
    # Markdown 与 HTML 指引均为：升级路径 → 步骤 → 按序清单 → 下载明细
    md = guide[guide.index('function _rsasGuideMarkdown'):guide.index('function _rsasGuideHtml')]
    html = guide[guide.index('function _rsasGuideHtml'):guide.index('function rsasOpenGuide')]
    for text, prefix in ((md, '## '), (html, '<h2>')):
        pos = [text.find(prefix + n) for n in
               ('一、升级路径', '二、下载与升级步骤', '三、按升级顺序下载清单', '四、下载明细')]
        assert all(x >= 0 for x in pos) and pos == sorted(pos), f'章节顺序错误: {pos}'
    # 指引弹层提供复制 / PDF / DOCX / Markdown / HTML 导出
    assert 'rsasCopyGuide' in guide and 'rsasDownloadGuide' in guide
    for needle in ('下载 PDF', '下载 DOCX', '下载 Markdown', '下载 HTML', '/tools/rsas/guide/export'):
        assert needle in guide


# ── 5. 后端路由注册 & RSAS 路径白名单 ─────────────────────────

def test_rsas_blueprint_registered_and_route_exists():
    assert 'from src.web.routes.rsas_routes import bp_rsas' in ROUTES_INIT
    assert 'app.register_blueprint(bp_rsas)' in ROUTES_INIT
    route_src = (ROOT / 'src' / 'web' / 'routes' / 'rsas_routes.py').read_text(encoding='utf-8')
    assert "url_prefix='/api/tools/rsas'" in route_src
    assert "@bp_rsas.route('/packages'" in route_src
    assert "@bp_rsas.route('/guide/export'" in route_src
    assert 'parse_rule_packages_from_html' in route_src
    assert '_resolve_collect_cookie' in route_src


def test_known_rsas_paths_only_accepts_system_and_web_plugin_paths(monkeypatch):
    from src.web.routes import rsas_routes

    rows = [
        {
            'name': '远程安全评估系统(RSAS)',
            'package_type': json.dumps({'paths': [
                {'url': '/update/listRsasDetail/v/vulsys2', 'chain': ['远程安全评估系统(RSAS)', 'V6.0R04F05', '系统插件升级包']},
                {'url': '/update/listRsasDetail/v/vulweb2', 'chain': ['远程安全评估系统(RSAS)', 'V6.0R04F05', 'Web插件升级包']},
                {'url': '/update/listRsasDetail/v/vulsys-arm64', 'chain': ['远程安全评估系统(RSAS)', '飞腾系列', '系统插件升级包']},
                {'url': '/update/listRsasDetail/v/rsassys', 'chain': ['远程安全评估系统(RSAS)', 'V6.0R04F04', '系统升级包']},
                {'url': '/update/listRsasDetail/v/vulca', 'chain': ['远程安全评估系统(RSAS)', 'V6.0R04F04', '代码审计规则包']},
                {'url': '/update/listAas/v/v5', 'chain': ['远程安全评估系统(RSAS)', 'RSAS-AAS 5.0']},
                {'url': '/update/listRsasScDetail/v/vulsys', 'chain': ['远程安全评估系统(RSAS)', 'RSAS-SC', '系统引擎升级包']},
            ]}),
            'package_type_discovered': '',
        },
        {
            'name': '绿盟远程安全评估管理系统(RSASM)',
            'package_type': None,
            'package_type_discovered': json.dumps({'paths': [
                {'url': '/update/listRsasmDetail/v/2021101401', 'chain': ['绿盟远程安全评估管理系统(RSASM)', '知识库升级包']},
            ]}),
        },
        {
            'name': 'WEB应用漏洞扫描系统(WVSS)',
            'package_type': json.dumps({'paths': [
                {'url': '/update/listWvssDetail/v/6/t/sys',
                 'chain': ['[信息技术应用创新系列]', 'WEB应用漏洞扫描系统（WVSS）列表', 'WVSS V6.0系统升级包']},
                {'url': '/update/listWvssDetail/v/6/t/plg',
                 'chain': ['[信息技术应用创新系列]', 'WEB应用漏洞扫描系统（WVSS）列表', 'WVSS V6.0插件升级包']},
                {'url': '/update/listWvssSpecialDetail/v/ctm',
                 'chain': ['[信息技术应用创新系列]', 'WEB应用漏洞扫描系统（WVSS）列表', 'WVSS V6.0特殊升级包']},
                {'url': '/update/listWvssSpecialDetail/v/hha-sys',
                 'chain': ['[信息技术应用创新系列]', 'WEB应用漏洞扫描系统（WVSS）列表', '海光系列', 'HHA系列', '系统升级包V6']},
                {'url': '/update/listWvssSpecialDetail/v/hha-plg',
                 'chain': ['[信息技术应用创新系列]', 'WEB应用漏洞扫描系统（WVSS）列表', '海光系列', 'HHA系列', '插件升级包V6']},
                {'url': '/update/listWvssSpecialDetail/v/hha-spl',
                 'chain': ['[信息技术应用创新系列]', 'WEB应用漏洞扫描系统（WVSS）列表', '海光系列', 'HHA系列', '特殊升级包']},
            ]}),
            'package_type_discovered': '',
        },
        {
            'name': 'WEB应用防护系统(WAF)',
            'package_type': json.dumps({'paths': [
                {'url': '/update/listWafV69Detail/v/rule', 'chain': ['WAF', '规则升级包']},
            ]}),
            'package_type_discovered': None,
        },
    ]
    monkeypatch.setattr('src.models.database.query', lambda sql, params=(): rows)
    known = rsas_routes._known_rsas_paths()
    assert '/update/listRsasDetail/v/vulsys2' in known
    assert known['/update/listRsasDetail/v/vulsys2']['types'] == ['系统插件升级包']
    assert known['/update/listRsasDetail/v/vulsys2']['products'] == ['远程安全评估系统(RSAS)']
    assert '/update/listRsasDetail/v/vulweb2' in known
    assert known['/update/listRsasDetail/v/vulweb2']['types'] == ['Web插件升级包']
    assert '/update/listRsasDetail/v/vulsys-arm64' in known
    # 其他路径类型（系统升级包 / 规则包 / RSAS-AAS / 系统引擎包）一律不进入白名单
    for bad in (
        '/update/listRsasDetail/v/rsassys', '/update/listRsasDetail/v/vulca',
        '/update/listAas/v/v5', '/update/listRsasScDetail/v/vulsys',
        '/update/listRsasmDetail/v/2021101401', '/update/listWafV69Detail/v/rule',
        # WVSS 只放行插件升级包，系统升级包 / 特殊升级包均不纳入
        '/update/listWvssDetail/v/6/t/sys', '/update/listWvssSpecialDetail/v/hha-sys',
        '/update/listWvssSpecialDetail/v/ctm', '/update/listWvssSpecialDetail/v/hha-spl',
    ):
        assert bad not in known
    for good in (
        '/update/listWvssDetail/v/6/t/plg', '/update/listWvssSpecialDetail/v/hha-plg',
    ):
        assert good in known
        assert known[good]['products'] == ['WEB应用漏洞扫描系统(WVSS)']
    assert known['/update/listWvssDetail/v/6/t/plg']['types'] == ['WVSS V6.0插件升级包']
    assert known['/update/listWvssSpecialDetail/v/hha-plg']['types'] == ['插件升级包V6']


def test_target_path_filter_and_version_helpers():
    assert is_target_path(['远程安全评估系统(RSAS)', '系统插件升级包'])
    assert is_target_path(['远程安全评估系统(RSAS)', 'Web插件升级包'])
    assert is_target_path(['远程安全评估系统(RSAS)', 'WEB插件升级包'])
    assert not is_target_path(['远程安全评估系统(RSAS)', '系统升级包'])
    assert not is_target_path(['远程安全评估系统(RSAS)', 'RSAS-AAS 5.0'])
    assert not is_target_path(['绿盟远程安全评估管理系统(RSASM)', '知识库升级包'])
    assert not is_target_path([])
    assert version_key('V6.0R02F01.4718') == (6, 0, 2, 1, 4718)
    assert version_key('V6.0R02F01.4700') < version_key('V6.0R02F01.4701')
    assert base_matches('V6.0R02F01.45*', 'V6.0R02F01.4505')
    assert not base_matches('V6.0R02F01.45*', 'V6.0R02F01.4600')
    assert base_matches('V6.0R02F01.4717', 'V6.0R02F01.4717')
    assert not base_matches('V6.0R02F01.4717', 'V6.0R02F01.4718')
    assert base_matches('', 'V6.0R02F01.4718')


# ── WVSS 支持：版本 / 基线与累积升级语义 ──────────────────────

def test_wvss_product_and_path_detection():
    assert is_wvss(product='WEB应用漏洞扫描系统(WVSS)')
    assert is_wvss(url='https://update.nsfocus.com/update/listWvssDetail/v/6/t/plg')
    assert not is_wvss(product='远程安全评估系统(RSAS)',
                       url='https://update.nsfocus.com/update/listRsasDetail/v/vulsys2')
    assert is_wvss_standard_plugin_path('WVSS V6.0插件升级包')
    assert not is_wvss_standard_plugin_path('插件升级包V6')
    # 带 product 时按产品白名单校验
    assert not is_target_path(['WEB应用漏洞扫描系统(WVSS)', 'WVSS V6.0系统升级包'], 'WEB应用漏洞扫描系统(WVSS)')
    assert is_target_path(['WEB应用漏洞扫描系统(WVSS)', 'WVSS V6.0插件升级包'], 'WEB应用漏洞扫描系统(WVSS)')
    assert not is_target_path(['[信息技术应用创新系列]', 'WEB应用漏洞扫描系统（WVSS）列表', '海光系列', 'HHA系列', '系统升级包V6'],
                              'WEB应用漏洞扫描系统(WVSS)')
    assert is_target_path(['WEB应用漏洞扫描系统(WVSS)', '插件升级包V6'], 'WEB应用漏洞扫描系统(WVSS)')
    assert not is_target_path(['WEB应用漏洞扫描系统(WVSS)', 'WVSS V6.0特殊升级包'], 'WEB应用漏洞扫描系统(WVSS)')
    assert not is_target_path(['WEB应用漏洞扫描系统(WVSS)', '特殊升级包'], 'WEB应用漏洞扫描系统(WVSS)')
    assert not is_target_path(['WEB应用漏洞扫描系统(WVSS)', '系统插件升级包'], 'WEB应用漏洞扫描系统(WVSS)')
    assert is_target_path(['WEB应用漏洞扫描系统(WVSS)', 'WVSS V6.0插件升级包'])  # 兼容不传 product 的旧调用


def test_wvss_version_and_base_parsing():
    # 旧 8 位版本号归一化为点分版本，新式版本保留原样
    assert extract_wvss_version('版本变更为 06000132。', 'wvss-plg-06000132.dat') == '6.0.1.32'
    assert extract_wvss_version('版本变更为 V6.0R04F00.4217。', 'wvss-vulweb-V6.0R04F00.4217.hha.dat') == 'V6.0R04F00.4217'
    # 描述里没有「版本变更为」时回退文件名
    assert extract_wvss_version('仅更新扫描插件', 'wvss-plg-V6.0R03F00.455.dat') == 'V6.0R03F00.455'
    assert extract_wvss_version('仅更新扫描插件', 'wvss-sys-06000132.dat') == '6.0.1.32'
    assert extract_wvss_version('无版本信息', '') == ''
    # 系统升级包：精确 / 区间 / 向上升级
    assert extract_wvss_base('适用于系统版本在 6.0.1.0 到 6.0.1.10 之间，版本变更为 V6.0R02F00') == '6.0.1.0~6.0.1.10'
    assert extract_wvss_base('适用于系统版本 6.0.1.2。版本变更为 V6.0R02F01') == '6.0.1.2'
    assert extract_wvss_base('本包支持从 V6.0R04F00 向上升级，版本变更为 V6.0R04F00SP01') == 'V6.0R04F00'
    # 标准插件升级包：依赖 / 区间 → 累积基线 >=X
    dep = '本版本依赖 插件升级包 wvss-plg-06000106.dat。版本变更为 06000107'
    assert extract_wvss_base(dep, cumulative_plugin=True) == '>=6.0.1.6'
    assert extract_wvss_base(dep, cumulative_plugin=False) == '6.0.1.6'
    rng = '该升级包除包含 wvss-plg-V6.0R03F00.49.dat 至 wvss-plg-V6.0R03F00.53.dat 插件升级包所含变动外，版本变更为 V6.0R03F00.54'
    assert extract_wvss_base(rng, cumulative_plugin=True) == '>=V6.0R03F00.49'
    # 旧版系统升级包依赖精确前置版本
    assert extract_wvss_base('本版本依赖 wvss-sys-06000108.dat。版本变更为 06000109') == '6.0.1.8'
    # HHA 插件：支持的 web 插件版本为精确 / 通配基线
    assert extract_wvss_base('本升级包为web插件升级包，支持的web插件版本为 V6.0R04F00.41*。版本变更为 V6.0R04F00.4110') == 'V6.0R04F00.41*'
    assert extract_wvss_base('本升级包为web插件升级包，支持的web插件版本为V6.0R04F00.4216，版本变更为 V6.0R04F00.4217') == 'V6.0R04F00.4216'


def test_wvss_normalize_package_and_sequential_bases():
    page = 'https://update.nsfocus.com/update/listWvssDetail/v/6/t/plg'
    raw = {
        'package_version': '',
        'file_name': 'wvss-plg-V6.0R03F00.455.dat',
        'md5_hash': 'abc123',
        'file_size_raw': '12.3M',
        'published_at': '2026-12-04 15:04:50',
        'description_raw': ('该升级包除包含 wvss-plg-V6.0R03F00.438.dat 至 wvss-plg-V6.0R03F00.454.dat '
                            '插件升级包所含变动外，版本变更为 V6.0R03F00.455。增加插件：XSS 扫描插件。'),
        'download_url': '/update/downloads/id/200001',
    }
    p = normalize_package(raw, page, 'WVSS V6.0插件升级包', product='WEB应用漏洞扫描系统(WVSS)')
    assert p['package_version'] == 'V6.0R03F00.455'
    assert p['base_version'] == '>=V6.0R03F00.438'
    # WVSS 描述未出现「合集 / 增量」字样时统一归为增量包（并标记为推断）
    assert p['kind'] == 'incremental' and p['kind_inferred'] is True
    assert p['path_type'] == 'WVSS V6.0插件升级包'
    assert p['download_url'] == 'https://update.nsfocus.com/update/downloads/id/200001'

    # 系统升级包：未写类型的描述统一归为增量包，版本/基线按系统包规则解析
    sysraw = {
        'package_version': '',
        'file_name': 'wvss-sys-V6.0R02F00.dat',
        'description_raw': '主要更新内容：1. 优化系统功能。适用于系统版本在 6.0.1.0 到 6.0.1.10 之间，版本变更为 V6.0R02F00。',
        'download_url': '/update/downloads/id/200002',
    }
    sys_url = 'https://update.nsfocus.com/update/listWvssDetail/v/6/t/sys'
    s = normalize_package(sysraw, sys_url, 'WVSS V6.0系统升级包', product='WEB应用漏洞扫描系统(WVSS)')
    assert s['package_version'] == 'V6.0R02F00'
    assert s['base_version'] == '6.0.1.0~6.0.1.10'
    assert s['kind'] == 'incremental' and s['kind_inferred'] is True

    # 自依赖笔误视为未写明基线，交由顺序推断
    selfdep = normalize_package(
        {'file_name': 'wvss-plg-06000110.dat', 'description_raw': '本版本依赖 插件升级包 wvss-plg-06000110.dat。版本变更为 06000110'},
        page, 'WVSS V6.0插件升级包', product='WEB应用漏洞扫描系统(WVSS)')
    assert selfdep['base_version'] == ''

    pkgs = [
        {'package_version': '6.0.0.1', 'kind': 'incremental', 'base_version': ''},
        {'package_version': '6.0.0.3', 'kind': 'incremental', 'base_version': '6.0.0.1'},
        {'package_version': '6.0.0.2', 'kind': 'incremental', 'base_version': ''},
    ]
    infer_sequential_bases(pkgs)
    by_v = {p['package_version']: p for p in pkgs}
    assert by_v['6.0.0.1']['base_version'] == ''
    assert by_v['6.0.0.2']['base_version'] == '6.0.0.1' and by_v['6.0.0.2']['base_inferred'] is True
    assert by_v['6.0.0.3']['base_version'] == '6.0.0.1' and 'base_inferred' not in by_v['6.0.0.3']


def test_wvss_cumulative_plugin_roadmap_and_route():
    assert base_matches('>=V6.0R03F00.48', 'V6.0R03F00.48')
    assert base_matches('>=V6.0R03F00.48', 'V6.0R03F00.489')
    assert not base_matches('>=V6.0R03F00.48', 'V6.0R03F00.47')
    assert base_matches('6.0.1.0~6.0.1.10', '6.0.1.5')
    assert not base_matches('6.0.1.0~6.0.1.10', '6.0.1.11')

    pkgs = [
        _mk_pkg('V6.0R03F00.36', 'bundle', '>=V6.0R03F00.28', 1),
        _mk_pkg('V6.0R03F00.48', 'bundle', '>=V6.0R03F00.36', 2),
        _mk_pkg('V6.0R03F00.57', 'bundle', '>=V6.0R03F00.48', 3),
        _mk_pkg('V6.0R03F00.60', 'incremental', '>=V6.0R03F00.57', 4),
        _mk_pkg('V6.0R03F00.70', 'incremental', '>=V6.0R03F00.57', 5),
    ]
    road = build_roadmap(pkgs)
    assert road['latest'] == 'V6.0R03F00.70'
    assert road['series'] == 'V6.0R03F00'
    # 累积基线 >= 候选只保留最高可达版本，避免 O(n²) 边
    assert road['applicable']['V6.0R03F00.36'] == ['V6.0R03F00.48']
    assert road['applicable']['V6.0R03F00.57'] == ['V6.0R03F00.70']
    assert [n['v'] for n in plan_upgrade_route('V6.0R03F00.36', road)] == [
        'V6.0R03F00.48', 'V6.0R03F00.57', 'V6.0R03F00.70',
    ]
    assert [n['v'] for n in plan_upgrade_route('V6.0R03F00.60', road)] == ['V6.0R03F00.70']

    # 系统升级包：精确 / 区间基线 + SP 版版本号排序（SP16 > SP2）
    syspkgs = [
        _mk_pkg('V6.0R02F00', 'incremental', '6.0.1.0~6.0.1.10', 0),
        _mk_pkg('V6.0R03F02', 'incremental', 'V6.0R02F00', 1),
        _mk_pkg('V6.0R03F02SP01', 'incremental', 'V6.0R03F02', 2),
        _mk_pkg('V6.0R03F02SP02', 'incremental', 'V6.0R03F02SP01', 3),
        _mk_pkg('V6.0R03F02SP16', 'incremental', 'V6.0R03F02SP02', 4),
    ]
    sroad = build_roadmap(syspkgs)
    assert sroad['latest'] == 'V6.0R03F02SP16'
    assert sroad['series'] == ''  # SP 版不提取系列前缀，展示完整版本号
    assert [n['v'] for n in plan_upgrade_route('6.0.1.5', sroad)] == [
        'V6.0R02F00', 'V6.0R03F02', 'V6.0R03F02SP01', 'V6.0R03F02SP02', 'V6.0R03F02SP16',
    ]
    assert [n['v'] for n in plan_upgrade_route('V6.0R03F02', sroad)] == [
        'V6.0R03F02SP01', 'V6.0R03F02SP02', 'V6.0R03F02SP16',
    ]


def _mk_pkg(ver, kind, base, day=1):
    return {
        'package_version': ver,
        'kind': kind,
        'kind_label': {'bundle': '合集包', 'incremental': '增量包', 'full': '全量包'}.get(kind, '未标注'),
        'base_version': base,
        'published_at': f'2026-01-{day:02d} 00:00:00',
        'file_size_raw': '1.0M',
        'file_name': f'rsas-vulsys-{ver}.dat',
        'download_url': f'https://update.nsfocus.com/update/downloads/id/{ver[-4:]}',
    }


def test_build_roadmap_and_plan_upgrade_route_prefer_bundle():
    pkgs = [
        _mk_pkg('V6.0R02F01.4500', 'bundle', 'V6.0R02F01.44*', 1),
        _mk_pkg('V6.0R02F01.4501', 'incremental', 'V6.0R02F01.4500', 2),
        _mk_pkg('V6.0R02F01.4502', 'incremental', 'V6.0R02F01.4501', 3),
        _mk_pkg('V6.0R02F01.4600', 'bundle', 'V6.0R02F01.45*', 4),
        _mk_pkg('V6.0R02F01.4601', 'incremental', 'V6.0R02F01.4600', 5),
        _mk_pkg('V6.0R02F01.4602', 'incremental', 'V6.0R02F01.4601', 6),
    ]
    road = build_roadmap(pkgs)
    assert road['latest'] == 'V6.0R02F01.4602'
    assert road['series'] == 'V6.0R02F01'
    assert [m['v'] for m in road['milestones']] == ['V6.0R02F01.4500', 'V6.0R02F01.4600']
    assert len(road['nodes']) == 6
    # 从 4501 出发：同时可升下一个增量包 4502 和合集包 4600，优先合集包
    assert road['applicable']['V6.0R02F01.4501'] == ['V6.0R02F01.4502', 'V6.0R02F01.4600']
    route = plan_upgrade_route('V6.0R02F01.4501', pkgs)
    assert [n['v'] for n in route] == ['V6.0R02F01.4600', 'V6.0R02F01.4601', 'V6.0R02F01.4602']
    # 页面外的历史版本也可通过合集包通配基线 44* 接入路线
    route2 = plan_upgrade_route('V6.0R02F01.4405', road)
    assert [n['v'] for n in route2] == [
        'V6.0R02F01.4500', 'V6.0R02F01.4600', 'V6.0R02F01.4601', 'V6.0R02F01.4602',
    ]
    # 已是最新 / 无匹配路径
    assert plan_upgrade_route('V6.0R02F01.4602', pkgs) == []
    assert plan_upgrade_route('V9.9.9.9999', pkgs) == []
    assert plan_upgrade_route('', pkgs) == []
    assert build_roadmap([])['latest'] == ''


def test_rsas_guide_export_pdf_and_docx():
    import io
    import zipfile
    from xml.etree import ElementTree as ET
    from src.core.rsas_guide_export import build_docx, build_pdf

    guide = {
        'pathLabel': '远程安全评估系统(RSAS) › 系统插件升级包',
        'pathType': '系统插件升级包',
        'url': 'https://update.nsfocus.com/update/listRsasDetail/v/vulsys',
        'start': 'V6.0R02F01.4505',
        'latest': 'V6.0R02F01.4506',
        'fetchedAt': '2026-12-31 12:00:00',
        'summary': {'total': 650, 'bundle': 32, 'incremental': 618},
        'chain': ['当前版本', '第 1 步 V6.0R02F01.4506', '目标 V6.0R02F01.4506'],
        'flowNodes': [
            {'label': '当前版本', 'version': 'V6.0R02F01.4505', 'base': '', 'kind': 'start'},
            {'label': '第 1 步', 'version': 'V6.0R02F01.4506', 'base': 'V6.0R02F01.4505', 'kind': 'incremental'},
            {'label': '目标版本', 'version': 'V6.0R02F01.4506', 'base': '', 'kind': 'end'},
        ],
        'routeRows': [{
            'no': 1,
            'kind': '系统插件升级包 · 增量包',
            'desc': '新增插件700个 <测试> & 校验',
            'version': 'V6.0R02F01.4506',
            'base': 'V6.0R02F01.4505',
            'date': '2026-01-02 03:04:05',
            'size': '1.2G',
            'file': 'rsas-vulsys-V6.0R02F01.4506.dat',
            'md5': 'ac9b3534b0b21fafd14b4f80e6af043a',
            'url': 'https://update.nsfocus.com/update/downloads/id/195583',
        }],
    }

    docx = build_docx(guide)
    assert docx[:2] == b'PK'
    with zipfile.ZipFile(io.BytesIO(docx)) as zf:
        assert '[Content_Types].xml' in zf.namelist()
        assert 'word/document.xml' in zf.namelist()
        for name in zf.namelist():
            if name.endswith('.xml') or name.endswith('.rels'):
                ET.fromstring(zf.read(name))  # 所有 OOXML 部件必须合法 XML
        doc_xml = zf.read('word/document.xml').decode('utf-8')
    for needle in ('RSAS 升级包下载与升级指引', '系统插件升级包 · 增量包', '新增插件700个',
                   'rsas-vulsys-V6.0R02F01.4506.dat', 'ac9b3534b0b21fafd14b4f80e6af043a',
                   'https://update.nsfocus.com/update/downloads/id/195583', '二、下载与升级步骤',
                   '三、按升级顺序下载清单', '四、下载明细', 'w:orient="landscape"',
                   '&lt;测试&gt; &amp; 校验', '4361EE', '16A34A', '→',
                   '序号', '文件名', 'MD5', '下载路径', 'MD5 批量校验',
                   'md5sum -c MD5SUMS.txt', 'Get-FileHash',
                   'ac9b3534b0b21fafd14b4f80e6af043a  rsas-vulsys-V6.0R02F01.4506.dat'):
        assert needle in doc_xml
    assert doc_xml.count('<w:tbl>') == 3  # 流程图 + 按序清单表 + 下载明细表
    pos = [doc_xml.find(n) for n in ('一、升级路径', '二、下载与升级步骤', '三、按升级顺序下载清单', '四、下载明细')]
    assert all(x >= 0 for x in pos) and pos == sorted(pos), f'DOCX 章节顺序错误: {pos}'

    pdf = build_pdf(guide)
    assert pdf.startswith(b'%PDF-')
    assert b'/Type /Page' in pdf and b'/Font' in pdf
    assert len(pdf) > 3000

    # 无路线时也能生成，不回落全量列表
    empty = dict(guide, routeRows=[], chain=['当前版本'])
    assert '升级路径不可用' in zipfile.ZipFile(io.BytesIO(build_docx(empty))).read('word/document.xml').decode('utf-8')
    assert build_pdf(empty).startswith(b'%PDF-')


def test_wvss_frontend_support():
    consts = _section('const _RSAS_WHITELIST', 'const _RSAS_KIND_META')
    assert "'WEB应用漏洞扫描系统(WVSS)'" in consts
    for lbl in ('WVSS V6\\.0插件升级包', '插件升级包V6'):
        assert lbl in consts
    # WVSS 仅展示插件升级包，系统升级包不再纳入白名单
    for drop in ('WVSS V6\\.0系统升级包', '系统升级包V6'):
        assert drop not in consts
    assert '系统升级包' not in _section('const _RSAS_PATH_LABEL_RE', 'const _RSAS_KIND_META')
    # 路线规划与后端一致的基线匹配：>= 累积基线 / lo~hi 区间
    base = _section('function _rsasBaseMatch', 'function _rsasPkgByVersion')
    assert "indexOf('>=')" in base and "indexOf('~')" in base
    # WVSS 系统升级包的「当前版本」可以是基线版本（如 V6.0R04F00），先于升级包版本列出
    starts = _section('function _rsasStartVersions', 'function _rsasStartOptions')
    assert '设备当前版本（基线版本）' in TOOLS and '_rsasStartVersions' in starts
    guide = _section('// ── 升级包下载指引', 'function rsasSelectPathByUrl')
    for needle in ('_rsasGuideTitle', '_rsasGuideNotes', '_RSAS_WVSS_PLUGIN_PATH', 'isWvss', '累积升级',
                   'WVSS V6.0 插件升级包为累积升级', '海光 HHA 系列'):
        assert needle in guide
    # 标题与导出文件名按产品动态生成，不再硬编码 RSAS
    assert 'RSAS 升级包下载与升级指引' not in guide
    assert 'RSAS升级包下载指引_' not in guide


def test_wvss_guide_export_title_and_notes():
    import io
    import zipfile
    from src.core.rsas_guide_export import build_docx, build_pdf

    row = {
        'no': 1,
        'kind': 'WVSS V6.0插件升级包 · 增量包',
        'desc': '增加 XSS 扫描插件',
        'version': 'V6.0R03F00.455',
        'base': '>=V6.0R03F00.297',
        'date': '2026-12-04 15:04:50',
        'size': '12.3M',
        'file': 'wvss-plg-V6.0R03F00.455.dat',
        'md5': 'ac9b3534b0b21fafd14b4f80e6af043a',
        'url': 'https://update.nsfocus.com/update/downloads/id/200001',
    }
    guide = {
        'product': 'WVSS',
        'pathLabel': 'WEB应用漏洞扫描系统（WVSS）列表 › WVSS V6.0插件升级包',
        'pathType': 'WVSS V6.0插件升级包',
        'url': 'https://update.nsfocus.com/update/listWvssDetail/v/6/t/plg',
        'start': 'V6.0R03F00.120',
        'latest': 'V6.0R03F00.455',
        'fetchedAt': '2026-12-31 12:00:00',
        'summary': {'total': 534, 'bundle': 3, 'incremental': 531},
        'chain': ['当前版本', '第 1 步 V6.0R03F00.455（增量包 · 适用版本 >=V6.0R03F00.297）', '目标 V6.0R03F00.455'],
        'flowNodes': [
            {'label': '当前版本', 'version': 'V6.0R03F00.120', 'base': '', 'kind': 'start'},
            {'label': '第 1 步', 'version': 'V6.0R03F00.455', 'base': '>=V6.0R03F00.297', 'kind': 'incremental'},
            {'label': '目标版本', 'version': 'V6.0R03F00.455', 'base': '', 'kind': 'end'},
        ],
        'routeRows': [row],
    }
    with zipfile.ZipFile(io.BytesIO(build_docx(guide))) as zf:
        doc_xml = zf.read('word/document.xml').decode('utf-8')
    assert 'WVSS 升级包下载与升级指引' in doc_xml
    assert 'RSAS 升级包下载与升级指引' not in doc_xml
    assert '累积升级' in doc_xml and '无需逐个安装中间版本' in doc_xml
    assert '&gt;=X' in doc_xml and '&gt;=V6.0R03F00.297' in doc_xml
    assert 'wvss-plg-V6.0R03F00.455.dat' in doc_xml
    pdf = build_pdf(guide)
    assert pdf.startswith(b'%PDF-') and len(pdf) > 3000
    # 未显式传 product 时按 URL 自动识别 WVSS
    auto = dict(guide)
    auto.pop('product')
    with zipfile.ZipFile(io.BytesIO(build_docx(auto))) as zf:
        assert 'WVSS 升级包下载与升级指引' in zf.read('word/document.xml').decode('utf-8')


def test_rsas_guide_export_pdf_font_fallback(monkeypatch):
    """无系统 CJK 字体时回退 reportlab 内置 CID 字体（Docker slim / CI 环境）。"""
    from src.core import rsas_guide_export
    from src.core.rsas_guide_export import build_pdf

    from reportlab.pdfbase import pdfmetrics

    monkeypatch.setattr(rsas_guide_export, '_FONT_CANDIDATES', ())
    monkeypatch.setattr(pdfmetrics, 'getRegisteredFontNames', lambda: [])
    pdf = build_pdf({'chain': ['V6.0R02F01.4700'], 'routeRows': []})
    assert pdf.startswith(b'%PDF-') and b'/Font' in pdf


# ── 6. 列表布局：描述列 / 全高表格 / 描述搜索（v47） ──────────

def test_rsas_table_has_description_column():
    """列表在「文件名 / MD5」与「大小」之间增加描述列，两行截断悬停看全文。"""
    # 直接断言 RSAS 列表表头（文件里另有 IDPS/WAF Diff 的表格，不能用第一个 <thead> 切片）
    assert '<th>文件名 / MD5</th><th>描述</th><th>大小</th>' in TOOLS
    assert '<td class="rsas-desc" data-tip=' in TOOLS
    assert 'escHtml(descShort) ||' in TOOLS
    # 空表占位列数同步为 10 列
    assert 'colspan="10"' in TOOLS
    css = (ROOT / 'src' / 'web' / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')
    assert '.rsas-desc{font-size:12px' in css
    assert '-webkit-line-clamp:2' in css

def test_rsas_table_full_height_no_inner_scroll():
    """表格容器不再限高 540px 内滚：自然撑开随页面滚动，消除表格下大片空白。"""
    css = (ROOT / 'src' / 'web' / 'static' / 'css' / 'app.css').read_text(encoding='utf-8')
    assert '.rsas-table-wrap{max-height:none;overflow:visible;margin-bottom:0}' in css
    assert '.rsas-table-wrap{max-height:540px}' not in css

def test_rsas_search_covers_full_description():
    """搜索关键词匹配完整清洗描述（短版被截断的尾部靠完整版命中）。"""
    filt = _section('function _rsasFiltered(){', 'function rsasRenderRows(){')
    assert "p.description || ''" in filt
    assert 'p.description_short || p.description_raw' in filt
    assert '筛选版本号 / 文件名 / 基线 / 描述…' in TOOLS

# ── 9. 上游笔误与架构后缀容错（飞腾 arm64 路径回归） ──────────
def test_normalize_package_fixes_version_from_file_name():
    """版本列 6.0.16.6 与文件名 V6.0R02F01.1606.arm_64 互不包含 → 以文件名为准。"""
    raw = {
        'package_version': '6.0.16.6',
        'file_name': 'rsas-vulsys-V6.0R02F01.1606.arm_64.dat',
        'md5_hash': 'x',
        'file_size_raw': '1M',
        'published_at': '2020-09-25 10:25:51',
        'download_url': '/update/downloads/id/1',
        'description_raw': '本升级包为增量升级包，适用基线：V6.0R02F01.1605',
    }
    p = normalize_package(raw, 'https://update.nsfocus.com/update/listRsasDetail/v/vulsys-arm64')
    assert p['package_version'] == 'V6.0R02F01.1606.arm_64'
    # 页面版本与文件名一致时保持不变
    raw2 = {**raw, 'package_version': 'V6.0R02F01.4800',
            'file_name': 'rsas-vulsys-V6.0R02F01.4800.dat'}
    p2 = normalize_package(raw2, 'https://update.nsfocus.com/update/listRsasDetail/v/vulsys2')
    assert p2['package_version'] == 'V6.0R02F01.4800'
    # 非升级包文件不做文件名纠偏
    raw3 = {**raw, 'file_name': 'tool.exe'}
    p3 = normalize_package(raw3, 'https://update.nsfocus.com/update/listRsasDetail/v/vulsys-arm64')
    assert p3['package_version'] == '6.0.16.6'


def test_base_matches_and_version_key_strip_arch_suffix():
    """版本比较 / 基线匹配对 .arm_64 等架构后缀容错。"""
    assert strip_arch_suffix('V6.0R02F01.3609.arm_64') == 'V6.0R02F01.3609'
    assert strip_arch_suffix('V6.0R02F01.3609_amd64') == 'V6.0R02F01.3609'
    assert strip_arch_suffix('V6.0R02F01.3609') == 'V6.0R02F01.3609'
    assert version_key('V6.0R02F01.3609.arm_64') == (6, 0, 2, 1, 3609)
    # 精确基线：包版本带后缀也要能命中不带后缀的基线
    assert base_matches('V6.0R02F01.3608', 'V6.0R02F01.3608.arm_64')
    assert not base_matches('V6.0R02F01.3608', 'V6.0R02F01.3609.arm_64')
    # 前缀通配基线：.35* 覆盖 .35xx 系列的带后缀版本
    assert base_matches('V6.0R02F01.35*', 'V6.0R02F01.3507.arm_64')
    assert not base_matches('V6.0R02F01.35*', 'V6.0R02F01.3600.arm_64')


def test_build_roadmap_latest_ignores_mislabeled_legacy_version():
    """混入笔误版本 6.0.16.6 的 arm64 列表，最新版本应为 .3609.arm_64 而非 6.0.16.6。"""
    url = 'https://update.nsfocus.com/update/listRsasDetail/v/vulsys-arm64'

    def _raw(ver, fname, base, at):
        return {
            'package_version': ver,
            'file_name': fname,
            'md5_hash': 'x',
            'file_size_raw': '1M',
            'published_at': at,
            'download_url': '/update/downloads/id/1',
            'description_raw': '本升级包为增量升级包，适用基线：' + base,
        }

    pkgs = [
        normalize_package(_raw('6.0.16.6', 'rsas-vulsys-V6.0R02F01.1606.arm_64.dat',
                              'V6.0R02F01.1605', '2020-09-25 10:25:51'), url),
        normalize_package(_raw('V6.0R02F01.3600.arm_64', 'rsas-vulsys-V6.0R02F01.3600.arm_64.dat',
                               'V6.0R02F01.35*', '2026-09-29 09:17:18'), url),
        normalize_package(_raw('V6.0R02F01.3609.arm_64', 'rsas-vulsys-V6.0R02F01.3609.arm_64.dat',
                               'V6.0R02F01.3608', '2026-12-31 13:50:06'), url),
    ]
    road = build_roadmap(pkgs)
    assert road['latest'] == 'V6.0R02F01.3609.arm_64'
    assert road['latest_published_at'] == '2026-12-31 13:50:06'
    # 从合集包 .3600.arm_64 能规划到最新版本（基线不带后缀也要能衔接）
    route = plan_upgrade_route('V6.0R02F01.3600.arm_64', road)
    assert route and route[-1]['v'] == 'V6.0R02F01.3609.arm_64'
