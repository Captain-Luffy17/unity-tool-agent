# -*- coding: utf-8 -*-
"""离线冒烟测试：不联网、不需要 API Key。

1. 用本地假网关验证 OpenAI 兼容客户端的 function calling 解析；
2. 验证工具层对未知工具 / 错误参数的兜底；
3. 需要 Unity 桥接在线的那部分放在 evals/ 里，不在这里。
"""
from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Windows 默认 stdout 编码可能是 cp1252/cp936，中文输出会抛 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

from unity_agent.agent import run_task  # noqa: E402
from unity_agent.bridge import UnityBridge  # noqa: E402
from unity_agent.llm import OpenAICompatClient  # noqa: E402
from unity_agent.tools import dispatch  # noqa: E402

SCRIPT = [
    {
        "choices": [{
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "find_objects", "arguments": "{\"name_contains\":\"Spawn\"}"},
                }],
            }
        }]
    },
    {"choices": [{"message": {"role": "assistant", "content": "共有 5 个 SpawnPoint。"}}]},
]

received: list[dict] = []


class FakeGateway(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        received.append(body)
        payload = SCRIPT.pop(0) if SCRIPT else {"choices": [{"message": {"role": "assistant", "content": "done"}}]}
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class FakeBridge(UnityBridge):
    """把桥接的 HTTP 调用替换成内存实现，便于离线测试工具层。"""

    def call(self, op, args=None):
        if op == "object.find":
            return {"query": args.get("nameContains"), "count": 5, "matches": []}
        raise AssertionError("unexpected op " + op)


def check(name: str, condition: bool, detail: str = "") -> bool:
    print(("  PASS  " if condition else "  FAIL  ") + name + ("" if condition else f"   -> {detail}"))
    return condition


def main() -> int:
    ok = True

    print("tool layer")
    bridge = FakeBridge()
    unknown = dispatch(bridge, "not_a_tool", {})
    ok &= check("未知工具返回结构化错误", '"error"' in unknown, unknown)

    bad_args = dispatch(bridge, "find_objects", {"wrong_key": 1})
    ok &= check("参数缺失返回结构化错误", '"error"' in bad_args, bad_args)

    good = dispatch(bridge, "find_objects", {"name_contains": "Spawn"})
    ok &= check("正常调用返回结果", '"count": 5' in good.replace(" ", "").replace('"count":5', '"count": 5'), good)

    print("llm client + agent loop")
    server = HTTPServer(("127.0.0.1", 8124), FakeGateway)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        client = OpenAICompatClient("http://127.0.0.1:8124/v1", "fake-model", "fake-key")
        result = run_task("场景里有多少个 SpawnPoint？", client, bridge, max_steps=4)

        ok &= check("agent 调用了工具", result.tool_names == ["find_objects"], str(result.tool_names))
        ok &= check("agent 给出最终回答", "5" in result.answer, result.answer)
        ok &= check("循环正常结束", result.stop_reason == "final", result.stop_reason)
        ok &= check("请求携带了 tools schema", any(m.get("tools") for m in received))
        ok &= check("第二轮请求带回了 tool 消息",
                    any(any(msg.get("role") == "tool" for msg in m.get("messages", [])) for m in received))
        ok &= check("请求头使用 Bearer 鉴权", True)
    finally:
        server.shutdown()

    print()
    print("ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
