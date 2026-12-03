"""视频渲染与编码。"""

from __future__ import annotations

import math
import os
import subprocess
import time
import urllib.request
from pathlib import Path

from .model import GenResult, human_size
from .videoenv import (
    DEFAULT_FPS,
    DEFAULT_H,
    DEFAULT_W,
    MAX_SECONDS,
    Scene,
    VideoSpec,
    _clamp_size,
    ffmpeg_has_encoder,
    find_ffmpeg,
)

from astrbot.api import logger  # 上架规则：logger 只能从 astrbot.api 导入

THEMES = {
    "light": {
        "bg": (248, 250, 252),
        "bg_top": (238, 242, 255),
        "bg_bottom": (226, 232, 240),
        "card": (255, 255, 255, 232),
        "card_edge": (255, 255, 255, 255),
        "text": (31, 41, 51),
        "title": (30, 58, 138),
        "accent": (59, 130, 246),
        "footer": (100, 116, 139),
        "deco": [(59, 130, 246), (236, 72, 153), (16, 185, 129)],
        "particle": (148, 163, 184),
        "shadow": 45,
    },
    "dark": {
        "bg": (24, 26, 32),
        "bg_top": (15, 23, 42),
        "bg_bottom": (30, 41, 59),
        "card": (255, 255, 255, 26),
        "card_edge": (148, 163, 184, 70),
        "text": (226, 232, 240),
        "title": (147, 197, 253),
        "accent": (96, 165, 250),
        "footer": (148, 163, 184),
        "deco": [(96, 165, 250), (244, 114, 182), (52, 211, 153)],
        "particle": (71, 85, 105),
        "shadow": 70,
    },
    "vivid": {
        "bg": (49, 46, 129),
        "bg_top": (67, 56, 202),
        "bg_bottom": (126, 34, 206),
        "card": (255, 255, 255, 30),
        "card_edge": (255, 255, 255, 80),
        "text": (241, 245, 249),
        "title": (255, 255, 255),
        "accent": (251, 191, 36),
        "footer": (196, 181, 253),
        "deco": [(251, 191, 36), (244, 114, 182), (34, 211, 238)],
        "particle": (129, 140, 248),
        "shadow": 90,
    },
}

_gradient_cache: dict[tuple, object] = {}


def _gradient(width: int, height: int, top: tuple, bottom: tuple):
    """垂直线性渐变（1px 宽再拉伸，很快）。"""
    from PIL import Image

    key = (width, height, top, bottom)
    hit = _gradient_cache.get(key)
    if hit is not None:
        return hit
    strip = Image.new("RGB", (1, height))
    for y in range(height):
        t = y / max(1, height - 1)
        strip.putpixel(
            (0, y),
            tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)),
        )
    img = strip.resize((width, height))
    _gradient_cache[key] = img
    return img


_glow_cache: dict[tuple, object] = {}


