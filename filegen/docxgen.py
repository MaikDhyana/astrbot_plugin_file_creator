"""用标准库生成 Word (.docx) 文档。

不依赖 python-docx：OOXML 结构直接拼装，手机上开箱即用。
"""

from __future__ import annotations

from pathlib import Path

from .model import Block, Inline
from .ooxml_utils import (
    NS_R,
    NS_W,
    XML_DECL,
    REL_APP,
    REL_CORE,
    REL_NUMBERING,
    REL_OFFICE_DOC,
    REL_STYLES,
    app_props_xml,
    content_types_xml,
    core_props_xml,
    esc,
    rels_xml,
    write_package,
)

PAGE_W = 11906  # A4 宽 (twips)
MARGIN = 1440
TEXT_W = PAGE_W - MARGIN * 2

CT_DOCUMENT = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
)
CT_STYLES = "application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"
CT_NUMBERING = "application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"
CT_CORE = "application/vnd.openxmlformats-package.core-properties+xml"
CT_APP = "application/vnd.openxmlformats-officedocument.extended-properties+xml"


def _rpr(
    bold: bool = False,
    italic: bool = False,
    code: bool = False,
    strike: bool = False,
    size: int | None = None,
    color: str | None = None,
) -> str:
    parts = []
    if code:
        parts.append(
            '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas" w:eastAsia="Microsoft YaHei"/>'
        )
    if bold:
        parts.append("<w:b/><w:bCs/>")
    if italic:
        parts.append("<w:i/><w:iCs/>")
    if strike:
        parts.append("<w:strike/>")
    if color:
        parts.append(f'<w:color w:val="{color}"/>')
    if size:
        parts.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')
    return f"<w:rPr>{''.join(parts)}</w:rPr>" if parts else ""


def _text_run(text: str, **fmt) -> str:
    """生成一个 run，text 中的换行转成 <w:br/>。"""
    if not text:
        return ""
    rpr = _rpr(**fmt)
    chunks = text.split("\n")
    body = []
    for idx, chunk in enumerate(chunks):
        if idx:
            body.append("<w:br/>")
        if chunk:
            body.append(f'<w:t xml:space="preserve">{esc(chunk)}</w:t>')
    return f"<w:r>{rpr}{''.join(body)}</w:r>"


def _inlines_runs(inlines: list[Inline], base_size: int | None = None) -> str:
    out = []
    for item in inlines:
        run = _text_run(
            item.text,
            bold=item.bold,
            italic=item.italic,
            code=item.code,
            strike=item.strike,
            size=base_size,
            color="1F6FEB" if item.link else None,
        )
        if run and item.link:
            run = f'<w:hyperlink w:anchor="">{run}</w:hyperlink>'
        out.append(run)
    return "".join(out)


def _para(content: str, style: str | None = None, extra_ppr: str = "", indent: int = 0) -> str:
    ppr = []
    if style:
        ppr.append(f'<w:pStyle w:val="{style}"/>')
    if indent:
        ppr.append(f'<w:ind w:left="{indent}" w:hanging="0"/>')
    if extra_ppr:
        ppr.append(extra_ppr)
    ppr_xml = f"<w:pPr>{''.join(ppr)}</w:pPr>" if ppr else ""
    return f"<w:p>{ppr_xml}{content}</w:p>"


