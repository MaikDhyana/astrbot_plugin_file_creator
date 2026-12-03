"""视频生成：把内容渲染成短卡片视频（MP4 / GIF）。

设计：
- 用 Pillow 逐帧渲染（文字卡、图片卡、标题卡、淡入淡出、打字机效果）
- 有 ffmpeg 时编码成 H.264 MP4（手机 QQ 可直接播放）
- 没有 ffmpeg 时降级为动画 GIF，并明确告知用户
- 所有帧通过管道推给 ffmpeg，不在磁盘上堆中间文件
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


from astrbot.api import logger  # 上架规则：logger 只能从 astrbot.api 导入

DEFAULT_W = 720
DEFAULT_H = 1280
DEFAULT_FPS = 20
MAX_SECONDS = 90.0
MAX_PIXELS = 1080 * 1920

# 找 ffmpeg 的顺序：配置 > PATH > 常见安装位置
_FFMPEG_CANDIDATES = [
    # Android 上常见的手动安装位置（/data/local/tmp 需要 chmod 755 才能被 app 执行）
    "/data/local/tmp/ffmpeg",
    "/data/local/tmp/bin/ffmpeg",
    "/data/adb/ffmpeg",
    "/system/bin/ffmpeg",
    "/system/xbin/ffmpeg",
    "/data/data/com.termux/files/usr/bin/ffmpeg",
    # Linux / macOS / Windows
    "/usr/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
    "/opt/homebrew/bin/ffmpeg",
    "C:/ffmpeg/bin/ffmpeg.exe",
]

_ffmpeg_cache: str | None | bool = False


_ffmpeg_notes: list[str] = []


def probe_ffmpeg(path: str) -> tuple[bool, str]:
    """实际执行一次 -version，确认这个 ffmpeg 真的能用。

    只看文件存在是不够的：Android 上 /data/local/tmp 里的文件默认 700 权限，
    app 身份读不到也执行不了；SELinux 也可能拦下。
    """
    try:
        if not Path(path).is_file():
            return False, "文件不存在"
    except OSError:
        return False, "无法访问"
    if not os.access(path, os.X_OK):
        return False, "没有执行权限（需要 chmod 755）"
    try:
        out = subprocess.run(
            [path, "-version"],
            capture_output=True,
            timeout=15,
            text=True,
            errors="ignore",
        )
    except PermissionError:
        return False, "系统拒绝了执行（SELinux 限制）"
    except Exception as exc:  # noqa: BLE001
        return False, f"执行失败：{type(exc).__name__}"
    if out.returncode != 0:
        return False, f"返回码 {out.returncode}"
    first = (out.stdout or "").splitlines()[0] if out.stdout else "ffmpeg"
    return True, first.strip()[:80]


def find_ffmpeg(configured: str = "") -> str | None:
    """返回真正能执行的 ffmpeg 路径，找不到返回 None。"""
    global _ffmpeg_cache
    if configured:
        ok, note = probe_ffmpeg(configured)
        if ok:
            return configured
        found = shutil.which(configured)
        if found:
            ok2, note = probe_ffmpeg(found)
            if ok2:
                return found
        logger.warning("[视频] 配置的 ffmpeg 不可用：%s（%s）", configured, note)
    if _ffmpeg_cache is not False:
        return _ffmpeg_cache  # type: ignore[return-value]

    _ffmpeg_notes.clear()
    path = None
    which = shutil.which("ffmpeg")
    if which:
        ok, note = probe_ffmpeg(which)
        if ok:
            path = which
        else:
            _ffmpeg_notes.append(f"{which}: {note}")

    if not path:
        for cand in _FFMPEG_CANDIDATES:
            try:
                if not Path(cand).is_file():
                    continue
            except OSError:
                continue
            ok, note = probe_ffmpeg(cand)
            if ok:
                path = cand
                break
            # 只记录有代表性的失败（权限/SELinux），避免噪音
            if "权限" in note or "SELinux" in note or "拒绝" in note:
                _ffmpeg_notes.append(f"{cand}: {note}")

    _ffmpeg_cache = path
    if path:
        logger.info("[视频] 使用 ffmpeg：%s", path)
    else:
        for note in _ffmpeg_notes[:5]:
            logger.info("[视频] ffmpeg 不可用 → %s", note)
        logger.info("[视频] 未找到可用的 ffmpeg，视频将降级为 GIF")
    return path


def ffmpeg_status() -> str:
    """给自检用的 ffmpeg 状态描述。"""
    path = find_ffmpeg()
    if path:
        ok, note = probe_ffmpeg(path)
        return f"ffmpeg ✓ {note}" if ok else f"ffmpeg 异常：{note}"
    if _ffmpeg_notes:
        return "ffmpeg ✗ " + "；".join(_ffmpeg_notes[:3])
    return "ffmpeg ✗ 未找到（视频会降级为 GIF）"


def ffmpeg_has_encoder(ffmpeg: str, encoder: str) -> bool:
    """探测 ffmpeg 是否带某个编码器。"""
    try:
        out = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True,
            timeout=15,
            text=True,
            errors="ignore",
        )
        return encoder in (out.stdout or "")
    except Exception:
        return False


@dataclass
class Scene:
    """一个镜头。"""

    text: str = ""
    title: str = ""
    image: str = ""       # 本地路径或 http(s) URL
    duration: float = 2.5
    style: str = "fade"   # fade / typewriter / slide / none


@dataclass
class VideoSpec:
    filename: str = "视频.mp4"
    title: str = ""
    scenes: list[Scene] = field(default_factory=list)
    width: int = DEFAULT_W
    height: int = DEFAULT_H
    fps: int = DEFAULT_FPS
    theme: str = "light"
    footer: str = "由 AstrBot 生成"
    bridge: str = ""      # Termux 编码服务地址，留空自动探测
    voice: bool = True    # 是否加 AI 配音
    voice_name: str = "female"  # 音色


_ERROR_TIPS = (
    "视频生成失败了。常见原因：内容太长、图片下载失败、或设备性能不足。"
)


def _clamp_size(width: int, height: int) -> tuple[int, int]:
    """限制分辨率，H.264 要求偶数边长。"""
    width = max(240, min(int(width), 1920))
    height = max(240, min(int(height), 1920))
    pixels = width * height
    if pixels > MAX_PIXELS:
        scale = (MAX_PIXELS / pixels) ** 0.5
        width = int(width * scale)
        height = int(height * scale)
    width -= width % 2
    height -= height % 2
    return width, height


def estimate_build_seconds(scene_count: int, has_voice: bool, total_duration: float) -> float:
    """粗估生成耗时，用来决定要不要先给用户提个醒。

    实测：每句配音约 2.5 秒（联网 TTS），每个镜头渲染约 1.6 秒，
    编码约按视频时长的 0.25 倍，再加固定开销。
    """
    scene_count = max(1, int(scene_count or 1))
    tts = scene_count * 3.0 if has_voice else 0.0
    render = scene_count * 2.0
    encode = max(1.0, float(total_duration or 0) * 0.3)
    return tts + render + encode + 4.0
