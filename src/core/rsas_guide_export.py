"""RSAS 升级包下载指引导出：PDF / DOCX。

导出内容与前端「升级包下载指引」一致（升级路径 + 按升级顺序下载清单 +
下载与升级步骤），由前端把已生成的指引结构 POST 到 /api/tools/rsas/guide/export，
后端只负责排版，不重新请求升级站点、不写库。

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

# 字体必须同时覆盖 CJK 与 ASCII（DroidSansFallbackFull 缺 ASCII，仅作末尾兜底）
_FONT_CANDIDATES = (
    '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
    '/usr/share/fonts/truetype/unifont/unifont.ttf',
    '/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf',
)

_STEPS = (
    '复制上方「本路线下载清单」（含文件名与 MD5，便于核对）或「纯下载链接」，粘贴到下载工具（如 IDM / 迅雷 / aria2）中批量下载，并按序号保存文件。',
    '下载完成后核对 MD5 与文件大小，确认文件完整。',
    '按「序号」顺序依次安装升级包：先安装合集包，再按序安装其后的增量包，不要跳过中间增量包。',
    '若设备当前版本不在本页历史范围内，或无法找到连续升级路径，可直接下载最新版本合集包升级。',
)


def _clean(value, limit=400):
    """去掉控制字符并限长，防止恶意/异常数据破坏文档。"""
    text = '' if value is None else str(value)
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', ' ', text)
    return text.strip()[:limit]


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
    return {
        'pathLabel': _clean(guide.get('pathLabel'), 400),
        'pathType': _clean(guide.get('pathType'), 120),
        'url': _clean(guide.get('url'), 500),
        'start': _clean(guide.get('start'), 120),
        'latest': _clean(guide.get('latest'), 120),
        'fetchedAt': _clean(guide.get('fetchedAt'), 120),
        'summary': {k: summary.get(k, 0) for k in ('total', 'bundle', 'incremental')},
        'chain': chain,
        'rows': rows,
    }


def _annotated_lines(rows):
    return [f"{r['no']}. {r['file'] or '—'} | MD5: {r['md5'] or '—'} | {r['url']}"
            for r in rows if r['url']]


def _plain_lines(rows):
    return [r['url'] for r in rows if r['url']]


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


def _docx_p(text, size=18, bold=False, color=None, space_after=80, mono=False, keep_next=False):
    ppr = [f'<w:spacing w:after="{space_after}" w:line="260" w:lineRule="auto"/>']
    if keep_next:
        ppr.append('<w:keepNext/>')
    return f'<w:p><w:pPr>{"".join(ppr)}</w:pPr>{_docx_run(text, size, bold, mono, color)}</w:p>'


def _docx_table(rows):
    if not rows:
        return ''
    borders = ''.join(
        f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'))
    grid = ''.join(f'<w:gridCol w:w="{w}"/>' for w in _DOCX_COL_WIDTHS)
    cell_mar = ('<w:tblCellMar><w:top w:w="60" w:type="dxa"/><w:left w:w="70" w:type="dxa"/>'
                '<w:bottom w:w="60" w:type="dxa"/><w:right w:w="70" w:type="dxa"/></w:tblCellMar>')

    def tr(values, header=False):
        cells = []
        for i, (val, width) in enumerate(zip(values, _DOCX_COL_WIDTHS)):
            shd = '<w:shd w:val="clear" w:color="auto" w:fill="EEF2FF"/>' if header else ''
            mono = i in (3, 4, 7, 8)
            size = 13 if i == 8 else 15
            p = _docx_p(val, size=size, bold=header, mono=mono, space_after=0)
            cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shd}</w:tcPr>{p}</w:tc>')
        trpr = '<w:trPr><w:tblHeader/></w:trPr>' if header else ''
        return f'<w:tr>{trpr}{"".join(cells)}</w:tr>'

    body = tr(_HEADERS, header=True) + ''.join(tr([r.get(k, '') for k in _ROW_KEYS]) for r in rows)
    return (f'<w:tbl><w:tblPr><w:tblW w:w="{sum(_DOCX_COL_WIDTHS)}" w:type="dxa"/>'
            f'<w:tblLayout w:type="fixed"/><w:tblBorders>{borders}</w:tblBorders>{cell_mar}</w:tblPr>'
            f'<w:tblGrid>{grid}</w:tblGrid>{body}</w:tbl>'
            f'<w:p><w:pPr><w:spacing w:after="80"/></w:pPr></w:p>')


def build_docx(guide):
    """生成标准 .docx 字节流（A4 横向，含升级路径、按序下载清单与纯链接）。"""
    g = _normalize_guide(guide)
    s = g['summary']
    parts = [
        _docx_p('RSAS 升级包下载与升级指引', size=32, bold=True, color='1E293B', space_after=140, keep_next=True),
        _docx_p(f"产品路径：{g['pathLabel']}", size=18),
        _docx_p(f"路径地址：{g['url']}", size=16, mono=True),
        _docx_p(f"当前版本：{g['start'] or '未选择'}  ·  目标版本：{g['latest'] or '—'}", size=18),
        _docx_p(f"路径升级包总数：{s['total']}（合集包 {s['bundle']} · 增量包 {s['incremental']}）  ·  "
                f"本路线需下载：{len(g['rows'])} 个  ·  拉取时间：{g['fetchedAt']}",
                size=18, space_after=160),
    ]
    parts += [
        _docx_p('一、升级路径', size=24, bold=True, color='1E3A8A', space_after=80, keep_next=True),
        _docx_p(' → '.join(g['chain']) if g['chain'] else '—', size=17, space_after=100),
        _docx_p('适用版本说明：合集包的适用版本为通配基线（如 V6.0R02F01.45*），可覆盖该系列下任意旧版本；增量包的适用版本为精确前置版本，必须从上一步版本开始依次升级。',
                size=16, color='64748B', space_after=60),
        _docx_p(f"类型说明：按当前产品路径「{g['pathType'] or '所选路径'}」补全包类型；升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。",
                size=16, color='64748B', space_after=160),
    ]
    if g['rows']:
        parts += [
            _docx_p(f"二、按升级顺序下载清单（共 {len(g['rows'])} 步）", size=24, bold=True,
                    color='1E3A8A', space_after=80, keep_next=True),
            _docx_table(g['rows']),
            _docx_p('本路线下载清单（序号 / 文件名 / MD5 / 下载路径，按升级顺序）', size=18, bold=True,
                    color='1E3A8A', space_after=60, keep_next=True),
            _docx_p('\n'.join(_annotated_lines(g['rows'])), size=14, mono=True, space_after=140),
            _docx_p('纯下载链接（每行一个，可粘贴到下载工具批量下载）', size=18, bold=True,
                    color='1E3A8A', space_after=60, keep_next=True),
            _docx_p('\n'.join(_plain_lines(g['rows'])), size=14, mono=True, space_after=160),
        ]
    else:
        parts += [
            _docx_p('二、升级路径不可用', size=24, bold=True, color='1E3A8A', space_after=80, keep_next=True),
            _docx_p('当前版本未匹配到连续升级路径，请在「升级路线图」中重新选择当前版本，或直接下载最新版本合集包升级。',
                    size=17, color='64748B', space_after=160),
        ]
    parts.append(_docx_p('下载与升级步骤', size=24, bold=True, color='1E3A8A', space_after=80, keep_next=True))
    for i, step in enumerate(_STEPS, 1):
        parts.append(_docx_p(f'{i}. {step}', size=17, space_after=70))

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


def build_pdf(guide):
    """生成中文 PDF 字节流（A4 横向）。"""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    g = _normalize_guide(guide)
    s = g['summary']
    font = _pdf_font()
    page_w, page_h = landscape(A4)

    def st(name, size, leading=None, bold=False, color='#1F2937', space_after=4):
        return ParagraphStyle(name, fontName=font, fontSize=size,
                              leading=leading or size * 1.4, textColor=colors.HexColor(color),
                              alignment=TA_LEFT, spaceAfter=space_after, splitLongWords=1)

    st_title = st('g_title', 15, 20, color='#1E293B', space_after=8)
    st_h2 = st('g_h2', 11, 15, color='#1E3A8A', space_after=5)
    st_body = st('g_body', 8.5, 12, space_after=3)
    st_meta = st('g_meta', 7.8, 11, color='#475569', space_after=2)
    st_note = st('g_note', 7.5, 10.5, color='#64748B', space_after=3)
    st_th = st('g_th', 7.2, 9.5, color='#1E293B', space_after=0)
    st_td = st('g_td', 6.8, 9, space_after=0)
    st_td_url = st('g_td_url', 6, 8, color='#1D4ED8', space_after=0)
    st_mono = st('g_mono', 6.5, 9, color='#334155', space_after=2)
    st_step = st('g_step', 8, 11.5, space_after=3)

    story = [
        Paragraph(_ptext('RSAS 升级包下载与升级指引'), st_title),
        Paragraph(_ptext(f"产品路径：{g['pathLabel']}"), st_meta),
        Paragraph(_ptext(f"路径地址：{g['url']}"), st_meta),
        Paragraph(_ptext(f"当前版本：{g['start'] or '未选择'}  ·  目标版本：{g['latest'] or '—'}"), st_meta),
        Paragraph(_ptext(f"路径升级包总数：{s['total']}（合集包 {s['bundle']} · 增量包 {s['incremental']}）  ·  "
                         f"本路线需下载：{len(g['rows'])} 个  ·  拉取时间：{g['fetchedAt']}"), st_meta),
        Spacer(1, 5),
        Paragraph(_ptext('一、升级路径'), st_h2),
        Paragraph(_ptext(' → '.join(g['chain']) if g['chain'] else '—'), st_body),
        Paragraph(_ptext('适用版本说明：合集包的适用版本为通配基线（如 V6.0R02F01.45*），可覆盖该系列下任意旧版本；'
                         '增量包的适用版本为精确前置版本，必须从上一步版本开始依次升级。'), st_note),
        Paragraph(_ptext(f"类型说明：按当前产品路径「{g['pathType'] or '所选路径'}」补全包类型；"
                         '升级包描述取自升级站点原始说明（已去除表头套话与注意事项）。'), st_note),
        Spacer(1, 5),
    ]

    if g['rows']:
        story.append(Paragraph(_ptext(f"二、按升级顺序下载清单（共 {len(g['rows'])} 步）"), st_h2))
        data = [[Paragraph(_ptext(h), st_th) for h in _HEADERS]]
        for r in g['rows']:
            cells = [r.get(k, '') or '—' for k in _ROW_KEYS]
            data.append([Paragraph(_ptext(c), st_td_url if i == 8 else st_td)
                         for i, c in enumerate(cells)])
        tb = Table(data, colWidths=_PDF_COL_WIDTHS, repeatRows=1, hAlign='LEFT')
        tb.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#EEF2FF')),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F8FAFC')]),
            ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#CBD5E1')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
        ]))
        story += [tb, Spacer(1, 7),
                  Paragraph(_ptext('本路线下载清单（序号 / 文件名 / MD5 / 下载路径，按升级顺序）'), st_h2)]
        story += [Paragraph(_ptext(line), st_mono) for line in _annotated_lines(g['rows'])]
        story += [Spacer(1, 5),
                  Paragraph(_ptext('纯下载链接（每行一个，可粘贴到下载工具批量下载）'), st_h2)]
        story += [Paragraph(_ptext(line), st_mono) for line in _plain_lines(g['rows'])]
    else:
        story += [Paragraph(_ptext('二、升级路径不可用'), st_h2),
                  Paragraph(_ptext('当前版本未匹配到连续升级路径，请在「升级路线图」中重新选择当前版本，'
                                   '或直接下载最新版本合集包升级。'), st_note)]

    story += [Spacer(1, 7), Paragraph(_ptext('下载与升级步骤'), st_h2)]
    story += [Paragraph(_ptext(f'{i}. {step}'), st_step) for i, step in enumerate(_STEPS, 1)]

    buf = io.BytesIO()

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(font, 7.5)
        canvas.setFillColor(colors.HexColor('#94A3B8'))
        canvas.drawString(28, 15, 'RSAS 升级包下载与升级指引')
        canvas.drawRightString(page_w - 28, 15, f'第 {doc.page} 页')
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=28, rightMargin=28,
                            topMargin=28, bottomMargin=30, title='RSAS 升级包下载与升级指引',
                            author='绿盟升级监控平台')
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
