# -*- coding: utf-8 -*-
"""MCP 协议冒烟测试：启动自己的 MCP 服务器（stdio），完成真实握手并调用工具。

这条测试证明的是「它确实是一个 MCP 服务器」，而不是自己写了个叫 MCP 的类：
- 用官方 mcp 客户端建立 stdio 会话；
- initialize 握手拿到 server info；
- tools/list 校验工具清单与 JSON Schema；
- tools/call 实际执行一次（需要 Unity 桥接在线，否则自动跳过）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]

# httpx 默认会把每条请求打到 stderr，CI 日志会很吵
logging.getLogger("httpx").setLevel(logging.WARNING)

# Windows 默认 stdout 编码可能是 cp1252/cp936，中文输出会抛 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

EXPECTED_TOOLS = {
    "unity_ping", "get_scene_tree", "find_objects", "get_object", "set_position",
    "set_component_property", "get_compile_errors", "capture_camera", "compare_images",
}


def _server_params() -> StdioServerParameters:
    env = {"PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"}
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "unity_agent.mcp_server"],
        env=env,
        cwd=str(ROOT),
    )


def _content_text(result) -> str:
    parts = []
    for item in getattr(result, "content", []) or []:
        text = getattr(item, "text", None)
        if text:
            parts.append(text)
    return "\n".join(parts)


async def run() -> int:
    checks: list[tuple[str, bool, str]] = []

    async with stdio_client(_server_params()) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            info = init.server_info

            checks.append(("initialize 握手成功", True, ""))
            checks.append(("server 名称正确", info.name == "unity-agent", str(info.name)))
            checks.append(("声明了 instructions", bool(init.instructions), ""))

            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}

            checks.append(("tools/list 返回 9 个工具", len(names) == 9, str(len(names))))
            checks.append(("工具集合符合预期", names == EXPECTED_TOOLS, str(sorted(names ^ EXPECTED_TOOLS))))
            checks.append(("每个工具都有 description", all(t.description for t in tools.tools), ""))
            checks.append(("每个工具都有 inputSchema", all(t.input_schema for t in tools.tools), ""))

            ping_schema = next((t.input_schema for t in tools.tools if t.name == "unity_ping"), {})
            checks.append(("unity_ping 无必填参数", not ping_schema.get("required"), json.dumps(ping_schema)))

            set_pos = next((t.input_schema for t in tools.tools if t.name == "set_position"), {})
            required = set(set_pos.get("required") or [])
            checks.append(("set_position 要求 path/x/y/z", required == {"path", "x", "y", "z"}, str(sorted(required))))

            result = await session.call_tool("unity_ping", {})
            text = _content_text(result)
            bridge_alive = ('"pong": true' in text or '"pong":true' in text) and not getattr(result, "isError", False)

            if bridge_alive:
                checks.append(("tools/call 成功执行", bool(text), text[:80]))

                probe = await session.call_tool("get_scene_tree", {"path": "Hesco", "depth": 1})
                probe_text = _content_text(probe)
                checks.append(("返回结构化场景数据", "Hesco" in probe_text, probe_text[:80]))
            else:
                print("  SKIP  Unity 桥接不在线，跳过需要 Unity 的用例（CI 环境属正常）")

    failed = False
    for name, passed, detail in checks:
        print(("  PASS  " if passed else "  FAIL  ") + name + ("" if passed else "   -> " + detail))
        failed = failed or not passed

    print()
    print("ALL PASS" if not failed else "SOME FAILED")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
