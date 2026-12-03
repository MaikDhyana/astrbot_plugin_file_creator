"""纯文本 / 代码 / 标记类格式的写出，以及 Markdown -> HTML / CSV 转换。"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from .mdparse import blocks_to_plain
from .model import Block, Inline

_FENCE_WRAP_RE = re.compile(r"^\s*```[\w+#.-]*\s*\n(.*)\n```\s*$", re.S)


def unwrap_code_fence(text: str) -> str:
    """AI 有时会把整份内容包在 ``` 里，这里剥掉外层围栏。"""
    m = _FENCE_WRAP_RE.match(text or "")
    if m:
        return m.group(1)
    return text or ""


def write_text(path: Path, content: str, bom: bool = False) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = unwrap_code_fence(content)
    encoding = "utf-8-sig" if bom else "utf-8"
    with open(path, "w", encoding=encoding, newline="\n") as fh:
        fh.write(data)
    return path.stat().st_size


def write_json(path: Path, content: str) -> int:
    """校验并美化 JSON；不合法则原样写出。"""
    raw = unwrap_code_fence(content)
    try:
        data = json.loads(raw)
        text = json.dumps(data, ensure_ascii=False, indent=2)
    except (json.JSONDecodeError, ValueError):
        text = raw
    return write_text(path, text)


def table_to_rows(block: Block) -> list[list[str]]:
    rows: list[list[str]] = []
    if block.header:
        rows.append(["".join(i.text for i in c) for c in block.header])
    for r in block.rows:
        rows.append(["".join(i.text for i in c) for c in r])
    return rows


def blocks_to_csv(blocks: list[Block], delimiter: str = ",") -> str:
    """把第一个表格转成 CSV；没有表格就按行输出单列。"""
    table = next((b for b in blocks if b.kind == "table"), None)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\r\n")
    if table is not None:
        for row in table_to_rows(table):
            writer.writerow(row)
    else:
        for block in blocks:
            text = blocks_to_plain([block])
            if text:
                writer.writerow([text])
    return buf.getvalue()


# ---------------------------------------------------------------- HTML

def _inline_html(inlines: list[Inline]) -> str:
    out = []
    for item in inlines:
        text = item.text
        if item.code:
            text = f"<code>{_html_escape(text)}</code>"
        else:
            text = _html_escape(text).replace("\n", "<br/>")
            if item.bold:
                text = f"<strong>{text}</strong>"
            if item.italic:
                text = f"<em>{text}</em>"
            if item.strike:
                text = f"<del>{text}</del>"
            if item.link:
                href = item.link if re.match(r"^(https?://|mailto:|#|/)", item.link or "") else "#"
                text = f'<a href="{_html_escape(href)}">{text}</a>'
        out.append(text)
    return "".join(out)


def _html_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def blocks_to_html_fragment(blocks: list[Block]) -> str:
    out: list[str] = []
    in_list = False
    list_tag = "ul"

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append(f"</{list_tag}>")
            in_list = False

    for block in blocks:
        if block.kind != "list":
            close_list()
        if block.kind == "heading":
            level = min(max(block.level, 1), 6)
            out.append(f"<h{level}>{_inline_html(block.inlines)}</h{level}>")
        elif block.kind == "para":
            out.append(f"<p>{_inline_html(block.inlines)}</p>")
        elif block.kind == "list":
            tag = "ol" if block.ordered else "ul"
            if not in_list or tag != list_tag:
                close_list()
                start = f' start="{block.start}"' if block.ordered and block.start != 1 else ""
                out.append(f"<{tag}{start}>")
                in_list = True
                list_tag = tag
            for item in block.items:
                out.append(f"<li>{_inline_html(item)}</li>")
        elif block.kind == "code":
            cls = f' class="language-{_html_escape(block.lang)}"' if block.lang else ""
            out.append(f"<pre><code{cls}>{_html_escape(block.text)}</code></pre>")
        elif block.kind == "table":
            out.append('<table><thead><tr>')
            for cell in block.header:
                out.append(f"<th>{_inline_html(cell)}</th>")
            out.append("</tr></thead><tbody>")
            for row in block.rows:
                out.append("<tr>")
                for cell in row:
                    out.append(f"<td>{_inline_html(cell)}</td>")
                out.append("</tr>")
            out.append("</tbody></table>")
        elif block.kind == "quote":
            out.append(f"<blockquote>{_inline_html(block.inlines)}</blockquote>")
        elif block.kind == "hr":
            out.append("<hr/>")
        elif block.kind == "image":
            out.append(
                f'<figure><img src="{_html_escape(block.url)}" alt="{_html_escape(block.text)}"/>'
                f"<figcaption>{_html_escape(block.text)}</figcaption></figure>"
            )
    close_list()
    return "\n".join(out)


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{title}</title>
<style>
  :root {{ --fg:#1f2933; --muted:#52606d; --line:#e4e7eb; --accent:#2e4a7d; --code-bg:#f4f6f8; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:#f7f9fb; color:var(--fg);
         font-family: -apple-system, "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
         line-height:1.75; }}
  main {{ max-width: 860px; margin: 32px auto; padding: 40px 44px; background:#fff;
          border-radius: 14px; box-shadow: 0 2px 24px rgba(15,23,42,.06); }}
  h1,h2,h3,h4,h5,h6 {{ color:var(--accent); margin: 1.6em 0 .6em; line-height:1.35; }}
  h1 {{ font-size: 1.9em; border-bottom: 2px solid var(--line); padding-bottom:.35em; margin-top:0; }}
  h2 {{ font-size: 1.5em; }} h3 {{ font-size: 1.25em; }}
  p {{ margin: .7em 0; }}
  ul,ol {{ padding-left: 1.6em; }} li {{ margin: .3em 0; }}
  code {{ background: var(--code-bg); padding: .15em .4em; border-radius: 4px;
          font-family: "SFMono-Regular", Consolas, monospace; font-size: .9em; }}
  pre {{ background: var(--code-bg); padding: 14px 16px; border-radius: 8px; overflow-x:auto;
         border: 1px solid var(--line); }}
  pre code {{ background:none; padding:0; }}
  blockquote {{ margin: 1em 0; padding: .4em 1em; border-left: 4px solid #7ba7d7;
                background: #f3f7fc; color: var(--muted); border-radius: 0 6px 6px 0; }}
  table {{ border-collapse: collapse; width: 100%; margin: 1.2em 0; font-size: .95em; }}
  th,td {{ border: 1px solid var(--line); padding: 8px 10px; text-align: left; vertical-align: top; }}
  th {{ background: #eef3f9; color: var(--accent); }}
  tr:nth-child(even) td {{ background: #fafcfe; }}
  hr {{ border:none; border-top:1px solid var(--line); margin: 2em 0; }}
  a {{ color:#1f6feb; }}
  img {{ max-width:100%; border-radius:8px; }}
  figcaption {{ color: var(--muted); font-size: .85em; text-align:center; margin-top:.4em; }}
  footer {{ margin-top: 2.4em; padding-top: 1em; border-top: 1px solid var(--line);
            color: var(--muted); font-size: .82em; text-align:center; }}
</style>
</head>
<body>
<main>
{body}
<footer>由 AstrBot 文件生成器生成 · {time}</footer>
</main>
</body>
</html>
"""


def blocks_to_html_document(blocks: list[Block], title: str) -> str:
    import datetime

    return _HTML_TEMPLATE.format(
        title=_html_escape(title or "文档"),
        body=blocks_to_html_fragment(blocks),
        time=datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    )
