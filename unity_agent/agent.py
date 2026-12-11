# -*- coding: utf-8 -*-
"""工具调用循环（最小可用的 agent 执行器）。

只做四件事：
1. 组装 system + user 消息与工具 schema；
2. 让模型决定下一步（可能并行多个 tool_calls）；
3. 执行工具，把结果作为 tool 消息回灌；
4. 直到模型给出最终回答或超过步数上限。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

from .bridge import UnityBridge
from .tools import TOOL_SCHEMAS, dispatch

SYSTEM_PROMPT = (
    "你是运行在 Unity 编辑器里的自动化助手。你可以调用工具来查看和修改当前场景。\n"
    "规则：\n"
    "1. 先观察（get_scene_tree / find_objects / get_object）再动手，不要凭猜测修改对象。\n"
    "2. 一次只做一件事；需要改多个对象时逐个调用工具，不要假设其他对象已被改好。\n"
    "3. 工具返回 error 时，读错误信息修正参数再试；连续两次同样错误就停下并说明原因。\n"
    "4. 完成操作后，用一句话总结你做了什么、结果如何，并给出关键数据。\n"
    "5. 不要编造结果，只根据工具返回值回答。"
)


class ChatClient(Protocol):
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        ...


@dataclass
class Step:
    tool: str
    args: dict[str, Any]
    ok: bool
    result: str

    def as_dict(self) -> dict[str, Any]:
        return {"tool": self.tool, "args": self.args, "ok": self.ok, "result": self.result}


@dataclass
class RunResult:
    answer: str = ""
    steps: list[Step] = field(default_factory=list)
    stop_reason: str = "final"
    messages: list[dict[str, Any]] = field(default_factory=list)

    @property
    def tool_names(self) -> list[str]:
        return [step.tool for step in self.steps]

    @property
    def ok(self) -> bool:
        return all(step.ok for step in self.steps)


def run_task(instruction: str, client: ChatClient, bridge: UnityBridge,
             max_steps: int = 8, extra_context: str = "") -> RunResult:
    user = instruction if not extra_context else f"{instruction}\n\n补充信息：{extra_context}"
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]

    result = RunResult(messages=messages)

    for _ in range(max_steps):
        response = client.chat(messages, TOOL_SCHEMAS)
        message = response["choices"][0]["message"]
        messages.append(message)

        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            result.answer = (message.get("content") or "").strip()
            result.stop_reason = "final"
            return result

        for call in tool_calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except json.JSONDecodeError:
                args = {}

            output = dispatch(bridge, name, args)
            ok = not output.lstrip().startswith("{\"error\"")
            result.steps.append(Step(tool=name, args=args, ok=ok, result=output))

            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id", name),
                "content": output,
            })

    result.stop_reason = "max_steps"
    result.answer = "（达到最大步数仍未完成）"
    return result
