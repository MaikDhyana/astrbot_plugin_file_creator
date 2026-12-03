"""轻量 Markdown 解析器。

只覆盖聊天场景里真正会被用到的语法：标题、段落、列表、表格、代码块、
引用、水平线、图片。刻意不引入第三方 markdown 库，保证在手机上零依赖可用。
"""

from __future__ import annotations

import re

from .model import Block, Inline

# 行内标记：加粗、斜体、删除线、行内代码、链接
_INLINE_RE = re.compile(
    r"(?P<bold>\*\*(?P<b1>.+?)\*\*)"
    r"|(?P<italic>(?<![\w*])\*(?P<i1>[^*\n]+?)\*(?![\w*]))"
    r"|(?P<strike>~~(?P<s1>.+?)~~)"
    r"|(?P<code>`(?P<c1>[^`\n]+?)`)"
    r"|(?P<link>\[(?P<l1>[^\]\n]*)\]\((?P<l2>[^)\s]*)\))"
)

_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*)$")
_ULIST_RE = re.compile(r"^(\s*)([-*+])\s+(.*)$")
_OLIST_RE = re.compile(r"^(\s*)(\d{1,9})[.)]\s+(.*)$")
_QUOTE_RE = re.compile(r"^\s{0,3}>\s?(.*)$")
_IMAGE_RE = re.compile(r"^\s*!\[([^\]]*)\]\(([^)\s]+)\)\s*$")
_HR_RE = re.compile(r"^\s{0,3}([-*_])(?:\s*\1){2,}\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)+\|?\s*$")
_FENCE_RE = re.compile(r"^\s*(```+|~~~+)\s*([\w+#.-]*)\s*$")


def _merge(inlines: list[Inline]) -> list[Inline]:
    """合并相邻同样式片段，减少 run 数量。"""
    out: list[Inline] = []
    for item in inlines:
        if not item.text:
            continue
        if out and (out[-1].bold, out[-1].italic, out[-1].code, out[-1].strike, out[-1].link) == (
            item.bold,
            item.italic,
            item.code,
            item.strike,
            item.link,
        ):
            out[-1].text += item.text
        else:
            out.append(item)
    return out


def parse_inline(text: str, base: Inline | None = None) -> list[Inline]:
    """把一行文本解析为带样式的片段。"""
    if not text:
        return []
    bold = base.bold if base else False
    italic = base.italic if base else False
    strike = base.strike if base else False
    link = base.link if base else None
    code = base.code if base else False

    out: list[Inline] = []
    pos = 0
    for m in _INLINE_RE.finditer(text):
        if m.start() > pos:
            out.append(Inline(text[pos : m.start()], bold, italic, code, strike, link))
        if m.group("bold") is not None:
            out.extend(parse_inline(m.group("b1"), Inline("", True, italic, code, strike, link)))
        elif m.group("italic") is not None:
            out.extend(parse_inline(m.group("i1"), Inline("", bold, True, code, strike, link)))
        elif m.group("strike") is not None:
            out.extend(parse_inline(m.group("s1"), Inline("", bold, italic, code, True, link)))
        elif m.group("code") is not None:
            out.append(Inline(m.group("c1"), bold, italic, True, strike, link))
        elif m.group("link") is not None:
            out.extend(parse_inline(m.group("l1"), Inline("", bold, italic, code, strike, m.group("l2"))))
        pos = m.end()
    if pos < len(text):
        out.append(Inline(text[pos:], bold, italic, code, strike, link))
    return _merge(out)


def _split_table_row(line: str) -> list[str]:
    """切分表格行，支持 \\| 转义。"""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells: list[str] = []
    buf = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            buf.append("|")
            i += 2
            continue
        if ch == "|":
            cells.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf))
    return [c.strip() for c in cells]


def _parse_aligns(sep_line: str) -> list[str]:
    out = []
    for cell in _split_table_row(sep_line):
        c = cell.strip()
        left = c.startswith(":")
        right = c.endswith(":")
        if left and right:
            out.append("center")
        elif right:
            out.append("right")
        elif left:
            out.append("left")
        else:
            out.append("left")
    return out


