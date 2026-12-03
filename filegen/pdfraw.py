"""纯标准库 PDF 生成器（不依赖 Pillow / reportlab）。

用途：当环境里 Pillow 或 reportlab 不可用时，仍然能产出结构合法、中文正常的 PDF。
做法是解析 TrueType 字体（cmap / hmtx / head / hhea），把字体以
CIDFontType2 + Identity-H 的方式嵌入 PDF，文本用字形编号（GID）绘制。

局限：
- 不做子集化，PDF 体积约等于字体本身大小
- 只支持文字排版（标题/段落/列表/代码/引用/分隔线），表格降级为文本行
- 不做花哨的配色（保留标题色和层级）
"""

from __future__ import annotations

import struct
from pathlib import Path

from .caps import STRUCTURED  # noqa: F401  (保持包内导入顺序)
from .fonts import BUNDLED_FONT, find_cjk_font
from .model import Block

from astrbot.api import logger  # 上架规则：logger 只能从 astrbot.api 导入

PAGE_W = 595.28
PAGE_H = 841.89
MARGIN = 51.0
TEXT_W = PAGE_W - MARGIN * 2
TOP = PAGE_H - MARGIN
BOTTOM = MARGIN + 24


# ---------------------------------------------------------------- TrueType 解析


class TrueTypeFont:
    """只解析排版需要的几张表。"""

    def __init__(self, path: str) -> None:
        self.path = path
        self.data = Path(path).read_bytes()
        self.tables = self._read_tables()
        if "head" not in self.tables:
            raise ValueError("不是有效的 TrueType 字体：缺少 head 表")

        head = self.tables["head"][0]
        self.units_per_em = struct.unpack(">H", self.data[head + 18 : head + 20])[0] or 1000
        self.x_min, self.y_min, self.x_max, self.y_max = struct.unpack(
            ">4h", self.data[head + 36 : head + 44]
        )
        self.index_to_loc = struct.unpack(">h", self.data[head + 50 : head + 52])[0]

        hhea = self.tables["hhea"][0]
        self.ascent = struct.unpack(">h", self.data[hhea + 4 : hhea + 6])[0]
        self.descent = struct.unpack(">h", self.data[hhea + 6 : hhea + 8])[0]
        self.num_hmetrics = struct.unpack(">H", self.data[hhea + 34 : hhea + 36])[0]

        maxp = self.tables["maxp"][0]
        self.num_glyphs = struct.unpack(">H", self.data[maxp + 4 : maxp + 6])[0]

        self.cmap = self._read_cmap()
        self.widths = self._read_hmtx()

    def _read_tables(self) -> dict[str, tuple[int, int]]:
        if len(self.data) < 12:
            raise ValueError("字体文件过小")
        num_tables = struct.unpack(">H", self.data[4:6])[0]
        out: dict[str, tuple[int, int]] = {}
        off = 12
        for _ in range(num_tables):
            if off + 16 > len(self.data):
                break
            tag, _chk, offset, length = struct.unpack(">4sIII", self.data[off : off + 16])
            out[tag.decode("latin-1")] = (offset, length)
            off += 16
        return out

    def _read_cmap(self) -> dict[int, int]:
        if "cmap" not in self.tables:
            raise ValueError("字体缺少 cmap 表")
        base = self.tables["cmap"][0]
        _ver, n = struct.unpack(">HH", self.data[base : base + 4])
        best: tuple[int, int] | None = None
        for i in range(n):
            pid, eid, off = struct.unpack(">HHI", self.data[base + 4 + i * 8 : base + 4 + i * 8 + 8])
            sub = base + off
            fmt = struct.unpack(">H", self.data[sub : sub + 2])[0]
            score = 0
            if fmt == 12:
                score = 3
            elif fmt == 4:
                score = 2
            elif fmt == 6:
                score = 1
            if score and (best is None or score > best[0]):
                best = (score, sub)
        if best is None:
            raise ValueError("字体没有可用的 Unicode cmap 子表")

        sub = best[1]
        fmt = struct.unpack(">H", self.data[sub : sub + 2])[0]
        if fmt == 4:
            return self._cmap4(sub)
        if fmt == 12:
            return self._cmap12(sub)
        return self._cmap6(sub)

    def _cmap4(self, off: int) -> dict[int, int]:
        seg_x2 = struct.unpack(">H", self.data[off + 6 : off + 8])[0]
        seg = seg_x2 // 2
        end_base = off + 14
        start_base = end_base + seg * 2 + 2
        delta_base = start_base + seg * 2
        range_base = delta_base + seg * 2

        mapping: dict[int, int] = {}
        for i in range(seg):
            end = struct.unpack(">H", self.data[end_base + i * 2 : end_base + i * 2 + 2])[0]
            start = struct.unpack(">H", self.data[start_base + i * 2 : start_base + i * 2 + 2])[0]
            delta = struct.unpack(">h", self.data[delta_base + i * 2 : delta_base + i * 2 + 2])[0]
            ro_pos = range_base + i * 2
            ro = struct.unpack(">H", self.data[ro_pos : ro_pos + 2])[0]
            if start > end:
                continue
            for code in range(start, min(end, 0xFFFF) + 1):
                if code == 0xFFFF:
                    continue
                if ro == 0:
                    gid = (code + delta) & 0xFFFF
                else:
                    addr = ro_pos + ro + (code - start) * 2
                    if addr + 2 > len(self.data):
                        continue
                    gid = struct.unpack(">H", self.data[addr : addr + 2])[0]
                    if gid:
                        gid = (gid + delta) & 0xFFFF
                if gid:
                    mapping[code] = gid
        return mapping

    def _cmap12(self, off: int) -> dict[int, int]:
        n_groups = struct.unpack(">I", self.data[off + 12 : off + 16])[0]
        mapping: dict[int, int] = {}
        pos = off + 16
        for _ in range(n_groups):
            start, end, start_gid = struct.unpack(">III", self.data[pos : pos + 12])
            pos += 12
            for code in range(start, end + 1):
                mapping[code] = start_gid + (code - start)
        return mapping

    def _cmap6(self, off: int) -> dict[int, int]:
        first, count = struct.unpack(">HH", self.data[off + 6 : off + 10])
        mapping: dict[int, int] = {}
        for i in range(count):
            gid = struct.unpack(">H", self.data[off + 10 + i * 2 : off + 10 + i * 2 + 2])[0]
            if gid:
                mapping[first + i] = gid
        return mapping

    def _read_hmtx(self) -> list[int]:
        if "hmtx" not in self.tables:
            return [self.units_per_em] * self.num_glyphs
        base = self.tables["hmtx"][0]
        widths: list[int] = []
        last = self.units_per_em // 2
        for i in range(self.num_glyphs):
            if i < self.num_hmetrics:
                pos = base + i * 4
                if pos + 2 > len(self.data):
                    widths.append(last)
                    continue
                last = struct.unpack(">H", self.data[pos : pos + 2])[0]
            widths.append(last)
        return widths

    # ---- 供排版使用

    def gid(self, ch: str) -> int:
        return self.cmap.get(ord(ch), 0)

    def advance(self, ch: str) -> int:
        gid = self.gid(ch)
        if 0 <= gid < len(self.widths):
            return self.widths[gid]
        return self.units_per_em // 2

    def text_width(self, text: str, size: float) -> float:
        return sum(self.advance(ch) for ch in text) * size / self.units_per_em

    def encode(self, text: str) -> bytes:
        """把文本转成 Identity-H 的 2 字节 GID 序列。"""
        out = bytearray()
        for ch in text:
            gid = self.gid(ch)
            out += struct.pack(">H", gid & 0xFFFF)
        return bytes(out)


