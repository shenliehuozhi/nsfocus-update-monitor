"""RSAS 升级包解析辅助：从描述中识别合集包 / 增量包、适用基线版本与下载地址。

页面解析复用 `src.diff.parse_rule_packages_from_html`（与规则库 Diff 同一套
HTML 表格解析），本模块只做单条包数据的归一化与汇总，不依赖 Flask / DB，
方便单元测试直接覆盖。
"""

import re
from urllib.parse import urljoin

# 类型 → 展示文案；bundle=合集包 incremental=增量包 full=全量包 other=未标注
KIND_LABELS = {
    'bundle': '合集包',
    'incremental': '增量包',
    'full': '全量包',
    'other': '未标注',
}

# 「支持的(系统插件)版本为 V6.0R02F01.4717」/「支持的web插件版本为V6.0R02F00.4216」
_BASE_VER_RE = re.compile(r'支持(?:的)?[^，。；\n]{0,28}?版本(?:为|是)\s*([^\s，。；,）)]+)')
# 「本升级包为系统插件升级包」
_PKG_TYPE_RE = re.compile(r'本升级包为([^，,。\s]+)')
_DOWNLOAD_ID_RE = re.compile(r'/downloads(?:Vm)?/id/(\d+)')
_PUBLISHED_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})')


def classify_kind(description: str) -> str:
    """按升级说明识别包类型。

    RSAS 页面文案里 合集包 会明确写「合集升级包 / 合集包 / 该升级包是个合集升级包」，
    增量包写「增量升级包」，配置核查模板类写「全量包」。合集优先于增量，
    避免个别描述同时出现两种词时误判为增量包。
    """
    text = description or ''
    if '合集' in text:
        return 'bundle'
    if '增量' in text:
        return 'incremental'
    if '全量包' in text:
        return 'full'
    return 'other'


def extract_base_version(description: str) -> str:
    """提取「支持的 xxx 版本为 YYY」中的基线版本，取不到返回空串。"""
    m = _BASE_VER_RE.search(description or '')
    if not m:
        return ''
    val = m.group(1).strip('，。；,.;()（）')
    # 「V6.0R04F02及以上版本」只保留版本号本身
    val = re.split(r'及以上|及以下|以上|以下', val)[0].strip()
    return val[:40]


def extract_package_type(description: str) -> str:
    """提取「本升级包为系统插件升级包」里的包类型名称。"""
    m = _PKG_TYPE_RE.search(description or '')
    return (m.group(1).strip() if m else '')[:40]


def normalize_download_url(download_url: str, page_url: str = '') -> str:
    """把页面上的相对下载地址补全为可直接访问的绝对地址。"""
    dl = (download_url or '').strip()
    if not dl:
        return ''
    if dl.startswith('http://') or dl.startswith('https://'):
        return dl
    return urljoin(page_url or '', dl)


def extract_download_id(download_url: str) -> str:
    m = _DOWNLOAD_ID_RE.search(download_url or '')
    return m.group(1) if m else ''


def normalize_package(raw: dict, page_url: str = '') -> dict:
    """把 parse_rule_packages_from_html 返回的单条数据补齐类型/基线/绝对链接。"""
    desc = raw.get('description_raw') or ''
    kind = classify_kind(desc)
    dl = normalize_download_url(raw.get('download_url') or '', page_url or raw.get('page_url') or '')
    published = (raw.get('published_at') or '').strip()
    m = _PUBLISHED_RE.match(published)
    if m:
        published = f'{m.group(1)} {m.group(2)}'
    return {
        'package_version': (raw.get('package_version') or '').strip(),
        'file_name': (raw.get('file_name') or '').strip(),
        'md5_hash': (raw.get('md5_hash') or '').strip(),
        'file_size_raw': (raw.get('file_size_raw') or '').strip(),
        'published_at': published,
        'kind': kind,
        'kind_label': KIND_LABELS.get(kind, '未标注'),
        'base_version': extract_base_version(desc),
        'package_type': extract_package_type(desc),
        'download_url': dl,
        'download_id': extract_download_id(dl),
        'description_raw': desc,
    }


def dedupe_packages(packages: list) -> list:
    """同一文件 + 同一链路只保留一条（页面偶有重复渲染）。"""
    seen = set()
    out = []
    for p in packages or []:
        key = (p.get('file_name') or '', p.get('download_url') or '')
        if not key[0] or key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def summarize_packages(packages: list) -> dict:
    """统计各类型包数量，供页面筛选标签与概览使用。"""
    summary = {'total': len(packages or []), 'bundle': 0, 'incremental': 0, 'full': 0, 'other': 0}
    for p in packages or []:
        k = p.get('kind') or 'other'
        if k not in summary:
            k = 'other'
        summary[k] += 1
    return summary