def _table_xml(block: Block) -> str:
    cols = max([len(block.header)] + [len(r) for r in block.rows] + [1])
    col_w = max(600, TEXT_W // cols)
    grid = "".join(f'<w:gridCol w:w="{col_w}"/>' for _ in range(cols))

    def cell(content: str, is_header: bool, align: str) -> str:
        shade = '<w:shd w:val="clear" w:color="auto" w:fill="EDF2F7"/>' if is_header else ""
        jc = {"center": "center", "right": "right"}.get(align, "left")
        return (
            f'<w:tc><w:tcPr><w:tcW w:w="{col_w}" w:type="dxa"/>{shade}'
            f'<w:vAlign w:val="center"/></w:tcPr>'
            f"<w:p><w:pPr><w:jc w:val=\"{jc}\"/><w:spacing w:before=\"20\" w:after=\"20\"/></w:pPr>"
            f"{content}</w:p></w:tc>"
        )

    rows_xml = []
    if block.header:
        cells = []
        for idx, cellin in enumerate(block.header):
            align = block.aligns[idx] if idx < len(block.aligns) else "left"
            cells.append(cell(_inlines_runs(cellin, base_size=21), True, align))
        rows_xml.append(f'<w:tr><w:trPr><w:tblHeader/></w:trPr>{"".join(cells)}</w:tr>')
    for row in block.rows:
        cells = []
        for idx in range(cols):
            align = block.aligns[idx] if idx < len(block.aligns) else "left"
            cellin = row[idx] if idx < len(row) else []
            cells.append(cell(_inlines_runs(cellin), False, align))
        rows_xml.append(f'<w:tr>{"".join(cells)}</w:tr>')

    borders = "".join(
        f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="B0BEC5"/>'
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    return (
        "<w:tbl><w:tblPr>"
        '<w:tblStyle w:val="TableGrid"/>'
        f'<w:tblW w:w="{col_w * cols}" w:type="dxa"/>'
        "<w:tblLayout w:type=\"fixed\"/>"
        f"<w:tblBorders>{borders}</w:tblBorders>"
        '<w:tblCellMar><w:top w:w="40" w:type="dxa"/><w:left w:w="100" w:type="dxa"/>'
        '<w:bottom w:w="40" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar>'
        f"</w:tblPr><w:tblGrid>{grid}</w:tblGrid>{''.join(rows_xml)}</w:tbl>"
        # 表格后补一个空段落，避免表格与后续内容粘连
        '<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="120" w:lineRule="exact"/></w:pPr></w:p>'
    )


def _body_xml(blocks: list[Block]) -> str:
    out: list[str] = []
    for block in blocks:
        if block.kind == "heading":
            style = f"Heading{min(block.level, 6)}"
            out.append(_para(_inlines_runs(block.inlines), style))
        elif block.kind == "para":
            out.append(_para(_inlines_runs(block.inlines)))
        elif block.kind == "list":
            num_id = 2 if block.ordered else 1
            for item in block.items:
                ppr = (
                    '<w:pStyle w:val="ListParagraph"/>'
                    f'<w:numPr><w:ilvl w:val="{min(block.indent, 3)}"/><w:numId w:val="{num_id}"/></w:numPr>'
                )
                out.append(f"<w:p><w:pPr>{ppr}</w:pPr>{_inlines_runs(item)}</w:p>")
        elif block.kind == "code":
            for line in (block.text or "").split("\n"):
                out.append(_para(_text_run(line, code=True, size=19), "CodeBlock"))
            out.append(_para("", extra_ppr='<w:spacing w:before="0" w:after="0"/>'))
        elif block.kind == "table":
            out.append(_table_xml(block))
        elif block.kind == "quote":
            out.append(_para(_inlines_runs(block.inlines), "Quote"))
        elif block.kind == "hr":
            out.append(
                '<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" '
                'w:color="CBD5E1"/></w:pBdr></w:pPr></w:p>'
            )
        elif block.kind == "image":
            out.append(_para(_text_run(f"[图片] {block.text} {block.url}", italic=True, size=19)))
    return "".join(out)


def _styles_xml() -> str:
    def heading(level: int, size: int, color: str) -> str:
        return (
            f'<w:style w:type="paragraph" w:styleId="Heading{level}">'
            f'<w:name w:val="heading {level}"/><w:basedOn w:val="Normal"/>'
            f'<w:next w:val="Normal"/><w:uiPriority w:val="9"/><w:qFormat/>'
            f'<w:pPr><w:keepNext/><w:keepLines/><w:spacing w:before="{max(240 - level * 20, 120)}" '
            f'w:after="120" w:line="240" w:lineRule="auto"/>'
            f'<w:outlineLvl w:val="{level - 1}"/></w:pPr>'
            f'<w:rPr><w:b/><w:bCs/><w:color w:val="{color}"/>'
            f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr></w:style>'
        )

    return (
        XML_DECL
        + f'<w:styles xmlns:w="{NS_W}" xmlns:r="{NS_R}">'
        "<w:docDefaults><w:rPrDefault><w:rPr>"
        '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri" w:eastAsia="Microsoft YaHei"/>'
        '<w:sz w:val="22"/><w:szCs w:val="22"/>'
        '<w:lang w:val="en-US" w:eastAsia="zh-CN" w:bidi="ar-SA"/>'
        "</w:rPr></w:rPrDefault>"
        '<w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="300" w:lineRule="auto"/></w:pPr></w:pPrDefault>'
        "</w:docDefaults>"
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/><w:qFormat/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/>'
        '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:uiPriority w:val="10"/><w:qFormat/>'
        '<w:pPr><w:spacing w:before="0" w:after="240"/><w:jc w:val="center"/></w:pPr>'
        '<w:rPr><w:b/><w:bCs/><w:color w:val="1F3864"/><w:sz w:val="44"/><w:szCs w:val="44"/></w:rPr>'
        "</w:style>"
        + heading(1, 32, "1F3864")
        + heading(2, 28, "2E4A7D")
        + heading(3, 24, "3B5A8C")
        + heading(4, 22, "4A5E78")
        + heading(5, 22, "4A5E78")
        + heading(6, 21, "5A6B7B")
        + '<w:style w:type="paragraph" w:styleId="Quote"><w:name w:val="Quote"/>'
        '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:uiPriority w:val="29"/><w:qFormat/>'
        '<w:pPr><w:pBdr><w:left w:val="single" w:sz="18" w:space="8" w:color="7BA7D7"/></w:pBdr>'
        '<w:ind w:left="284" w:right="284"/><w:spacing w:before="60" w:after="60"/></w:pPr>'
        '<w:rPr><w:color w:val="4A5568"/><w:i/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="CodeBlock"><w:name w:val="Code Block"/>'
        '<w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:uiPriority w:val="99"/>'
        '<w:pPr><w:shd w:val="clear" w:color="auto" w:fill="F4F6F8"/>'
        '<w:spacing w:before="0" w:after="0" w:line="240" w:lineRule="auto"/>'
        '<w:ind w:left="113" w:right="113"/></w:pPr>'
        '<w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>'
        '<w:sz w:val="19"/><w:szCs w:val="19"/></w:rPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/>'
        '<w:basedOn w:val="Normal"/><w:uiPriority w:val="34"/><w:qFormat/>'
        '<w:pPr><w:spacing w:before="0" w:after="60"/></w:pPr></w:style>'
        '<w:style w:type="table" w:default="1" w:styleId="TableNormal">'
        '<w:name w:val="Normal Table"/><w:uiPriority w:val="99"/><w:semiHidden/><w:unhideWhenUsed/>'
        '<w:tblPr><w:tblInd w:w="0" w:type="dxa"/><w:tblCellMar>'
        '<w:top w:w="0" w:type="dxa"/><w:left w:w="108" w:type="dxa"/>'
        '<w:bottom w:w="0" w:type="dxa"/><w:right w:w="108" w:type="dxa"/>'
        "</w:tblCellMar></w:tblPr></w:style>"
        '<w:style w:type="table" w:styleId="TableGrid"><w:name w:val="Table Grid"/>'
        '<w:basedOn w:val="TableNormal"/><w:uiPriority w:val="39"/><w:tblPr><w:tblBorders>'
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="B0BEC5"/>'
        '<w:left w:val="single" w:sz="4" w:space="0" w:color="B0BEC5"/>'
        '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="B0BEC5"/>'
        '<w:right w:val="single" w:sz="4" w:space="0" w:color="B0BEC5"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="B0BEC5"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="B0BEC5"/>'
        "</w:tblBorders></w:tblPr></w:style>"
        "</w:styles>"
    )


def _numbering_xml() -> str:
    def lvl(ilvl: int, bullet: bool) -> str:
        left = 720 * (ilvl + 1)
        if bullet:
            mark = ["\u2022", "\u25e6", "\u25aa", "\u2022"][ilvl]
            return (
                f'<w:lvl w:ilvl="{ilvl}"><w:start w:val="1"/><w:numFmt w:val="bullet"/>'
                f'<w:lvlText w:val="{mark}"/><w:lvlJc w:val="left"/>'
                f'<w:pPr><w:ind w:left="{left}" w:hanging="360"/></w:pPr>'
                f'<w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/></w:rPr></w:lvl>'
            )
        return (
            f'<w:lvl w:ilvl="{ilvl}"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
            f'<w:lvlText w:val="%{ilvl + 1}."/><w:lvlJc w:val="left"/>'
            f'<w:pPr><w:ind w:left="{left}" w:hanging="360"/></w:pPr></w:lvl>'
        )

    ul = "".join(lvl(i, True) for i in range(4))
    ol = "".join(lvl(i, False) for i in range(4))
    return (
        XML_DECL
        + f'<w:numbering xmlns:w="{NS_W}">'
        '<w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/>'
        f"{ul}</w:abstractNum>"
        '<w:abstractNum w:abstractNumId="1"><w:multiLevelType w:val="hybridMultilevel"/>'
        f"{ol}</w:abstractNum>"
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
        "</w:numbering>"
    )


def build_docx(blocks: list[Block], path: Path, title: str = "") -> int:
    """生成 docx，返回文件大小（字节）。"""
    body = _body_xml(blocks)
    sect = (
        "<w:sectPr>"
        f'<w:pgSz w:w="{PAGE_W}" w:h="16838"/>'
        f'<w:pgMar w:top="{MARGIN}" w:right="{MARGIN}" w:bottom="{MARGIN}" w:left="{MARGIN}" '
        'w:header="851" w:footer="992" w:gutter="0"/>'
        '<w:cols w:space="425"/><w:docGrid w:linePitch="312"/>'
        "</w:sectPr>"
    )
    document = (
        XML_DECL
        + f'<w:document xmlns:w="{NS_W}" xmlns:r="{NS_R}">'
        f"<w:body>{body}{sect}</w:body></w:document>"
    )
    parts = {
        "[Content_Types].xml": content_types_xml(
            {
                "/word/document.xml": CT_DOCUMENT,
                "/word/styles.xml": CT_STYLES,
                "/word/numbering.xml": CT_NUMBERING,
                "/docProps/core.xml": CT_CORE,
                "/docProps/app.xml": CT_APP,
            }
        ),
        "_rels/.rels": rels_xml(
            [
                ("rId1", REL_OFFICE_DOC, "word/document.xml"),
                ("rId2", REL_CORE, "docProps/core.xml"),
                ("rId3", REL_APP, "docProps/app.xml"),
            ]
        ),
        "docProps/core.xml": core_props_xml(title or path.stem),
        "docProps/app.xml": app_props_xml("AstrBot File Creator"),
        "word/document.xml": document,
        "word/styles.xml": _styles_xml(),
        "word/numbering.xml": _numbering_xml(),
        "word/_rels/document.xml.rels": rels_xml(
            [
                ("rId1", REL_STYLES, "styles.xml"),
                ("rId2", REL_NUMBERING, "numbering.xml"),
            ]
        ),
    }
    write_package(path, parts)
    return path.stat().st_size
