"""纯标准库 PDF 生成器测试（不依赖 Pillow / reportlab）。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from filegen.fonts import BUNDLED_FONT  # noqa: E402
from filegen.mdparse import parse_markdown  # noqa: E402
from filegen.pdfraw import TrueTypeFont, build_raw_pdf  # noqa: E402

OUT = Path("/tmp/fc_pdfraw_test")
PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} :: {detail}")
        print(f"  ❌ {name}  {detail}")


SAMPLE = """# 纯标准库文档

这是正文段落，包含中文、English、数字 123 和标点。

## 第二节

- 列表项一
- 列表项二

> 引用内容

| 列A | 列B |
|---|---|
| 值1 | 值2 |

```
code line
```

结束。
"""


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    print("=== 1. TrueType 解析 ===")
    font = TrueTypeFont(BUNDLED_FONT)
    check("unitsPerEm 合理", 1000 <= font.units_per_em <= 4096, str(font.units_per_em))
    check("cmap 非空", len(font.cmap) > 5000, str(len(font.cmap)))
    check("字形数 > 5000", font.num_glyphs > 5000, str(font.num_glyphs))
    check("宽度表长度对齐", len(font.widths) >= font.num_glyphs, f"{len(font.widths)} vs {font.num_glyphs}")
    check("常用字有字形", font.gid("中") > 0 and font.gid("国") > 0, f"{font.gid('中')},{font.gid('国')}")
    check("ASCII 有字形", font.gid("A") > 0, str(font.gid("A")))
    w1 = font.text_width("中文", 12)
    w2 = font.text_width("中文字", 12)
    check("宽度随字数增加", w2 > w1, f"{w1} -> {w2}")
    check("宽高比例合理", 0 < w1 < 200, str(w1))

    print("\n=== 2. 生成 PDF ===")
    t0 = time.time()
    size = build_raw_pdf(parse_markdown(SAMPLE), OUT / "raw.pdf", title="纯标准库文档")
    cost = time.time() - t0
    check("生成成功", size > 1000, str(size))
    check("耗时 < 3s", cost < 3, f"{cost:.2f}s")
    print(f"     {cost:.2f}s, {size/1024:.0f}KB")

    print("\n=== 3. 结构合法性 ===")
    raw = (OUT / "raw.pdf").read_bytes()
    check("PDF 头", raw.startswith(b"%PDF-"))
    check("EOF", raw.rstrip().endswith(b"%%EOF"))
    check("含 Catalog", b"/Type /Catalog" in raw)
    check("含 Pages", b"/Type /Pages" in raw)
    check("含 CIDFontType2", b"/CIDFontType2" in raw)
    check("含 FontFile2", b"/FontFile2" in raw)
    check("含 ToUnicode", b"/ToUnicode" in raw)
    check("含 Identity-H", b"/Identity-H" in raw)
    check("含 xref", b"\nxref\n" in raw or b"xref" in raw)

    print("\n=== 4. 内容正确性 ===")
    try:
        import pymupdf

        doc = pymupdf.open(OUT / "raw.pdf")
        text = "\n".join(p.get_text() for p in doc)
        check("能打开", doc.page_count >= 1, str(doc.page_count))
        check("标题在文本层", "纯标准库文档" in text, text[:60])
        check("正文在文本层", "English" in text, text[:80])
        check("列表在文本层", "列表项一" in text, text[:120])
        check("结束段在文本层", "结束" in text, text[-60:])
    except ImportError:
        print("     （未安装 pymupdf，跳过内容校验）")

    print("\n=== 5. 多页与长文档 ===")
    long_md = "\n\n".join(f"## 第 {i} 节\n\n这是第 {i} 节的内容，用于测试分页。" for i in range(60))
    size = build_raw_pdf(parse_markdown(long_md), OUT / "long.pdf", title="长文档")
    check("长文档生成", size > 1000, str(size))
    try:
        import pymupdf

        doc = pymupdf.open(OUT / "long.pdf")
        check("长文档多页", doc.page_count > 1, str(doc.page_count))
    except ImportError:
        pass

    print("\n=== 5.5 字体子集化 ===")
    from filegen.pdfraw import subset_font_bytes

    full = TrueTypeFont(BUNDLED_FONT)
    used = {full.gid(ch) for ch in "中文测试报告年度总结" if full.gid(ch)}
    sub = subset_font_bytes(full, used)
    check("子集体积大幅缩小", len(sub) < len(full.data) // 3, f"{len(sub)} vs {len(full.data)}")
    check("子集仍是合法 TTF", sub[:4] == b"\x00\x01\x00\x00", str(sub[:4]))
    sub_path = OUT / "subset.ttf"
    sub_path.write_bytes(sub)
    try:
        f2 = TrueTypeFont(str(sub_path))
        check("子集可被重新解析", f2.num_glyphs == full.num_glyphs, f"{f2.num_glyphs}")
        check("子集保留中文字形映射", f2.gid("中") == full.gid("中"), f"{f2.gid('中')} vs {full.gid('中')}")
    except Exception as exc:  # noqa: BLE001
        check("子集可被重新解析", False, repr(exc))

    raw_pdf = (OUT / "raw.pdf").read_bytes()
    check("生成 PDF 体积 < 400KB", len(raw_pdf) < 400 * 1024, f"{len(raw_pdf)}")

    print("\n=== 6. 边界 ===")
    size = build_raw_pdf([], OUT / "empty.pdf", title="空")
    check("空内容不崩溃", size > 500, str(size))
    size = build_raw_pdf(parse_markdown("只有一行"), OUT / "one.pdf")
    check("无标题不崩溃", size > 500, str(size))

    print("\n" + "=" * 50)
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAILURES:
        print("\n失败明细：")
        for f in FAILURES:
            print("  -", f)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
