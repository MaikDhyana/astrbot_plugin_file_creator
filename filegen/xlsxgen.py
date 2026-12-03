"""用标准库生成 Excel (.xlsx) 表格。

Markdown 表格 -> 多个工作表；纯文本 -> 单列清单。
不依赖 openpyxl。
"""

from __future__ import annotations

import re
from pathlib import Path

from .model import Block
from .ooxml_utils import (
    NS_SS,
    XML_DECL,
    REL_APP,
    REL_CORE,
    REL_OFFICE_DOC,
    REL_SHEET,
    REL_STYLES,
    app_props_xml,
    col_letter,
    content_types_xml,
    core_props_xml,
    esc,
    rels_xml,
    write_package,
)

CT_SHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"
CT_STYLES = "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"
CT_WORKBOOK = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
CT_CORE = "application/vnd.openxmlformats-package.core-properties+xml"
CT_APP = "application/vnd.openxmlformats-officedocument.extended-properties+xml"

_NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")


def _cell_text(value: str) -> str:
    return (value or "").replace("\r\n", "\n").replace("\r", "\n")


def _display_width(text: str) -> int:
    """估算显示宽度：中文按 2 个字符宽。"""
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 0x2E80 else 1
    return width


def _cells_from_table(block: Block) -> list[list[str]]:
    rows: list[list[str]] = []
    if block.header:
        rows.append(["".join(i.text for i in cell) for cell in block.header])
    for row in block.rows:
        rows.append(["".join(i.text for i in cell) for cell in row])
    return rows


def _cells_from_blocks(blocks: list[Block]) -> list[list[str]]:
    """没有表格时，把正文逐行落到 A 列。"""
    rows: list[list[str]] = []
    for block in blocks:
        if block.kind == "heading":
            rows.append(["#" * block.level + " " + "".join(i.text for i in block.inlines)])
        elif block.kind == "para":
            text = "".join(i.text for i in block.inlines)
            for line in text.split("\n"):
                rows.append([line])
        elif block.kind == "list":
            for idx, item in enumerate(block.items):
                prefix = f"{block.start + idx}. " if block.ordered else "• "
                rows.append(["  " * block.indent + prefix + "".join(i.text for i in item)])
        elif block.kind == "code":
            for line in block.text.split("\n"):
                rows.append([line])
        elif block.kind == "quote":
            rows.append(["> " + "".join(i.text for i in block.inlines)])
        elif block.kind == "table":
            for row in _cells_from_table(block):
                rows.append(row)
    return rows or [[""]]


def _sheet_xml(rows: list[list[str]], header_row: bool = True) -> str:
    if not rows:
        rows = [[""]]
    ncols = max(len(r) for r in rows)
    nrows = len(rows)

    # 列宽估算
    widths = [8] * ncols
    for row in rows:
        for c_idx in range(ncols):
            val = row[c_idx] if c_idx < len(row) else ""
            first = val.split("\n")[0]
            est = min(_display_width(first) + 2, 60)
            if est > widths[c_idx]:
                widths[c_idx] = est
    cols_xml = "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="{max(8, min(w, 60))}" customWidth="1"/>'
        for i, w in enumerate(widths)
    )

    body = []
    for r_idx, row in enumerate(rows):
        is_header = header_row and r_idx == 0
        height = 24 if is_header else 18
        cells = []
        for c_idx in range(ncols):
            val = _cell_text(row[c_idx] if c_idx < len(row) else "")
            ref = f"{col_letter(c_idx)}{r_idx + 1}"
            style = 1 if is_header else 2
            if val == "":
                cells.append(f'<c r="{ref}" s="{style}"/>')
                continue
            if not is_header and _NUM_RE.match(val) and len(val) < 16:
                cells.append(f'<c r="{ref}" s="{style}"><v>{val}</v></c>')
            else:
                # 简单呈现：单元格内换行用 &#10;
                text = esc(val).replace("\n", "&#10;")
                cells.append(
                    f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'
                )
        body.append(
            f'<row r="{r_idx + 1}" ht="{height}" customHeight="1">{"".join(cells)}</row>'
        )

    last_ref = f"{col_letter(ncols - 1)}{nrows}"
    freeze = (
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/>'
        if header_row and nrows > 1
        else '<selection activeCell="A1" sqref="A1"/>'
    )
    return (
        XML_DECL
        + f'<worksheet xmlns="{NS_SS}">'
        '<sheetPr><outlinePr summaryBelow="1" summaryRight="1"/><pageSetUpPr fitToPage="1"/></sheetPr>'
        f'<dimension ref="A1:{last_ref}"/>'
        f'<sheetViews><sheetView workbookViewId="0">{freeze}</sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="18"/>'
        f"<cols>{cols_xml}</cols>"
        f'<sheetData>{"".join(body)}</sheetData>'
        '<pageMargins left="0.5" right="0.5" top="0.6" bottom="0.6" header="0.3" footer="0.3"/>'
        "</worksheet>"
    )


