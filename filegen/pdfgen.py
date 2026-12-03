"""用 reportlab 生成 PDF。

依赖：reportlab（可选）。缺依赖时由 builder 层给出友好提示。
中文依赖系统字体，自动探测。
"""

from __future__ import annotations

import datetime
import threading
from pathlib import Path

from .fonts import find_mono_font, find_pdf_usable_font
from .model import Block, Inline

from astrbot.api import logger  # 上架规则：logger 只能从 astrbot.api 导入

# reportlab 的字体注册表是全局状态，并发注册需要串行化
_REPORTLAB_LOCK = threading.Lock()

_PAGE_W = 595.28  # A4 pt
_PAGE_H = 841.89
_MARGIN = 51  # 18mm
_AVAIL_W = _PAGE_W - _MARGIN * 2


_CJK_RANGES = ((0x2E80, 0x9FFF), (0xF900, 0xFAFF), (0xFE30, 0xFE4F), (0xFF00, 0xFFEF))


def _has_cjk(text: str) -> bool:
    return any(
        any(lo <= ord(ch) <= hi for lo, hi in _CJK_RANGES) for ch in text or ""
    )


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
def _inline_markup(inlines: list[Inline], mono: str = "Mono", cjk: str = "CJK") -> str:
    out = []
    for item in inlines:
        text = _escape(item.text).replace("\n", "<br/>")
        if item.code:
            # 含中文的行内代码必须用中文字体，否则会出现空字形
            face = cjk if _has_cjk(item.text) else mono
            text = f'<font face="{face}" backColor="#F4F6F8">{text}</font>'
        if item.bold:
            text = f"<b>{text}</b>"
        if item.italic:
            text = f"<i>{text}</i>"
        if item.strike:
            text = f"<strike>{text}</strike>"
        if item.link:
            text = f'<link href="{_escape(item.link)}" color="#1F6FEB">{text}</link>'
        out.append(text)
    return "".join(out)


def _register_fonts(fallback_cid: bool) -> tuple[str, str]:
    """注册 PDF 用字体，返回 (正文字体名, 等宽字体名)。"""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    with _REPORTLAB_LOCK:
        font_name = "Helvetica"
        mono_name = "Courier"
        usable = find_pdf_usable_font()
        if usable:
            fpath, fidx, _ = usable
            try:
                pdfmetrics.registerFont(TTFont("CJK", fpath, subfontIndex=fidx))
                font_name = "CJK"
            except Exception:
                usable = None

        if font_name == "CJK":
            mono_name = "CJK"
            mono_cand = find_mono_font()
            if mono_cand:
                mpath, midx, _ = mono_cand
                try:
                    pdfmetrics.registerFont(TTFont("Mono", mpath, subfontIndex=midx))
                    mono_name = "Mono"
                except Exception:
                    pass
        elif fallback_cid:
            try:
                from reportlab.pdfbase.cidfonts import UnicodeCIDFont

                pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
                font_name = "STSong-Light"
                mono_name = "STSong-Light"
            except Exception:
                logger.warning("CID 字体不可用", exc_info=True)
        return font_name, mono_name


