"""视频生成测试。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from filegen import videoenv  # noqa: E402
from filegen.videoenv import Scene, VideoSpec, _clamp_size, find_ffmpeg  # noqa: E402
from filegen import videogen  # noqa: E402
from filegen.videogen import _iter_frames, build_video  # noqa: E402

OUT = Path("/tmp/fc_video_test")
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


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    print("=== 1. 环境探测 ===")
    ff = find_ffmpeg()
    print(f"     ffmpeg: {ff}")
    check("探测结果类型正确", ff is None or isinstance(ff, str), str(ff))
    if ff:
        check("ffmpeg 可执行", Path(ff).is_file(), ff)
        has = videoenv.ffmpeg_has_encoder(ff, "libx264") or videoenv.ffmpeg_has_encoder(ff, "mpeg4")
        check("带 H.264/MPEG-4 编码器", has, "无可用编码器")

    print("\n=== 2. 尺寸约束 ===")
    w, h = _clamp_size(4000, 4000)
    check("超大尺寸被压缩", w <= 1920 and h <= 1920, f"{w}x{h}")
    check("边长为偶数", w % 2 == 0 and h % 2 == 0, f"{w}x{h}")
    w2, h2 = _clamp_size(100, 100)
    check("过小尺寸被抬高", w2 >= 240 and h2 >= 240, f"{w2}x{h2}")

    print("\n=== 3. 场景渲染 ===")
    spec = VideoSpec(
        filename="t.mp4",
        title="测试标题",
        scenes=[Scene(text="一段中文文字"), Scene(text="第二段", style="typewriter")],
        width=480,
        height=854,
    )
    img = videogen._render_scene_base(spec.scenes[0], spec, 480, 854)
    check("渲染尺寸正确", img.size == (480, 854), str(img.size))
    check("画面非空白", videogen._font is not None and img.getbbox() is not None, "")
    from PIL import ImageStat

    std = ImageStat.Stat(img.convert("L")).stddev[0]
    check("画面有内容", std > 2, str(std))

    print("\n=== 4. 逐帧输出 ===")
    count = sum(1 for _ in videogen._iter_frames(spec, 480, 854, 12))
    expected = sum(max(2, int(s.duration * 12)) for s in spec.scenes)
    check("帧数与时长匹配", abs(count - expected) <= 2, f"{count} vs {expected}")

    print("\n=== 5. MP4 生成 ===")
    if find_ffmpeg():
        spec2 = VideoSpec(
            filename="mp4测试.mp4",
            title="MP4",
            scenes=[Scene(text="第一句", duration=1.0), Scene(text="第二句", duration=1.0)],
            width=480,
            height=854,
            fps=15,
        )
        res = build_video(spec2, OUT)
        check("MP4 生成成功", res.ok, res.message)
        if res.ok:
            check("扩展名是 mp4", res.path.suffix == ".mp4", str(res.path))
            check("体积合理", 2000 < res.size < 8 * 1024 * 1024, str(res.size))
            head = res.path.read_bytes()[:12]
            check("MP4 文件头", b"ftyp" in head, str(head))
    else:
        print("     （无 ffmpeg，跳过）")

    print("\n=== 6. GIF 降级 ===")
    _saved_v = videoenv.find_ffmpeg
    _saved_g = videogen.find_ffmpeg
    _saved_b = videogen.find_bridge
    videoenv.find_ffmpeg = lambda configured="": None
    videogen.find_ffmpeg = lambda configured="": None
    videogen.find_bridge = lambda configured="": None  # 连桥接也断开，纯 GIF 路径
    try:
        spec3 = VideoSpec(
            filename="降级.mp4",
            title="降级",
            scenes=[Scene(text="一", duration=0.8), Scene(text="二", duration=0.8)],
            width=480,
            height=854,
            fps=12,
        )
        res = build_video(spec3, OUT)
        check("降级为 GIF", res.ok and res.path.suffix == ".gif", res.message)
        if res.ok:
            check("提示说明降级原因", "ffmpeg" in res.message, res.message[:50])
            from PIL import Image

            with Image.open(res.path) as im:
                check("GIF 可打开", getattr(im, "n_frames", 1) >= 2, str(getattr(im, "n_frames", 1)))
    finally:
        videoenv.find_ffmpeg = _saved_v
        videogen.find_ffmpeg = _saved_g
        videogen.find_bridge = _saved_b

    print("\n=== 6.5 Termux 桥接 ===")
    from filegen.videogen import _probe_bridge, find_bridge

    if _probe_bridge("http://127.0.0.1:8765"):
        saved_v = videoenv.find_ffmpeg
        saved_g = videogen.find_ffmpeg
        videoenv.find_ffmpeg = lambda configured="": None
        videogen.find_ffmpeg = lambda configured="": None
        videogen._bridge_cache = None; videogen._bridge_cache_at = 0.0
        try:
            spec5 = VideoSpec(
                filename="桥接.mp4",
                title="桥接",
                scenes=[Scene(text="桥接测试", duration=0.8)],
                width=360,
                height=640,
                fps=10,
            )
            res = build_video(spec5, OUT)
            check("无本地 ffmpeg 时走桥接", res.ok and res.path.suffix == ".mp4", res.message)
            if res.ok:
                check("桥接产出 MP4", b"ftyp" in res.path.read_bytes()[:32], "")
                check("提示注明 Termux", "Termux" in res.message, res.message[:50])
        finally:
            videoenv.find_ffmpeg = saved_v
            videogen.find_ffmpeg = saved_g
            videogen._bridge_cache = None; videogen._bridge_cache_at = 0.0
    else:
        print("     （Termux 服务未运行，跳过）")
        check("桥接探测不崩溃", find_bridge("http://127.0.0.1:1") is None, "")

    print("\n=== 6.8 动效帧不重复 ===")
    from PIL import Image

    saved_v = videoenv.find_ffmpeg
    saved_g = videogen.find_ffmpeg
    saved_b = videogen.find_bridge
    videoenv.find_ffmpeg = lambda configured="": None
    videogen.find_ffmpeg = lambda configured="": None
    videogen.find_bridge = lambda configured="": None
    try:
        spec6 = VideoSpec(
            filename="zoom.mp4",
            title="动效",
            scenes=[Scene(text="我是艾斯贼", duration=2.0, style="zoom")],
            width=360,
            height=640,
            fps=12,
        )
        res = build_video(spec6, OUT)
        check("zoom 风格生成成功", res.ok, res.message[:60])
        if res.ok and res.path.suffix == ".gif":
            with Image.open(res.path) as im:
                n = getattr(im, "n_frames", 1)
                check("zoom 帧没有被合并掉", n >= 10, f"{n} 帧")
                im.seek(0)
                first = im.convert("RGB").tobytes()
                im.seek(n // 2)
                mid = im.convert("RGB").tobytes()
                check("首帧与中间帧不同", first != mid, "")
    finally:
        videoenv.find_ffmpeg = saved_v
        videogen.find_ffmpeg = saved_g
        videogen.find_bridge = saved_b

    print("\n=== 6.9 多次生成不覆盖 ===")
    saved_v = videoenv.find_ffmpeg
    saved_g = videogen.find_ffmpeg
    saved_b = videogen.find_bridge
    videoenv.find_ffmpeg = lambda configured="": None
    videogen.find_ffmpeg = lambda configured="": None
    videogen.find_bridge = lambda configured="": None
    try:
        paths = []
        for i in range(3):
            spec7 = VideoSpec(
                filename="同名.mp4",
                title=f"第{i}个",
                scenes=[Scene(text=f"第 {i} 个视频", duration=0.5, style="zoom")],
                width=240,
                height=426,
                fps=8,
            )
            res = build_video(spec7, OUT / "multi")
            if res.ok:
                paths.append(res.path)
        check("三次都生成成功", len(paths) == 3, str(len(paths)))
        check("文件名互不相同", len({p.name for p in paths}) == 3, str([p.name for p in paths]))
        blobs = {p.read_bytes()[-200:] for p in paths}
        check("内容互不相同", len(blobs) == 3, str(len(blobs)))
    finally:
        videoenv.find_ffmpeg = saved_v
        videogen.find_ffmpeg = saved_g
        videogen.find_bridge = saved_b

    print("\n=== 6.95 配音降级 ===")
    from filegen import tts as ttsmod

    check("配音可用性探测不崩溃", isinstance(ttsmod.is_available(), bool))
    check("空场景返回 None", ttsmod.synthesize_scenes([]) == (None, []))
    check("音色映射 female", ttsmod.resolve_voice("female").startswith("zh-CN-"), "")
    check("音色映射直传", "Neural" in ttsmod.resolve_voice("zh-CN-YunxiNeural"), "")
    est = ttsmod.estimate_duration("圆的周长就是绕圆一圈的长度")
    check("时长估算合理", 2.0 < est < 8.0, f"{est:.1f}s")

    saved_v = videoenv.find_ffmpeg
    saved_g = videogen.find_ffmpeg
    saved_b = videogen.find_bridge
    videoenv.find_ffmpeg = lambda configured="": None
    videogen.find_ffmpeg = lambda configured="": None
    videogen.find_bridge = lambda configured="": None
    try:
        spec8 = VideoSpec(
            filename="配音降级.mp4",
            title="降级",
            scenes=[Scene(text="没有网络也要能出视频", duration=0.6)],
            width=240,
            height=426,
            fps=8,
            voice=True,
        )
        res = build_video(spec8, OUT / "voicefallback")
        check("配音失败仍能出视频", res.ok, res.message[:60])
    finally:
        videoenv.find_ffmpeg = saved_v
        videogen.find_ffmpeg = saved_g
        videogen.find_bridge = saved_b

    print("\n=== 6.97 性能优化 & 新功能 ===")

    # 预缩放：同样内容走 zoom 应明显快于逐帧全尺寸 resize
    specz = VideoSpec(
        filename="perf.mp4", title="性能",
        scenes=[Scene(text="渲染速度测试", duration=1.0, style="zoom")],
        width=360, height=640, fps=12, voice=False,
    )
    t0 = time.time()
    frame_list = list(_iter_frames(specz, 360, 640, 12))
    cost = time.time() - t0
    check("zoom 帧数正确", len(frame_list) == 12, f"{len(frame_list)} 帧")
    check("zoom 渲染够快", cost < 2.0, f"{cost:.2f}s / {cost/len(frame_list)*1000:.0f}ms 每帧")

    # 封面帧
    from filegen.videogen import _save_cover
    cover = _save_cover(specz, OUT / "cover", 360, 640)
    check("封面帧已生成", cover is not None and cover.exists(), str(cover))
    if cover:
        from PIL import Image as _Img
        with _Img.open(cover) as im:
            check("封面尺寸正确", im.size == (360, 640), str(im.size))

    # TTS 缓存
    from filegen import tts as tts2
    cache_dir = OUT / "tts_cache_probe"
    tts2.set_cache_dir(cache_dir)
    if tts2.is_available():
        first = tts2.synthesize("缓存测试句子", "zh-CN-XiaoxiaoNeural")
        if first:
            t0 = time.time()
            second = tts2.synthesize("缓存测试句子", "zh-CN-XiaoxiaoNeural")
            hit_cost = time.time() - t0
            check("缓存命中返回同样数据", first == second, "")
            check("缓存命中足够快", hit_cost < 0.5, f"{hit_cost:.3f}s")
        else:
            check("TTS 网络不可用（跳过缓存测试）", True, "")
    else:
        check("未装 edge-tts（跳过）", True, "")

    print("\n=== 7. 边界 ===")
    spec4 = VideoSpec(filename="空.mp4", scenes=[], width=320, height=320)
    res = build_video(spec4, OUT)
    check("空场景不崩溃", res.ok or "失败" in res.message, res.message[:40])

    print("\n" + "=" * 50)
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAILURES:
        print("\n失败明细：")
        for f in FAILURES:
            print("  -", f)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
