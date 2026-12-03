"""文件生成器核心数据结构。

本模块不依赖 AstrBot，可独立单测。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Inline:
    """一段带样式的行内文本。"""

    text: str
    bold: bool = False
    italic: bool = False
    code: bool = False
    strike: bool = False
    link: str | None = None


@dataclass
class Block:
    """Markdown 块级元素。"""

    kind: str  # heading / para / list / code / table / quote / hr / image
    level: int = 0
    inlines: list[Inline] = field(default_factory=list)
    text: str = ""
    items: list[list[Inline]] = field(default_factory=list)
    ordered: bool = False
    start: int = 1
    indent: int = 0
    lang: str = ""
    header: list[list[Inline]] = field(default_factory=list)
    rows: list[list[list[Inline]]] = field(default_factory=list)
    aligns: list[str] = field(default_factory=list)
    url: str = ""


@dataclass
class GenResult:
    """生成结果。"""

    ok: bool
    message: str
    path: Path | None = None
    ext: str = ""
    size: int = 0

    def __bool__(self) -> bool:  # pragma: no cover - 语法糖
        return self.ok


def plain_text(block: Block) -> str:
    """把块里的行内文本拼成纯文本。"""
    if block.kind in ("code", "hr"):
        return block.text
    if block.kind == "list":
        return "\n".join("".join(i.text for i in item) for item in block.items)
    if block.kind == "table":
        rows = [block.header] + block.rows if block.header else block.rows
        return "\n".join(" | ".join("".join(i.text for i in cell) for cell in row) for row in rows)
    return "".join(i.text for i in block.inlines)


def human_size(num: int) -> str:
    """人类可读的文件大小。"""
    size = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(size)}{unit}"
            return f"{size:.1f}{unit}"
        size /= 1024
    return f"{size:.1f}GB"


def safe_filename(name: str, default: str = "文件") -> str:
    """清洗文件名：去掉目录成分与非法字符，保留扩展名。"""
    raw = (name or "").strip().replace("\\", "/")
    raw = raw.split("/")[-1]  # 防路径穿越
    bad = '<>:"/\\|?*\x00-\x1f'
    cleaned = []
    for ch in raw:
        if ch in bad or ord(ch) < 32:
            continue
        cleaned.append(ch)
    result = "".join(cleaned).strip(" .")
    if not result or result in (".", ".."):
        return default
    # 限制长度（扩展名之外的 stem 最多 80 字符）
    stem, ext = os.path.splitext(result)
    if len(stem) > 80:
        stem = stem[:80]
        result = stem + ext
    return result
