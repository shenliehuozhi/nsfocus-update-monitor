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

# ── WVSS（WEB 应用漏洞扫描系统）解析规则 ─────────────────────────
# 页面表格只有名称 / 大小 / MD5 / 描述，没有版本列，版本需从描述「版本变更为 X」或文件名提取；
# 旧版 8 位版本号（06000132）按 06.00.01.32 归一化为 6.0.1.32，与新式 6.0.1.32 / V6.0R03F00.455
# 保持同一 version_key 可比。
_WVSS_LEGACY8_RE = re.compile(r'^(\d{2})(\d{2})(\d{2})(\d{2})$')
_WVSS_CHANGE_RE = re.compile(r'变更为\s*([A-Za-z0-9][A-Za-z0-9._-]*)')
_WVSS_FILE_RE = re.compile(r'wvss-(?:sys|plg|vulweb)-(V?[0-9A-Za-z._-]+?)(?:\.hha)?\.dat', re.I)
_WVSS_SYS_BASE_RE = re.compile(
    r'适用于系统版本\s*(?:在\s*)?([0-9A-Za-z._*-]+)(?:\s*到\s*([0-9A-Za-z._*-]+)\s*之间)?')
_WVSS_FROM_RE = re.compile(r'本包支持从\s*([0-9A-Za-z._*-]+)\s*向上升级')
_WVSS_DEP_PLUGIN_RE = re.compile(r'依赖\s*(?:插件升级包|插件包)?\s*wvss-plg-([0-9A-Za-z._-]+?)\.dat', re.I)
_WVSS_DEP_SYS_RE = re.compile(r'依赖\s*wvss-sys-([0-9A-Za-z._-]+?)\.dat', re.I)
_WVSS_RANGE_RE = re.compile(
    r'除包含\s*wvss-plg-([0-9A-Za-z._-]+?)\.dat(?:\s*至\s*wvss-plg-([0-9A-Za-z._-]+?)\.dat)?', re.I)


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


def is_wvss(product: str = '', path_type: str = '', url: str = '') -> bool:
    """判断是否为 WVSS 产品路径（用于切换版本/基线解析与累积升级语义）。"""
    blob = f'{product} {path_type} {url}'.lower()
    return 'wvss' in blob


def is_wvss_standard_plugin_path(path_type: str = '') -> bool:
    """WVSS 标准「WVSS V6.0插件升级包」：增量包/合集包为累积升级（依赖基线及以上均可升级）。"""
    return (path_type or '').strip().lower() == 'wvss v6.0插件升级包'


def _norm_wvss_version(value: str) -> str:
    """归一化 WVSS 版本：旧 8 位 06000132 → 6.0.1.32；其余保留原样（如 V6.0R03F00.455）。"""
    v = (value or '').strip().strip('。；;，,')
    m = _WVSS_LEGACY8_RE.match(v)
    if m:
        return '.'.join(str(int(x)) for x in m.groups())
    return v


def extract_wvss_version(description: str, file_name: str = '') -> str:
    """提取 WVSS 升级包版本：优先描述「版本变更为 X」，回退文件名/版本列。"""
    text = (description or '').replace('>', '')
    m = _WVSS_CHANGE_RE.search(text)
    if m:
        return _norm_wvss_version(m.group(1))
    m = _WVSS_FILE_RE.search(file_name or '')
    if m:
        return _norm_wvss_version(m.group(1))
    return ''


def extract_wvss_base(description: str, version: str = '', *, cumulative_plugin: bool = False) -> str:
    """提取 WVSS 升级包适用基线。

    支持：
    - 「支持的(web插件)版本为 X」（HHA 系列）→ 精确/通配基线
    - 「适用于系统版本 X」/「在 lo 到 hi 之间」→ 精确/通配/区间基线（lo~hi）
    - 「本包支持从 X 向上升级」→ 精确基线（HHA 系统升级包）
    - 「依赖插件升级包 wvss-plg-X.dat」/「除包含 wvss-plg-A.dat 至 B.dat」→
      标准插件升级包为累积升级，返回 `>=X`（当前版本不低于基线即可直接升级）
    - 「升级包依赖 wvss-sys-X.dat」→ 旧版系统升级包依赖的精确前置版本
    """
    text = (description or '').replace('>', '')
    base = extract_base_version(text)
    if base:
        return _norm_wvss_version(base)
    m = _WVSS_SYS_BASE_RE.search(text)
    if m:
        lo, hi = _norm_wvss_version(m.group(1)), _norm_wvss_version(m.group(2) or '')
        if hi and hi != lo:
            return f'{lo}~{hi}'
        return lo
    m = _WVSS_FROM_RE.search(text)
    if m:
        return _norm_wvss_version(m.group(1))
    m = _WVSS_DEP_PLUGIN_RE.search(text)
    if m:
        base = _norm_wvss_version(m.group(1))
        return ('>=' + base) if cumulative_plugin else base
    if cumulative_plugin:
        m = _WVSS_RANGE_RE.search(text)
        if m:
            return '>=' + _norm_wvss_version(m.group(1))
    m = _WVSS_DEP_SYS_RE.search(text)
    if m:
        return _norm_wvss_version(m.group(1))
    return ''


