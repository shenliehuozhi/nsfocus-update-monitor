"""RSAS 升级包下载指引导出：PDF / DOCX。

导出内容与前端「升级包下载指引」一致：升级路径（流程图）→ 下载与升级步骤 →
按升级顺序下载清单（明细表）→ 下载明细（清单表格 + 纯链接 + md5sum 校验文本）。
由前端把已生成的指引结构 POST 到 /api/tools/rsas/guide/export，后端只负责排版，
不重新请求升级站点、不写库。

- PDF：reportlab（生产已预装，Docker 通过 requirements.txt 安装 + 中文字体）
- DOCX：纯标准库 zipfile + OOXML，避免引入额外依赖
"""

import io
import os
import re
import zipfile
from xml.sax.saxutils import escape as _xml_escape

# 表格列（与 HTML/Markdown 指引的按序下载清单一致）
_HEADERS = ['序号', '类型', '升级包描述', '版本号', '适用版本', '发布时间', '大小', '文件名 / MD5', '下载路径']
_ROW_KEYS = ('no', 'kind', 'desc', 'version', 'base', 'date', 'size', '_file_md5', 'url')

# A4 横向可用宽度：DOCX twips / PDF pt
_DOCX_COL_WIDTHS = (480, 1450, 2800, 1750, 1750, 1100, 680, 2200, 3188)
_PDF_COL_WIDTHS = (25, 74, 143, 89, 89, 56, 35, 112, 163)
# 下载明细表格（序号 / 文件名 / MD5 / 下载路径）
_DETAIL_HEADERS = ['序号', '文件名', 'MD5', '下载路径']
_DETAIL_ROW_KEYS = ('no', 'file', 'md5', 'url')
_DETAIL_DOCX_WIDTHS = (600, 3400, 3200, 8198)
_DETAIL_PDF_WIDTHS = (30, 173, 163, 420)

# 流程图节点配色：填充 / 边框 / 主文字 / 次文字
_NODE_STYLE = {
    'start': ('#1E293B', '#1E293B', '#FFFFFF', '#CBD5E1'),
    'bundle': ('#4361EE', '#4361EE', '#FFFFFF', '#E0E7FF'),
    'full': ('#4361EE', '#4361EE', '#FFFFFF', '#E0E7FF'),
    'incremental': ('#F8FAFC', '#BFDBFE', '#1E293B', '#64748B'),
    'end': ('#16A34A', '#16A34A', '#FFFFFF', '#DCFCE7'),
}

# 字体必须同时覆盖 CJK 与 ASCII（DroidSansFallbackFull 缺 ASCII，仅作末尾兜底）
_FONT_CANDIDATES = (
    '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
    '/usr/share/fonts/truetype/unifont/unifont.ttf',
    '/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf',
)

_COMMON_STEPS = (
    '复制下方「下载明细」中的本路线下载清单（含文件名与 MD5，便于核对）或纯下载链接，粘贴到下载工具（如 IDM / 迅雷 / aria2）中批量下载，并按序号保存文件。',
    '下载完成后批量校验 MD5：将「MD5SUMS.txt」与升级包放在同一目录，Linux / macOS / Git Bash 执行 md5sum -c MD5SUMS.txt（Windows 可用 PowerShell 校验脚本），全部显示 OK 后再升级。',
)
_RSAS_TAIL_STEPS = (
    '按「序号」顺序依次安装升级包：先安装合集包，再按序安装其后的增量包，不要跳过中间增量包。',
    '若设备当前版本不在本页历史范围内，或无法找到连续升级路径，可直接下载最新版本合集包升级。',
)
# 兼容旧引用：RSAS 默认步骤
_STEPS = _COMMON_STEPS + _RSAS_TAIL_STEPS