def build_pdf(
    blocks: list[Block], path: Path, title: str = "", fallback_cid: bool = False
) -> int:
    """生成 PDF，返回文件大小。

    fallback_cid=True 时，如果找不到可嵌入的中文字体，改用 reportlab 内置的
    STSong-Light CID 字体（不嵌入字库，兼容性优先，避免出现方块）。
    """
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import (
        HRFlowable,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
        XPreformatted,
    )

    # ---- 字体：只有 TrueType 轮廓能被 reportlab 嵌入（注册是全局操作，需串行）
    font_name, mono_name = _register_fonts(fallback_cid)
    base = font_name
    body_style = ParagraphStyle(
        "Body",
        fontName=base,
        fontSize=10.5,
        leading=19,
        alignment=TA_JUSTIFY,
        wordWrap="CJK",
        spaceBefore=2,
        spaceAfter=6,
        textColor=colors.HexColor("#1F2933"),
    )
    title_style = ParagraphStyle(
        "DocTitle",
        parent=body_style,
        fontSize=20,
        leading=28,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#1F3864"),
        spaceBefore=0,
        spaceAfter=14,
    )
    h_styles = {}
    for lv, size, color in [
        (1, 16, "#1F3864"),
        (2, 14, "#2E4A7D"),
        (3, 12.5, "#3B5A8C"),
        (4, 11.5, "#4A5E78"),
        (5, 11, "#4A5E78"),
        (6, 10.5, "#5A6B7B"),
    ]:
        h_styles[lv] = ParagraphStyle(
            f"H{lv}",
            parent=body_style,
            fontName=base,
            fontSize=size,
            leading=size * 1.55,
            textColor=colors.HexColor(color),
            spaceBefore=14 if lv == 1 else 10,
            spaceAfter=6,
            alignment=TA_LEFT,
        )
    code_style = ParagraphStyle(
        "Code",
        parent=body_style,
        fontName=mono_name,
        fontSize=8.8,
        leading=13.2,
        backColor=colors.HexColor("#F4F6F8"),
        borderPadding=5,
        leftIndent=2,
        rightIndent=2,
        spaceBefore=3,
        spaceAfter=8,
        alignment=TA_LEFT,
    )
    quote_style = ParagraphStyle(
        "Quote",
        parent=body_style,
        fontSize=10,
        textColor=colors.HexColor("#4A5568"),
        leftIndent=12,
        rightIndent=6,
        spaceBefore=4,
        spaceAfter=8,
        backColor=colors.HexColor("#F3F7FC"),
        borderPadding=6,
    )

    list_para_style = ParagraphStyle(
        "ListPara",
        parent=body_style,
        leftIndent=24,
        bulletIndent=6,
        spaceBefore=0,
        spaceAfter=4,
    )

    doc_title = title or path.stem
    story: list = []
    first_heading = next((b for b in blocks if b.kind == "heading"), None)
    heading_text = (
        "".join(i.text for i in first_heading.inlines).strip() if first_heading else ""
    )
    # 文档标题与首个一级标题重复时不再单独渲染，避免同一行出现两次
    if not (heading_text and heading_text == doc_title.strip()):
        story.append(Paragraph(_escape(doc_title), title_style))

    for block in blocks:
        if block.kind == "heading":
            lv = min(max(block.level, 1), 6)
            story.append(Paragraph(_inline_markup(block.inlines, mono_name, base), h_styles[lv]))
        elif block.kind == "para":
            story.append(Paragraph(_inline_markup(block.inlines, mono_name, base), body_style))
        elif block.kind == "list":
            for idx, item in enumerate(block.items):
                mark = (
                    f"{block.start + idx}."
                    if block.ordered
                    else "•"
                )
                story.append(
                    Paragraph(
                        _inline_markup(item, mono_name, base),
                        list_para_style,
                        bulletText=mark,
                    )
                )
            story.append(Spacer(1, 4))
        elif block.kind == "code":
            # 按可用宽度折行，避免溢出页面
            max_chars = 78
            lines: list[str] = []
            for raw in block.text.split("\n"):
                if len(raw) <= max_chars:
                    lines.append(raw)
                else:
                    for i in range(0, len(raw), max_chars):
                        lines.append(raw[i : i + max_chars])
            code_text = "\n".join(_escape(ln).replace(" ", "\u00a0") for ln in lines) or "\u00a0"
            if _has_cjk(block.text) and mono_name != "CJK":
                cjk_code_style = ParagraphStyle(
                    "CodeCJK", parent=code_style, fontName=base
                )
                story.append(XPreformatted(code_text, cjk_code_style))
            else:
                story.append(XPreformatted(code_text, code_style))
            story.append(Spacer(1, 4))
        elif block.kind == "table":
            rows = []
            if block.header:
                rows.append([Paragraph("<b>" + _inline_markup(c, mono_name, base) + "</b>", body_style) for c in block.header])
            for row in block.rows:
                rows.append([Paragraph(_inline_markup(c, mono_name, base), body_style) for c in row])
            if rows:
                ncols = max(len(r) for r in rows)
                for r in rows:
                    while len(r) < ncols:
                        r.append(Paragraph("", body_style))
                col_w = _AVAIL_W / ncols
                table = Table(rows, colWidths=[col_w] * ncols, hAlign="LEFT", repeatRows=1)
                table.setStyle(
                    TableStyle(
                        [
                            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#B0BEC5")),
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EDF2F7")),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 4),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                            ("LEFTPADDING", (0, 0), (-1, -1), 5),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                        ]
                    )
                )
                story.append(table)
                story.append(Spacer(1, 8))
        elif block.kind == "quote":
            story.append(Paragraph(_inline_markup(block.inlines, mono_name, base), quote_style))
        elif block.kind == "hr":
            story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#CBD5E1")))
            story.append(Spacer(1, 8))
        elif block.kind == "image":
            story.append(
                Paragraph(
                    f'<i>[图片] {_escape(block.text)} {_escape(block.url)}</i>',
                    ParagraphStyle("ImgNote", parent=body_style, fontSize=9, textColor=colors.grey),
                )
            )

    if len(story) == 1:
        story.append(Paragraph("（文档内容为空）", body_style))

    def _footer(canvas, doc_obj):
        canvas.saveState()
        canvas.setFont(base, 8)
        canvas.setFillColor(colors.HexColor("#8A94A6"))
        canvas.drawCentredString(_PAGE_W / 2, 28, f"第 {doc_obj.page} 页")
        canvas.drawRightString(
            _PAGE_W - _MARGIN, 28, datetime.date.today().strftime("%Y-%m-%d")
        )
        canvas.restoreState()

    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(path),
        pagesize=(_PAGE_W, _PAGE_H),
        leftMargin=_MARGIN,
        rightMargin=_MARGIN,
        topMargin=_MARGIN,
        bottomMargin=_MARGIN,
        title=doc_title,
        author="AstrBot File Creator",
    )
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return path.stat().st_size


