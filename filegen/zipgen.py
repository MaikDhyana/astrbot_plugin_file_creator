"""压缩包生成：zip / tar / tar.gz。"""

from __future__ import annotations

import gzip
import io
import tarfile
import zipfile
from pathlib import Path


def _clean_parts(name: str) -> str:
    """清洗归档内路径，禁止绝对路径与 .. 穿越。"""
    raw = (name or "").replace("\\", "/").strip()
    parts = [p for p in raw.split("/") if p not in ("", ".", "..")]
    if not parts:
        return "unnamed.txt"
    return "/".join(parts)


def build_zip(out_path: Path, files: list[tuple[str, str]]) -> int:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files:
            arc = _clean_parts(name)
            base, ext = arc.rsplit(".", 1) if "." in arc else (arc, "")
            idx = 2
            while arc in seen:
                arc = f"{base}({idx}).{ext}" if ext else f"{base}({idx})"
                idx += 1
            seen.add(arc)
            data = content.encode("utf-8") if isinstance(content, str) else content
            info = zipfile.ZipInfo(arc, date_time=(2024, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data)
    return out_path.stat().st_size


def build_tar(out_path: Path, files: list[tuple[str, str]], gz: bool = False) -> int:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[str] = set()
    mode = "w:gz" if gz else "w"
    with tarfile.open(out_path, mode) as tf:
        for name, content in files:
            arc = _clean_parts(name)
            base, ext = arc.rsplit(".", 1) if "." in arc else (arc, "")
            idx = 2
            while arc in seen:
                arc = f"{base}({idx}).{ext}" if ext else f"{base}({idx})"
                idx += 1
            seen.add(arc)
            data = content.encode("utf-8") if isinstance(content, str) else content
            info = tarfile.TarInfo(arc)
            info.size = len(data)
            info.mtime = 1704067200
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))
    return out_path.stat().st_size


def build_gz(out_path: Path, filename: str, content: str) -> int:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_path, "wb", mtime=1704067200) as fh:
        fh.write(content.encode("utf-8"))
    return out_path.stat().st_size