def _guide_texts(g):
    """按产品（RSAS / WVSS）与路径类型生成指引标题、适用版本/类型说明、步骤与空路线提示。"""
    product = g.get('product') or 'RSAS'
    pt = g.get('pathType') or ''
    title = f'{product} 升级包下载与升级指引'
    plugin_path = pt == 'WVSS V6.0插件升级包'
    if product != 'WVSS':
        base_note = ('适用版本说明：合集包的适用版本为通配基线（如 V6.0R02F01.45*），可覆盖该系列下任意旧版本；'
                     '增量包的适用版本为精确前置版本，必须从上一步版本开始依次升级。')
        type_note = (f"类型说明：类型按当前产品路径「{pt or '所选路径'}」补全；"
                     '升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。')
        steps = _STEPS
        empty_note = '当前版本未匹配到连续升级路径，请在「升级路线图」中重新选择当前版本，或直接下载最新版本合集包升级。'
    elif plugin_path:
        base_note = ('适用版本说明：WVSS V6.0 插件升级包为累积升级，适用版本为依赖基线（>=X 表示当前插件版本不低于 X '
                     '即可直接升级到该包，该包已包含基线之后至当前版本的全部插件变动）；路线已按依赖基线取最短升级顺序，'
                     '无需逐个安装中间版本。')
        type_note = (f"类型说明：类型按当前产品路径「{pt or '所选路径'}」补全，历史未标注类型的升级包在 WVSS 下统一按增量包归类；"
                     '升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。')
        steps = _COMMON_STEPS + (
            '按「序号」顺序依次安装升级包；WVSS V6.0 插件升级包为累积升级，路线已取最短顺序，无需逐个安装中间版本。',
            '若设备当前版本低于最新升级包的最低依赖基线、无法找到连续升级路径，请先升级到满足基线的版本，或联系厂商获取完整升级包。',
        )
        empty_note = ('当前版本未匹配到连续升级路径（低于最新升级包的依赖基线或历史过渡包缺失），请在「升级路线图」中重新选择当前版本，'
                      '或查看升级包列表选择适用基线覆盖当前版本的升级包。')
    elif pt in ('WVSS V6.0系统升级包', '系统升级包V6'):
        base_note = ('适用版本说明：海光 HHA 系列系统升级包的适用版本为设备当前系统版本（如 V6.0R04F00），仅当设备当前版本匹配适用版本时才可安装。'
                     if pt == '系统升级包V6' else
                     '适用版本说明：WVSS V6.0 系统升级包的适用版本为精确前置版本、版本区间（如 6.0.1.0~6.0.1.10）或通配；'
                     '必须从匹配的适用版本开始按顺序依次安装。')
        type_note = (f"类型说明：类型按当前产品路径「{pt or '所选路径'}」补全，历史未标注类型的升级包在 WVSS 下统一按增量包归类；"
                     '升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。')
        steps = _COMMON_STEPS + (
            '按「序号」顺序依次安装升级包，不要跳过中间版本。',
            '若设备当前版本不在本页适用范围内，或无法找到连续升级路径，请确认设备当前版本后重新选择。',
        )
        empty_note = '当前版本未匹配到连续升级路径，请在「升级路线图」中重新选择当前版本。'
    else:
        base_note = ('适用版本说明：海光 HHA 系列插件升级包中，合集包的适用版本为通配基线（如 V6.0R04F00.38*），'
                     '可覆盖该系列下任意旧版本；增量包的适用版本为精确前置版本，必须从上一步版本开始依次升级。')
        type_note = (f"类型说明：类型按当前产品路径「{pt or '所选路径'}」补全，历史未标注类型的升级包在 WVSS 下统一按增量包归类；"
                     '升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。')
        steps = _COMMON_STEPS + (
            '按「序号」顺序依次安装升级包：先安装合集包，再按序安装其后的增量包，不要跳过中间增量包。',
            '若设备当前版本不在本页适用范围内，或无法找到连续升级路径，请确认设备当前版本后重新选择。',
        )
        empty_note = '当前版本未匹配到连续升级路径，请在「升级路线图」中重新选择当前版本。'
    return {'title': title, 'base_note': base_note, 'type_note': type_note,
            'steps': steps, 'empty_note': empty_note}


def _clean(value, limit=400):
    """去掉控制字符并限长，防止恶意/异常数据破坏文档。"""
    text = '' if value is None else str(value)
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', text)
    return text.strip()[:limit]