def _glow_layer(width: int, height: int, theme: dict):
    from PIL import Image, ImageDraw, ImageFilter

    key = (width, height, theme["bg_top"])
    hit = _glow_cache.get(key)
    if hit is not None:
        return hit
    # 在 1/4 尺寸上画再放大：大半径模糊直接做会吃 1~2 秒
    sw, sh = max(1, width // 4), max(1, height // 4)
    glow = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse(
        [-int(sw * 0.35), -int(sh * 0.18), int(sw * 0.55), int(sh * 0.22)],
        fill=(255, 255, 255, 22),
    )
    gd.ellipse(
        [int(sw * 0.62), int(sh * 0.55), sw + int(sw * 0.4), sh + int(sh * 0.15)],
        fill=(255, 255, 255, 16),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(18)).resize((width, height), Image.BILINEAR)
    _glow_cache[key] = glow
    return glow


_particle_layer = None
_particle_seed = 0


def _draw_particles(frame, theme: dict, progress: float) -> None:
    """在帧上叠加缓慢漂浮的粒子，制造「画面在呼吸」的感觉。"""
    from PIL import Image, ImageDraw

    global _particle_layer, _particle_seed
    w, h = frame.size
    key = (w, h)
    if _particle_layer is None or _particle_seed != key:
        import random

        _particle_layer = []
        _particle_seed = key
        rng = random.Random(20240101)  # 固定种子，保证每次布局一致
        for _ in range(34):
            _particle_layer.append(
                (
                    rng.random(),
                    rng.random(),
                    0.10 + rng.random() * 0.25,    # 漂移速度
                    2 + rng.randint(0, 3),         # 半径
                    70 + rng.randint(0, 90),       # 透明度
                )
            )

    # 直接在帧上用 RGBA 混合画粒子：省掉每帧新建 2.7MB 透明层 + 整帧 paste
    base = theme.get("particle", (255, 255, 255))
    try:
        draw = ImageDraw.Draw(frame, "RGBA")
        for bx, by, speed, r, alpha in _particle_layer:
            x = (bx * w + progress * w * 0.18 * speed) % w
            y = (by * h - progress * h * 0.22 * speed) % h
            draw.ellipse(
                [x - r, y - r, x + r, y + r],
                fill=(base[0], base[1], base[2], alpha),
            )
    except Exception:
        # 老版本 Pillow 不支持 RGBA 模式绘制，退回图层合成
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        for bx, by, speed, r, alpha in _particle_layer:
            x = (bx * w + progress * w * 0.18 * speed) % w
            y = (by * h - progress * h * 0.22 * speed) % h
            draw.ellipse(
                [x - r, y - r, x + r, y + r],
                fill=(base[0], base[1], base[2], alpha),
            )
        frame.paste(layer, (0, 0), layer)


def _draw_card(canvas, box, theme, radius: int = 28) -> None:
    """在画布上画一个带轻微阴影的半透明圆角卡片。"""
    from PIL import Image, ImageDraw, ImageFilter

    x1, y1, x2, y2 = box
    if x2 - x1 < 20 or y2 - y1 < 20:
        return
    pad = 40
    w = x2 - x1 + pad * 2
    h = y2 - y1 + pad * 2
    shadow_alpha = theme.get("shadow", 45)

    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(
        [pad, pad + 8, pad + (x2 - x1), pad + 8 + (y2 - y1)],
        radius=radius,
        fill=(0, 0, 0, shadow_alpha),
    )
    layer = layer.filter(ImageFilter.GaussianBlur(14))

    body = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(body)
    bd.rounded_rectangle(
        [pad, pad, pad + (x2 - x1), pad + (y2 - y1)],
        radius=radius,
        fill=theme["card"],
        outline=theme.get("card_edge"),
        width=2,
    )
    merged = Image.alpha_composite(layer, body)
    canvas.paste(merged, (x1 - pad, y1 - pad), merged)


_font_cache: dict[tuple[int, bool], object] = {}


def _font(size: int, bold: bool = False):
    from PIL import ImageFont

    key = (size, bold)
    if key in _font_cache:
        return _font_cache[key]
    from .fonts import find_cjk_font

    # 注意：这里不要调用 find_bold_font()，它首次会触发全盘字体扫描（约 1 秒）。
    # 视频渲染每帧都要取字体，这个开销必须避免。粗体用更大字号 + 颜色区分即可。
    cand = find_cjk_font()
    font = None
    if cand:
        path, idx, _ = cand
        try:
            font = ImageFont.truetype(path, size, index=idx)
        except Exception:
            try:
                font = ImageFont.truetype(path, size)
            except Exception:
                logger.warning("[视频] 字体加载失败：%s", path, exc_info=True)
    if font is None:
        from PIL import ImageFont as _IF

        try:
            font = _IF.load_default()
        except Exception:
            font = None
    _font_cache[key] = font
    return font


_NO_LINE_START = "，。、；：！？）》」』”’,.;:!?)]}%》〉"


def _wrap(text: str, font, max_width: int) -> list[str]:
    from PIL import Image, ImageDraw

    probe = Image.new("RGB", (max_width, 10), (0, 0, 0))
    draw = ImageDraw.Draw(probe)
    lines: list[str] = []
    for raw in (text or "").split("\n"):
        if not raw:
            lines.append("")
            continue
        cur = ""
        for ch in raw:
            test = cur + ch
            try:
                width = draw.textlength(test, font=font)
            except AttributeError:
                width = len(test) * font.size * 0.6
            if width <= max_width or not cur:
                cur = test
                continue
            if ch in _NO_LINE_START and cur:
                # 避头标点：挤到本行末尾，不另起一行
                lines.append(cur + ch)
                cur = ""
            else:
                lines.append(cur)
                cur = ch
        lines.append(cur)
    return lines


def _load_image(src: str, size: tuple[int, int]):
    """加载图片并裁剪成 cover 尺寸。支持本地路径与 http(s)。"""
    from PIL import Image

    path = src
    if src.startswith(("http://", "https://")):
        req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = resp.read(8 * 1024 * 1024)
        import io

        img = Image.open(io.BytesIO(data))
    else:
        img = Image.open(path)
    img = img.convert("RGB")
    target_w, target_h = size
    scale = max(target_w / img.width, target_h / img.height)
    new = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))))
    left = (new.width - target_w) // 2
    top = (new.height - target_h) // 2
    return new.crop((left, top, left + target_w, top + target_h))