# ---------------------------------------------------------------- PDF 写出


class _Pdf:
    def __init__(self) -> None:
        self.objects: list[bytes] = []

    def reserve(self) -> int:
        self.objects.append(b"")
        return len(self.objects)

    def set(self, num: int, body: bytes) -> None:
        self.objects[num - 1] = body

    def add(self, body: bytes) -> int:
        self.objects.append(body)
        return len(self.objects)

    def add_stream(self, data: bytes, extra: str = "") -> int:
        body = (
            f"<< /Length {len(data)} {extra}>>\nstream\n".encode()
            + data
            + b"\nendstream"
        )
        return self.add(body)

    def write(self, path: Path, root: int) -> int:
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for idx, body in enumerate(self.objects, 1):
            offsets.append(len(out))
            out += f"{idx} 0 obj\n".encode() + body + b"\nendobj\n"
        xref_pos = len(out)
        out += f"xref\n0 {len(self.objects) + 1}\n".encode()
        out += b"0000000000 65535 f \n"
        for off in offsets[1:]:
            out += f"{off:010d} 00000 n \n".encode()
        out += (
            f"trailer\n<< /Size {len(self.objects) + 1} /Root {root} 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes(out))
        return path.stat().st_size


# ---------------------------------------------------------------- 排版


class _Canvas:
    def __init__(self, font: TrueTypeFont) -> None:
        self.font = font
        self.pages: list[list[str]] = [[]]
        self.y = TOP
        self.used_gids: set[int] = set()

    def new_page(self) -> None:
        self.pages.append([])
        self.y = TOP

    def ensure(self, height: float) -> None:
        if self.y - height < BOTTOM:
            self.new_page()

    def draw(self, text: str, size: float, x: float, color: str = "0 0 0") -> None:
        if not text:
            return
        enc = self.font.encode(text)
        self.used_gids.update(
            struct.unpack(">H", enc[i : i + 2])[0] for i in range(0, len(enc), 2)
        )
        hex_str = enc.hex().upper()
        y = self.y
        self.pages[-1].append(
            f"BT {color} rg /F1 {size:.2f} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm <{hex_str}> Tj ET"
        )

    def wrap(self, text: str, size: float, width: float) -> list[str]:
        lines: list[str] = []
        for raw in text.split("\n"):
            if not raw:
                lines.append("")
                continue
            cur = ""
            for ch in raw:
                if self.font.text_width(cur + ch, size) <= width or not cur:
                    cur += ch
                else:
                    lines.append(cur)
                    cur = ch
            lines.append(cur)
        return lines

    def paragraph(
        self,
        text: str,
        size: float,
        color: str,
        leading: float,
        indent: float = 0.0,
        space_before: float = 0.0,
    ) -> None:
        if space_before:
            self.y -= space_before
        for line in self.wrap(text, size, TEXT_W - indent):
            self.ensure(leading)
            self.draw(line, size, MARGIN + indent, color)
            self.y -= leading

def _block_lines(block: Block) -> list[tuple[str, str]]:
    """把块转成 (文本, 类型) 列表。"""
    out: list[tuple[str, str]] = []
    if block.kind == "heading":
        out.append(("".join(i.text for i in block.inlines), f"h{min(block.level, 6)}"))
    elif block.kind == "para":
        out.append(("".join(i.text for i in block.inlines), "p"))
    elif block.kind == "list":
        for idx, item in enumerate(block.items):
            mark = f"{block.start + idx}. " if block.ordered else "• "
            out.append(("  " * block.indent + mark + "".join(i.text for i in item), "li"))
    elif block.kind == "code":
        out.append((block.text, "code"))
    elif block.kind == "quote":
        out.append(("▍ " + "".join(i.text for i in block.inlines), "q"))
    elif block.kind == "table":
        rows = []
        if block.header:
            rows.append(["".join(i.text for i in c) for c in block.header])
        rows.extend([["".join(i.text for i in c) for c in r] for r in block.rows])
        for row in rows:
            out.append((" | ".join(row), "t"))
    elif block.kind == "hr":
        out.append(("─" * 40, "hr"))
    elif block.kind == "image":
        out.append((f"[图片] {block.text} {block.url}", "p"))
    return out


def build_raw_pdf(blocks: list[Block], path: Path, title: str = "") -> int:
    """纯标准库生成 PDF，返回文件大小。"""
    font_path = BUNDLED_FONT
    if not Path(font_path).is_file():
        cand = find_cjk_font()
        if cand and str(cand[0]).lower().endswith((".ttf", ".otf")):
            font_path = cand[0]
        else:
            raise RuntimeError("没有可用于纯标准库 PDF 的 TrueType 字体")

    font = TrueTypeFont(font_path)

    # ---- 排版
    canvas = _Canvas(font)
    style = {
        "h1": (18.0, "0.12 0.22 0.39", 28.0, 14.0),
        "h2": (15.0, "0.18 0.29 0.49", 24.0, 12.0),
        "h3": (13.0, "0.23 0.35 0.55", 21.0, 10.0),
        "h4": (12.0, "0.29 0.37 0.47", 19.0, 8.0),
        "h5": (11.5, "0.29 0.37 0.47", 18.0, 8.0),
        "h6": (11.0, "0.35 0.42 0.48", 18.0, 8.0),
        "p": (10.5, "0.12 0.16 0.20", 18.0, 6.0),
        "li": (10.5, "0.12 0.16 0.20", 17.0, 3.0),
        "q": (10.0, "0.29 0.33 0.41", 17.0, 8.0),
        "t": (9.0, "0.12 0.16 0.20", 14.0, 1.0),
        "hr": (9.0, "0.80 0.84 0.88", 14.0, 10.0),
        "code": (9.0, "0.22 0.25 0.32", 13.0, 2.0),
    }

    if title:
        canvas.paragraph(title, 20.0, "0.12 0.22 0.39", 30.0, space_before=0)
        canvas.y -= 6
        canvas.paragraph("─" * 46, 9.0, "0.82 0.86 0.90", 14.0)

    for block in blocks:
        for text, kind in _block_lines(block):
            size, color, leading, before = style.get(kind, style["p"])
            indent = 18.0 if kind == "code" else 0.0
            if kind == "code":
                for line in text.split("\n"):
                    canvas.paragraph(line or " ", size, color, leading, indent, 0)
            else:
                canvas.paragraph(text.replace("\t", "    "), size, color, leading, indent, before)

    if not canvas.pages[0] and len(canvas.pages) == 1:
        canvas.paragraph("（内容为空）", 10.5, "0.5 0.5 0.5", 18.0)

    # ---- 组装 PDF
    pdf = _Pdf()
    catalog_num = pdf.reserve()
    pages_num = pdf.reserve()

    # 字体链
    font_num = pdf.reserve()
    cid_num = pdf.reserve()
    desc_num = pdf.reserve()

    # 只嵌入实际用到的字形，PDF 体积能小一个数量级
    try:
        ttf_bytes = subset_font_bytes(font, canvas.used_gids)
        logger.info(
            "[PDF] 字体子集化：%d KB -> %d KB（%d 个字形）",
            len(font.data) // 1024,
            len(ttf_bytes) // 1024,
            len(canvas.used_gids),
        )
    except Exception:
        logger.warning("字体子集化失败，改用完整字体", exc_info=True)
        ttf_bytes = font.data
    scale = 1000.0 / font.units_per_em

    # 只给实际用到的字形列宽度，PDF 更小
    width_parts: list[str] = []
    for gid in sorted(canvas.used_gids):
        adv = font.widths[gid] if gid < len(font.widths) else font.units_per_em // 2
        width_parts.append(f"{gid} [{max(0, int(round(adv * scale)))}]")
    w_array = " ".join(width_parts) if width_parts else ""

    # GID -> Unicode 反查，用于 ToUnicode（让 PDF 文字可复制、可搜索）
    gid_to_uni: dict[int, int] = {}
    for code, gid in font.cmap.items():
        if gid not in gid_to_uni:
            gid_to_uni[gid] = code
    bf_entries = []
    for gid in sorted(canvas.used_gids):
        uni = gid_to_uni.get(gid)
        if uni is None or uni > 0xFFFF:
            continue
        bf_entries.append(f"<{gid:04X}> <{uni:04X}>")

    cmap_lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]
    for i in range(0, len(bf_entries), 100):
        chunk = bf_entries[i : i + 100]
        cmap_lines.append(f"{len(chunk)} beginbfchar")
        cmap_lines.extend(chunk)
        cmap_lines.append("endbfchar")
    cmap_lines.extend(
        ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
    )
    tounicode_data = "\n".join(cmap_lines).encode("latin-1", "replace")

    file_num = pdf.add_stream(
        ttf_bytes,
        f"/Length1 {len(ttf_bytes)} ",
    )
    tounicode_num = pdf.add_stream(tounicode_data)

    pdf.set(
        desc_num,
        (
            f"<< /Type /FontDescriptor /FontName /WQYSub /Flags 4 "
            f"/FontBBox [{font.x_min} {font.y_min} {font.x_max} {font.y_max}] "
            f"/ItalicAngle 0 /Ascent {font.ascent} /Descent {font.descent} "
            f"/CapHeight {int(font.ascent * 0.7)} /StemV 80 "
            f"/FontFile2 {file_num} 0 R >>"
        ).encode(),
    )

    pdf.set(
        cid_num,
        (
            f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /WQYSub "
            f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
            f"/FontDescriptor {desc_num} 0 R /DW 1000 /W [{w_array}] "
            f"/CIDToGIDMap /Identity >>"
        ).encode(),
    )

    pdf.set(
        font_num,
        (
            f"<< /Type /Font /Subtype /Type0 /BaseFont /WQYSub "
            f"/Encoding /Identity-H /DescendantFonts [{cid_num} 0 R] "
            f"/ToUnicode {tounicode_num} 0 R >>"
        ).encode(),
    )

    # 页面
    page_nums: list[int] = []
    for commands in canvas.pages:
        stream = "\n".join(commands).encode("latin-1", "replace")
        content_num = pdf.add_stream(stream)
        page_num = pdf.add(
            (
                f"<< /Type /Page /Parent {pages_num} 0 R "
                f"/MediaBox [0 0 {PAGE_W:.2f} {PAGE_H:.2f}] "
                f"/Resources << /Font << /F1 {font_num} 0 R >> >> "
                f"/Contents {content_num} 0 R >>"
            ).encode()
        )
        page_nums.append(page_num)

    pdf.set(
        pages_num,
        (
            f"<< /Type /Pages /Kids [{' '.join(f'{n} 0 R' for n in page_nums)}] "
            f"/Count {len(page_nums)} >>"
        ).encode(),
    )
    pdf.set(catalog_num, f"<< /Type /Catalog /Pages {pages_num} 0 R >>".encode())

    size = pdf.write(path, catalog_num)
    logger.info("[PDF] 纯标准库生成完成：%d 页，%d 字节", len(page_nums), size)
    return size