def _flow_nodes(guide):
    """提取流程图节点：优先用前端 flowNodes，缺省时从 chain 文本解析。"""
    raw = guide.get('flowNodes')
    if isinstance(raw, list) and raw:
        nodes = []
        for x in raw[:80]:
            if not isinstance(x, dict):
                continue
            kind = _clean(x.get('kind'), 20) or 'incremental'
            if kind not in _NODE_STYLE:
                kind = 'bundle' if x.get('bundle') else 'incremental'
            nodes.append({
                'label': _clean(x.get('label'), 40),
                'version': _clean(x.get('version'), 80),
                'base': _clean(x.get('base'), 80),
                'kind': kind,
            })
        if nodes:
            return nodes
    nodes = []
    chain = guide.get('chain') or []
    for i, item in enumerate(chain):
        text = _clean(item, 300)
        if not text:
            continue
        if i == 0:
            nodes.append({'label': '当前版本', 'version': text, 'base': '', 'kind': 'start'})
        elif i == len(chain) - 1:
            nodes.append({'label': '目标版本', 'version': text.replace('目标 ', '', 1), 'base': '', 'kind': 'end'})
        else:
            m = re.match(r'第\s*(\d+)\s*步\s*(\S+)（(.+?)）', text)
            if m:
                meta = m.group(3)
                bundle = '合集包' in meta or '全量包' in meta
                mb = re.search(r'适用版本\s+(\S+)', meta)
                nodes.append({
                    'label': f'第 {m.group(1)} 步',
                    'version': m.group(2),
                    'base': mb.group(1) if mb else '',
                    'kind': 'bundle' if bundle else 'incremental',
                })
    return nodes


def _normalize_guide(guide):
    """把前端传来的指引结构规范化为排版用的纯文本字典。"""
    guide = guide if isinstance(guide, dict) else {}
    summary = guide.get('summary') if isinstance(guide.get('summary'), dict) else {}
    rows = []
    for idx, raw in enumerate((guide.get('routeRows') or [])[:500]):
        if not isinstance(raw, dict):
            continue
        r = {k: _clean(raw.get(k), 1200 if k in ('url', 'desc') else 300) for k in
             ('no', 'kind', 'desc', 'version', 'base', 'date', 'size', 'file', 'md5', 'url')}
        r['no'] = str(r['no'] or idx + 1)
        r['_file_md5'] = f"{r['file'] or '—'}\nMD5: {r['md5'] or '—'}"
        rows.append(r)
    chain = [_clean(x, 300) for x in (guide.get('chain') or [])[:600] if x]
    product = _clean(guide.get('product'), 20).upper()
    if product not in ('RSAS', 'WVSS'):
        blob = f"{guide.get('product') or ''} {guide.get('url') or ''} {guide.get('pathLabel') or ''} {guide.get('pathType') or ''}".lower()
        product = 'WVSS' if 'wvss' in blob else 'RSAS'
    return {
        'product': product,
        'pathLabel': _clean(guide.get('pathLabel'), 400),
        'pathType': _clean(guide.get('pathType'), 120),
        'url': _clean(guide.get('url'), 500),
        'start': _clean(guide.get('start'), 120),
        'latest': _clean(guide.get('latest'), 120),
        'fetchedAt': _clean(guide.get('fetchedAt'), 120),
        'summary': {k: summary.get(k, 0) for k in ('total', 'bundle', 'incremental')},
        'chain': chain,
        'flowNodes': _flow_nodes(guide),
        'rows': rows,
    }


def _md5sum_lines(rows):
    """标准 md5sum 格式：<md5>  <文件名>（两个空格），可直接 md5sum -c 批量校验。"""
    return [f"{r['md5'].lower()}  {r['file']}" for r in rows
            if r['url'] and r['md5'] and r['file']]


def _plain_lines(rows):
    return [r['url'] for r in rows if r['url']]


_MD5_TIP = ('将 MD5SUMS.txt 与升级包放在同一目录：Linux / macOS / Git Bash 执行 md5sum -c MD5SUMS.txt；'
            'Windows 可执行 PowerShell 校验脚本，全部显示 OK 即校验通过（下载文件不要重命名）。')
_PS_TIP = ('Get-Content .\\MD5SUMS.txt | ForEach-Object { $m,$f = $_ -split "  ",2; '
           'if ((Get-FileHash $f -Algorithm MD5).Hash.ToLower() -eq $m) {"OK  $f"} else {"FAIL  $f"} }')


# ── DOCX（纯标准库 OOXML，A4 横向） ──────────────────────────────────────────

def _docx_run(text, size=18, bold=False, mono=False, color=None):
    font = 'Consolas' if mono else 'Microsoft YaHei'
    rpr = [f'<w:rFonts w:ascii="{font}" w:hAnsi="{font}" w:eastAsia="{font}" w:cs="{font}"/>',
           f'<w:sz w:val="{size}"/>', f'<w:szCs w:val="{size}"/>']
    if bold:
        rpr.append('<w:b/>')
    if color:
        rpr.append(f'<w:color w:val="{color}"/>')
    parts = str(text).split('\n')
    body = '<w:br/>'.join(f'<w:t xml:space="preserve">{_xml_escape(p)}</w:t>' for p in parts)
    return f'<w:r><w:rPr>{"".join(rpr)}</w:rPr>{body}</w:r>'