def _styles_xml() -> str:
    return (
        XML_DECL
        + f'<styleSheet xmlns="{NS_SS}">'
        '<fonts count="4">'
        '<font><sz val="11"/><color theme="1"/><name val="Calibri"/><charset val="134"/></font>'
        '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/><charset val="134"/></font>'
        '<font><b/><sz val="12"/><color rgb="FF1F3864"/><name val="Calibri"/><charset val="134"/></font>'
        '<font><sz val="10"/><name val="Consolas"/><charset val="134"/></font>'
        "</fonts>"
        '<fills count="4">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF2E4A7D"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF2F5F9"/><bgColor indexed="64"/></patternFill></fill>'
        "</fills>"
        '<borders count="2">'
        "<border><left/><right/><top/><bottom/><diagonal/></border>"
        '<border><left style="thin"><color rgb="FFB0BEC5"/></left>'
        '<right style="thin"><color rgb="FFB0BEC5"/></right>'
        '<top style="thin"><color rgb="FFB0BEC5"/></top>'
        '<bottom style="thin"><color rgb="FFB0BEC5"/></bottom><diagonal/></border>'
        "</borders>"
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="4">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" '
        'applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1">'
        '<alignment vertical="top" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="3" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" '
        'applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
        "</cellXfs>"
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )


def _safe_sheet_name(name: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]\*\?/\\:]", " ", name or "").strip() or "Sheet"
    base = base[:28]
    candidate = base
    idx = 2
    while candidate.lower() in used:
        candidate = f"{base}{idx}"
        idx += 1
    used.add(candidate.lower())
    return candidate


def build_xlsx(
    blocks: list[Block],
    path: Path,
    title: str = "",
    sheets: list[tuple[str, list[list[str]]]] | None = None,
) -> int:
    """生成 xlsx，返回文件大小。"""
    if sheets is None:
        sheets = []
        current_heading = ""
        for block in blocks:
            if block.kind == "heading":
                current_heading = "".join(i.text for i in block.inlines)
            elif block.kind == "table":
                name = current_heading or f"表格{len(sheets) + 1}"
                sheets.append((name, _cells_from_table(block)))
                current_heading = ""
        if not sheets:
            sheets.append((title or "Sheet1", _cells_from_blocks(blocks)))

    used_names: set[str] = set()
    named: list[tuple[str, list[list[str]]]] = [
        (_safe_sheet_name(name, used_names), rows) for name, rows in sheets
    ]

    overrides = {"/xl/workbook.xml": CT_WORKBOOK, "/xl/styles.xml": CT_STYLES}
    workbook_sheets = []
    wb_rels = []
    parts: dict[str, str | bytes] = {}
    for idx, (name, rows) in enumerate(named, start=1):
        overrides[f"/xl/worksheets/sheet{idx}.xml"] = CT_SHEET
        workbook_sheets.append(f'<sheet name="{esc(name)}" sheetId="{idx}" r:id="rId{idx}"/>')
        wb_rels.append((f"rId{idx}", REL_SHEET, f"worksheets/sheet{idx}.xml"))
        parts[f"xl/worksheets/sheet{idx}.xml"] = _sheet_xml(rows)
    wb_rels.append((f"rId{len(named) + 1}", REL_STYLES, "styles.xml"))

    overrides["/docProps/core.xml"] = CT_CORE
    overrides["/docProps/app.xml"] = CT_APP

    workbook = (
        XML_DECL
        + f'<workbook xmlns="{NS_SS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<workbookPr defaultThemeVersion="166925"/>'
        '<bookViews><workbookView xWindow="0" yWindow="0" windowWidth="16384" windowHeight="8192"/></bookViews>'
        f'<sheets>{"".join(workbook_sheets)}</sheets>'
        '<calcPr calcId="191029"/>'
        "</workbook>"
    )

    full: dict[str, str | bytes] = {
        "[Content_Types].xml": content_types_xml(overrides),
        "_rels/.rels": rels_xml(
            [
                ("rId1", REL_OFFICE_DOC, "xl/workbook.xml"),
                ("rId2", REL_CORE, "docProps/core.xml"),
                ("rId3", REL_APP, "docProps/app.xml"),
            ]
        ),
        "docProps/core.xml": core_props_xml(title or path.stem),
        "docProps/app.xml": app_props_xml("AstrBot File Creator"),
        "xl/workbook.xml": workbook,
        "xl/_rels/workbook.xml.rels": rels_xml(wb_rels),
        "xl/styles.xml": _styles_xml(),
    }
    full.update(parts)
    write_package(path, full)
    return path.stat().st_size