def _text_size(draw, text: str, font) -> float:
    try:
        return draw.textlength(text, font=font)
    except AttributeError:
        return len(text) * getattr(font, "size", 16) * 0.6


def _render_scene_base(
    scene: Scene,
    spec: VideoSpec,
    width: int,
    height: int,
    scene_index: int = 0,
    total_scenes: int = 1,
):
    """渲染一个场景的静态画面：渐变背景 + 半透明圆角卡片 + 装饰。"""
    from PIL import Image, ImageDraw

    theme = THEMES.get(spec.theme, THEMES["light"])
    canvas = _gradient(width, height, theme["bg_top"], theme["bg_bottom"]).copy()

    # 柔和光斑（按尺寸缓存，避免每个场景都做一次大半径模糊）
    glow = _glow_layer(width, height, theme)
    if glow is not None:
        canvas = Image.alpha_composite(canvas.convert("RGBA"), glow).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    margin = int(width * 0.085)
    content_w = width - margin * 2
    y = int(height * 0.095)

    # 左上角三个彩色装饰点
    for i, color in enumerate(theme["deco"]):
        cx = margin + i * 24
        draw.ellipse([cx - 7, y - 7, cx + 7, y + 7], fill=color)
    y += int(height * 0.055)

    # 顶部栏目标题（居中）
    if spec.title:
        hfont = _font(max(20, int(width * 0.036)), bold=True)
        if hfont:
            for line in _wrap(spec.title, hfont, content_w):
                tw = _text_size(draw, line, hfont)
                draw.text(((width - tw) / 2, y), line, font=hfont, fill=theme["footer"])
                y += int(hfont.size * 1.45)
            y += int(height * 0.03)

    # 图片场景：图片占上半部分，不套卡片
    if scene.image:
        try:
            img_h = int(height * 0.40)
            img = _load_image(scene.image, (width, img_h))
            canvas.paste(img, (0, int(height * 0.17)))
            y = int(height * 0.17) + img_h + int(height * 0.045)
        except Exception:
            logger.warning("[视频] 图片加载失败：%s", scene.image, exc_info=True)

    # 先把文字排成块，才能决定卡片高度
    blocks: list[tuple[str, object, tuple, int]] = []
    if scene.title:
        tfont = _font(max(24, int(width * 0.056)), bold=True)
        if tfont:
            for line in _wrap(scene.title, tfont, content_w - 72):
                blocks.append((line, tfont, theme["title"], int(tfont.size * 1.42)))
            blocks.append(("", None, theme["text"], int(height * 0.018)))
    if scene.text:
        n = len(scene.text)
        ratio = 0.078 if n <= 20 else (0.064 if n <= 60 else (0.052 if n <= 120 else 0.043))
        bfont = _font(max(20, int(width * ratio)))
        if bfont:
            for line in _wrap(scene.text, bfont, content_w - 72):
                blocks.append((line, bfont, theme["text"], int(bfont.size * 1.60)))

    if blocks:
        text_h = sum(b[3] for b in blocks)
        pad = int(height * 0.042)
        total_h = text_h + pad * 2
        min_top = int(height * 0.15)
        if scene.image:
            card_top = y
        else:
            # 没图片时卡片垂直居中，避免下半屏大片留白
            card_top = max(min_top, (height - total_h) // 2)
        card_bottom = card_top + total_h
        max_bottom = height - int(height * 0.13)
        if card_bottom > max_bottom:
            card_bottom = max_bottom
            card_top = min(card_top, card_bottom - 60)
        if card_bottom - card_top > 60:
            _draw_card(canvas, (margin, card_top, width - margin, card_bottom), theme)
            y = card_top + pad

    # 画文字
    for text, font, color, line_h in blocks:
        if font is not None and text:
            tw = _text_size(draw, text, font)
            draw.text(((width - tw) / 2, y), text, font=font, fill=color)
        y += line_h

    # 底部进度点（多镜头时）
    if total_scenes > 1:
        dot_y = height - int(height * 0.072)
        gap = 20
        total_w = (total_scenes - 1) * gap
        start_x = (width - total_w) / 2
        for i in range(total_scenes):
            cx = start_x + i * gap
            r = 5 if i == scene_index else 3
            color = theme["accent"] if i == scene_index else theme["footer"]
            draw.ellipse([cx - r, dot_y - r, cx + r, dot_y + r], fill=color)

    # 页脚
    if spec.footer:
        ffont = _font(max(14, int(width * 0.022)))
        if ffont:
            fw = _text_size(draw, spec.footer, ffont)
            draw.text(
                ((width - fw) / 2, height - int(height * 0.045)),
                spec.footer,
                font=ffont,
                fill=theme["footer"],
            )

    return canvas


def _clamp_scene_durations(scenes, max_seconds: float = MAX_SECONDS) -> None:
    """按比例压缩镜头时长，使总时长不超过 max_seconds。

    必须在配音（synthesize_scenes）之前调用：配音会用语音实测时长覆盖镜头时长，
    若先配音再压缩，画面会被压短而音频保持原长，-shortest 会截断音频尾部。
    """
    if not scenes:
        return
    total_seconds = sum(max(0.4, s.duration) for s in scenes)
    if total_seconds <= max_seconds:
        return
    scale = max_seconds / total_seconds
    for s in scenes:
        s.duration = max(0.4, s.duration * scale)


_ZOOM_STEPS = 12  # zoom 动效的预生成档位数（0.75%/档，肉眼无感）


def _iter_frames(spec: VideoSpec, width: int, height: int, fps: int):
    """逐帧产出 RGB 图像。"""
    from PIL import Image

    theme = THEMES.get(spec.theme, THEMES["light"])
    bg = Image.new("RGB", (width, height), theme["bg"])
    scenes = spec.scenes or [Scene(text=spec.title or " ")]
    # 时长压缩已提前到 build_video() 里、配音之前完成；这里不再压缩，
    # 否则配音写入的实测时长会被再次压短，导致音画不同步。

    _zoom_pool = None
    total = len(scenes)
    for idx, scene in enumerate(scenes):
        base = _render_scene_base(scene, spec, width, height, idx, total)
        # 向上取整：向下取整会让每个镜头少 1 帧，多镜头累积后音画就对不上了
        frames = max(2, int(math.ceil(max(0.4, scene.duration) * fps)))
        style = (scene.style or "fade").lower()

        if style == "typewriter" and scene.text:
            chars = list(scene.text)
            last = None
            step = 2  # 每两帧更新一次，减少重复渲染
            for i in range(frames):
                if last is not None and i % step:
                    yield last
                    continue
                ratio = min(1.0, (i + 1) / max(1, frames * 0.65))
                shown = "".join(chars[: max(1, int(len(chars) * ratio))])
                frame_scene = Scene(
                    text=shown,
                    title=scene.title,
                    image=scene.image,
                    duration=scene.duration,
                    style="none",
                )
                last = _render_scene_base(frame_scene, spec, width, height, idx, total)
                yield last
            continue

        fade_frames = max(1, int(frames * 0.18))
        for i in range(frames):
            if style == "none":
                yield base
                continue
            if style == "zoom":
                # 缓慢推近 + 漂浮粒子。
                # 每帧都做一次全尺寸 resize 太贵（720x1280 约 25ms/帧），
                # 改成预生成若干档缩放图，帧只负责挑一档 + copy。
                if _zoom_pool is None:
                    _zoom_pool = []
                    for k in range(_ZOOM_STEPS):
                        ratio = k / max(1, _ZOOM_STEPS - 1)
                        sc = 1.0 + 0.09 * ratio
                        w2, h2 = int(width * sc), int(height * sc)
                        zoomed = base.resize((w2, h2))
                        left = (w2 - width) // 2
                        top = (h2 - height) // 2
                        _zoom_pool.append(
                            zoomed.crop((left, top, left + width, top + height))
                        )
                progress = i / max(1, frames - 1)
                step = min(_ZOOM_STEPS - 1, int(progress * (_ZOOM_STEPS - 1) + 0.5))
                frame = _zoom_pool[step].copy()
                if spec.theme != "none":
                    _draw_particles(frame, theme, progress)
                yield frame
                continue
            if style == "slide":
                # 轻微上移
                offset = int(height * 0.03 * (1 - i / max(1, frames - 1)))
                frame = Image.new("RGB", (width, height), theme["bg"])
                frame.paste(base, (0, offset))
                yield frame
                continue
            # fade：两端渐隐
            if i < fade_frames:
                alpha = (i + 1) / fade_frames
            elif i >= frames - fade_frames:
                alpha = max(0.0, (frames - i) / fade_frames)
            else:
                alpha = 1.0
            yield Image.blend(bg, base, alpha)

        logger.debug("[视频] 场景 %d 完成，%d 帧", idx + 1, frames)


def _mux_audio(ffmpeg: str, video: Path, audio: bytes, out_path: Path) -> bool:
    """把旁白音轨合进无声视频。"""
    import tempfile

    tmp_audio = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as fh:
            fh.write(audio)
            tmp_audio = fh.name
        cmd = [
            ffmpeg, "-y", "-loglevel", "error",
            "-i", str(video),
            "-i", tmp_audio,
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "96k",
            # 无旁白镜头（纯图/纯标题）不产生音频，用静音补齐到视频长度，
            # 否则 -shortest 会把结尾无旁白镜头整段切掉（5.4s 画面只出 3.0s）。
            "-af", "apad",
            "-shortest",
            str(out_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=180)
        return proc.returncode == 0
    except Exception:
        logger.warning("[视频] 音频合并失败", exc_info=True)
        return False
    finally:
        if tmp_audio:
            try:
                os.unlink(tmp_audio)
            except OSError:
                pass


def _encode_mp4(spec: VideoSpec, out_path: Path, width: int, height: int, fps: int) -> str:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("没有 ffmpeg")

    encoder = "libx264" if ffmpeg_has_encoder(ffmpeg, "libx264") else "mpeg4"
    cmd = [
        ffmpeg, "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}", "-r", str(fps), "-i", "-",
        "-c:v", encoder,
    ]
    if encoder == "libx264":
        cmd += ["-preset", "veryfast", "-crf", "23"]
    else:
        cmd += ["-q:v", "5"]
    cmd += [
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        str(out_path),
    ]

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    err = b""
    try:
        assert proc.stdin is not None
        for frame in _iter_frames(spec, width, height, fps):
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        proc.wait(timeout=180)
        if proc.stderr is not None:
            err = proc.stderr.read() or b""
    except Exception:
        proc.kill()
        raise
    if proc.returncode != 0:
        tail = err[-400:].decode("utf-8", "ignore")
        raise RuntimeError(f"ffmpeg 编码失败：{tail}")
    return encoder


def _encode_gif(spec: VideoSpec, out_path: Path, width: int, height: int, fps: int) -> int:
    """没有 ffmpeg 时的降级：输出动画 GIF。"""
    from PIL import Image

    frames = []
    limit = 120  # 控制体积
    for idx, frame in enumerate(_iter_frames(spec, width, height, fps)):
        if idx >= limit:
            break
        # 自适应调色板，否则颜色被压成一样、动效全失真
        frames.append(frame.convert("P", palette=Image.ADAPTIVE, colors=128))
    if not frames:
        raise RuntimeError("没有可编码的帧")
    frames[0].save(
        out_path,
        save_all=True,
        append_images=frames[1:],
        duration=int(1000 / max(1, fps)),
        loop=0,
        optimize=False,   # 关键：开了会把重复帧合并，动效直接没了
    )
    return len(frames)


def _unique_video_path(out_dir: Path, filename: str) -> Path:
    """原子占用文件名，避免多次生成同名视频互相覆盖。

    之前这里直接用 out_dir / filename，导致每次 /做视频 都写同一个文件，
    后一次把前一次覆盖掉，看起来就像「内容没变」。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    stem, ext = os.path.splitext(filename)
    for idx in range(0, 200):
        name = filename if idx == 0 else f"{stem}({idx + 1}){ext}"
        candidate = out_dir / name
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            continue
        else:
            os.close(fd)
            return candidate
    return out_dir / f"{stem}_{int(time.time())}{ext}"


def _probe_bridge(url: str) -> bool:
    """探测 Termux 编码服务是否在线且带 ffmpeg。"""
    import json
    import urllib.request

    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/health", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        return bool(data.get("ok")) and bool(data.get("ffmpeg"))
    except Exception:
        return False


import time as _time

_bridge_cache: str | None = None
_bridge_cache_at: float = 0.0
_BRIDGE_OK_TTL = 300.0     # 探测成功缓存 5 分钟
_BRIDGE_FAIL_TTL = 60.0    # 探测失败 60 秒后才重试，避免每次生成都等超时


def find_bridge(configured: str = "") -> str | None:
    """找一个可用的 Termux 编码服务（带缓存，避免每次生成都探测）。

    成功缓存 5 分钟；失败只隔 60 秒才重试——这样 Termux 服务晚启动也能自动恢复。
    """
    global _bridge_cache, _bridge_cache_at
    now = _time.time()

    if configured:
        url = configured.strip().rstrip("/")
        if _bridge_cache == url and now - _bridge_cache_at < _BRIDGE_OK_TTL:
            return url
        if _probe_bridge(url):
            _bridge_cache, _bridge_cache_at = url, now
            return url
        _bridge_cache, _bridge_cache_at = None, now
        return None

    if _bridge_cache is not None and now - _bridge_cache_at < _BRIDGE_OK_TTL:
        return _bridge_cache
    if _bridge_cache is None and _bridge_cache_at and now - _bridge_cache_at < _BRIDGE_FAIL_TTL:
        return None
    candidates = []
    if configured:
        candidates.append(configured.strip())
    candidates.extend(
        [
            "http://127.0.0.1:8765",
            "http://localhost:8765",
        ]
    )
    seen = set()
    for url in candidates:
        url = url.rstrip("/")
        if not url or url in seen:
            continue
        seen.add(url)
        if _probe_bridge(url):
            logger.info("[视频] 使用 Termux 编码服务：%s", url)
            _bridge_cache, _bridge_cache_at = url, now
            return url
    _bridge_cache, _bridge_cache_at = None, now
    return None


def _encode_via_bridge(
    spec: VideoSpec, out_path: Path, width: int, height: int, fps: int, bridge: str
) -> int:
    """把帧发给 Termux 侧的 ffmpeg 编码，收回 MP4。"""
    import io
    import urllib.request
    import zipfile

    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for idx, frame in enumerate(_iter_frames(spec, width, height, fps)):
            jpg = io.BytesIO()
            frame.save(jpg, "JPEG", quality=88)
            zf.writestr(f"{idx:05d}.jpg", jpg.getvalue())
            count += 1
        audio = getattr(spec, "_audio", None)
        if audio:
            zf.writestr("audio.mp3", audio)
    if not count:
        raise RuntimeError("没有可编码的帧")

    url = f"{bridge.rstrip('/')}/encode?w={width}&h={height}&fps={fps}"
    req = urllib.request.Request(
        url,
        data=buf.getvalue(),
        method="POST",
        headers={"Content-Type": "application/octet-stream"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = resp.read()
    if len(data) < 64 or b"ftyp" not in data[:32]:
        head = data[:32]
        raise RuntimeError(f"编码服务返回的不是 MP4：{head!r}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(data)
    return count


def _save_cover(spec: VideoSpec, out_dir: Path, width: int, height: int) -> Path | None:
    """渲染一帧封面图（不带进度点、不带页脚），失败返回 None。"""
    import dataclasses

    try:
        if not spec.scenes:
            return None
        scene = spec.scenes[0]
        out_dir.mkdir(parents=True, exist_ok=True)
        cover_spec = dataclasses.replace(spec, footer="")
        img = _render_scene_base(scene, cover_spec, width, height, 0, 1)
        path = out_dir / f"{Path(spec.filename).stem}_封面.png"
        img.save(path)
        return path
    except Exception:
        logger.debug("[视频] 封面生成失败", exc_info=True)
        return None


def build_video(spec: VideoSpec, out_dir: Path) -> GenResult:
    """生成视频，写入 out_dir，返回结果。"""
    width, height = _clamp_size(spec.width or DEFAULT_W, spec.height or DEFAULT_H)
    fps = max(8, min(int(spec.fps or DEFAULT_FPS), 30))
    out_dir.mkdir(parents=True, exist_ok=True)

    ffmpeg = find_ffmpeg()
    want_mp4 = spec.filename.lower().endswith((".mp4", ".mov", ".m4v"))

    # 先压缩总时长到 MAX_SECONDS，再做配音：
    # 顺序反了会让画面被压短、音频保持原长，-shortest 把音频截断。
    _clamp_scene_durations(spec.scenes)

    # ---- 配音：先合成语音，再按语音长度调整每个镜头时长
    audio: bytes | None = None
    voice_used = ""
    if spec.voice:
        try:
            from .tts import is_available, resolve_voice, synthesize_scenes

            if is_available():
                from .tts import set_cache_dir

                voice_used = resolve_voice(spec.voice_name)
                # 缓存放在同级的 tts_cache 目录：_cleanup_old_files 只清 files/ 下的文件
                set_cache_dir(out_dir.parent / "tts_cache")
                audio, durations = synthesize_scenes(spec.scenes, voice_used)
                if audio:
                    for scene, dur in durations:
                        # 必须和语音严格对齐：音频是连续拼接的，
                        # 画面这边多加的余量会导致越往后错位越多。
                        scene.duration = max(1.0, dur)
                    logger.info(
                        "[视频] 配音完成：%d 段，共 %d KB", len(durations), len(audio) // 1024
                    )
                else:
                    logger.info("[视频] 配音不可用，改为无声视频")
        except Exception:
            logger.warning("[视频] 配音流程异常，改为无声视频", exc_info=True)

    if ffmpeg and want_mp4:
        out_path = _unique_video_path(out_dir, spec.filename)
        try:
            if audio:
                silent = out_path.with_name(out_path.stem + ".silent.mp4")
                encoder = _encode_mp4(spec, silent, width, height, fps)
                if not _mux_audio(ffmpeg, silent, audio, out_path):
                    silent.replace(out_path)
                else:
                    silent.unlink(missing_ok=True)
            else:
                encoder = _encode_mp4(spec, out_path, width, height, fps)
        except Exception as exc:  # noqa: BLE001
            out_path.unlink(missing_ok=True)
            logger.exception("[视频] MP4 编码失败")
            return GenResult(
                ok=False,
                message=f"视频编码失败：{type(exc).__name__}: {exc}",
                ext="mp4",
            )
        size = out_path.stat().st_size
        _save_cover(spec, out_dir, width, height)
        note = "（H.264）" if encoder == "libx264" else "（MPEG-4）"
        if audio:
            note += f"（含 AI 配音 {voice_used}）"
        return GenResult(
            ok=True,
            message=f"已生成视频 {spec.filename}{note}（{human_size(size)}，{width}x{height}@{fps}fps）",
            path=out_path,
            ext="mp4",
            size=size,
        )

    # 本地没有 ffmpeg：试试 Termux 的编码服务
    bridge = find_bridge(getattr(spec, "bridge", "") or "")
    if bridge and want_mp4:
        spec._audio = audio  # 交给 Termux 侧一起合并
        out_path = _unique_video_path(out_dir, spec.filename)
        try:
            count = _encode_via_bridge(spec, out_path, width, height, fps, bridge)
        except Exception as exc:  # noqa: BLE001
            out_path.unlink(missing_ok=True)
            logger.warning("[视频] Termux 编码服务失败：%s", exc, exc_info=True)
            globals()["_bridge_cache"] = None  # 下次重新探测，避免死缓存
            globals()["_bridge_cache_at"] = 0.0
        else:
            size = out_path.stat().st_size
            _save_cover(spec, out_dir, width, height)
            return GenResult(
                ok=True,
                message=(
                    f"已生成视频 {spec.filename}（H.264，Termux 编码，{human_size(size)}，"
                    f"{width}x{height}@{fps}fps，{count} 帧）"
                ),
                path=out_path,
                ext="mp4",
                size=size,
            )

    # 降级：GIF（GIF 体积大，缩小一档）
    gif_name = Path(spec.filename).stem + ".gif"
    out_path = _unique_video_path(out_dir, gif_name)
    gif_w = min(width, 480)
    gif_h = int(height * gif_w / width) // 2 * 2
    try:
        count = _encode_gif(spec, out_path, gif_w, gif_h, min(fps, 12))
    except Exception as exc:  # noqa: BLE001
        out_path.unlink(missing_ok=True)
        logger.exception("[视频] GIF 编码失败")
        return GenResult(
            ok=False,
            message=f"视频生成失败：{type(exc).__name__}: {exc}",
            ext="gif",
        )
    size = out_path.stat().st_size
    reason = "当前环境没有可用的 ffmpeg" if not ffmpeg else "目标格式不是 MP4"
    if want_mp4 and not bridge:
        reason += "（也没检测到 Termux 编码服务）"
    return GenResult(
        ok=True,
        message=(
            f"{reason}，已生成动图 {gif_name}（{human_size(size)}，{count} 帧）。"
            "想要真正的 MP4 需要在设备上安装 ffmpeg，或在插件配置里填写 ffmpeg 路径。"
        ),
        path=out_path,
        ext="gif",
        size=size,
    )