def _docx_p(text, size=18, bold=False, color=None, space_after=80, mono=False,
            keep_next=False, align=None):
    ppr = [f'<w:spacing w:after="{space_after}" w:line="260" w:lineRule="auto"/>']
    if keep_next:
        ppr.append('<w:keepNext/>')
    if align:
        ppr.append(f'<w:jc w:val="{align}"/>')
    return f'<w:p><w:pPr>{"".join(ppr)}</w:pPr>{_docx_run(text, size, bold, mono, color)}</w:p>'


def _docx_cell(content, width, fill='', borders=True, mar=None):
    shd = f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/>' if fill else ''
    if borders:
        b = ''.join(f'<w:{s} w:val="single" w:sz="6" w:space="0" w:color="CBD5E1"/>'
                    for s in ('top', 'left', 'bottom', 'right'))
    else:
        b = ''.join(f'<w:{s} w:val="nil"/>' for s in ('top', 'left', 'bottom', 'right'))
    mar = mar or ('<w:tcMar><w:top w:w="60" w:type="dxa"/><w:left w:w="70" w:type="dxa"/>'
                  '<w:bottom w:w="60" w:type="dxa"/><w:right w:w="70" w:type="dxa"/></w:tcMar>')
    return f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shd}{b}{mar}</w:tcPr>{content}</w:tc>'


def _docx_flow(nodes):
    """用带底纹的节点卡片 + 箭头单元格模拟升级路线流程图。"""
    if not nodes:
        return ''
    node_w, arrow_w = 2759, 400
    max_per_row = 5
    total_w = node_w * max_per_row + arrow_w * (max_per_row - 1)
    rows = []
    for i in range(0, len(nodes), max_per_row):
        chunk = nodes[i:i + max_per_row]
        cells = []
        for j, node in enumerate(chunk):
            fill, _, fg, sub = _NODE_STYLE.get(node['kind'], _NODE_STYLE['incremental'])
            inner = [
                _docx_p(node['label'] or '—', size=13, color=sub.lstrip('#'), space_after=10, align='center'),
                _docx_p(node['version'] or '—', size=15, bold=True, color=fg.lstrip('#'),
                        space_after=10, mono=True, align='center'),
            ]
            if node['base']:
                inner.append(_docx_p('适用 ' + node['base'], size=11, color=sub.lstrip('#'),
                                     space_after=0, align='center'))
            cells.append(_docx_cell(''.join(inner), node_w, fill=fill.lstrip('#'),
                                    mar='<w:tcMar><w:top w:w="70" w:type="dxa"/><w:bottom w:w="70" w:type="dxa"/></w:tcMar>'))
            if j < len(chunk) - 1:
                arrow = _docx_p('→', size=18, color='94A3B8', space_after=0, align='center')
                cells.append(_docx_cell(arrow, arrow_w, borders=False))
        # 补齐空列，保持每行节点宽度对齐
        while len(chunk) < max_per_row:
            if len(cells) > 0 and (len(cells) % 2 == 1):
                cells.append(_docx_cell('', arrow_w, borders=False))
            cells.append(_docx_cell('', node_w, borders=False))
            chunk = chunk + [None]
        rows.append(f'<w:tr>{"".join(cells[:max_per_row * 2 - 1])}</w:tr>')
    # 补齐逻辑：每行始终为 5 节点 + 4 箭头 = 9 个单元格
    grid = ''.join(f'<w:gridCol w:w="{node_w if i % 2 == 0 else arrow_w}"/>' for i in range(9))
    flow = (f'<w:tbl><w:tblPr><w:tblW w:w="{total_w}" w:type="dxa"/>'
            '<w:tblLayout w:type="fixed"/><w:tblBorders>'
            '<w:top w:val="nil"/><w:left w:val="nil"/><w:bottom w:val="nil"/>'
            '<w:right w:val="nil"/><w:insideH w:val="nil"/><w:insideV w:val="nil"/>'
            '</w:tblBorders></w:tblPr><w:tblGrid>' + grid + '</w:tblGrid>' + ''.join(rows) + '</w:tbl>')
    legend_items = [('■', '1E293B', ' 当前版本  '), ('■', '4361EE', ' 合集包  '),
                    ('■', 'BFDBFE', ' 增量包  '), ('■', '16A34A', ' 目标版本  '),
                    ('（按行从左到右、从上到下依次升级）', '64748B', '')]
    legend = '<w:p><w:pPr><w:spacing w:before="60" w:after="100"/></w:pPr>' + ''.join(
        _docx_run(sq, size=15, color=c) + _docx_run(label, size=15, color='64748B')
        for sq, c, label in legend_items) + '</w:p>'
    return flow + legend


