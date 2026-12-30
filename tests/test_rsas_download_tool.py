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
    classify_kind,
    dedupe_packages,
    extract_base_version,
    extract_download_id,
    extract_package_type,
    normalize_download_url,
    normalize_package,
    summarize_packages,
)

ROOT = Path(__file__).resolve().parents[1]
TOOLS = (ROOT / 'src' / 'web' / 'static' / 'js' / 'tools.js').read_text(encoding='utf-8')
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
    assert 'RSAS 漏洞库下载' in home

    picker = _section('async function rsasOpenPicker', 'function rsasSelectPathByUrl')
    assert 'class="rd-picker-modal"' in picker
    assert 'class="rd-picker-hd"' in picker
    assert 'placeholder="筛选产品名…"' in picker
    assert 'rd-picker-product' in picker
    assert 'rd-picker-select-btn' in picker
    assert '✅ 选取' in picker
    assert 'flex items-center gap8' in picker  # 底部操作栏
    assert 'rsasSelectPathByUrl(url, chainStr)' in picker
    assert '_RSAS_WHITELIST' in picker


def test_rsas_download_ui_marks_kinds_and_offers_batch_actions():
    rsas = _section('async function toolRsasDownloadOpen', 'function rsasSelectPathByUrl')
    for needle in (
        '合集包', '增量包', '全量包', '未标注',
        'rsasKindChips', 'rsasToggleAll', 'rsasCopySelectedLinks',
        'rsasExportCsv', 'rsasBatchDownload', 'rsasCopyLink',
        'rsasSelectPathByUrl',
    ):
        assert needle in rsas
    # 行渲染里标注类型徽章 + 下载链接
    rows = _section('function rsasRenderRows', 'function rsasUpdateSelUI')
    assert 'rsas-kind' in rows
    assert 'download_url' in rows and '下载' in rows
    # 批量下载顺序触发并提示允许多文件下载
    batch = _section('async function rsasBatchDownload', '// RSAS 产品路径')
    assert 'sel[i]' in batch and 'setTimeout' in batch
    assert '允许下载多个文件' in batch


# ── 5. 后端路由注册 & RSAS 路径白名单 ─────────────────────────

def test_rsas_blueprint_registered_and_route_exists():
    assert 'from src.web.routes.rsas_routes import bp_rsas' in ROUTES_INIT
    assert 'app.register_blueprint(bp_rsas)' in ROUTES_INIT
    route_src = (ROOT / 'src' / 'web' / 'routes' / 'rsas_routes.py').read_text(encoding='utf-8')
    assert "url_prefix='/api/tools/rsas'" in route_src
    assert "@bp_rsas.route('/packages'" in route_src
    assert 'parse_rule_packages_from_html' in route_src
    assert '_resolve_collect_cookie' in route_src


def test_known_rsas_paths_only_accepts_rsas_products(monkeypatch):
    from src.web.routes import rsas_routes

    rows = [
        {
            'name': '远程安全评估系统(RSAS)',
            'package_type': json.dumps({'paths': [
                {'url': '/update/listRsasDetail/v/vulsys2', 'chain': ['远程安全评估系统(RSAS)', '系统插件升级包']},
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
    assert '/update/listRsasmDetail/v/2021101401' in known
    # 非 RSAS 产品路径不得进入白名单
    assert '/update/listWafV69Detail/v/rule' not in known