def _verify_pdf_or_raise(path: Path, expect_pages: int) -> None:
    """生成后粗校验 PDF 结构，避免把损坏或空白的文件发出去。"""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"PDF 写入失败：{exc}") from exc
    if not raw.startswith(b"%PDF"):
        raise RuntimeError("生成的 PDF 文件头异常，可能已损坏")
    if b"%%EOF" not in raw[-2048:]:
        raise RuntimeError("生成的 PDF 缺少 EOF 标记，可能已损坏")
    if expect_pages and raw.count(b"/Type /Page") == 0 and raw.count(b"/Type/Page") == 0:
        raise RuntimeError("生成的 PDF 没有页面对象")
    if len(raw) < 1200:
        raise RuntimeError("生成的 PDF 体积异常小，可能内容为空")


def can_embed_cjk() -> bool:
    """当前环境是否有可信的、能正确显示中文的矢量字体。"""
    return find_pdf_usable_font() is not None


def build_image_pdf(
    blocks: list[Block], path: Path, title: str = "", theme: str = "light"
) -> tuple[int, str]:
    """把内容渲染成图片再拼成 PDF。

    返回 (文件大小, 封装方式)，封装方式是 "reportlab" 或 "pillow"。
    前者是标准 PDF（图片以 XObject 嵌入），手机阅读器兼容性最好；
    后者是 Pillow 直出，只有在 reportlab 不可用时才会用到。
    """
    from PIL import Image

    from .imagegen import render_text_image

    width = 1240
    page_h = int(width * 1.4142)
    tmp_dir = path.parent / ".pdf_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    base = tmp_dir / f"render_{abs(hash(path.name)) % 99999}.png"
    pages = render_text_image(
        blocks,
        base,
        title=title,
        theme_name=theme,
        width=width,
        footer="由 AstrBot 生成",
        page_h_limit=page_h,
        fixed_height=True,
    )
    # 优先用 reportlab 封装页面图片：标准 PDF 结构，手机阅读器兼容性最好
    try:
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen import canvas as rl_canvas

        path.parent.mkdir(parents=True, exist_ok=True)
        c = rl_canvas.Canvas(str(path), pagesize=(_PAGE_W, _PAGE_H))
        c.setTitle(title or path.stem)
        c.setAuthor("AstrBot File Creator")
        for page in pages:
            c.drawImage(
                ImageReader(str(page)),
                0,
                0,
                width=_PAGE_W,
                height=_PAGE_H,
                preserveAspectRatio=False,
                anchor="c",
            )
            c.showPage()
        c.save()
        size = path.stat().st_size
        _verify_pdf_or_raise(path, len(pages))
        logger.info("[PDF] reportlab 封装完成：%d 页，%d 字节", len(pages), size)
        for page in pages:
            try:
                Path(page).unlink()
            except OSError:
                pass
        try:
            tmp_dir.rmdir()
        except OSError:
            pass
        return size, "reportlab"
    except Exception:
        logger.warning("reportlab 封装图片失败，回退 Pillow 直接输出", exc_info=True)


    frames = []
    for page in pages:
        with Image.open(page) as im:
            canvas_img = Image.new("RGB", (width, page_h), (255, 255, 255))
            canvas_img.paste(im.convert("RGB"), (0, 0))
            frames.append(canvas_img)
    if not frames:
        raise RuntimeError("PDF 渲染失败：没有生成任何页面")
    path.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        str(path),
        "PDF",
        resolution=150.0,
        save_all=True,
        append_images=frames[1:],
    )
    _verify_pdf_or_raise(path, len(pages))
    for page in pages:
        try:
            Path(page).unlink()
        except OSError:
            pass
    try:
        tmp_dir.rmdir()
    except OSError:
        pass
    return path.stat().st_size, "pillow"