def _docx_table(rows, headers=_HEADERS, keys=_ROW_KEYS, widths=_DOCX_COL_WIDTHS,
                mono_cols=(3, 4, 7, 8), small_cols=(8,)):
    if not rows:
        return ''
    borders = ''.join(
        f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'))
    grid = ''.join(f'<w:gridCol w:w="{w}"/>' for w in widths)
    cell_mar = ('<w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="70" w:type="dxa"/>'
                '<w:bottom w:w="60" w:type="dxa"/><w:right w:w="70" w:type="dxa"/></w:tblCellMar>')

    def tr(values, header=False):
        cells = []
        for i, (val, width) in enumerate(zip(values, widths)):
            shd = '<w:shd w:val="clear" w:color="auto" w:fill="EEF2FF"/>' if header else ''
            mono = i in mono_cols
            size = 13 if i in small_cols else 15
            p = _docx_p(val, size=size, bold=header, mono=mono, space_after=0)
            cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shd}</w:tcPr>{p}</w:tc>')
        trpr = '<w:trPr><w:tblHeader/></w:trPr>' if header else ''
        return f'<w:tr>{trpr}{"".join(cells)}</w:tr>'

    body = tr(headers, header=True) + ''.join(tr([r.get(k, '') or '—' for k in keys]) for r in rows)
    return (f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/>'
            f'<w:tblLayout w:type="fixed"/><w:tblBorders>{borders}</w:tblBorders>{cell_mar}</w:tblPr>'
            f'<w:tblGrid>{grid}</w:tblGrid>{body}</w:tbl>'
            f'<w:p><w:pPr><w:spacing w:after="80"/></w:pPr></w:p>')


