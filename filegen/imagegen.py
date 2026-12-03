"""把文字渲染成图片（长图 / 卡片）。

依赖 Pillow。适合"把这段话做成图片"这类需求。
支持标题、正文、有序/无序列表、代码块（整块底色）、表格（网格线）、引用、分割线。
超长内容自动分页成多张图。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .fonts import find_bold_font, find_cjk_font, find_mono_font
from .model import Block

from astrbot.api import logger  # 上架规则：logger 只能从 astrbot.api 导入

MAX_HEIGHT = 12000  # 单张图片最大高度（约 39MB 位图），超过则分页，防止手机内存吃紧
PAGE_W = 1080
PAD = 56

# 避头标点：不能出现在行首
_NO_LINE_START = "，。、；：！？）》」』”’,.;:!?)]}%"
_NO_LINE_END = "（《「『“‘([{"


_CJK_RANGES = ((0x2E80, 0x9FFF), (0xF900, 0xFAFF), (0xFE30, 0xFE4F), (0xFF00, 0xFFEF))


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return any(lo <= code <= hi for lo, hi in _CJK_RANGES)


def _draw_mixed(draw, x: int, y: int, text: str, size: int, color: tuple, bold: bool = False, stroke: int = 0) -> None:
    """等宽字体画 ASCII、中文字体画汉字，避免代码块里的中文变成方块。"""
    mono_font = _load_font(size, mono=True)
    cjk_font = _load_font(size, bold=bold)
    segs: list[tuple[str, bool]] = []
    cur = ""
    cur_cjk = None
    for ch in text:
        flag = _is_cjk(ch)
        if cur and flag != cur_cjk:
            segs.append((cur, bool(cur_cjk)))
            cur = ""
        cur += ch
        cur_cjk = flag
    if cur:
        segs.append((cur, bool(cur_cjk)))
    for seg, is_cjk in segs:
        font = cjk_font if is_cjk else mono_font
        _draw_text(draw, (x, y), seg, font, color, stroke)
        x += _text_w(draw, seg, font)


def _text_w(draw, text: str, font) -> float:
    """测量文本宽度，兼容 Pillow 8.0 以前没有 textlength 的版本。"""
    try:
        return draw.textlength(text, font=font)
    except AttributeError:
        pass
    try:
        return font.getlength(text)
    except AttributeError:
        pass
    try:
        return font.getsize(text)[0]
    except Exception:
        return len(text) * getattr(font, "size", 16) * 0.6


def _draw_text(draw, xy, text: str, font, fill, stroke: int = 0) -> None:
    """绘制文本，兼容不同 Pillow 版本的 stroke 支持。"""
    if stroke:
        try:
            draw.text(xy, text, font=font, fill=fill, stroke_width=stroke, stroke_fill=fill)
            return
        except TypeError:
            pass
    draw.text(xy, text, font=font, fill=fill)


def _rounded(draw, box, radius: int, fill) -> None:
    """圆角矩形，老版本 Pillow 退回直角矩形。"""
    try:
        draw.rounded_rectangle(box, radius=radius, fill=fill)
    except AttributeError:
        draw.rectangle(box, fill=fill)


def _has_visible_content(img, bg: tuple) -> bool:
    """粗检图片内容区到底有没有画出东西，避免把一张白纸发出去。

    做法：裁掉顶部装饰条和底部页脚，对内容区做灰度统计。
    纯色背景的标准差接近 0；有文字时标准差会明显变大。
    """
    try:
        from PIL import ImageStat

        w, h = img.size
        top = int(h * 0.04)
        bottom = int(h * 0.90)
        if bottom - top < 10:
            return True
        region = img.crop((0, top, w, bottom)).convert("L")
        std = ImageStat.Stat(region).stddev[0]
        return std > 6.0
    except Exception:
        return True


def _display_width(text: str) -> int:
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 0x2E80 else 1
    return width


@dataclass
class _Line:
    text: str
    size: int
    color: tuple
    bold: bool = False
    indent: int = 0
    space_before: int = 0
    mono: bool = False
    code: bool = False


@dataclass
class _Table:
    rows: list[list[str]]
    widths: list[int]
    row_heights: list[int]
    size: int
    header: bool
    col_aligns: list[str]


THEMES = {
    "light": {
        "bg": (255, 255, 255),
        "text": (31, 41, 51),
        "heading": (31, 56, 100),
        "code_bg": (244, 246, 248),
        "code_text": (55, 65, 81),
        "quote": (74, 85, 104),
        "line": (203, 213, 225),
        "table_head_bg": (46, 74, 125),
        "table_head_text": (255, 255, 255),
        "table_row_bg": (247, 250, 253),
        "table_border": (203, 213, 225),
        "body_size": 34,
        "mono_size": 27,
    },
    "dark": {
        "bg": (24, 26, 32),
        "text": (226, 232, 240),
        "heading": (147, 197, 253),
        "code_bg": (38, 41, 50),
        "code_text": (203, 213, 225),
        "quote": (148, 163, 184),
        "line": (71, 85, 105),
        "table_head_bg": (51, 65, 100),
        "table_head_text": (240, 246, 255),
        "table_row_bg": (32, 36, 44),
        "table_border": (71, 85, 105),
        "body_size": 34,
        "mono_size": 27,
    },
}

_font_cache: dict[tuple, object] = {}


def _load_font(size: int, mono: bool = False, bold: bool = False):
    key = (size, mono, bold)
    if key in _font_cache:
        return _font_cache[key]
    from PIL import ImageFont

    cand = None
    if bold and not mono:
        cand = find_bold_font()
    if cand is None:
        cand = find_mono_font() if mono else find_cjk_font()
    font = None
    if cand:
        path, idx, _ = cand
        try:
            font = ImageFont.truetype(path, size, index=idx)
        except Exception:
            try:
                font = ImageFont.truetype(path, size)
            except Exception:
                logger.warning("加载字体失败：%s", path, exc_info=True)
    if font is None:
        # 宁可报错也不生成一张全是方块的图
        raise RuntimeError(
            "未找到可用的中文字体，无法渲染中文。"
            "请在插件配置里填写「中文字体路径」，例如 /system/fonts/NotoSansCJK-Regular.ttc"
        )
    _font_cache[key] = font
    return font


def _wrap(text: str, font, max_width: int, draw) -> list[str]:
    """按像素宽度折行，兼容中英文混排。"""
    lines: list[str] = []
    for raw in (text or "").replace("\t", "    ").split("\n"):
        if not raw:
            lines.append("")
            continue
        cur = ""
        for ch in raw:
            test = cur + ch
            if _text_w(draw, test, font) <= max_width or not cur:
                cur = test
                continue
            break_at = cur.rfind(" ")
            if ch.isascii() and ch.isalnum() and break_at > len(cur) * 0.5:
                lines.append(cur[:break_at])
                cur = cur[break_at + 1 :] + ch
            elif ch in _NO_LINE_START and len(cur) > 1:
                cur = cur + ch
                lines.append(cur)
                cur = ""
            elif cur[-1] in _NO_LINE_END and len(cur) > 1:
                lines.append(cur[:-1])
                cur = cur[-1] + ch
            else:
                lines.append(cur)
                cur = ch
        lines.append(cur)
    return lines


def _plan_table(block: Block, draw, theme: dict, content_w: int) -> _Table | None:
    rows: list[list[str]] = []
    if block.header:
        rows.append(["".join(i.text for i in c) for c in block.header])
    rows.extend([["".join(i.text for i in c) for c in r] for r in block.rows])
    if not rows:
        return None
    ncols = max(len(r) for r in rows)
    for r in rows:
        while len(r) < ncols:
            r.append("")

    size = max(theme["body_size"] - 8, 20)
    font = _load_font(size)
    pad_x, pad_y = 14, 12
    min_col = 110

    weights = []
    for c in range(ncols):
        longest = max(_display_width(rows[r][c]) for r in range(len(rows)))
        weights.append(max(min(longest, 26), 5))
    total_w = sum(weights)
    widths = [max(min_col, int(content_w * w / total_w)) for w in weights]
    over = sum(widths) - content_w
    if over > 0:
        flex = [w for w in widths if w > min_col]
        shrink_total = sum(flex) or 1
        widths = [w - int(over * (w / shrink_total)) if w > min_col else w for w in widths]
    widths[-1] += content_w - sum(widths)

    line_h = int(size * 1.55)
    row_heights = []
    for row in rows:
        max_lines = 1
        for c in range(ncols):
            wrapped = _wrap(row[c], font, widths[c] - pad_x * 2, draw)
            max_lines = max(max_lines, len(wrapped))
        row_heights.append(max_lines * line_h + pad_y * 2)

    return _Table(
        rows=rows,
        widths=widths,
        row_heights=row_heights,
        size=size,
        header=bool(block.header),
        col_aligns=block.aligns or ["left"] * ncols,
    )


def _block_to_items(block: Block, draw, theme: dict, content_w: int) -> list:
    items: list = []
    body_size = theme["body_size"]

    if block.kind == "heading":
        sizes = {1: 52, 2: 44, 3: 38, 4: 34, 5: 32, 6: 30}
        size = sizes.get(min(block.level, 6), 32)
        text = "".join(i.text for i in block.inlines)
        font = _load_font(size, bold=True)
        for i, ln in enumerate(_wrap(text, font, content_w, draw)):
            items.append(
                {
                    "t": "line",
                    "h": int(size * 1.7),
                    "line": _Line(
                        ln, size, theme["heading"], bold=True, space_before=26 if i == 0 else 0
                    ),
                }
            )
        items.append({"t": "space", "h": int(size * 0.5)})
    elif block.kind == "para":
        text = "".join(i.text for i in block.inlines)
        font = _load_font(body_size)
        for i, ln in enumerate(_wrap(text, font, content_w, draw)):
            items.append(
                {
                    "t": "line",
                    "h": int(body_size * 1.74),
                    "line": _Line(ln, body_size, theme["text"], space_before=10 if i == 0 else 0),
                }
            )
    elif block.kind == "list":
        for idx, item in enumerate(block.items):
            mark = f"{block.start + idx}. " if block.ordered else "•  "
            text = mark + "".join(i.text for i in item)
            font = _load_font(body_size)
            indent = 38 * block.indent
            wrapped = _wrap(text, font, content_w - indent, draw)
            for j, ln in enumerate(wrapped):
                items.append(
                    {
                        "t": "line",
                        "h": int(body_size * 1.74),
                        "line": _Line(
                            ln,
                            body_size,
                            theme["text"],
                            indent=indent,
                            space_before=10 if j == 0 else 0,
                        ),
                    }
                )
        items.append({"t": "space", "h": 8})
    elif block.kind == "code":
        size = theme["mono_size"]
        font = _load_font(size, mono=True)
        for i, ln in enumerate(_wrap(block.text, font, content_w - 44, draw)):
            items.append(
                {
                    "t": "line",
                    "h": int(size * 1.6),
                    "line": _Line(
                        ln,
                        size,
                        theme["code_text"],
                        indent=22,
                        space_before=14 if i == 0 else 0,
                        mono=True,
                        code=True,
                    ),
                }
            )
        items.append({"t": "space", "h": 16})
    elif block.kind == "table":
        table = _plan_table(block, draw, theme, content_w)
        if table:
            items.append({"t": "table", "h": sum(table.row_heights), "table": table})
            items.append({"t": "space", "h": 16})
    elif block.kind == "quote":
        text = "".join(i.text for i in block.inlines)
        font = _load_font(body_size)
        for i, ln in enumerate(_wrap(text, font, content_w - 52, draw)):
            items.append(
                {
                    "t": "line",
                    "h": int(body_size * 1.7),
                    "line": _Line(
                        ("▍  " + ln) if i == 0 else ("    " + ln),
                        body_size,
                        theme["quote"],
                        space_before=14 if i == 0 else 0,
                    ),
                }
            )
        items.append({"t": "space", "h": 8})
    elif block.kind == "hr":
        items.append({"t": "hr", "h": 40})
    elif block.kind == "image":
        items.append(
            {
                "t": "line",
                "h": int((body_size - 6) * 1.7),
                "line": _Line(
                    f"[图片] {block.text}", body_size - 6, theme["quote"], space_before=10
                ),
            }
        )
    return items


def _draw_table(draw, table: _Table, x: int, y: int, theme: dict, real_bold: bool = True) -> int:
    font = _load_font(table.size)
    head_font = _load_font(table.size, bold=True)
    pad_x, pad_y = 14, 12
    line_h = int(table.size * 1.55)
    total_w = sum(table.widths)
    border = theme["table_border"]

    if table.header:
        draw.rectangle([x, y, x + total_w, y + table.row_heights[0]], fill=theme["table_head_bg"])
    first_data = 1 if table.header else 0
    for r_idx in range(first_data, len(table.rows)):
        if (r_idx - first_data) % 2 == 1:
            top = y + sum(table.row_heights[:r_idx])
            draw.rectangle(
                [x, top, x + total_w, top + table.row_heights[r_idx]],
                fill=theme["table_row_bg"],
            )

    cy = y
    for r_idx, row in enumerate(table.rows):
        cx = x
        is_head = table.header and r_idx == 0
        cell_font = head_font if is_head else font
        for c_idx, text in enumerate(row):
            width = table.widths[c_idx]
            wrapped = _wrap(text, cell_font, width - pad_x * 2, draw)
            ty = cy + pad_y
            align = table.col_aligns[c_idx] if c_idx < len(table.col_aligns) else "left"
            for ln in wrapped:
                tw = _text_w(draw, ln, cell_font)
                if align == "center":
                    tx = cx + (width - tw) / 2
                elif align == "right":
                    tx = cx + width - pad_x - tw
                else:
                    tx = cx + pad_x
                stroke = 1 if (is_head and not real_bold) else 0
                _draw_text(
                    draw,
                    (tx, ty),
                    ln,
                    cell_font,
                    theme["table_head_text"] if is_head else theme["text"],
                    stroke,
                )
                ty += line_h
            cx += width
        cy += table.row_heights[r_idx]

    total_h = cy - y
    cy = y
    for h in table.row_heights:
        draw.line([(x, cy), (x + total_w, cy)], fill=border, width=2)
        cy += h
    draw.line([(x, cy), (x + total_w, cy)], fill=border, width=2)
    cx = x
    for width in table.widths:
        draw.line([(cx, y), (cx, y + total_h)], fill=border, width=2)
        cx += width
    draw.line([(cx, y), (cx, y + total_h)], fill=border, width=2)
    return total_h


def render_text_image(
    blocks: list[Block],
    out_path: Path,
    title: str = "",
    theme_name: str = "light",
    width: int = PAGE_W,
    footer: str = "由 AstrBot 生成",
    page_h_limit: int | None = None,
    fixed_height: bool = False,
) -> list[Path]:
    """渲染为图片，返回生成的图片路径列表（超长会分页）。"""
    from PIL import Image, ImageDraw

    theme = dict(THEMES.get(theme_name, THEMES["light"]))
    width = max(480, min(int(width or PAGE_W), 2160))
    scale = width / PAGE_W
    theme["body_size"] = max(22, int(theme["body_size"] * scale))
    theme["mono_size"] = max(18, int(theme["mono_size"] * scale))
    pad = max(28, int(PAD * scale))
    content_w = width - pad * 2

    probe = Image.new("RGB", (width, 100), theme["bg"])
    pdraw = ImageDraw.Draw(probe)

    items: list = []
    if title:
        size = max(30, int(52 * scale))
        font = _load_font(size, bold=True)
        for ln in _wrap(title, font, content_w, pdraw):
            items.append(
                {
                    "t": "line",
                    "h": int(size * 1.62),
                    "line": _Line(ln, size, theme["heading"], bold=True),
                }
            )
        items.append({"t": "hr", "h": int(38 * scale)})

    for block in blocks:
        items.extend(_block_to_items(block, pdraw, theme, content_w))

    if not items:
        items = [
            {
                "t": "line",
                "h": 80,
                "line": _Line("（内容为空）", theme["body_size"], theme["text"]),
            }
        ]

    header_h = max(6, int(8 * scale))
    footer_h = max(64, int(78 * scale))

    limit = int(page_h_limit) if page_h_limit else MAX_HEIGHT
    pages: list[list] = []
    current: list = []
    used = pad + header_h + footer_h
    for item in items:
        h = item["h"]
        if used + h > limit and current:
            pages.append(current)
            current = []
            used = pad + header_h + footer_h
        current.append(item)
        used += h
    if current:
        pages.append(current)

    real_bold = find_bold_font() is not None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    results: list[Path] = []
    for page_idx, page in enumerate(pages):
        # ---- 先布局：确定每个元素在画布上的 y 坐标
        layout: list[tuple[dict, int]] = []
        y = pad + header_h
        for item in page:
            layout.append((item, y))
            y += item["h"] + (2 if item["t"] == "table" else 0)
        content_bottom = y

        img_h = max(int(320 * scale), content_bottom + pad + footer_h)
        if fixed_height and page_h_limit:
            img_h = max(img_h, int(page_h_limit))
        img = Image.new("RGB", (width, img_h), theme["bg"])
        draw = ImageDraw.Draw(img)
        draw.rectangle([0, 0, width, header_h], fill=theme["heading"])

        # ---- 先铺代码块底色，避免圆角矩形盖住文字
        group_start = None
        group_bottom = 0
        for item, iy in layout:
            is_code = item["t"] == "line" and item["line"].code
            if is_code:
                if group_start is None:
                    group_start = iy + item["line"].space_before - 6
                group_bottom = iy + item["h"] + 10
            elif group_start is not None:
                _rounded(
                    draw,
                    [pad - 6, group_start, width - pad + 6, group_bottom],
                    10,
                    theme["code_bg"],
                )
                group_start = None
        if group_start is not None:
            _rounded(
                draw,
                [pad - 6, group_start, width - pad + 6, group_bottom],
                10,
                theme["code_bg"],
            )

        # ---- 再绘制内容
        for item, iy in layout:
            kind = item["t"]
            if kind == "space":
                continue
            if kind == "hr":
                draw.line(
                    [(pad, iy + item["h"] // 2), (width - pad, iy + item["h"] // 2)],
                    fill=theme["line"],
                    width=2,
                )
                continue
            if kind == "table":
                _draw_table(draw, item["table"], pad, iy, theme, real_bold)
                continue
            line: _Line = item["line"]
            if not line.text:
                continue
            stroke = 1 if (line.bold and not real_bold) else 0
            if line.mono:
                _draw_mixed(
                    draw,
                    pad + line.indent,
                    iy + line.space_before,
                    line.text,
                    line.size,
                    line.color,
                    line.bold,
                    stroke,
                )
                continue
            font = _load_font(line.size, mono=False, bold=line.bold)
            _draw_text(
                draw,
                (pad + line.indent, iy + line.space_before),
                line.text,
                font,
                line.color,
                stroke,
            )

        foot = footer if len(pages) == 1 else f"{footer} · {page_idx + 1}/{len(pages)}"
        ffont = _load_font(max(18, int(21 * scale)))
        fw = _text_w(draw, foot, ffont)
        _draw_text(
            draw,
            ((width - fw) / 2, img.height - footer_h + 10),
            foot,
            ffont,
            theme["quote"],
        )

        if not _has_visible_content(img, theme["bg"]):
            raise RuntimeError(
                "渲染结果为空（画布上看不到任何文字），通常是字体无法正确绘制汉字。"
                "请发送 /文件自检 查看字体状态。"
            )

        target = out_path
        if page_idx:
            target = out_path.with_name(f"{out_path.stem}_{page_idx + 1}{out_path.suffix}")
        results.append(target)
        ext = target.suffix.lower()
        if ext == ".ico":
            img.save(target, sizes=[(256, 256)])
        elif ext in {".jpg", ".jpeg", ".webp"}:
            img.save(target, quality=92)
        else:
            img.save(target)
    return results