# ---------------------------------------------------------------- 字体子集化

# PDF 嵌入只需要这些表，其余（OpenType 布局 / 垂直度量 / hinting）可丢
_KEEP_TABLES = ("head", "hhea", "maxp", "hmtx", "cmap", "glyf", "loca", "name", "post", "OS/2")


def _table_checksum(data: bytes) -> int:
    if len(data) % 4:
        data += b"\x00" * (4 - len(data) % 4)
    total = 0
    for i in range(0, len(data), 4):
        total = (total + struct.unpack(">I", data[i : i + 4])[0]) & 0xFFFFFFFF
    return total


def _glyph_range(font: TrueTypeFont, gid: int) -> tuple[int, int]:
    base, _length = font.tables["loca"]
    data = font.data
    if font.index_to_loc == 0:
        start = struct.unpack(">H", data[base + gid * 2 : base + gid * 2 + 2])[0] * 2
        end = struct.unpack(">H", data[base + (gid + 1) * 2 : base + (gid + 1) * 2 + 2])[0] * 2
    else:
        start = struct.unpack(">I", data[base + gid * 4 : base + gid * 4 + 4])[0]
        end = struct.unpack(">I", data[base + (gid + 1) * 4 : base + (gid + 1) * 4 + 4])[0]
    return start, end