def build_docx(guide):
    """生成标准 .docx 字节流（A4 横向，流程图 + 步骤 + 按序清单 + 下载明细）。"""
    g = _normalize_guide(guide)
    s = g['summary']
    tx = _guide_texts(g)
    parts = [
        _docx_p(tx['title'], size=32, bold=True, color='1E293B', space_after=140, keep_next=True),
        _docx_p(f"产品路径：{g['pathLabel']}", size=18),
        _docx_p(f"路径地址：{g['url']}", size=16, mono=True),
        _docx_p(f"当前版本：{g['start'] or '未选择'}  ·  目标版本：{g['latest'] or '—'}", size=18),
        _docx_p(f"路径升级包总数：{s['total']}（合集包 {s['bundle']} · 增量包 {s['incremental']}）  ·  "
                f"本路线需下载：{len(g['rows'])} 个  ·  拉取时间：{g['fetchedAt']}",
                size=18, space_after=160),
        _docx_p('一、升级路径', size=24, bold=True, color='1E3A8A', space_after=80, keep_next=True),
        _docx_flow(g['flowNodes']),
        _docx_p(tx['base_note'], size=16, color='64748B', space_after=60),
        _docx_p(tx['type_note'], size=16, color='64748B', space_after=160),
        _docx_p('二、下载与升级步骤', size=24, bold=True, color='1E3A8A', space_after=80, keep_next=True),
    ]
    for i, step in enumerate(tx['steps'], 1):
        parts.append(_docx_p(f'{i}. {step}', size=17, space_after=70))
    parts.append(_docx_p('', size=12, space_after=60))
    if g['rows']:
        parts += [
            _docx_p(f"三、按升级顺序下载清单（共 {len(g['rows'])} 步）", size=24, bold=True,
                    color='1E3A8A', space_after=80, keep_next=True),
            _docx_table(g['rows']),
            _docx_p('四、下载明细', size=24, bold=True, color='1E3A8A', space_after=80, keep_next=True),
            _docx_p('本路线下载清单（序号 / 文件名 / MD5 / 下载路径，按升级顺序）', size=18, bold=True,
                    color='1E3A8A', space_after=60, keep_next=True),
            _docx_table(g['rows'], headers=_DETAIL_HEADERS, keys=_DETAIL_ROW_KEYS,
                        widths=_DETAIL_DOCX_WIDTHS, mono_cols=(1, 2), small_cols=(3,)),
            _docx_p('纯下载链接（每行一个，可粘贴到下载工具批量下载）', size=18, bold=True,
                    color='1E3A8A', space_after=60, keep_next=True),
            _docx_p('\n'.join(_plain_lines(g['rows'])), size=14, mono=True, space_after=100),
            _docx_p('MD5 批量校验（md5sum 格式）', size=18, bold=True,
                    color='1E3A8A', space_after=60, keep_next=True),
            _docx_p('将以下内容保存为 MD5SUMS.txt，与下载好的升级包放在同一目录：',
                    size=15, color='64748B', space_after=60),
            _docx_p('\n'.join(_md5sum_lines(g['rows'])), size=14, mono=True, space_after=80),
            _docx_p(_MD5_TIP, size=14, color='64748B', space_after=50),
            _docx_p('Windows PowerShell 一键校验：' + _PS_TIP, size=13, mono=True, color='64748B', space_after=100),
        ]
    else:
        parts += [
            _docx_p('三、升级路径不可用', size=24, bold=True, color='1E3A8A', space_after=80, keep_next=True),
            _docx_p(tx['empty_note'], size=17, color='64748B', space_after=100),
        ]

    sect = ('<w:sectPr><w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/>'
            '<w:pgMar w:top="720" w:right="720" w:bottom="720" w:left="720" '
            'w:header="400" w:footer="400" w:gutter="0"/></w:sectPr>')
    document = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                f'<w:body>{"".join(parts)}{sect}</w:body></w:document>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
              '<w:docDefaults><w:rPrDefault><w:rPr>'
              '<w:rFonts w:ascii="Microsoft YaHei" w:hAnsi="Microsoft YaHei" '
              'w:eastAsia="Microsoft YaHei" w:cs="Microsoft YaHei"/>'
              '<w:sz w:val="18"/><w:szCs w:val="18"/></w:rPr></w:rPrDefault></w:docDefaults>'
              '</w:styles>')
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/word/document.xml" '
                     'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                     '<Override PartName="/word/styles.xml" '
                     'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
                     '</Types>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" '
                 'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                 'Target="word/document.xml"/></Relationships>')
    doc_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
                'Target="styles.xml"/></Relationships>')

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('[Content_Types].xml', content_types)
        zf.writestr('_rels/.rels', root_rels)
        zf.writestr('word/document.xml', document)
        zf.writestr('word/styles.xml', styles)
        zf.writestr('word/_rels/document.xml.rels', doc_rels)
    return buf.getvalue()


# ── PDF（reportlab，A4 横向） ────────────────────────────────────────────────

def _pdf_font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont
    if 'RsasGuideCJK' in pdfmetrics.getRegisteredFontNames():
        return 'RsasGuideCJK'
    for path in _FONT_CANDIDATES:
        if os.path.isfile(path):
            try:
                pdfmetrics.registerFont(TTFont('RsasGuideCJK', path))
                return 'RsasGuideCJK'
            except Exception:
                continue
    pdfmetrics.registerFont(UnicodeCIDFont('STSong-Light'))
    return 'STSong-Light'


def _ptext(text):
    return _xml_escape('' if text is None else str(text)).replace('\r\n', '\n').replace('\n', '<br/>')