def infer_sequential_bases(packages: list) -> list:
    """WVSS 历史包未写明依赖时，按版本升序用前一版本补齐基线（精确前置版本）。

    仅用于补全缺失基线；已有基线（含 >= 累积基线、通配、区间）不会被覆盖。
    """
    ordered = sorted(
        packages or [],
        key=lambda p: (version_key(p.get('package_version')), p.get('published_at') or ''),
    )
    prev_v = ''
    for p in ordered:
        v = (p.get('package_version') or '').strip()
        if not v:
            continue
        if (not (p.get('base_version') or '').strip()
                and p.get('kind') in ('incremental', 'full', 'bundle') and prev_v):
            p['base_version'] = prev_v
            p['base_inferred'] = True
        prev_v = v
    return packages


# 上游页面偶发版本列笔误：如飞腾(arm64) 系统插件升级包路径中，某包版本列写
# 「6.0.16.6」而文件名是 rsas-vulsys-V6.0R02F01.1606.arm_64.dat。两个版本互不
# 包含时以文件名内嵌版本为准，避免污染版本排序与「最新版本」判定。
_FILE_VER_RE = re.compile(
    r'-(?P<ver>V\d[0-9A-Za-z.]*)'
    r'(?P<arch>[._-](?:arm|amd|x86|aarch)[._-]?64)?'
    r'\.dat$', re.I)


def _fix_version_from_file(version: str, file_name: str) -> str:
    """版本列与文件名内嵌版本互不包含（上游笔误）时，以文件名版本为准。"""
    if not (file_name or '').lower().endswith('.dat'):
        return version
    m = _FILE_VER_RE.search(file_name)
    if not m:
        return version
    fv = m.group('ver') + (m.group('arch') or '')
    if not version:
        return fv
    if version == fv or version in fv or fv in version:
        return version
    return fv


