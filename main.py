"""AI 文件生成器 —— AstrBot 插件入口。

用户对 AI 说"帮我做个 Word 报告 / 导出 CSV / 做成图片"，
AI 调用本插件的工具把内容落成文件并直接发到当前会话（QQ 等）。

兼容 AstrBot v4.5+ 的工具注册方式，v4.30 前后的 API 路径都做了兜底。
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic.dataclasses import dataclass

import astrbot.api.message_components as Comp
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star

# ---- 兼容导入：4.30 起走 astrbot.api.agents，更早版本走 core 路径
try:
    from astrbot.api.agents import AstrAgentContext, ContextWrapper  # type: ignore
except ImportError:  # pragma: no cover - 老版本
    from astrbot.core.astr_agent_context import AstrAgentContext
    from astrbot.core.agent.run_context import ContextWrapper

try:
    from astrbot.api import FunctionTool, ToolExecResult  # type: ignore
except ImportError:  # pragma: no cover
    from astrbot.core.agent.tool import FunctionTool, ToolExecResult

# ---- FunctionTool 泛型兼容：极老版本不支持 FunctionTool[T] 下标
try:
    _ToolBase = FunctionTool[AstrAgentContext]  # type: ignore[index]
except TypeError:  # pragma: no cover - 老版本兜底
    _ToolBase = FunctionTool  # type: ignore[misc]

from .filegen import BuildRequest, build_file, capability_report, human_size
from .filegen.caps import STRUCTURED


PLUGIN_NAME = "astrbot_plugin_file_creator"
PLUGIN_VERSION = "2.4.1"

# 判断用户这一句是不是在要文件（用于注入能力提示，提高工具触发率）
_ASK_FILE_RE = re.compile(
    r"(发|给|传|丢).{0,8}(我|一下).{0,12}(文件|文档|表格|图片|图|压缩包|附件|视频|动图|mp4|gif)",
    re.I,
)
_EXPORT_RE = re.compile(
    r"(导出|生成|做成|做个|转为|转成|保存为|存成|整理成|写成|写一份|出一份|来一份|做|剪辑|合成)"
    r".{0,20}(文件|文档|表格|报告|图片|压缩包|视频|短片|片子|动图|小视频|md5|null|pdf|word|excel|ppt|pptx|xlsx|docx|zip|csv|txt|mp4|mov|gif|avi)",
    re.I,
)
_EXT_RE = re.compile(
    r"\.(docx?|xlsx?|pptx?|pdf|png|jpe?g|webp|gif|mp4|mov|m4v|webm|avi|mkv|zip|tar|tgz|csv|tsv|json|ya?ml|txt|md|html?|svg|xml|srt|ics|mp3|wav)\b",
    re.I,
)

WAIT_HINT_SECONDS = 12.0  # 预计超过这个秒数就先提示用户耐心等

WAIT_TEXT = "⏳ 视频生成中，预计需要 {secs} 秒左右，请耐心等待…"

HINT_TEXT = (
    "\n\n[文件生成能力] 你有一个工具 create_and_send_file，可以按用户要求直接生成文件并发到聊天窗口。"
    "当用户想拿到「文件 / 文档 / 表格 / 报告 / 图片 / 压缩包 / 视频」或指定了文件格式时，"
    "必须调用该工具生成并发送，不要只在聊天里贴长文本。"
    "支持 docx、xlsx、pptx、pdf、png/jpg/webp、zip/tar 以及 txt/md/csv/json/html/svg 等 150+ 种文本格式；"
    "**也能生成短视频**：filename 用 .mp4，用 scenes 参数写分镜（每个镜头一句文字或一张图 + 时长 + 动画），"
    "插件会渲染成竖屏卡片视频并发送，不需要用户提供任何视频素材。"
    "只有音频、可执行程序、旧版 .doc/.xls/.ppt 这类确实无法生成，遇到时要如实说明并给出替代方案。"
    "注意：每次生成文件/视频都用本次请求的内容，不要自动沿用上一次的分镜、台词或结构；"
    "只有用户明确说「和刚才一样」「再来一次」「在刚才基础上改」时才复用。"
)


def _looks_like_file_request(text: str) -> bool:
    if not text or len(text) > 300:
        return False
    return bool(_ASK_FILE_RE.search(text) or _EXPORT_RE.search(text) or _EXT_RE.search(text))


_VALID_STYLES = ("zoom", "fade", "typewriter", "slide", "none")


def _safe_duration(value: Any, default: float = 2.4) -> float:
    """把模型返回的 duration 转成安全的正数（秒）；非法值回退默认。"""
    try:
        d = float(value)
    except (TypeError, ValueError):
        return default
    if d != d:  # NaN
        return default
    return max(0.4, min(d, 30.0))


def _validated_style(value: Any, default: str = "zoom") -> str:
    """把模型返回的 style 规范成合法动画名；非法值回退默认。"""
    s = str(value or "").strip().lower()
    return s if s in _VALID_STYLES else default


def _parse_scenes_json(text: str) -> list[dict]:
    """从 LLM 回复里抠出分镜 JSON。"""
    import json
    import re

    if not text:
        return []
    match = re.search(r"\[[\s\S]*\]", text)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except Exception:
        return []
    out: list[dict] = []
    if not isinstance(data, list):
        return []
    for item in data:
        if not isinstance(item, dict):
            continue
        body = str(item.get("text") or "").strip()
        if not body:
            continue
        out.append(
            {
                "text": body[:150],
                "title": str(item.get("title") or "")[:24],
                # 透传模型给的 duration/style，不再固定成 2.4s + zoom
                "duration": _safe_duration(item.get("duration"), 2.4),
                "style": _validated_style(item.get("style"), "zoom"),
            }
        )
    return out[:8]


def _optional_hook(name: str):
    """老版本 AstrBot 没有某些钩子时，退化为不注册，保证插件能加载。"""

    def decorator(fn):
        hook = getattr(filter, name, None)
        if hook is None:
            logger.debug("[文件生成器] 当前 AstrBot 不支持钩子 %s，已跳过", name)
            return fn
        try:
            return hook()(fn)
        except Exception:
            logger.warning("[文件生成器] 注册钩子 %s 失败", name, exc_info=True)
            return fn

    return decorator


def _to_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "y")
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@dataclass
class CreateAndSendFileTool(_ToolBase):
    """把 AI 生成的内容写成文件并发送给用户。"""

    __pydantic_config__ = {"arbitrary_types_allowed": True}

    name: str = "create_and_send_file"
    description: str = (
        "根据用户需求创建文件并直接发送给用户（QQ 等聊天窗口）。"
        "当用户要求'发给我一个文件/文档/表格/图片/压缩包'、'导出成 xxx'、"
        "'做个 Word/PDF/Excel/PPT'时使用本工具。"
        "content 使用 Markdown 书写：标题(#)、列表(-)、表格(|a|b|)、代码块(```) 会自动"
        "排版进 Word/PDF/PPT/Excel；纯文本类文件则原样写入。"
        "每次调用都用本次 scenes 的内容，不要复用之前视频的台词或镜头。"
        "【短视频】不需要用户提供任何视频素材，用文字分镜就能生成竖屏短视频："
        "filename 填 xxx.mp4，scenes 里每个镜头写**完整的一句话（15~45 字）**+ 时长 + 动画风格，"
        "4~6 个镜头能讲清一个主题；只写标题或关键词是做不出内容来的，"
        "插件会渲染成卡片视频并发送。设备有 ffmpeg 时输出 H.264 MP4，没有时自动降级为动图 GIF。"
        "支持 .docx .xlsx .pptx .pdf .png .jpg .webp .mp4 .zip .tar .txt .md .csv .json .html .svg "
        "以及 150+ 种文本/代码格式。视频、音频、可执行程序等无法生成的格式不要调用本工具，"
        "直接告知用户无法生成并给出替代格式。"
    )
    parameters: dict = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string",
                    "description": "目标文件名，必须包含扩展名，例如 '市场分析报告.docx'、'data.csv'、'语录.png'",
                },
                "content": {
                    "type": "string",
                    "description": (
                        "文件内容。文档类（docx/pdf/pptx/xlsx/图片）请用 Markdown 描述结构："
                        "# 一级标题、## 二级标题、- 列表、| 表头 |、``` 代码块、> 引用。"
                        "文本/代码/配置类文件直接写原始内容。"
                    ),
                },
                "title": {
                    "type": "string",
                    "description": "文档标题（可选，会显示在 Word/PDF/PPT/图片顶部）",
                },
                "theme": {
                    "type": "string",
                    "description": "配色主题：light（浅色）/ dark（深色）/ vivid（紫蓝渐变，最吸睛，视频推荐）",
                },
                "scenes": {
                    "type": "array",
                    "description": (
                        "视频分镜：当 filename 以 .mp4/.mov 结尾时使用。"
                        "每个镜头一个对象，按顺序播放。不给 scenes 时会按 content 的换行自动切分。"
                    ),
                    "items": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "description": "这个镜头显示的文字"},
                            "title": {"type": "string", "description": "镜头小标题（可选）"},
                            "image": {"type": "string", "description": "图片地址，支持 http(s) URL 或本地路径（可选）"},
                            "duration": {"type": "number", "description": "显示时长（秒），建议 1.5~4"},
                            "style": {
                                "type": "string",
                                "description": "动画：zoom（缓慢推近，每帧都有变化，推荐）/ fade（淡入淡出）/ typewriter（打字机）/ slide（上移）/ none",
                            },
                        },
                    },
                },
                "files": {
                    "type": "array",
                    "description": "多文件场景：当 filename 是 .zip/.tar 时用于打包多个文件；否则每个元素都会被单独生成并发送。",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "该文件的完整文件名"},
                            "content": {"type": "string", "description": "该文件的内容"},
                        },
                        "required": ["name", "content"],
                    },
                },
            },
            "required": ["filename"],
        }
    )
    plugin: Any = None

    async def call(
        self, context: ContextWrapper[AstrAgentContext], **kwargs
    ) -> ToolExecResult:
        if self.plugin is None:  # pragma: no cover
            return "插件未正确初始化，无法生成文件。"
        event = getattr(context.context, "event", None)
        return await self.plugin.handle_tool_call(event, kwargs)


class FileCreatorPlugin(Star):
    def __init__(self, context: Context, config: dict | None = None) -> None:
        super().__init__(context)
        self.config = config or {}

        self.enable_tool = _to_bool(self.config.get("enable_tool", True), True)
        self.enable_command = _to_bool(self.config.get("enable_command", True), True)
        self.max_size_mb = max(1, _to_int(self.config.get("max_size_mb", 30), 30))
        self.image_width = max(480, _to_int(self.config.get("image_width", 1080), 1080))
        self.image_theme = str(self.config.get("image_theme", "light") or "light")
        self.cleanup_hours = max(0, _to_int(self.config.get("cleanup_hours", 6), 6))
        self.font_path = str(self.config.get("font_path", "") or "").strip()
        self.pdf_vector = _to_bool(self.config.get("pdf_vector", False), False)
        self.ffmpeg_path = str(self.config.get("ffmpeg_path", "") or "").strip()
        self.termux_bridge = str(self.config.get("termux_bridge", "") or "").strip()
        self.voice_enabled = _to_bool(self.config.get("voice_enabled", True), True)
        self.voice_name = str(self.config.get("voice_name", "female") or "female").strip()
        try:
            self.video_fps = max(8, min(30, int(self.config.get("video_fps", 20) or 20)))
        except (TypeError, ValueError):
            self.video_fps = 20
        self.enable_prompt_hint = _to_bool(self.config.get("enable_prompt_hint", True), True)
        self._hint_enabled_reported = False

        try:
            self.data_dir = self._resolve_data_dir()
            self.out_dir = self.data_dir / "files"
            self.out_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            logger.exception("[文件生成器] 数据目录不可用，改用临时目录")
            import tempfile

            self.data_dir = Path(tempfile.gettempdir()) / PLUGIN_NAME
            self.out_dir = self.data_dir
            self.out_dir.mkdir(parents=True, exist_ok=True)

        self._tool_registered = False
        if self.enable_tool:
            try:
                self.tool = CreateAndSendFileTool(plugin=self)
                self.context.add_llm_tools(self.tool)
                self._tool_registered = True
                logger.info("[文件生成器] 已注册 LLM 工具 create_and_send_file")
            except Exception:
                logger.exception("[文件生成器] 注册 LLM 工具失败，/发文件 命令仍可用")

        # 字体探测推迟到首次生成时做：全盘扫描在手机上要 1~3 秒，不该拖慢插件加载
        self._font_checked = False
        try:
            from .filegen.videoenv import find_ffmpeg

            if self.ffmpeg_path:
                ff = find_ffmpeg(self.ffmpeg_path)
                if ff:
                    logger.info("[文件生成器] ffmpeg：%s", ff)
                else:
                    logger.warning("[文件生成器] 配置的 ffmpeg 不可用：%s", self.ffmpeg_path)
        except Exception:
            logger.debug("[文件生成器] ffmpeg 探测失败", exc_info=True)
        try:
            self._cleanup_old_files()
        except Exception:
            logger.debug("[文件生成器] 清理旧文件失败", exc_info=True)

    # ------------------------------------------------------------------ 工具

    def _resolve_data_dir(self) -> Path:
        candidates = []
        try:
            from astrbot.core.utils.astrbot_path import (
                get_astrbot_plugin_data_path,
            )

            candidates.append(Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME)
        except Exception:
            pass
        try:
            from astrbot.core.utils.astrbot_path import get_astrbot_data_path

            candidates.append(Path(get_astrbot_data_path()) / "plugin_data" / PLUGIN_NAME)
        except Exception:
            pass
        candidates.append(Path(os.getcwd()) / "data" / "plugin_data" / PLUGIN_NAME)
        for path in candidates:
            try:
                path.mkdir(parents=True, exist_ok=True)
                return path
            except OSError:
                continue
        fallback = Path.home() / ".astrbot" / PLUGIN_NAME
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    @staticmethod
    def _is_admin(event: AstrMessageEvent) -> bool:
        try:
            if hasattr(event, "is_admin") and event.is_admin():
                return True
        except Exception:
            pass
        return str(getattr(event, "role", "") or "").lower() == "admin"

    def _cleanup_old_files(self) -> None:
        if self.cleanup_hours <= 0:
            return
        # 至少保留 1 小时，避免清理误伤正在生成的请求
        cutoff = time.time() - max(self.cleanup_hours * 3600, 3600)
        removed = 0
        try:
            for item in self.out_dir.iterdir():
                try:
                    if item.is_file() and item.stat().st_mtime < cutoff:
                        item.unlink()
                        removed += 1
                except OSError:
                    continue
        except OSError:
            return
        if removed:
            logger.debug("[文件生成器] 清理了 %d 个过期文件", removed)

    async def handle_tool_call(self, event: AstrMessageEvent | None, args: dict) -> str:
        """工具的实体逻辑：生成 + 发送，返回给 LLM 的文字结果。"""
        filename = str(args.get("filename") or "").strip()
        content = str(args.get("content") or "")
        title = str(args.get("title") or "").strip()
        theme = str(args.get("theme") or self.image_theme).strip() or self.image_theme
        if theme not in ("light", "dark", "vivid"):
            theme = self.image_theme
        raw_scenes = args.get("scenes") or []
        scenes: list[dict] = []
        if isinstance(raw_scenes, list):
            for item in raw_scenes:
                if isinstance(item, dict):
                    scenes.append(item)
                elif isinstance(item, str):
                    scenes.append({"text": item})

        raw_files = args.get("files") or []
        files: list[dict] = []
        if isinstance(raw_files, list):
            for item in raw_files:
                if isinstance(item, dict) and item.get("name"):
                    files.append(
                        {"name": str(item.get("name")), "content": str(item.get("content") or "")}
                    )

        if not self._font_checked:
            self._font_checked = True
            try:
                from .filegen.fonts import find_cjk_font

                font = find_cjk_font([self.font_path] if self.font_path else None)
                if font:
                    logger.info("[文件生成器] 中文字体：%s[%d]（%s）", font[0], font[1], font[2])
                else:
                    logger.warning("[文件生成器] 未找到可用中文字体，PDF/图片中文会异常")
            except Exception:
                logger.debug("[文件生成器] 字体预检失败", exc_info=True)

        if not filename:
            return "缺少 filename 参数，请提供带扩展名的目标文件名。"

        if not content.strip() and not files and not scenes:
            return f"content 为空，无法生成 {filename}。请补充内容后重试。"

        self._cleanup_old_files()

        # 视频耗时较长时先主动说一句
        if scenes:
            try:
                from .filegen.videoenv import estimate_build_seconds

                total_dur = sum(float(s.get("duration") or 2.4) for s in scenes)
                est = estimate_build_seconds(len(scenes), self.voice_enabled, total_dur)
                if est >= WAIT_HINT_SECONDS and event is not None:
                    await self._say(event, WAIT_TEXT.format(secs=int(round(est / 5) * 5)))
            except Exception:
                logger.debug("[视频] 耗时估算失败", exc_info=True)

        req = BuildRequest(
            filename=filename,
            content=content,
            title=title,
            files=files,
            scenes=scenes,
            bridge=self.termux_bridge,
            voice=self.voice_enabled,
            voice_name=self.voice_name,
            fps=self.video_fps,
            theme=theme,
            width=self.image_width,
            pdf_vector=self.pdf_vector,
        )
        results = await asyncio.to_thread(build_file, req, self.out_dir)

        if not results:
            return f"生成 {filename} 失败：没有产生任何文件。"

        failed = [r for r in results if not r.ok]
        if len(results) == len(failed):
            return failed[0].message

        sent_names: list[str] = []
        problems: list[str] = []
        for result in results:
            if not result.ok or result.path is None:
                problems.append(result.message)
                continue
            if result.size > self.max_size_mb * 1024 * 1024:
                problems.append(
                    f"{result.path.name} 体积 {human_size(result.size)} 超过 {self.max_size_mb}MB 上限，未发送。"
                )
                continue
            ok, err = await self._send_file(event, result.path)
            if ok:
                sent_names.append(f"{result.path.name}（{human_size(result.size)}）")
            else:
                problems.append(f"{result.path.name} 发送失败：{err}")

        parts: list[str] = []
        if sent_names:
            parts.append("已成功发送文件：" + "、".join(sent_names) + "。")
            parts.append(f"（生成器 v{PLUGIN_VERSION}）")
            parts.append("请用一句话告诉用户文件已经发出，不要再重复文件内容。")
        if problems:
            parts.append("以下文件未能发送：" + "；".join(problems))
        return "\n".join(parts) if parts else "文件生成失败。"

    async def _send_file(self, event: AstrMessageEvent | None, path: Path) -> tuple[bool, str]:
        """发送文件到当前会话，失败时尝试备用通道。"""
        if event is None:
            return False, "缺少会话上下文"
        chain = MessageChain(chain=[Comp.File(name=path.name, file=str(path.resolve()))])

        # 首选：直接在当前事件上发送（各平台适配器通用）
        try:
            await event.send(chain)
            self._mark_sent(event)
            return True, ""
        except Exception as exc:
            logger.warning("[文件生成器] event.send 发送失败：%s", exc)

        # 备选：通过 session 主动发送
        try:
            session = getattr(event, "unified_msg_origin", None)
            if session:
                ok = await self.context.send_message(session, chain)
                if ok:
                    self._mark_sent(event)
                    return True, ""
                return False, "平台未接受该会话的消息"
        except Exception as exc:
            return False, str(exc)
        return False, "发送通道不可用"

    async def _say(self, event: AstrMessageEvent, text: str) -> None:
        """在工具调用过程中主动给用户发一句提示。"""
        try:
            chain = MessageChain(chain=[Comp.Plain(text)])
            await event.send(chain)
        except Exception:
            logger.debug("[文件生成器] 发送提示失败", exc_info=True)

    @staticmethod
    def _mark_sent(event: AstrMessageEvent) -> None:
        try:
            if hasattr(event, "_has_send_oper"):
                event._has_send_oper = True
        except Exception:
            pass

    # ------------------------------------------------------------------ 提示注入

    @_optional_hook("on_llm_request")
    async def inject_file_hint(self, event: AstrMessageEvent, req) -> None:
        """用户这句话像是在要文件时，补一句能力提示，提高工具触发率。"""
        if not (self.enable_prompt_hint and self.enable_tool and self._tool_registered):
            return
        try:
            if not _looks_like_file_request(getattr(event, "message_str", "") or ""):
                return
            current = getattr(req, "system_prompt", None)
            if current is None:
                return
            if "[文件生成能力]" in current:
                return
            req.system_prompt = current + HINT_TEXT
        except Exception:
            if not self._hint_enabled_reported:
                logger.debug("[文件生成器] 注入提示失败", exc_info=True)
                self._hint_enabled_reported = True

    # ------------------------------------------------------------------ 命令

    @filter.command("发文件")
    async def cmd_make_file(self, event: AstrMessageEvent):
        """把文字内容保存成文件发给你。用法：/发文件 文件名.扩展名 内容"""
        if not self.enable_command:
            yield event.plain_result("发文件命令已被管理员关闭。")
            return
        text = (event.message_str or "").strip()
        if not text:
            yield event.plain_result(
                "用法：/发文件 报告.docx # 标题\n正文内容\n\n"
                "支持的格式：docx、xlsx、pptx、pdf、png、zip 以及 txt/md/csv/json/html 等文本类格式。"
                "发送 /文件格式 查看完整清单。"
            )
            return
        parts = text.split(None, 1)
        filename = parts[0]
        content = parts[1] if len(parts) > 1 else ""
        if "." not in filename:
            yield event.plain_result("文件名需要带扩展名，例如：报告.docx")
            return
        if not content.strip():
            yield event.plain_result("请把要写入文件的内容放在文件名后面。")
            return

        req = BuildRequest(
            filename=filename,
            content=content,
            theme=self.image_theme,
            width=self.image_width,
            pdf_vector=self.pdf_vector,
        )
        results = await asyncio.to_thread(build_file, req, self.out_dir)
        sent_any = False
        for result in results:
            if not result.ok or result.path is None:
                yield event.plain_result(result.message)
                continue
            if result.size > self.max_size_mb * 1024 * 1024:
                yield event.plain_result(
                    f"{result.path.name} 体积 {human_size(result.size)} 超过上限，未发送。"
                )
                continue
            ok, err = await self._send_file(event, result.path)
            if ok:
                sent_any = True
            else:
                yield event.plain_result(f"发送 {result.path.name} 失败：{err}")
        if sent_any:
            yield event.plain_result("\u200b")

    async def _expand_topic_to_scenes(self, topic: str) -> list[dict]:
        """把一句主题交给 AI 展开成多镜头脚本；失败返回空列表。"""
        try:
            provider = self.context.get_using_provider()
        except Exception:
            provider = None
        if provider is None:
            return []
        prompt = (
            f"主题：{topic}\n\n"
            "请写一个竖屏短视频脚本，4~6 个镜头，每个镜头一句话（15~45 字），"
            "要有具体信息：关键点、公式、例子、结论，不要只写标题或关键词。\n"
            "每个镜头都要给 duration（显示时长，秒，建议 1.5~4）和 "
            "style（动画，可选：zoom/fade/typewriter/slide/none）。\n"
            "只输出 JSON 数组，不要任何解释，格式：\n"
            '[{"title":"小标题","text":"这一句的内容","duration":2.5,"style":"zoom"}]'
        )
        try:
            resp = await asyncio.wait_for(
                provider.text_chat(
                    prompt=prompt,
                    system_prompt="你是短视频脚本作者，只输出 JSON 数组，不要解释。",
                    contexts=[],
                ),
                timeout=45,
            )
        except Exception:
            logger.debug("[视频] AI 扩展脚本失败", exc_info=True)
            return []
        text = getattr(resp, "completion_text", "") or ""
        if not text:
            chain = getattr(resp, "result_chain", None)
            try:
                text = chain.get_plain_text() if chain is not None else ""
            except Exception:
                text = ""
        scenes = _parse_scenes_json(text)
        if scenes:
            logger.info("[视频] AI 展开出 %d 个镜头", len(scenes))
        return scenes

    @filter.command("做视频")
    async def cmd_make_video(self, event: AstrMessageEvent):
        """直接把几行文字做成短视频。用法：/做视频 标题\n第一句\n第二句"""
        if not self.enable_command:
            yield event.plain_result("命令已被管理员关闭。")
            return
        text = (event.message_str or "").strip()
        if not text:
            yield event.plain_result(
                "用法一（让 AI 写内容）：\n/做视频 圆的周长怎么算\n\n"
                "用法二（自己写分镜）：\n/做视频 标题\n第一句\n第二句\n...\n\n"
                "只写一行时会把主题交给 AI 展开成多个镜头；写多行时按你的分镜来。"
            )
            return
        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        title = lines[0] if len(lines) > 1 else "小视频"
        body_lines = lines[1:] if len(lines) > 1 else lines
        # 单镜头用打字机（每帧都有变化），多镜头用淡入淡出
        one = len(body_lines) == 1
        scenes = [
            {
                "text": ln,
                "duration": max(2.2, min(4.5, 0.07 * len(ln) + 1.4)),
                # 单镜头用推近（每一帧都不同，GIF 也不会被合并成几张）
                "style": "zoom" if one else "fade",
            }
            for ln in body_lines[:10]
        ]
        # 先估一下要多久，太久就先说一声，别让用户干等
        try:
            from .filegen.videoenv import estimate_build_seconds

            total_dur = sum(float(s.get("duration") or 2.4) for s in scenes)
            est = estimate_build_seconds(len(scenes), self.voice_enabled, total_dur)
            if est >= WAIT_HINT_SECONDS:
                yield event.plain_result(WAIT_TEXT.format(secs=int(round(est / 5) * 5)))
        except Exception:
            logger.debug("[视频] 耗时估算失败", exc_info=True)

        req = BuildRequest(
            filename="小视频.mp4",
            title=title,
            scenes=scenes,
            bridge=self.termux_bridge,
            voice=self.voice_enabled,
            voice_name=self.voice_name,
            fps=self.video_fps,
            theme=self.image_theme,
            width=self.image_width,
        )
        try:
            results = await asyncio.to_thread(build_file, req, self.out_dir)
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"生成失败：{type(exc).__name__}: {exc}")
            return
        for result in results:
            if not result.ok or result.path is None:
                yield event.plain_result(result.message)
                continue
            if result.size > self.max_size_mb * 1024 * 1024:
                yield event.plain_result(
                    f"{result.path.name} 体积 {human_size(result.size)} 超过上限，未发送。"
                )
                continue
            ok, err = await self._send_file(event, result.path)
            if ok:
                yield event.plain_result(f"\u200b{result.message}")
            else:
                yield event.plain_result(f"发送失败：{err}")

    @filter.command("文件测试")
    async def cmd_smoke(self, event: AstrMessageEvent):
        """对每种格式做一次真实生成，报告哪些真的能用。"""
        cases: list[tuple[str, str, list | None]] = [
            ("冒烟.txt", "纯文本内容", None),
            ("冒烟.md", "# 标题\n\n正文", None),
            ("冒烟.csv", "| a | b |\n|---|---|\n| 1 | 2 |", None),
            ("冒烟.json", '{"a": 1}', None),
            ("冒烟.html", "# 标题\n\n正文", None),
            ("冒烟.svg", "<svg xmlns='http://www.w3.org/2000/svg'/>", None),
            ("冒烟.docx", "# 标题\n\n正文 **加粗**\n\n- 列表", None),
            ("冒烟.xlsx", "| 列A | 列B |\n|---|---|\n| 1 | 2 |", None),
            ("冒烟.pptx", "# 第一页\n\n- 要点", None),
            ("冒烟.pdf", "# 标题\n\n中文正文测试", None),
            ("冒烟.png", "# 标题\n\n中文图片测试", None),
            ("冒烟.zip", "", [{"name": "a.txt", "content": "a"}]),
        ]
        rows: list[str] = []
        ok_count = 0
        notes: list[str] = []
        for name, content, files in cases:
            req = BuildRequest(
                filename=name,
                content=content,
                title="冒烟测试",
                files=files or [],
                theme=self.image_theme,
                width=self.image_width,
                pdf_vector=self.pdf_vector,
            )
            try:
                results = await asyncio.to_thread(build_file, req, self.out_dir)
                good = [r for r in results if r.ok and r.path is not None]
                if good:
                    ok_count += 1
                    size = good[0].size
                    tag = "✓"
                    if name.endswith(".pdf"):
                        for word in ("标准 PDF", "纯标准库", "CID", "Pillow 直出"):
                            if word in good[0].message:
                                tag = f"✓({word})"
                                break
                    rows.append(f"{name.split('.')[-1]:5s} {tag} {human_size(size)}")
                    for r in good:
                        try:
                            r.path.unlink()
                        except OSError:
                            pass
                else:
                    rows.append(f"{name.split('.')[-1]:5s} ✗")
                    notes.append(f"{name}: {results[0].message if results else '无结果'}")
            except Exception as exc:  # noqa: BLE001
                rows.append(f"{name.split('.')[-1]:5s} ✗")
                notes.append(f"{name}: {type(exc).__name__}: {exc}")

        head = f"格式冒烟测试 · v{PLUGIN_VERSION}\n共 {len(cases)} 项，通过 {ok_count} 项"
        body = head + "\n\n" + "\n".join(rows)
        if notes:
            body += "\n\n失败原因：\n" + "\n".join(notes[:6])
        yield event.plain_result(body)

    @filter.command("文件自检")
    async def cmd_selfcheck(self, event: AstrMessageEvent):
        """检查字体与依赖，并生成测试图片 + 测试 PDF 直接发出来。"""
        from .filegen.fonts import brief, diagnose

        try:
            from .filegen.videoenv import ffmpeg_status

            report = await asyncio.to_thread(diagnose, self.font_path, self.pdf_vector)
            short = await asyncio.to_thread(brief, self.font_path, self.pdf_vector)
            report += "\n\n" + await asyncio.to_thread(ffmpeg_status)
            short += "\n" + await asyncio.to_thread(ffmpeg_status)
        except Exception as exc:  # noqa: BLE001
            report = f"自检执行失败：{type(exc).__name__}: {exc}"
            short = f"自检执行失败：{type(exc).__name__}"

        header = f"文件生成器 v{PLUGIN_VERSION}"
        body = f"{header}\n{short}\n\n完整报告见随附的 文件自检报告.txt\n\n{report}"
        if len(body) > 2600:
            body = body[:2600] + "\n…（已截断）"
        yield event.plain_result(body)

        # 同时落一份 txt，方便转发排查
        try:
            txt_path = self.out_dir / "文件自检报告.txt"
            txt_path.write_text(body, encoding="utf-8")
            await self._send_file(event, txt_path)
        except Exception:
            logger.debug("[文件生成器] 自检报告写文件失败", exc_info=True)

        # 现场生成一张图 + 一个 PDF，用同一套字体渲染，是否方框一眼可见
        probe = "# 字体渲染测试\n\n中文：如果这行不是方块，说明字体正常。\n\nEnglish 123 ABC\n\n| 项目 | 结果 |\n|---|---|\n| 图片 | 见本图 |\n| PDF | 见下一条文件 |"
        for name in ("字体测试.png", "字体测试.pdf"):
            req = BuildRequest(
                filename=name,
                content=probe,
                title="字体渲染测试",
                theme=self.image_theme,
                width=self.image_width,
                pdf_vector=self.pdf_vector,
            )
            try:
                results = await asyncio.to_thread(build_file, req, self.out_dir)
            except Exception as exc:  # noqa: BLE001
                yield event.plain_result(f"生成 {name} 失败：{type(exc).__name__}: {exc}")
                continue
            for result in results:
                if not result.ok or result.path is None:
                    yield event.plain_result(result.message)
                    continue
                ok, err = await self._send_file(event, result.path)
                if not ok:
                    yield event.plain_result(f"发送 {result.path.name} 失败：{err}")

    @filter.command("清理")
    async def cleanup_files(self, event: AstrMessageEvent):
        """手动清空插件生成的文件（仅管理员）。

        用法：/清理        清空全部生成文件
             /清理 状态   只看占用，不删
        """
        if not self._is_admin(event):
            yield event.plain_result("⚠️ 只有管理员能清理文件。")
            return
        parts = str(getattr(event, "message_str", "") or "").split()
        only_status = len(parts) > 1 and parts[1].strip() in ("状态", "status")

        items = []
        total = 0
        try:
            for item in self.out_dir.iterdir():
                if item.is_file():
                    try:
                        size = item.stat().st_size
                    except OSError:
                        continue
                    items.append((item, size))
                    total += size
        except OSError:
            yield event.plain_result("文件目录不存在或不可读。")
            return

        if only_status:
            yield event.plain_result(
                f"当前共 {len(items)} 个文件，占用 {human_size(total)}。\n"
                f"目录：{self.out_dir}\n\n"
                f"要清空请发 /清理"
            )
            return

        removed = 0
        freed = 0
        for item, size in items:
            try:
                item.unlink()
                removed += 1
                freed += size
            except OSError:
                continue
        yield event.plain_result(
            f"已清理 {removed} 个文件，释放 {human_size(freed)}。\n"
            f"（配音缓存 tts_cache 不在清理范围内，需要的话手动删）"
        )

    @filter.command("文件格式")
    async def cmd_formats(self, event: AstrMessageEvent):
        """查看本插件支持生成的文件格式。"""
        report = capability_report()
        available = [f".{e}" for e, f in STRUCTURED.items() if f.available()]
        missing = [f".{e}" for e, f in STRUCTURED.items() if not f.available()]
        lines = [report]
        if available:
            lines.append("")
            lines.append("可直接生成：" + "、".join(available))
        if missing:
            lines.append("缺少依赖：" + "、".join(missing) + "（安装 requirements.txt 后可用）")
        try:
            import PIL

            env = f"环境：Pillow {PIL.__version__}"
        except Exception:
            env = "环境：Pillow 缺失 ✗"
        try:
            from .filegen.videoenv import find_ffmpeg

            env += " · ffmpeg ✓" if await asyncio.to_thread(find_ffmpeg) else " · ffmpeg ✗（视频出 GIF）"
        except Exception:
            env += " · ffmpeg 未知"
        lines.append("")
        lines.append(env + f" · 插件 v{PLUGIN_VERSION}")
        yield event.plain_result("\n".join(lines))

    async def terminate(self) -> None:
        try:
            if self._tool_registered:
                self.context.unregister_llm_tool(
                    getattr(self.tool, "name", "create_and_send_file")
                )
        except Exception:
            pass