class _GuideFlow:
    """reportlab Flowable：绘制轨道式节点卡片流程图（含箭头与图例）。"""

    def __init__(self, nodes, width, font):
        from reportlab.lib import colors
        from reportlab.platypus import Flowable

        class _Flow(Flowable):
            def wrap(self, availWidth, availHeight):
                return (width, self.total_h)

            def draw(self):
                c = self.canv
                c.saveState()
                for ri, row in enumerate(self.rows):
                    y = 20 + (len(self.rows) - 1 - ri) * (self.row_h + self.row_gap)
                    x = 0
                    for ni, node in enumerate(row):
                        fill, stroke, fg, sub = _NODE_STYLE.get(node['kind'], _NODE_STYLE['incremental'])
                        c.setFillColor(colors.HexColor(fill))
                        c.setStrokeColor(colors.HexColor(stroke))
                        c.setLineWidth(0.8)
                        c.roundRect(x, y, self.node_w, self.row_h, 5, stroke=1, fill=1)
                        c.setFont(font, 6.8)
                        c.setFillColor(colors.HexColor(sub))
                        c.drawCentredString(x + self.node_w / 2, y + self.row_h - 11, node['label'] or '—')
                        c.setFont(font, 7.6)
                        c.setFillColor(colors.HexColor(fg))
                        c.drawCentredString(x + self.node_w / 2, y + self.row_h - 23, node['version'] or '—')
                        if node['base']:
                            c.setFont(font, 5.8)
                            c.setFillColor(colors.HexColor(sub))
                            c.drawCentredString(x + self.node_w / 2, y + 5, '适用 ' + node['base'])
                        x += self.node_w
                        if ni < len(row) - 1:
                            ax, ay = x + 2, y + self.row_h / 2
                            c.setStrokeColor(colors.HexColor('#94A3B8'))
                            c.setFillColor(colors.HexColor('#94A3B8'))
                            c.setLineWidth(0.9)
                            c.line(ax, ay, ax + self.arrow_w - 6, ay)
                            p = c.beginPath()
                            p.moveTo(ax + self.arrow_w - 6, ay + 3)
                            p.lineTo(ax + self.arrow_w - 1, ay)
                            p.lineTo(ax + self.arrow_w - 6, ay - 3)
                            p.close()
                            c.drawPath(p, stroke=0, fill=1)
                            x += self.arrow_w + 6
                # 图例
                lx, ly = 2, 4
                c.setFont(font, 6.8)
                for label, key in ((' 当前版本', 'start'), (' 合集包', 'bundle'),
                                   (' 增量包', 'incremental'), (' 目标版本', 'end')):
                    fill = _NODE_STYLE[key][0]
                    c.setFillColor(colors.HexColor(fill))
                    c.setStrokeColor(colors.HexColor(_NODE_STYLE[key][1]))
                    c.roundRect(lx, ly, 8, 8, 2, stroke=1, fill=1)
                    lx += 10
                    c.setFillColor(colors.HexColor('#64748B'))
                    c.drawString(lx, ly + 1, label)
                    lx += c.stringWidth(label, font, 6.8) + 10
                c.setFillColor(colors.HexColor('#94A3B8'))
                c.drawRightString(width, ly + 1, '按行从左到右、从上到下依次升级')
                c.restoreState()

        self._f = _Flow()
        self._f.node_w = min(138, (width - 4 * 20) / 5)
        self._f.arrow_w = 20
        self._f.row_h = 42
        self._f.row_gap = 8
        per_row = max(1, int((width + 6) // (self._f.node_w + self._f.arrow_w + 6)))
        self._f.rows = [nodes[i:i + per_row] for i in range(0, len(nodes), per_row)] or [[]]
        self._f.total_h = len(self._f.rows) * (self._f.row_h + self._f.row_gap) + 20

    def flowable(self):
        return self._f


def build_pdf(guide):
    """生成中文 PDF 字节流（A4 横向，含流程图、步骤、按序清单与下载明细）。"""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    g = _normalize_guide(guide)
    s = g['summary']
    tx = _guide_texts(g)
    font = _pdf_font()
    page_w, page_h = landscape(A4)

    def st(name, size, leading=None, bold=False, color='#1F2937', space_after=4, keep_next=False):
        return ParagraphStyle(name, fontName=font, fontSize=size,
                              leading=leading or size * 1.4, textColor=colors.HexColor(color),
                              alignment=TA_LEFT, spaceAfter=space_after, splitLongWords=1,
                              keepWithNext=keep_next)

    st_title = st('g_title', 15, 20, color='#1E293B', space_after=8)
    st_h2 = st('g_h2', 11, 15, color='#1E3A8A', space_after=5, keep_next=True)
    st_h3 = st('g_h3', 9.5, 13, color='#1E3A8A', space_after=4, keep_next=True)
    st_body = st('g_body', 8.5, 12, space_after=3)
    st_meta = st('g_meta', 7.8, 11, color='#475569', space_after=2)
    st_note = st('g_note', 7.5, 10.5, color='#64748B', space_after=3)
    st_th = st('g_th', 7.2, 9.5, color='#1E293B', space_after=0)
    st_td = st('g_td', 6.8, 9, space_after=0)
    st_td_url = st('g_td_url', 6, 8, color='#1D4ED8', space_after=0)
    st_mono = st('g_mono', 6.5, 9, color='#334155', space_after=2)
    st_step = st('g_step', 8, 11.5, space_after=3)

    story = [
        Paragraph(_ptext(tx['title']), st_title),
        Paragraph(_ptext(f"产品路径：{g['pathLabel']}"), st_meta),
        Paragraph(_ptext(f"路径地址：{g['url']}"), st_meta),
        Paragraph(_ptext(f"当前版本：{g['start'] or '未选择'}  ·  目标版本：{g['latest'] or '—'}"), st_meta),
        Paragraph(_ptext(f"路径升级包总数：{s['total']}（合集包 {s['bundle']} · 增量包 {s['incremental']}）  ·  "
                         f"本路线需下载：{len(g['rows'])} 个  ·  拉取时间：{g['fetchedAt']}"), st_meta),
        Spacer(1, 5),
        Paragraph(_ptext('一、升级路径'), st_h2),
    ]
    if g['flowNodes']:
        story.append(_GuideFlow(g['flowNodes'], page_w - 56, font).flowable())
    else:
        story.append(Paragraph(_ptext(' → '.join(g['chain']) if g['chain'] else '—'), st_body))
    story += [
        Paragraph(_ptext(tx['base_note']), st_note),
        Paragraph(_ptext(tx['type_note']), st_note),
        Spacer(1, 5),
        Paragraph(_ptext('二、下载与升级步骤'), st_h2),
    ]
    story += [Paragraph(_ptext(f'{i}. {step}'), st_step) for i, step in enumerate(tx['steps'], 1)]
    story.append(Spacer(1, 7))

    def _grid_table(data_rows, widths):
        t = Table(data_rows, colWidths=widths, repeatRows=1, hAlign='LEFT')
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#EEF2FF')),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ]))
        return t

    if g['rows']:
        story.append(Paragraph(_ptext(f"三、按升级顺序下载清单（共 {len(g['rows'])} 步）"), st_h2))
        data = [[Paragraph(_ptext(h), st_th) for h in _HEADERS]]
        for r in g['rows']:
            cells = [r.get(k, '') or '—' for k in _ROW_KEYS]
            data.append([Paragraph(_ptext(c), st_td_url if i == 8 else st_td)
                         for i, c in enumerate(cells)])
        story += [_grid_table(data, _PDF_COL_WIDTHS), Spacer(1, 7),
                  Paragraph(_ptext('四、下载明细'), st_h2),
                  Paragraph(_ptext('本路线下载清单（序号 / 文件名 / MD5 / 下载路径，按升级顺序）'), st_h3)]
        detail = [[Paragraph(_ptext(h), st_th) for h in _DETAIL_HEADERS]]
        for r in g['rows']:
            cells = [r.get(k, '') or '—' for k in _DETAIL_ROW_KEYS]
            detail.append([Paragraph(_ptext(c), st_td_url if i == 3 else st_td)
                           for i, c in enumerate(cells)])
        story += [_grid_table(detail, _DETAIL_PDF_WIDTHS), Spacer(1, 5),
                  Paragraph(_ptext('纯下载链接（每行一个，可粘贴到下载工具批量下载）'), st_h3)]
        story += [Paragraph(_ptext(line), st_mono) for line in _plain_lines(g['rows'])]
        story += [Spacer(1, 5),
                  Paragraph(_ptext('MD5 批量校验（md5sum 格式）'), st_h3),
                  Paragraph(_ptext('将以下内容保存为 MD5SUMS.txt，与下载好的升级包放在同一目录：'), st_note)]
        story += [Paragraph(_ptext(line), st_mono) for line in _md5sum_lines(g['rows'])]
        story += [Spacer(1, 3),
                  Paragraph(_ptext(_MD5_TIP), st_note),
                  Paragraph(_ptext('Windows PowerShell 一键校验：' + _PS_TIP), st_note)]
    else:
        story += [Paragraph(_ptext('三、升级路径不可用'), st_h2),
                  Paragraph(_ptext(tx['empty_note']), st_note)]

    buf = io.BytesIO()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 7.5)
        canvas.setFillColor(colors.HexColor('#94A3B8'))
        canvas.drawString(28, 15, tx['title'])
        canvas.drawRightString(page_w - 28, 15, f'第 {doc.page} 页')
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=28, rightMargin=28,
                            topMargin=28, bottomMargin=30, title=tx['title'],
                            author='绿盟升级监控平台')
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
