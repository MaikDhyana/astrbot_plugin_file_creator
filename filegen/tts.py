"""语音合成（配音）。

用 edge-tts 调微软的在线 TTS，把每句台词转成语音，再拼成整段旁白。
没有网络或没装 edge-tts 时返回 None，视频就退化成无声版，不影响生成。
"""

from __future__ import annotations

import asyncio

from astrbot.api import logger  # 上架规则：logger 只能从 astrbot.api 导入

# 常用中文音色（配置里填左边的名字即可）
VOICES = {
    "female": "zh-CN-XiaoxiaoNeural",        # 晓晓，温柔女声
    "male": "zh-CN-YunxiNeural",             # 云希，年轻男声
    "girl": "zh-CN-XiaoyiNeural",            # 晓伊，少女音
    "boy": "zh-CN-YunxiaNeural",             # 云夏，少年音
    "news": "zh-CN-YunyangNeural",           # 云扬，新闻播报
    "narrator": "zh-CN-YunjianNeural",       # 云健，沉稳男声
    "dongbei": "zh-CN-liaoning-XiaobeiNeural",  # 东北话
    "shaanxi": "zh-CN-shaanxi-XiaoniNeural",    # 陕西话
    "cantonese": "zh-HK-HiuMaanNeural",      # 粤语
    "taiwan": "zh-TW-HsiaoChenNeural",       # 台湾腔
}
DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_RATE = 4.0  # 中文约 4 字/秒


async def _synthesize_async(text: str, voice: str) -> bytes:
    import edge_tts

    communicate = edge_tts.Communicate(text, voice)
    buf = b""
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio":
            buf += chunk["data"]
    return buf


_cache_dir = None


def set_cache_dir(path) -> None:
    """指定 TTS 缓存目录（同 voice+text 只联网合成一次）。"""
    global _cache_dir
    if path is None:
        _cache_dir = None
        return
    try:
        from pathlib import Path

        p = Path(path)
        p.mkdir(parents=True, exist_ok=True)
        _cache_dir = p
    except Exception:
        logger.debug("[配音] 缓存目录不可用", exc_info=True)
        _cache_dir = None


def _cache_file(text: str, voice: str):
    import hashlib

    key = hashlib.sha1(f"{voice}|{text}".encode("utf-8")).hexdigest()[:20]
    return _cache_dir / f"{key}.mp3"


def synthesize(text: str, voice: str = DEFAULT_VOICE, timeout: float = 25.0) -> bytes | None:
    """把一段文字合成 mp3 字节，失败返回 None。

    同 (voice, text) 命中缓存时直接读文件，改一版视频只重合成改动过的句子。
    """
    text = (text or "").strip()
    if not text:
        return None
    try:
        import edge_tts  # noqa: F401
    except ImportError:
        logger.info("[配音] 未安装 edge-tts，跳过配音")
        return None

    cached = None
    if _cache_dir is not None:
        try:
            cached = _cache_file(text, voice)
            if cached.exists() and cached.stat().st_size > 512:
                return cached.read_bytes()
        except Exception:
            cached = None

    try:
        data = asyncio.run(
            asyncio.wait_for(_synthesize_async(text, voice), timeout=timeout)
        )
    except Exception:
        logger.warning("[配音] 合成失败：%s", text[:20], exc_info=True)
        return None

    if data and cached is not None:
        try:
            cached.write_bytes(data)
        except Exception:
            logger.debug("[配音] 写缓存失败", exc_info=True)
    return data


def probe_duration(data: bytes) -> float:
    """精确测量一段 mp3 的时长（秒）。

    之前用「字数/语速」估算，语速一有波动就会算出偏差，
    配音比画面长就会被 -shortest 截断，听起来就是「话没说完画面就跳了」。
    """
    if not data:
        return 1.0
    try:
        import io

        from mutagen.mp3 import MP3

        return max(0.4, float(MP3(io.BytesIO(data)).info.length))
    except Exception:
        pass
    # 兜底：edge-tts 输出是 48kbps CBR，按字节数换算也足够准
    return max(0.4, len(data) * 8 / 48000.0)


def estimate_duration(text: str, rate: float = DEFAULT_RATE) -> float:
    """按字数估算朗读时长（带一点余量）。"""
    n = len((text or "").strip())
    if not n:
        return 1.0
    return max(1.2, n / rate + 0.45)


def resolve_voice(name: str) -> str:
    """把 female/male/具体音色名统一成 edge-tts 的音色 id。"""
    name = (name or "").strip()
    if not name:
        return DEFAULT_VOICE
    return VOICES.get(name.lower(), name)


def synthesize_scenes(scenes, voice: str = DEFAULT_VOICE, rate: float = DEFAULT_RATE):
    """给每个镜头合成语音。

    实测并发反而更慢（edge-tts 侧有串行限制），所以这里逐句合成。
    返回 (音频字节, [(镜头, 时长), ...])；任何一句失败就整体放弃配音，
    避免出现「有的有声音有的没声音」的割裂感。
    """
    if not scenes:
        return None, []
    try:
        import edge_tts  # noqa: F401
    except ImportError:
        return None, []

    chunks: list[bytes] = []
    durations: list[tuple[object, float]] = []
    for scene in scenes:
        text = (getattr(scene, "text", "") or "").strip()
        if not text:
            durations.append((scene, float(getattr(scene, "duration", 2.0))))
            continue
        data = None
        for _attempt in range(2):  # 失败重试一次
            data = synthesize(text, voice)
            if data:
                break
        if not data:
            logger.warning("[配音] 放弃配音（某句合成失败）")
            return None, []
        chunks.append(data)
        durations.append((scene, probe_duration(data)))
    return b"".join(chunks), durations


def is_available() -> bool:
    try:
        import edge_tts  # noqa: F401

        return True
    except ImportError:
        return False
