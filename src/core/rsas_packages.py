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
# 早期（2013~2014）RSAS 插件升级包只写「新增插件 N 个。其中...」，不带「增量升级包」字样
_LEGACY_INCREMENTAL_RE = re.compile(r'新增(?:0day)?(?:插件|漏洞|微软插件|windows插件|www插件|紧急)|增加.{0,12}插件')
_NOTES_RE = re.compile(r'^注意事项[：:]|^注意[：:]')


def classify_kind_detail(description: str) -> tuple:
    """按升级说明识别包类型，返回 (kind, is_inferred)。

    RSAS 页面文案里 合集包 会明确写「合集升级包 / 合集包 / 该升级包是个合集升级包」，
    增量包写「增量升级包」，配置核查模板类写「全量包」。合集优先于增量，
    避免个别描述同时出现两种词时误判为增量包。早期历史包没有显式类型词，
    但描述为「新增插件 N 个...」时按增量包推断，并标记 is_inferred=True。
    """
    text = description or ''
    if '合集' in text:
        return 'bundle', False
    if '增量' in text:
        return 'incremental', False
    if '全量包' in text:
        return 'full', False
    if _LEGACY_INCREMENTAL_RE.search(text):
        return 'incremental', True
    return 'other', False


def classify_kind(description: str) -> str:
    """按升级说明识别包类型（兼容旧签名）。"""
    return classify_kind_detail(description)[0]


def clean_description(description: str, limit: int = 160) -> str:
    """清洗升级包描述：去掉表头套话与「注意事项」，压缩为便于表格展示的纯文本。

    表头「本升级包为系统插件升级包，支持的系统插件版本为...，版本变更为...」
    与列表中的类型 / 适用版本（基线）/ 版本号列重复，去掉后只保留实际变更内容
    （新增漏洞、新增插件数量、合集覆盖范围等）。
    """
    lines = []
    for line in (description or '').splitlines():
        s = ' '.join(line.split())
        if not s:
            continue
        if _NOTES_RE.match(s):
            break
        lines.append(s)
    if lines and lines[0].startswith('本升级包为') and '升级包为' in lines[0]:
        lines = lines[1:]
    text = ' '.join(lines).strip()
    if limit and len(text) > limit:
        return text[:limit].rstrip() + '…'
    return text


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


