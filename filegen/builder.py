"""统一调度：根据目标扩展名选择生成器。

对外只暴露 build_file()，插件层不关心具体格式。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import caps
from .mdparse import parse_markdown
from .model import GenResult, human_size, safe_filename
from .textgen import (
    blocks_to_csv,
    blocks_to_html_document,
    unwrap_code_fence,
    write_json,
    write_text,
)

from astrbot.api import logger  # 上架规则：logger 只能从 astrbot.api 导入

_HTML_EXTS = {"html", "htm", "xhtml"}
_CSV_EXTS = {"csv"}
_TSV_EXTS = {"tsv"}


@dataclass
class BuildRequest:
    filename: str
    content: str = ""
    title: str = ""
    files: list[dict] = field(default_factory=list)
    scenes: list[dict] = field(default_factory=list)
    bridge: str = ""
    voice: bool = True
    voice_name: str = "female"
    fps: int = 20
    theme: str = "light"
    width: int = 1080
    pdf_vector: bool = False


def _unique_path(directory: Path, filename: str) -> Path:
    """原子地占住一个文件名，避免并发请求互相覆盖。"""
    import uuid

    directory.mkdir(parents=True, exist_ok=True)
    stem, ext = os.path.splitext(filename)
    for idx in range(0, 200):
        name = filename if idx == 0 else f"{stem}({idx + 1}){ext}"
        candidate = directory / name
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            continue
        except OSError:
            # 目录不可写等异常交给上层处理
            raise
        else:
            os.close(fd)
            return candidate
    return directory / f"{stem}_{uuid.uuid4().hex[:8]}{ext}"


def _build_one(req: BuildRequest, out_dir: Path, forced_ext: str | None = None) -> list[GenResult]:
    name = safe_filename(req.filename, default="文件.txt")
    ext = forced_ext or caps.normalize_ext(name)
    if not ext:
        ext = "txt"
        name = name + ".txt"

    kind = caps.kind_of(ext)

    # ---- 明确不支持
    if kind == "unsupported":
        hint = caps.UNSUPPORTED.get(ext, "")
        msg = f"无法生成 .{ext} 文件。{hint}".strip()
        return [GenResult(ok=False, message=msg, ext=ext)]

    # ---- 视频
    if kind == "video":
        from PIL import Image  # noqa: F401  (视频渲染依赖 Pillow)

        from .videoenv import Scene, VideoSpec
        from .videogen import build_video

        raw_scenes = req.scenes or []
        if not raw_scenes and (req.content or "").strip():
            # 没给分镜时，按段落自动切场景
            paras = [p.strip() for p in (req.content or "").split("\n") if p.strip()]
            raw_scenes = [{"text": p, "duration": 2.2} for p in paras[:12]]
        if not raw_scenes:
            return [GenResult(ok=False, message="视频内容为空：请提供 scenes 分镜或 content 文本。", ext=ext)]

        scenes = []
        for item in raw_scenes:
            if isinstance(item, str):
                scenes.append(Scene(text=item))
            elif isinstance(item, dict):
                scenes.append(
                    Scene(
                        text=str(item.get("text") or ""),
                        title=str(item.get("title") or ""),
                        image=str(item.get("image") or ""),
                        duration=float(item.get("duration") or 2.5),
                        style=str(item.get("style") or "fade"),
                    )
                )
        spec = VideoSpec(
            filename=name,
            title=req.title.strip() or Path(name).stem,
            scenes=scenes,
            theme=req.theme,
            footer="由 AstrBot 生成",
            bridge=req.bridge,
            voice=req.voice,
            voice_name=req.voice_name,
            fps=req.fps,
        )
        result = build_video(spec, out_dir)
        results = [result]
        # 视频成功时通常还会生成一张封面图，一并发出去
        if result.ok and result.path is not None:
            cover = out_dir / f"{result.path.stem.split('.')[0]}_封面.png"
            if cover.exists():
                try:
                    results.append(
                        GenResult(
                            ok=True,
                            message="视频封面",
                            path=cover,
                            ext="png",
                            size=cover.stat().st_size,
                        )
                    )
                except Exception:
                    pass
        return results

    # ---- 可用性检查
    if kind in ("structured", "image", "archive") and ext in caps.STRUCTURED:
        fmt = caps.STRUCTURED[ext]
        if not fmt.available():
            need = fmt.needs
            msg = (
                f"当前环境缺少 {need} 依赖，暂时无法生成 .{ext} 文件。"
                f"请在 AstrBot 插件页为该插件安装依赖（requirements.txt），或改用其他格式。"
            )
            return [GenResult(ok=False, message=msg, ext=ext)]

    path = _unique_path(out_dir, name)
    blocks = parse_markdown(req.content or "")
    title = req.title.strip() or Path(name).stem

    try:
        # ---------------- 压缩包
        if kind == "archive":
            files = req.files or []
            if not files:
                if not (req.content or "").strip():
                    return [GenResult(ok=False, message="压缩包内容为空：请提供 files 列表或文本内容。", ext=ext)]
                inner_name = (req.title.strip() or "README") + ".txt"
                files = [{"name": inner_name, "content": req.content}]
            pairs: list[tuple[str, str]] = []
            for item in files:
                if isinstance(item, str):
                    pairs.append((f"file{len(pairs) + 1}.txt", item))
                elif isinstance(item, dict):
                    pairs.append((str(item.get("name") or f"file{len(pairs) + 1}.txt"), str(item.get("content") or "")))
            if ext == "zip":
                from .zipgen import build_zip

                size = build_zip(path, pairs)
            elif ext == "tar":
                from .zipgen import build_tar

                size = build_tar(path, pairs, gz=False)
            else:
                from .zipgen import build_tar

                size = build_tar(path, pairs, gz=True)
            listing = "、".join(n for n, _ in pairs[:8]) + ("…" if len(pairs) > 8 else "")
            return [
                GenResult(
                    ok=True,
                    message=f"已生成 {name}（{len(pairs)} 个文件：{listing}，{human_size(size)}）",
                    path=path,
                    ext=ext,
                    size=size,
                )
            ]

        # ---------------- 图片
        if kind == "image":
            from .imagegen import render_text_image

            if not (req.content or "").strip():
                return [GenResult(ok=False, message="图片内容为空。", ext=ext)]
            paths = render_text_image(
                blocks,
                path,
                title=req.title.strip(),
                theme_name=req.theme,
                width=max(480, min(int(req.width or 1080), 2160)),
            )
            results = []
            for p in paths:
                results.append(
                    GenResult(
                        ok=True,
                        message=f"已生成图片 {p.name}（{human_size(p.stat().st_size)}）",
                        path=p,
                        ext=ext,
                        size=p.stat().st_size,
                    )
                )
            return results

        # ---------------- Word
        if ext == "docx":
            from .docxgen import build_docx

            size = build_docx(blocks, path, title=title)
            return [GenResult(ok=True, message=f"已生成 Word 文档 {name}（{human_size(size)}）", path=path, ext=ext, size=size)]

        # ---------------- Excel
        if ext in ("xlsx", "xlsm"):
            from .xlsxgen import build_xlsx

            if not (req.content or "").strip() and not req.files:
                return [GenResult(ok=False, message="表格内容为空。", ext=ext)]
            size = build_xlsx(blocks, path, title=title)
            return [GenResult(ok=True, message=f"已生成 Excel 表格 {name}（{human_size(size)}）", path=path, ext=ext, size=size)]

        # ---------------- PPT
        if ext in ("pptx", "potx"):
            from .pptxgen import build_pptx

            if not (req.content or "").strip():
                return [GenResult(ok=False, message="演示文稿内容为空。", ext=ext)]
            size = build_pptx(blocks, path, title=title)
            return [GenResult(ok=True, message=f"已生成演示文稿 {name}（{human_size(size)}）", path=path, ext=ext, size=size)]

        # ---------------- PDF
        if ext == "pdf":
            from .pdfgen import build_image_pdf, build_pdf, can_embed_cjk

            if not (req.content or "").strip():
                return [GenResult(ok=False, message="PDF 内容为空。", ext=ext)]
            size = 0
            note = ""
            # 默认图片渲染：不依赖字体嵌入，中文 100% 正常
            if req.pdf_vector and can_embed_cjk():
                try:
                    size = build_pdf(blocks, path, title=title)
                    note = "（矢量渲染，可选中文字）"
                except Exception:
                    logger.warning("矢量 PDF 生成失败，回退图片渲染", exc_info=True)
                    size = 0
            if not size:
                try:
                    size, wrapper = build_image_pdf(blocks, path, title=title, theme=req.theme)
                    if wrapper == "reportlab":
                        note = "（图片渲染 · 标准 PDF）"
                    else:
                        note = "（图片渲染 · Pillow 直出：建议安装 reportlab 以获得更好的阅读器兼容性）"
                except Exception:
                    logger.warning("图片渲染失败，尝试 reportlab 文本模式", exc_info=True)
                    try:
                        size = build_pdf(blocks, path, title=title, fallback_cid=True)
                        note = "（兼容模式：未找到可嵌入字体，已用内置 CID 字体）"
                    except Exception:
                        logger.warning("reportlab 也不可用，改用纯标准库渲染", exc_info=True)
                        from .pdfraw import build_raw_pdf

                        size = build_raw_pdf(blocks, path, title=title)
                        note = "（纯标准库渲染，不依赖 Pillow / reportlab）"
            return [
                GenResult(
                    ok=True,
                    message=f"已生成 PDF {name}（{human_size(size)}）{note}",
                    path=path,
                    ext=ext,
                    size=size,
                )
            ]

        # ---------------- 文本类
        content = req.content if (req.content or "").strip() else ""
        if not content:
            return [GenResult(ok=False, message=f"内容为空，无法生成 {name}。", ext=ext)]

        if ext in _HTML_EXTS:
            raw = unwrap_code_fence(content)
            if "<html" in raw.lower() or "<!doctype" in raw.lower():
                size = write_text(path, raw)
            else:
                size = write_text(path, blocks_to_html_document(blocks, title))
        elif ext in _CSV_EXTS:
            if any(b.kind == "table" for b in blocks):
                size = write_text(path, blocks_to_csv(blocks, ","))
            else:
                size = write_text(path, unwrap_code_fence(content))
        elif ext in _TSV_EXTS:
            if any(b.kind == "table" for b in blocks):
                size = write_text(path, blocks_to_csv(blocks, "\t"))
            else:
                size = write_text(path, unwrap_code_fence(content))
        elif ext == "json":
            size = write_json(path, content)
        else:
            size = write_text(path, content)

        note = ""
        if kind == "unknown":
            note = "（该扩展名未在支持清单内，已按纯文本写入）"
        return [
            GenResult(ok=True, message=f"已生成 {name}（{human_size(size)}）{note}", path=path, ext=ext, size=size)
        ]
    except Exception as exc:  # pragma: no cover - 兜底
        logger.exception("生成 %s 失败", name)
        return [GenResult(ok=False, message=f"生成 {name} 时出错：{type(exc).__name__}: {exc}", ext=ext)]


def build_file(req: BuildRequest, out_dir: Path) -> list[GenResult]:
    """生成一个或多个文件。

    - 给了多个 files 且目标是压缩包 -> 打包成一个文件
    - 给了多个 files 且目标不是压缩包 -> 每个 files 项按自身扩展名生成
    - 否则按 filename 生成单个文件
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = caps.normalize_ext(req.filename)

    if req.files and ext not in caps.ARCHIVE_EXTS:
        results: list[GenResult] = []
        for item in req.files:
            name = item.get("name") if isinstance(item, dict) else None
            content = item.get("content") if isinstance(item, dict) else str(item)
            if not name:
                continue
            sub = BuildRequest(
                filename=name,
                content=content or "",
                title="",
                theme=req.theme,
                width=req.width,
            )
            results.extend(_build_one(sub, out_dir))
        if results:
            return results
        return [GenResult(ok=False, message="files 里没有有效的文件名。")]

    return _build_one(req, out_dir)
