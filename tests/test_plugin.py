"""用最小 AstrBot 桩验证插件入口的集成逻辑。

不连接真实 AstrBot，只验证：
- 导入路径与 pydantic dataclass 定义在 4.29 风格 API 下可用
- 工具 schema 合法（能被 LLM 使用）
- 工具调用 -> 生成文件 -> 发送消息的链路
- 命令处理与异常兜底
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import sys
from pathlib import Path

STUB = Path(os.environ.get("ASTRBOT_STUB_DIR", "/tmp/abstub"))
PLUGIN = Path(__file__).resolve().parent.parent
if not STUB.is_dir():
    print(f"跳过：未找到 AstrBot 桩目录 {STUB}（仅开发环境可用）")
    raise SystemExit(0)
sys.path.insert(0, str(STUB))
sys.path.insert(0, str(PLUGIN.parent))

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


class FakeEvent:
    def __init__(self):
        self.unified_msg_origin = "aiocqhttp:group:12345"
        self.message_str = ""
        self._has_send_oper = False
        self.sent: list = []

    async def send(self, chain):
        self.sent.append(chain)

    def plain_result(self, text):
        return ("plain", text)


async def main() -> int:
    print("=== 1. 模块导入 ===")
    import astrbot.api.message_components as Comp  # noqa: F401
    from astrbot.api.event import AstrMessageEvent
    from astrbot.api.star import Context

    try:
        main_mod = importlib.import_module("astrbot_plugin_file_creator.main")
        check("main.py 可导入", True)
    except Exception as exc:  # noqa: BLE001
        check("main.py 可导入", False, repr(exc))
        return 1

    from astrbot_plugin_file_creator.main import CreateAndSendFileTool, FileCreatorPlugin

    print("\n=== 2. 插件初始化 ===")
    ctx = Context()
    config = {"max_size_mb": 30, "image_width": 1080, "image_theme": "light"}
    plugin = FileCreatorPlugin(ctx, config)
    check("插件实例化", plugin is not None)
    check("注册了 1 个工具", len(ctx.tools) == 1, str(ctx.tools))
    tool = ctx.tools[0]
    check("工具是 FunctionTool 子类", isinstance(tool, CreateAndSendFileTool))
    check("工具名", tool.name == "create_and_send_file", tool.name)
    check("工具关联插件", tool.plugin is plugin)

    print("\n=== 3. 工具 schema ===")
    params = tool.parameters
    try:
        json.dumps(params)
        check("schema 可 JSON 序列化", True)
    except Exception as exc:  # noqa: BLE001
        check("schema 可 JSON 序列化", False, repr(exc))
    check("schema 类型 object", params.get("type") == "object")
    check("必需参数 filename", params.get("required") == ["filename"], str(params.get("required")))
    props = params.get("properties", {})
    check("含 content", "content" in props)
    check("含 title", "title" in props)
    check("含 files", "files" in props)
    check("files 是数组", props["files"]["type"] == "array")
    check("描述提到 docx", "docx" in tool.description, tool.description[:60])

    print("\n=== 4. 工具调用链路 ===")
    from astrbot.core.agent.run_context import ContextWrapper
    from astrbot.core.astr_agent_context import AstrAgentContext

    event = FakeEvent()
    agent_ctx = AstrAgentContext(context=ctx, event=event)
    run_ctx = ContextWrapper(context=agent_ctx)

    result = await tool.call(
        run_ctx,
        filename="测试文档.docx",
        content="# 标题\n\n正文内容 **加粗**",
        title="测试",
    )
    check("工具返回文字", isinstance(result, str) and len(result) > 0, str(result)[:80])
    check("返回提到已发送", "已成功发送" in result, result[:100])
    check("事件收到文件消息", len(event.sent) == 1, str(len(event.sent)))
    if event.sent:
        seg = event.sent[0].chain[0]
        check("消息段是 File", seg.type == "file", str(seg.type))
        check("文件名正确", seg.name.startswith("测试文档") and seg.name.endswith(".docx"), seg.name)
        check("文件真实存在", Path(seg.file_).is_file(), seg.file_)
        check("标记已发送", event._has_send_oper is True)

    print("\n=== 5. 不支持格式与异常 ===")
    event2 = FakeEvent()
    r2 = await tool.call(
        ContextWrapper(context=AstrAgentContext(context=ctx, event=event2)),
        filename="程序.exe",
        content="x",
    )
    check("拒绝 exe 且不发送", "无法生成" in r2 and not event2.sent, r2[:80])

    r3 = await tool.call(
        ContextWrapper(context=AstrAgentContext(context=ctx, event=FakeEvent())),
        filename="空.txt",
        content="",
    )
    check("空内容提示", "为空" in r3, r3[:60])

    r4 = await tool.call(
        ContextWrapper(context=AstrAgentContext(context=ctx, event=FakeEvent())),
        filename="",
        content="x",
    )
    check("缺 filename 提示", "filename" in r4, r4[:60])

    print("\n=== 6. 多文件与压缩包 ===")
    event3 = FakeEvent()
    r5 = await tool.call(
        ContextWrapper(context=AstrAgentContext(context=ctx, event=event3)),
        filename="打包.zip",
        files=[
            {"name": "a.txt", "content": "aaa"},
            {"name": "b.md", "content": "## b"},
        ],
    )
    check("zip 一次发送", len(event3.sent) == 1 and "已成功发送" in r5, r5[:80])

    event4 = FakeEvent()
    r6 = await tool.call(
        ContextWrapper(context=AstrAgentContext(context=ctx, event=event4)),
        filename="忽略.txt",
        files=[
            {"name": "x.txt", "content": "1"},
            {"name": "y.csv", "content": "a,b\n1,2"},
        ],
    )
    check("多文件逐个发送", len(event4.sent) == 2, str(len(event4.sent)))

    print("\n=== 7. 大小限制 ===")
    event5 = FakeEvent()
    plugin.max_size_mb = 0  # 全部超限
    r7 = await tool.call(
        ContextWrapper(context=AstrAgentContext(context=ctx, event=event5)),
        filename="big.txt",
        content="内容" * 100,
    )
    check("超限不发送", not event5.sent and "上限" in r7, r7[:80])
    plugin.max_size_mb = 30

    print("\n=== 8. 发送失败降级 ===")

    class BrokenEvent(FakeEvent):
        async def send(self, chain):
            raise RuntimeError("平台不支持 file 段")

    be = BrokenEvent()
    ok, err = await plugin._send_file(be, PLUGIN / "requirements.txt")
    check("event.send 失败后走 context.send_message", ok is True, err)

    class DeadEvent(FakeEvent):
        async def send(self, chain):
            raise RuntimeError("boom")

    ctx2 = Context()

    async def fake_send(session, chain):
        return False

    ctx2.send_message = fake_send
    plugin2 = FileCreatorPlugin(ctx2, {"enable_tool": False})

    class DeadEvent2(DeadEvent):
        def __init__(self):
            super().__init__()
            self.unified_msg_origin = "aiocqhttp:group:1"

    ok2, err2 = await plugin2._send_file(DeadEvent2(), PLUGIN / "requirements.txt")
    check("全部通道失败时返回错误", ok2 is False and err2, err2)

    print("\n=== 9. 命令 ===")
    cmd_event = FakeEvent()
    cmd_event.message_str = "报告.docx # 标题\n正文"
    outs = [x async for x in plugin.cmd_make_file(cmd_event)]
    check("命令生成文件", len(cmd_event.sent) == 1, str(len(cmd_event.sent)))
    check("命令有回复", len(outs) >= 1, str(outs))

    fmt_event = FakeEvent()
    outs2 = [x async for x in plugin.cmd_formats(fmt_event)]
    text = outs2[0][1] if outs2 else ""
    check("格式清单命令", "可生成的文件格式" in text, text[:60])

    usage_event = FakeEvent()
    usage_event.message_str = ""
    outs3 = [x async for x in plugin.cmd_make_file(usage_event)]
    check("空命令显示用法", "用法" in outs3[0][1], str(outs3)[:60])

    print("\n=== 10. 配置开关 ===")
    ctx3 = Context()
    p3 = FileCreatorPlugin(ctx3, {"enable_tool": False, "enable_command": False})
    check("关闭工具时不注册", len(ctx3.tools) == 0, str(ctx3.tools))

    off_event = FakeEvent()
    off_event.message_str = "a.txt hi"
    outs4 = [x async for x in p3.cmd_make_file(off_event)]
    check("关闭命令时不执行", "关闭" in outs4[0][1], str(outs4)[:60])

    print("\n=== 11. 文件意图识别与提示注入 ===")
    from astrbot_plugin_file_creator.main import _looks_like_file_request

    positives = [
        "帮我做个 Word 报告发我",
        "把这份数据导出成 Excel",
        "这段话做成图片发给我",
        "生成一份 2024 总结.pdf",
        "整理成 csv 发我",
        "给我一份压缩包",
        "给我做个MP4",
        "帮我做个短视频发我",
        "生成一个视频",
        "做个视频给我",
    ]
    for text in positives:
        check(f"识别文件需求：{text[:14]}", _looks_like_file_request(text), text)

    negatives = [
        "你好呀",
        "这个文件是什么时候建的",
        "今天天气怎么样",
        "解释一下什么是 PDF 格式",
    ]
    for text in negatives:
        check(f"非文件需求：{text[:14]}", not _looks_like_file_request(text), text)

    class FakeReq:
        def __init__(self):
            self.system_prompt = "你是一个助手"

    hint_event = FakeEvent()
    hint_event.message_str = "帮我做个报告.docx 发我"
    req = FakeReq()
    await plugin.inject_file_hint(hint_event, req)
    check("注入能力提示", "[文件生成能力]" in req.system_prompt, req.system_prompt[-40:])

    req2 = FakeReq()
    plain_event = FakeEvent()
    plain_event.message_str = "你好"
    await plugin.inject_file_hint(plain_event, req2)
    check("普通聊天不注入", "[文件生成能力]" not in req2.system_prompt, req2.system_prompt)

    req3 = FakeReq()
    await plugin.inject_file_hint(hint_event, req3)
    before = req3.system_prompt
    await plugin.inject_file_hint(hint_event, req3)
    check("不重复注入", req3.system_prompt.count("[文件生成能力]") == 1, req3.system_prompt.count("[文件生成能力]"))

    print("\n" + "=" * 50)
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    if FAILURES:
        print("\n失败明细：")
        for f in FAILURES:
            print("  -", f)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