def _glyph_bytes(font: TrueTypeFont, gid: int) -> bytes:
    glyf_off, glyf_len = font.tables["glyf"]
    start, end = _glyph_range(font, gid)
    if end <= start:
        return b""
    end = min(end, glyf_len)
    return font.data[glyf_off + start : glyf_off + end]


def _component_gids(glyph: bytes) -> list[int]:
    """解析复合字形的组件字形编号。"""
    if len(glyph) < 10:
        return []
    contours = struct.unpack(">h", glyph[:2])[0]
    if contours >= 0:
        return []
    out: list[int] = []
    pos = 10
    while pos + 4 <= len(glyph):
        flags, gid = struct.unpack(">HH", glyph[pos : pos + 4])
        pos += 4
        out.append(gid)
        # 参数长度
        pos += 4 if flags & 0x0001 else 2
        if flags & 0x0008:
            pos += 2
        elif flags & 0x0040:
            pos += 4
        elif flags & 0x0080:
            pos += 8
        if not flags & 0x0020:
            break
    return out


def subset_font_bytes(font: TrueTypeFont, used_gids: set[int]) -> bytes:
    """只保留用到的字形轮廓，重建一份小的 TTF。

    GID 保持不变（不重排），这样 hmtx / cmap 可以原样复用，
    未用到的字形在 glyf 里留空、loca 指向同一位置。
    """
    if not used_gids:
        used_gids = {0}

    # 递归收集复合字形依赖
    keep: set[int] = set()
    stack = [g for g in used_gids if 0 <= g < font.num_glyphs]
    while stack:
        gid = stack.pop()
        if gid in keep:
            continue
        keep.add(gid)
        for comp in _component_gids(_glyph_bytes(font, gid)):
            if 0 <= comp < font.num_glyphs and comp not in keep:
                stack.append(comp)
    keep.add(0)

    # 重建 glyf / loca（保持 GID 序号不变）
    new_glyf = bytearray()
    offsets: list[int] = []
    for gid in range(font.num_glyphs):
        offsets.append(len(new_glyf))
        if gid in keep:
            data = _glyph_bytes(font, gid)
            if len(data) % 4:
                data += b"\x00" * (4 - len(data) % 4)
            new_glyf += data
    offsets.append(len(new_glyf))

    use_short = len(new_glyf) < 0x20000
    if use_short:
        loca_data = b"".join(struct.pack(">H", min(off // 2, 0xFFFF)) for off in offsets)
        index_to_loc = 0
    else:
        loca_data = b"".join(struct.pack(">I", off) for off in offsets)
        index_to_loc = 1

    tables: dict[str, bytes] = {}
    for tag in _KEEP_TABLES:
        if tag in ("glyf", "loca"):
            continue
        if tag not in font.tables:
            continue
        off, length = font.tables[tag]
        tables[tag] = font.data[off : off + length]
    tables["glyf"] = bytes(new_glyf)
    tables["loca"] = loca_data

    head = bytearray(tables["head"])
    struct.pack_into(">h", head, 50, index_to_loc)
    struct.pack_into(">I", head, 8, 0)  # checkSumAdjustment 占位
    tables["head"] = bytes(head)

    tags = sorted(tables)
    num = len(tags)
    entry_selector = max(0, (num).bit_length() - 1)
    search_range = (2 ** entry_selector) * 16
    range_shift = num * 16 - search_range

    header = struct.pack(">IHHHH", 0x00010000, num, search_range, entry_selector, range_shift)
    offset = 12 + num * 16
    records = b""
    body = b""
    for tag in tags:
        data = tables[tag]
        records += struct.pack(">4sIII", tag.encode("latin-1"), _table_checksum(data), offset, len(data))
        padded = data + b"\x00" * ((4 - len(data) % 4) % 4)
        body += padded
        offset += len(padded)

    return header + records + body