def normalize_package(raw: dict, page_url: str = '', path_type: str = '', product: str = '') -> dict:
    """把 parse_rule_packages_from_html 返回的单条数据补齐类型/基线/绝对链接/描述。

    path_type 为当前选择的产品路径叶子（如系统插件升级包 / WVSS V6.0插件升级包）；
    当历史包描述未写明「本升级包为XXX」时，用所选路径补全 package_type。
    WVSS 页面没有版本列且描述格式不同：版本从「版本变更为 X」/文件名提取，基线按
    系统升级包（精确/通配/区间）与插件升级包（>= 累积基线）分别解析；旧版未写明类型
    的升级包统一推断为增量包。
    """
    desc = raw.get('description_raw') or ''
    file_name = (raw.get('file_name') or '').strip()
    wvss = is_wvss(product, path_type, page_url or raw.get('page_url') or '')
    kind, kind_inferred = classify_kind_detail(desc)
    if wvss and kind == 'other':
        kind, kind_inferred = 'incremental', True
    dl = normalize_download_url(raw.get('download_url') or '', page_url or raw.get('page_url') or '')
    published = (raw.get('published_at') or '').strip()
    m = _PUBLISHED_RE.match(published)
    if m:
        published = f'{m.group(1)} {m.group(2)}'
    path_type = (path_type or '').strip()
    if wvss:
        version = (extract_wvss_version(desc, file_name)
                   or _norm_wvss_version((raw.get('package_version') or '').strip()))
        base = extract_wvss_base(desc, version,
                                 cumulative_plugin=is_wvss_standard_plugin_path(path_type))
        # 页面偶有自依赖笔误（依赖自己），视为未写明基线，交由顺序推断补齐
        if base in (version, '>=' + version):
            base = ''
    else:
        version = _fix_version_from_file((raw.get('package_version') or '').strip(), file_name)
        base = extract_base_version(desc)
    return {
        'package_version': version,
        'file_name': file_name,
        'md5_hash': (raw.get('md5_hash') or '').strip(),
        'file_size_raw': (raw.get('file_size_raw') or '').strip(),
        'published_at': published,
        'kind': kind,
        'kind_label': KIND_LABELS.get(kind, '未标注'),
        'kind_inferred': kind_inferred,
        'base_version': base,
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

# 飞腾(arm64) 等路径的升级包版本带架构后缀（V6.0R02F01.3609.arm_64），
# 而适用基线是不带后缀的精确版本（V6.0R02F01.3608）；比较/匹配前先归一。
_ARCH_SUFFIX_RE = re.compile(r'[._-](?:arm|amd|x86|aarch)[._-]?64$', re.I)


def strip_arch_suffix(version: str) -> str:
    """去掉版本号末尾的架构后缀（.arm_64 / _amd64 / .x86-64 等）。"""
    return _ARCH_SUFFIX_RE.sub('', (version or '').strip())


def version_key(version: str) -> tuple:
    """版本号自然排序键：V6.0R02F01.4718 → (6, 0, 2, 1, 4718)。"""
    return tuple(int(x) for x in re.findall(r'\d+', strip_arch_suffix(version)))


def base_matches(base: str, version: str) -> bool:
    """判断适用基线是否覆盖给定版本。

    - 普通值：精确匹配
    - `X*`：前缀通配（如 V6.0R02F00* 覆盖该系列任意旧版本）
    - `>=X`：WVSS 标准插件升级包的累积基线，当前版本不低于基线即可升级
    - `lo~hi`：版本区间（如 6.0.1.0~6.0.1.10）
    """
    base = (base or '').strip()
    version = (version or '').strip()
    if not base:
        return True
    if base.startswith('>='):
        return version_key(version) >= version_key(base[2:])
    if '~' in base:
        lo, hi = base.split('~', 1)
        k = version_key(version)
        return version_key(lo) <= k <= version_key(hi)
    if base.endswith('*'):
        return strip_arch_suffix(version).startswith(base[:-1])
    return strip_arch_suffix(base) == strip_arch_suffix(version)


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
    series = ''
    if '.' in latest:
        head, tail = latest.rsplit('.', 1)
        # 仅点分数字版本（如 V6.0R03F00.455）提取系列前缀；SP 版（V6.0R03F02SP16）无系列，展示完整版本号
        if tail.isdigit():
            series = head

    applicable = {}
    for v in versions:
        nxt = []
        best_min = ''
        for n in nodes:
            pv = n['v']
            if pv == v or n['kind'] not in ('bundle', 'incremental', 'full'):
                continue
            if version_key(pv) <= version_key(v):
                continue
            base = n['base']
            if (base or '').strip().startswith('>='):
                # 累积基线（WVSS 插件升级包）：只记录最高可达版本，避免 O(n²) 边导致响应膨胀
                if base_matches(base, v) and (not best_min or version_key(pv) > version_key(best_min)):
                    best_min = pv
                continue
            if n['kind'] == 'full' and not base:
                nxt.append(pv)
            elif base_matches(base, v):
                nxt.append(pv)
        if best_min:
            nxt.append(best_min)
            nxt.sort(key=version_key)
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


# 升级包下载工具支持的产品与路径叶子类型：
# - RSAS：系统插件升级包 / Web 插件升级包
# - WVSS：只处理插件升级包（WVSS V6.0插件升级包 / 海光 HHA 插件升级包V6）
#   （系统升级包、特殊升级包 / 定制包不展示不处理，与 RSAS 不处理系统升级包 /
#   补丁 / 规则包一致）
ALLOWED_PRODUCT_PATHS = {
    '远程安全评估系统(RSAS)': ('系统插件升级包', 'web插件升级包'),
    'WEB应用漏洞扫描系统(WVSS)': ('WVSS V6.0插件升级包', '插件升级包V6'),
}
# 兼容旧常量：RSAS 允许的路径类型
TARGET_PATH_LABELS = ALLOWED_PRODUCT_PATHS['远程安全评估系统(RSAS)']


def is_target_path(chain, product: str = '') -> bool:
    """只放行指定产品允许的升级包路径（叶子名称匹配，忽略大小写）。

    product 为空时按任一支持的产品判断（兼容旧调用）。
    """
    if not chain:
        return False
    leaf = str(list(chain)[-1] or '').strip().lower()
    if product:
        labels = ALLOWED_PRODUCT_PATHS.get(product, ())
        return leaf in tuple(str(x).lower() for x in labels)
    return any(leaf in tuple(str(x).lower() for x in labels)
               for labels in ALLOWED_PRODUCT_PATHS.values())
