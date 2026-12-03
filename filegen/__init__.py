"""文件生成器核心包（不依赖 AstrBot，可独立测试）。"""

from __future__ import annotations

from .builder import BuildRequest, build_file
from .caps import capability_report, kind_of, normalize_ext, summary_short
from .model import GenResult, human_size, safe_filename

__all__ = [
    "BuildRequest",
    "build_file",
    "capability_report",
    "kind_of",
    "normalize_ext",
    "summary_short",
    "GenResult",
    "human_size",
    "safe_filename",
]