def normalize_package(raw: dict, page_url: str = '', path_type: str = '') -> dict:
    """把 parse_rule_packages_from_html 返回的单条数据补齐类型/基线/绝对链接/描述。

    path_type 为当前选择的产品路径叶子（系统插件升级包 / Web插件升级包）；
    当历史包描述未写明「本升级包为XXX」时，用所选路径补全 package_type。
    """
    desc = raw.get('description_raw') or ''
    kind, kind_inferred = classify_kind_detail(desc)
    dl = normalize_download_url(raw.get('download_url') or '', page_url or raw.get('page_url') or '')
    published = (raw.get('published_at') or '').strip()
    m = _PUBLISHED_RE.match(published)
    if m:
        published = f'{m.group(1)} {m.group(2)}'
    path_type = (path_type or '').strip()
    return {
        'package_version': (raw.get('package_version') or '').strip(),
        'file_name': (raw.get('file_name') or '').strip(),
        'md5_hash': (raw.get('md5_hash') or '').strip(),
        'file_size_raw': (raw.get('file_size_raw') or '').strip(),
        'published_at': published,
        'kind': kind,
        'kind_label': KIND_LABELS.get(kind, '未标注'),
        'kind_inferred': kind_inferred,
        'base_version': extract_base_version(desc),
        'path_type': path_type,
        'package_type': extract_package_type(desc) or path_type,
        'download_url': dl,
        'download_id': extract_download_id(dl),
        'description': clean_description(desc, limit=2000),
        'description_short': clean_description(desc, limit=150),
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


# ── 升级路线图 ─────────────────────────────────────────────────
# 合集包的基线是通配写法（如 V6.0R02F01.45*），表示可覆盖该系列下的任意版本；
# 增量包的基线是精确版本号（如 V6.0R02F01.4717），表示必须从该版本起升级。

def version_key(version: str) -> tuple:
    """版本号自然排序键：V6.0R02F01.4718 → (6, 0, 2, 1, 4718)。"""
    return tuple(int(x) for x in re.findall(r'\d+', version or ''))


def base_matches(base: str, version: str) -> bool:
    """判断适用基线是否覆盖给定版本；通配符 `*` 按前缀匹配。"""
    base = (base or '').strip()
    version = (version or '').strip()
    if not base:
        return True
    if base.endswith('*'):
        return version.startswith(base[:-1])
    return base == version


def _roadmap_node(p: dict) -> dict:
    return {
        'v': p.get('package_version') or '',
        'kind': p.get('kind') or 'other',
        'kind_label': p.get('kind_label') or '',
        'kind_inferred': bool(p.get('kind_inferred')),
        'base': p.get('base_version') or '',
        'published_at': p.get('published_at') or '',
        'file_size': p.get('file_size_raw') or '',
        'file_name': p.get('file_name') or '',
        'download_url': p.get('download_url') or '',
        'package_type': p.get('package_type') or '',
        'path_type': p.get('path_type') or '',
        'description': p.get('description') or '',
        'description_short': p.get('description_short') or '',
    }


def build_roadmap(packages: list) -> dict:
    """根据全量升级包构建升级路线图（按版本升序的节点、合集里程碑、可升级边）。

    边定义：从版本 v 出发，可升级到「适用基线覆盖 v 且版本高于 v」的合集包 /
    增量包 / 全量包；若同时存在多个候选（如既可升合集包也可升下一个增量包），
    路线规划优先取版本最高的候选，从而自动跳过被合集包覆盖的中间增量包。
    """
    pkgs = [p for p in (packages or []) if (p.get('package_version') or '').strip()]
    pkgs.sort(key=lambda p: (version_key(p.get('package_version')), p.get('published_at') or ''))
    if not pkgs:
        return {'series': '', 'latest': '', 'nodes': [], 'milestones': [], 'applicable': {}}

    nodes = [_roadmap_node(p) for p in pkgs]
    versions = [n['v'] for n in nodes]
    latest = versions[-1]
    series = latest.rsplit('.', 1)[0] if '.' in latest else ''

    applicable = {}
    for v in versions:
        nxt = []
        for n in nodes:
            pv = n['v']
            if pv == v or n['kind'] not in ('bundle', 'incremental', 'full'):
                continue
            if version_key(pv) <= version_key(v):
                continue
            base = n['base']
            if n['kind'] == 'full' and not base:
                nxt.append(pv)
            elif base_matches(base, v):
                nxt.append(pv)
        applicable[v] = nxt

    milestones = [
        {
            'v': n['v'],
            'base': n['base'],
            'published_at': n['published_at'],
            'file_size': n['file_size'],
            'file_name': n['file_name'],
            'download_url': n['download_url'],
        }
        for n in nodes if n['kind'] == 'bundle'
    ]
    return {
        'series': series,
        'latest': latest,
        'latest_published_at': nodes[-1]['published_at'],
        'nodes': nodes,
        'milestones': milestones,
        'applicable': applicable,
    }


def plan_upgrade_route(start_version: str, packages_or_roadmap) -> list:
    """按当前版本规划到最新版本的最短升级顺序（返回节点列表）。

    输入可以是 packages 列表，也可以是 build_roadmap 的结果。无法匹配任何
    后续包时返回空列表；已是最新版本时也返回空列表。
    """
    if isinstance(packages_or_roadmap, dict):
        nodes = packages_or_roadmap.get('nodes') or []
        latest = packages_or_roadmap.get('latest') or ''
    else:
        nodes = [_roadmap_node(p) for p in (packages_or_roadmap or []) if (p.get('package_version') or '').strip()]
        nodes.sort(key=lambda n: version_key(n['v']))
        latest = nodes[-1]['v'] if nodes else ''
    start = (start_version or '').strip()
    if not start or not nodes or not latest:
        return []
    if version_key(start) >= version_key(latest):
        return []

    route = []
    cur = start
    used = {start}
    for _ in range(len(nodes) + 2):
        if cur == latest:
            break
        candidates = []
        for n in nodes:
            v = n['v']
            if v in used or version_key(v) <= version_key(cur):
                continue
            kind = n.get('kind') or 'other'
            if kind not in ('bundle', 'incremental', 'full'):
                continue
            base = n.get('base') or ''
            if kind == 'full' and not base:
                candidates.append(n)
            elif base_matches(base, cur):
                candidates.append(n)
        if not candidates:
            break
        nxt = max(candidates, key=lambda n: version_key(n['v']))
        route.append(nxt)
        used.add(nxt['v'])
        cur = nxt['v']
    return route if cur == latest else []


# RSAS 工具只处理系统插件包与 Web 插件包这两类路径
TARGET_PATH_LABELS = ('系统插件升级包', 'web插件升级包')


def is_target_path(chain) -> bool:
    """只放行系统插件升级包 / Web 插件升级包路径（叶子名称匹配，忽略大小写）。"""
    if not chain:
        return False
    leaf = str(list(chain)[-1] or '').strip().lower()
    return leaf in TARGET_PATH_LABELS
