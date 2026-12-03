"""生成器全格式验证测试。

运行：/tmp/tvenv/bin/python astrbot_plugin_file_creator/tests/test_build.py
（从插件根目录运行亦可）
"""

from __future__ import annotations

import json
import sys
import time
import zipfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from filegen import BuildRequest, build_file  # noqa: E402
from filegen.mdparse import parse_markdown  # noqa: E402

OUT = Path("/tmp/fc_test_out")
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


SAMPLE_MD = """# 2024 年度总结

本次总结覆盖 **核心指标**、*风险点* 与 `下一步计划`。

## 一、关键数据

| 指标 | 数值 | 同比 |
|------|-----:|:----:|
| 收入 | 1234.5 | +12% |
| 成本 | 890.1 | -3% |
| 利润 | 344.4 | +28% |

## 二、主要工作

1. 完成 A 项目上线
2. 完成 B 项目调研
3. 启动 C 项目

- 团队扩充 3 人
- 引入自动化测试

## 三、代码片段

```python
def add(a, b):
    return a + b
```

> 引用：数据来源为财务系统导出。

---

结束。
"""


def run_build(filename: str, content: str = "", **kw) -> list:
    req = BuildRequest(filename=filename, content=content, **kw)
    return build_file(req, OUT)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.iterdir():
        if old.is_file():
            old.unlink()

    print("\n=== 1. Markdown 解析 ===")
    blocks = parse_markdown(SAMPLE_MD)
    kinds = [b.kind for b in blocks]
    check("识别标题", kinds.count("heading") == 4, str(kinds))
    check("识别表格", "table" in kinds, str(kinds))
    check("识别代码块", "code" in kinds, str(kinds))
    check("识别列表", kinds.count("list") == 2, str(kinds))
    check("识别引用", "quote" in kinds, str(kinds))
    check("识别水平线", "hr" in kinds, str(kinds))
    table = next(b for b in blocks if b.kind == "table")
    check("表格列数", len(table.header) == 3, str(len(table.header)))
    check("表格行数", len(table.rows) == 3, str(len(table.rows)))

    print("\n=== 2. 纯文本类 ===")
    r = run_build("readme.txt", "你好，世界\n第二行")
    check("txt 生成", r and r[0].ok, r[0].message)
    check("txt 内容", (OUT / "readme.txt").read_text(encoding="utf-8").startswith("你好"))
    check("txt 大小", r[0].size > 0)

    r = run_build("notes.md", SAMPLE_MD)
    check("md 生成", r[0].ok)
    check("md 原文保留", "## 一、关键数据" in (OUT / "notes.md").read_text(encoding="utf-8"))

    r = run_build("data.json", '{"b":1,"a":[1,2,3]}')
    obj = json.loads((OUT / "data.json").read_text(encoding="utf-8"))
    check("json 美化", obj == {"b": 1, "a": [1, 2, 3]}, str(obj))

    r = run_build("code.py", "```python\ndef f():\n    return 1\n```")
    check("代码围栏剥离", (OUT / "code.py").read_text(encoding="utf-8").lstrip().startswith("def f"))

    r = run_build("table.csv", SAMPLE_MD)
    csv_text = (OUT / "table.csv").read_text(encoding="utf-8")
    check("csv 从表格提取", csv_text.splitlines()[0].startswith("指标"), csv_text[:60])

    r = run_build("page.html", SAMPLE_MD)
    html = (OUT / "page.html").read_text(encoding="utf-8")
    check("html 含表格", "<table>" in html)
    check("html 含标题", "<h1>2024 年度总结</h1>" in html)
    check("html 含代码", "<pre><code" in html)
    check("html 完整文档", "<!DOCTYPE html>" in html)

    r = run_build("icon.svg", "<svg xmlns='http://www.w3.org/2000/svg'/>")
    check("svg 原样", "<svg" in (OUT / "icon.svg").read_text(encoding="utf-8"))

    print("\n=== 3. Word (.docx) ===")
    r = run_build("年度总结.docx", SAMPLE_MD)
    check("docx 生成", r[0].ok, r[0].message)
    docx_path = OUT / "年度总结.docx"
    check("docx 是合法 zip", zipfile.is_zipfile(docx_path))
    with zipfile.ZipFile(docx_path) as zf:
        names = set(zf.namelist())
        check("docx 含 document.xml", "word/document.xml" in names, str(sorted(names)))
        check("docx 含 styles", "word/styles.xml" in names)
        check("docx 含 numbering", "word/numbering.xml" in names)
        xml = zf.read("word/document.xml").decode("utf-8")
        check("docx 写入正文", "2024 年度总结" in xml)
        check("docx 含表格", "<w:tbl>" in xml)
        check("docx 含代码样式", "CodeBlock" in xml)
        check("docx 含编号", "<w:numPr>" in xml)
        # XML 合法性
        import xml.etree.ElementTree as ET

        for part in ("word/document.xml", "word/styles.xml", "word/numbering.xml",
                     "[Content_Types].xml", "_rels/.rels", "word/_rels/document.xml.rels"):
            try:
                ET.fromstring(zf.read(part))
            except Exception as exc:  # noqa: BLE001
                check(f"docx XML 合法 {part}", False, str(exc))
            else:
                check(f"docx XML 合法 {part}", True)

    try:
        from docx import Document

        doc = Document(str(docx_path))
        texts = "\n".join(p.text for p in doc.paragraphs)
        check("python-docx 能打开", True)
        check("docx 段落含标题", "2024 年度总结" in texts, texts[:100])
        check("docx 表格数", len(doc.tables) == 1, str(len(doc.tables)))
        if doc.tables:
            check("docx 表格内容", doc.tables[0].cell(1, 0).text.strip() == "收入",
                  doc.tables[0].cell(1, 0).text)
        check("docx 列表项", "完成 A 项目上线" in texts, texts[:200])
    except Exception as exc:  # noqa: BLE001
        check("python-docx 能打开", False, repr(exc))

    print("\n=== 4. Excel (.xlsx) ===")
    multi = "# 一季度\n\n| 月份 | 销售额 |\n|---|---|\n| 1月 | 100 |\n| 2月 | 200 |\n\n# 二季度\n\n| 月份 | 销售额 |\n|---|---|\n| 4月 | 300 |\n"
    r = run_build("销售.xlsx", multi)
    check("xlsx 生成", r[0].ok, r[0].message)
    xlsx_path = OUT / "销售.xlsx"
    try:
        from openpyxl import load_workbook

        wb = load_workbook(str(xlsx_path))
        check("openpyxl 能打开", True)
        check("xlsx 双工作表", len(wb.worksheets) == 2, str(wb.sheetnames))
        ws = wb.worksheets[0]
        check("xlsx 表头", ws["A1"].value == "月份", str(ws["A1"].value))
        check("xlsx 数值单元格", ws["B2"].value == 100, str(ws["B2"].value))
        check("xlsx 冻结首行", ws.freeze_panes == "A2", str(ws.freeze_panes))
        check("xlsx 列宽", ws.column_dimensions["A"].width >= 8)
    except Exception as exc:  # noqa: BLE001
        check("openpyxl 能打开", False, repr(exc))

    r = run_build("清单.xlsx", "第一行\n第二行")
    check("xlsx 无表格降级", r[0].ok, r[0].message)

    print("\n=== 5. PDF ===")
    r = run_build("报告.pdf", SAMPLE_MD, title="年度总结")
    check("pdf 生成", r[0].ok, r[0].message)
    pdf_path = OUT / "报告.pdf"
    head = pdf_path.read_bytes()[:8]
    check("pdf 文件头", head.startswith(b"%PDF"), str(head))
    size = pdf_path.stat().st_size
    check("pdf 体积合理", 3000 < size < 5_000_000, str(size))
    raw = pdf_path.read_bytes()
    check("pdf 含页面对象", b"/Type /Page" in raw or b"/Type/Page" in raw)

    print("\n=== 6. PPT (.pptx) ===")
    r = run_build("汇报.pptx", SAMPLE_MD)
    check("pptx 生成", r[0].ok, r[0].message)
    try:
        from pptx import Presentation

        prs = Presentation(str(OUT / "汇报.pptx"))
        check("python-pptx 能打开", True)
        check("pptx 页数>=2", len(prs.slides) >= 2, str(len(prs.slides)))
        first_text = "\n".join(
            sh.text_frame.text for sh in prs.slides[0].shapes if sh.has_text_frame
        )
        check("pptx 封面标题", "年度总结" in first_text or "汇报" in first_text, first_text[:80])
    except Exception as exc:  # noqa: BLE001
        check("python-pptx 能打开", False, repr(exc))

    print("\n=== 7. 图片 ===")
    for ext in ("png", "jpg", "webp"):
        r = run_build(f"语录.{ext}", SAMPLE_MD, title="今日份的句子", theme="light")
        ok = r and r[0].ok
        check(f"{ext} 生成", ok, r[0].message if r else "no result")
        if ok:
            from PIL import Image

            with Image.open(r[0].path) as im:
                check(f"{ext} 可打开", im.size[0] == 1080, str(im.size))
                check(f"{ext} 高度合理", im.size[1] > 200, str(im.size))
    r = run_build("深色.png", SAMPLE_MD, theme="dark")
    check("深色主题", r[0].ok)

    print("\n=== 7.5 静默失败防护 ===")
    from PIL import Image as _Img
    from PIL import ImageDraw as _IDraw
    from PIL import ImageFont as _IFont
    from filegen.imagegen import _has_visible_content

    _bg = (255, 255, 255)
    check("全白图被判定为空", not _has_visible_content(_Img.new("RGB", (1080, 800), _bg), _bg))
    _f = _IFont.truetype(str(PLUGIN_ROOT / "filegen/assets/cjk-fallback.ttf"), 40)
    _with_text = _Img.new("RGB", (1080, 800), _bg)
    _IDraw.Draw(_with_text).text((50, 50), "中文内容", font=_f, fill=(0, 0, 0))
    check("有文字的图被判定有效", _has_visible_content(_with_text, _bg))
    _bar = _Img.new("RGB", (1080, 800), _bg)
    _IDraw.Draw(_bar).rectangle([0, 0, 1080, 8], fill=(31, 56, 100))
    check("只有装饰条被判空", not _has_visible_content(_bar, _bg))

    from filegen.pdfgen import _verify_pdf_or_raise

    _bad = OUT / "_bad.pdf"
    _bad.write_bytes(b"%PDF-1.4\nbroken")
    try:
        _verify_pdf_or_raise(_bad, 1)
        check("损坏 PDF 被拦下", False, "未抛异常")
    except RuntimeError:
        check("损坏 PDF 被拦下", True)
    _bad.unlink(missing_ok=True)

    print("\n=== 8. 压缩包 ===")
    r = run_build(
        "资料包.zip",
        files=[
            {"name": "说明.txt", "content": "这是说明"},
            {"name": "src/main.py", "content": "print(1)"},
            {"name": "../evil.txt", "content": "路径穿越"},
        ],
    )
    check("zip 生成", r[0].ok, r[0].message)
    with zipfile.ZipFile(OUT / "资料包.zip") as zf:
        names = zf.namelist()
        check("zip 文件数", len(names) == 3, str(names))
        check("zip 保留目录", "src/main.py" in names, str(names))
        check("zip 防穿越", not any(".." in n for n in names), str(names))
        check("zip 内容", zf.read("说明.txt").decode() == "这是说明")

    r = run_build("archive.tar", files=[{"name": "a.txt", "content": "a"}])
    check("tar 生成", r[0].ok, r[0].message)
    r = run_build("archive.tgz", files=[{"name": "a.txt", "content": "a"}])
    check("tgz 生成", r[0].ok, r[0].message)

    print("\n=== 9. 边界与错误处理 ===")
    r = run_build("app.exe", "随便")
    check("拒绝 exe", not r[0].ok, r[0].message)
    check("exe 提示含原因", "无法" in r[0].message, r[0].message)

    r = run_build("片子.mp4", title="视频", scenes=[{"text": "一", "duration": 0.6}])
    check("支持 mp4 生成", r[0].ok and r[0].path.suffix in (".mp4", ".gif"), r[0].message)

    r = run_build("old.doc", "x")
    check("拒绝 doc 并建议 docx", not r[0].ok and "docx" in r[0].message, r[0].message)

    r = run_build("../../etc/passwd.txt", "hack")
    check("路径穿越被清洗", r[0].ok and r[0].path.parent == OUT, str(r[0].path))
    check("文件名不含 ..", ".." not in r[0].path.name, r[0].path.name)

    r = run_build("奇怪.xyz", "内容")
    check("未知扩展名降级为文本", r[0].ok and "纯文本" in r[0].message, r[0].message)

    r = run_build("空.txt", "")
    check("空内容报错", not r[0].ok, r[0].message)

    r = run_build("a:b*c?.txt", "x")
    check("非法字符被过滤", r[0].ok and ":" not in r[0].path.name, r[0].path.name)

    r = run_build("多文件", files=[{"name": "x.txt", "content": "1"}, {"name": "y.md", "content": "2"}])
    check("多文件分别生成", len(r) == 2 and all(x.ok for x in r), str([x.message for x in r]))

    r = run_build("重名.txt", "1")
    r2 = run_build("重名.txt", "2")
    check("重名自动改名", r[0].path != r2[0].path, f"{r[0].path} vs {r2[0].path}")

    print("\n=== 9.5 并发安全 ===")
    import concurrent.futures

    race_dir = OUT / "race"
    if race_dir.exists():
        for f in race_dir.iterdir():
            f.unlink()

    def _job(i: int) -> Path:
        res = build_file(BuildRequest(filename="同名.txt", content=f"内容{i}"), race_dir)
        return res[0].path

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        paths = list(pool.map(_job, range(20)))
    check("并发同名不覆盖", len(set(paths)) == 20, str(len(set(paths))))
    contents = {p.read_text(encoding="utf-8") for p in set(paths)}
    check("并发内容不串", len(contents) == 20, str(len(contents)))

    def _pdf_job(i: int) -> bool:
        res = build_file(BuildRequest(filename=f"并发{i}.pdf", content="# 标题\n\n中文正文"), race_dir)
        return res[0].ok

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        ok_list = list(pool.map(_pdf_job, range(4)))
    check("并发 PDF 全部成功", all(ok_list), str(ok_list))

    print("\n=== 10. 性能 ===")
    big = "\n\n".join(f"## 第 {i} 节\n\n这是第 {i} 段的正文内容。" * 3 for i in range(200))
    t0 = time.time()
    r = run_build("大文档.docx", big)
    cost = time.time() - t0
    check("大文档 docx", r[0].ok, r[0].message)
    check("docx 速度 < 5s", cost < 5, f"{cost:.2f}s")
    print(f"     200 节文档耗时 {cost:.2f}s，大小 {r[0].size/1024:.0f}KB")

    t0 = time.time()
    r = run_build("长图.png", SAMPLE_MD * 8)
    check("超长图分页", len(r) >= 1 and all(x.ok for x in r), str(len(r)))
    print(f"     长图耗时 {time.time()-t0:.2f}s，产出 {len(r)} 张")

    print("\n" + "=" * 50)
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAILURES:
        print("\n失败明细：")
        for f in FAILURES:
            print("  -", f)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