def parse_markdown(text: str) -> list[Block]:
    """解析 Markdown 文本为块列表。"""
    if text is None:
        return []
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    blocks: list[Block] = []
    i = 0
    n = len(lines)
    para_buf: list[str] = []
    list_buf: Block | None = None

    def flush_para() -> None:
        nonlocal para_buf
        if not para_buf:
            return
        inlines: list[Inline] = []
        for idx, ln in enumerate(para_buf):
            if idx:
                inlines.append(Inline("\n"))
            inlines.extend(parse_inline(ln))
        blocks.append(Block(kind="para", inlines=_merge(inlines)))
        para_buf = []

    def flush_list() -> None:
        nonlocal list_buf
        if list_buf is not None:
            blocks.append(list_buf)
            list_buf = None

    while i < n:
        line = lines[i]

        # 代码块
        m = _FENCE_RE.match(line)
        if m:
            flush_para()
            flush_list()
            fence = m.group(1)[0] * 3
            lang = m.group(2) or ""
            i += 1
            code_lines = []
            while i < n:
                if lines[i].strip().startswith(fence):
                    i += 1
                    break
                code_lines.append(lines[i])
                i += 1
            blocks.append(Block(kind="code", text="\n".join(code_lines), lang=lang))
            continue

        # 空行
        if not line.strip():
            flush_para()
            flush_list()
            i += 1
            continue

        # 标题
        m = _HEADING_RE.match(line)
        if m:
            flush_para()
            flush_list()
            blocks.append(
                Block(kind="heading", level=len(m.group(1)), inlines=parse_inline(m.group(2).strip()))
            )
            i += 1
            continue

        # 水平线（必须在表格分隔行判断之前排除掉表格语境）
        if _HR_RE.match(line) and "|" not in line:
            flush_para()
            flush_list()
            blocks.append(Block(kind="hr"))
            i += 1
            continue

        # 表格
        if (
            "|" in line
            and i + 1 < n
            and _TABLE_SEP_RE.match(lines[i + 1])
            and "-" in lines[i + 1]
        ):
            flush_para()
            flush_list()
            header_cells = _split_table_row(line)
            aligns = _parse_aligns(lines[i + 1])
            i += 2
            rows: list[list[list[Inline]]] = []
            while i < n and lines[i].strip() and "|" in lines[i]:
                cells = _split_table_row(lines[i])
                rows.append([parse_inline(c) for c in cells])
                i += 1
            blocks.append(
                Block(
                    kind="table",
                    header=[parse_inline(c) for c in header_cells],
                    rows=rows,
                    aligns=aligns,
                )
            )
            continue

        # 图片（独占一行）
        m = _IMAGE_RE.match(line)
        if m:
            flush_para()
            flush_list()
            blocks.append(Block(kind="image", text=m.group(1), url=m.group(2)))
            i += 1
            continue

        # 引用
        m = _QUOTE_RE.match(line)
        if m:
            flush_para()
            flush_list()
            blocks.append(Block(kind="quote", inlines=parse_inline(m.group(1))))
            i += 1
            continue

        # 无序列表
        m = _ULIST_RE.match(line)
        if m:
            flush_para()
            indent = len(m.group(1).expandtabs(4)) // 2
            content = parse_inline(m.group(3))
            if list_buf is None or list_buf.ordered or indent != list_buf.indent:
                flush_list()
                list_buf = Block(kind="list", ordered=False, indent=indent)
            list_buf.items.append(content)
            i += 1
            continue

        # 有序列表
        m = _OLIST_RE.match(line)
        if m:
            flush_para()
            indent = len(m.group(1).expandtabs(4)) // 2
            content = parse_inline(m.group(3))
            if list_buf is None or not list_buf.ordered or indent != list_buf.indent:
                flush_list()
                list_buf = Block(kind="list", ordered=True, start=int(m.group(2)), indent=indent)
            list_buf.items.append(content)
            i += 1
            continue

        # 普通段落行
        flush_list()
        para_buf.append(line)
        i += 1

    flush_para()
    flush_list()
    return blocks


def blocks_to_plain(blocks: list[Block]) -> str:
    """把块列表还原成朴素文本（用于纯文本类格式的兜底转换）。"""
    out: list[str] = []
    for b in blocks:
        if b.kind == "heading":
            out.append("#" * b.level + " " + "".join(i.text for i in b.inlines))
        elif b.kind == "para":
            out.append("".join(i.text for i in b.inlines))
        elif b.kind == "list":
            for idx, item in enumerate(b.items):
                prefix = f"{b.start + idx}. " if b.ordered else "- "
                out.append("  " * b.indent + prefix + "".join(i.text for i in item))
        elif b.kind == "code":
            out.append("```" + b.lang)
            out.append(b.text)
            out.append("```")
        elif b.kind == "table":
            if b.header:
                out.append("| " + " | ".join("".join(i.text for i in c) for c in b.header) + " |")
                out.append("|" + "---|" * len(b.header))
            for row in b.rows:
                out.append("| " + " | ".join("".join(i.text for i in c) for c in row) + " |")
        elif b.kind == "quote":
            out.append("> " + "".join(i.text for i in b.inlines))
        elif b.kind == "hr":
            out.append("---")
        elif b.kind == "image":
            out.append(f"![{b.text}]({b.url})")
    return "\n".join(out)
