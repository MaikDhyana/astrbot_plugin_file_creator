"""用 python-pptx 生成演示文稿 (.pptx)。"""

from __future__ import annotations

import datetime
from pathlib import Path

from .model import Block

MAX_LINES_PER_SLIDE = 11
MAX_CHARS_PER_SLIDE = 900


def _split_into_slides(blocks: list[Block], default_title: str) -> list[dict]:
    """按一级标题 / 水平线切分成幻灯片分组。"""
    slides: list[dict] = []
    current = {"title": default_title, "items": [], "tables": []}
    for block in blocks:
        if block.kind == "heading" and block.level == 1:
            if current["items"] or current["tables"] or current["title"] != default_title:
                slides.append(current)
            current = {
                "title": "".join(i.text for i in block.inlines) or default_title,
                "items": [],
                "tables": [],
            }
        elif block.kind == "hr":
            if current["items"] or current["tables"]:
                slides.append(current)
                current = {"title": default_title, "items": [], "tables": []}
        elif block.kind == "table":
            current["tables"].append(block)
        elif block.kind == "heading":
            text = "".join(i.text for i in block.inlines)
            current["items"].append((text, block.level, True, False))
        elif block.kind == "para":
            text = "".join(i.text for i in block.inlines).strip()
            if text:
                current["items"].append((text, 0, False, False))
        elif block.kind == "list":
            for item in block.items:
                text = "".join(i.text for i in item).strip()
                if text:
                    prefix = "・" if block.ordered else "• "
                    current["items"].append(
                        (prefix + text, block.indent, False, block.ordered)
                    )
        elif block.kind == "code":
            code_lines = block.text.split("\n")
            text = code_lines[0] + (" …" if len(code_lines) > 1 else "")
            current["items"].append((text, 0, False, False))
        elif block.kind == "quote":
            text = "".join(i.text for i in block.inlines).strip()
            if text:
                current["items"].append(("“" + text + "”", 0, False, False))
        elif block.kind == "image":
            current["items"].append((f"[图片] {block.text}", 0, False, False))
    if current["items"] or current["tables"] or not slides:
        slides.append(current)
    return slides


def _paginate(slides: list[dict]) -> list[dict]:
    """内容过多的幻灯片按条目拆分。"""
    out: list[dict] = []
    for slide in slides:
        items = slide["items"]
        header_added = False
        page: list = []
        chars = 0
        for item in items:
            text_len = len(item[0])
            if page and (len(page) >= MAX_LINES_PER_SLIDE or chars + text_len > MAX_CHARS_PER_SLIDE):
                out.append(
                    {
                        "title": slide["title"] + ("（续）" if header_added else ""),
                        "items": page,
                        "tables": [],
                    }
                )
                header_added = True
                page = []
                chars = 0
            page.append(item)
            chars += text_len
        out.append(
            {
                "title": slide["title"] + ("（续）" if header_added else ""),
                "items": page,
                "tables": slide["tables"],
            }
        )
    return out


def build_pptx(blocks: list[Block], path: Path, title: str = "") -> int:
    """生成 pptx，返回文件大小。"""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Emu, Inches, Pt

    doc_title = title or path.stem
    slides_data = _paginate(_split_into_slides(blocks, doc_title))

    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    # ---- 封面
    cover = prs.slides.add_slide(prs.slide_layouts[0])
    cover.shapes.title.text = doc_title
    for para in cover.shapes.title.text_frame.paragraphs:
        for run in para.runs:
            run.font.size = Pt(40)
            run.font.bold = True
            run.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)
    if len(cover.placeholders) > 1:
        sub = cover.placeholders[1].text_frame
        sub.text = f"由 AstrBot 文件生成器生成 · {datetime.date.today().isoformat()}"
        for para in sub.paragraphs:
            for run in para.runs:
                run.font.size = Pt(16)
                run.font.color.rgb = RGBColor(0x5A, 0x6B, 0x7B)

    for data in slides_data:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = data["title"]
        for para in slide.shapes.title.text_frame.paragraphs:
            for run in para.runs:
                run.font.size = Pt(30)
                run.font.bold = True
                run.font.color.rgb = RGBColor(0x1F, 0x38, 0x64)

        body = None
        if len(slide.placeholders) > 1:
            body = slide.placeholders[1].text_frame
        if body is not None:
            body.word_wrap = True
            first = True
            for text, indent, is_sub, _ordered in data["items"]:
                para = body.paragraphs[0] if first else body.add_paragraph()
                first = False
                para.text = text
                para.level = min(indent + (1 if is_sub else 0), 4)
                for run in para.runs:
                    run.font.size = Pt(18 if not is_sub else 22)
                    run.font.bold = is_sub
                    run.font.color.rgb = RGBColor(
                        0x2E, 0x4A, 0x7D
                    ) if is_sub else RGBColor(0x1F, 0x29, 0x33)

        # 表格
        top = Inches(1.7)
        for tblock in data["tables"]:
            rows = []
            if tblock.header:
                rows.append(["".join(i.text for i in c) for c in tblock.header])
            rows.extend([["".join(i.text for i in c) for c in r] for r in tblock.rows])
            if not rows:
                continue
            ncols = max(len(r) for r in rows)
            for r in rows:
                while len(r) < ncols:
                    r.append("")
            shape = slide.shapes.add_table(
                len(rows),
                ncols,
                Inches(0.7),
                top,
                Inches(11.9),
                Inches(min(0.4 * len(rows), 5.0)),
            )
            table = shape.table
            for r_idx, row in enumerate(rows):
                for c_idx, val in enumerate(row):
                    cell = table.cell(r_idx, c_idx)
                    cell.text = val
                    for para in cell.text_frame.paragraphs:
                        for run in para.runs:
                            run.font.size = Pt(12)
                            run.font.bold = r_idx == 0
            top = Emu(top + Inches(0.4 * len(rows) + 0.3))
            if top > Inches(6.5):
                break

    prs.save(str(path))
    return path.stat().st_size
