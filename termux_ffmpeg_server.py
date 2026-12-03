#!/usr/bin/env python3
"""Termux 端视频编码服务。

作用：AstrBot 那边没有 ffmpeg，但 Termux 里有。
这个脚本在 Termux 里跑一个本地 HTTP 服务，接收帧图片，
用 ffmpeg 编码成 MP4 再返回给 AstrBot。

用法（在 Termux 里）：

    pkg install ffmpeg python
    cp /sdcard/Download/termux_ffmpeg_server.py ~/
    python ~/termux_ffmpeg_server.py

想让它常驻（关掉 Termux 窗口也不停）：

    nohup python ~/termux_ffmpeg_server.py > ~/ffmpeg_server.log 2>&1 &

然后 AstrBot 插件里把「Termux 编码服务」填成 http://127.0.0.1:8765
（默认就是这个，通常不用改）

安全：只监听 127.0.0.1，外网访问不到。
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("FFMPEG_BRIDGE_PORT", "8765"))
HOST = "127.0.0.1"
MAX_BODY = 400 * 1024 * 1024  # 400MB 上限，帧多的时候别爆内存


def find_ffmpeg() -> str | None:
    for name in ("ffmpeg",):
        path = shutil.which(name)
        if path:
            return path
    for cand in (
        "/data/data/com.termux/files/usr/bin/ffmpeg",
        "/data/local/tmp/ffmpeg",
        "/system/bin/ffmpeg",
    ):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


FFMPEG = find_ffmpeg()


def encode(frames_zip: bytes, width: int, height: int, fps: int, crf: int = 23) -> bytes:
    """把 zip 里的 jpg 序列编码成 mp4，返回 mp4 字节。"""
    if not FFMPEG:
        raise RuntimeError("没找到 ffmpeg，请先执行 pkg install ffmpeg")

    workdir = tempfile.mkdtemp(prefix="astrbot_frames_")
    try:
        with zipfile.ZipFile(io.BytesIO(frames_zip)) as zf:
            all_names = zf.namelist()
            names = [n for n in all_names if n.lower().endswith((".jpg", ".jpeg", ".png"))]
            if not names:
                raise RuntimeError("压缩包里没有图片帧")
            names.sort()
            for name in names:
                data = zf.read(name)
                with open(os.path.join(workdir, name), "wb") as fh:
                    fh.write(data)
            # 可选旁白音轨
            for extra in all_names:
                if extra.lower().endswith((".mp3", ".m4a", ".aac", ".wav")):
                    with open(os.path.join(workdir, "audio" + os.path.splitext(extra)[1].lower()), "wb") as fh:
                        fh.write(zf.read(extra))

        out_path = os.path.join(workdir, "out.mp4")
        ext = ".jpg" if names[0].lower().endswith(".jpg") else ".png"
        audio_file = None
        for ext_a in (".mp3", ".m4a", ".aac", ".wav"):
            cand = os.path.join(workdir, "audio" + ext_a)
            if os.path.isfile(cand):
                audio_file = cand
                break

        cmd = [
            FFMPEG, "-y", "-loglevel", "error",
            "-framerate", str(fps),
            "-i", os.path.join(workdir, f"%05d{ext}"),
        ]
        if audio_file:
            cmd += ["-i", audio_file]
        cmd += [
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", str(crf),
            "-pix_fmt", "yuv420p",
        ]
        if audio_file:
            # 无旁白镜头不产生音频，用 apad 静音补齐到视频长度，
            # 避免 -shortest 把结尾无旁白镜头切掉。
            cmd += ["-c:a", "aac", "-b:a", "96k", "-af", "apad", "-shortest"]
        cmd += ["-movflags", "+faststart", out_path]
        proc = subprocess.run(cmd, capture_output=True, timeout=300)
        if proc.returncode != 0:
            tail = (proc.stderr or b"")[-500:].decode("utf-8", "ignore")
            raise RuntimeError(f"ffmpeg 编码失败：{tail}")
        with open(out_path, "rb") as fh:
            return fh.read()
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "AstrBotFfmpegBridge/1.0"

    def log_message(self, fmt, *args):  # noqa: A003
        sys.stderr.write("[bridge] " + (fmt % args) + "\n")

    def _json(self, code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/health"):
            self._json(
                200,
                {
                    "ok": True,
                    "ffmpeg": FFMPEG,
                    "version": "1.0",
                },
            )
            return
        self._json(404, {"ok": False, "error": "unknown path"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path not in ("/encode", "/encode/"):
            self._json(404, {"ok": False, "error": "unknown path"})
            return

        query = parse_qs(parsed.query)
        try:
            width = int(query.get("w", ["720"])[0])
            height = int(query.get("h", ["1280"])[0])
            fps = int(query.get("fps", ["24"])[0])
            crf = int(query.get("crf", ["23"])[0])
        except ValueError:
            self._json(400, {"ok": False, "error": "参数不是整数"})
            return

        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            self._json(400, {"ok": False, "error": "没有收到帧数据"})
            return
        if length > MAX_BODY:
            self._json(413, {"ok": False, "error": "帧数据太大"})
            return

        body = b""
        while len(body) < length:
            chunk = self.rfile.read(min(1024 * 1024, length - len(body)))
            if not chunk:
                break
            body += chunk

        try:
            mp4 = encode(body, width, height, fps, crf)
        except Exception as exc:  # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return

        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(mp4)))
        self.end_headers()
        self.wfile.write(mp4)


def keep_awake() -> None:
    """尽量阻止 Android 冻结 Termux 后台进程。"""
    import shutil as _sh

    if not _sh.which("termux-wake-lock"):
        print(" 提示: 没找到 termux-wake-lock，请手动执行 termux-wake-lock")
        return
    try:
        subprocess.run(["termux-wake-lock"], timeout=10, check=False)
        print(" 已申请唤醒锁（通知栏会有常驻通知）")
    except Exception:
        print(" 申请唤醒锁失败，请手动执行 termux-wake-lock")


def main() -> None:
    print("=" * 46)
    print(" AstrBot × Termux 视频编码服务")
    print("=" * 46)
    if FFMPEG:
        print(f" ffmpeg: {FFMPEG}")
    else:
        print(" ffmpeg: 没找到！请先执行  pkg install ffmpeg")
    keep_awake()
    print(f" 监听: http://{HOST}:{PORT}")
    print(" 在 AstrBot 插件配置里把「Termux 编码服务」填成上面的地址")
    print(" 按 Ctrl+C 停止")
    print(" 提示: 建议把 Termux 的电池优化设为「无限制」，否则锁屏后会被系统冻结")
    print("=" * 46)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
