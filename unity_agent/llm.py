# -*- coding: utf-8 -*-
"""LLM 客户端：OpenAI 兼容（DeepSeek / OpenAI / 本地 vLLM 均可）+ 离线脚本化实现。

脚本化客户端用于在没有 API Key 时验证 agent 循环、工具路由与评测harness，
保证 CI 与本地开发不依赖网络。
"""
from __future__ import annotations

import json
from typing import Any

import httpx


class LLMError(RuntimeError):
    pass


class OpenAICompatClient:
    """POST {base_url}/chat/completions，支持 function calling。"""

    def __init__(self, base_url: str, model: str, api_key: str,
                 temperature: float = 0.2, timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.timeout = timeout

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        try:
            response = httpx.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                timeout=self.timeout,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM 请求失败：{exc}") from exc

        body = response.json()
        if not body.get("choices"):
            raise LLMError(f"LLM 返回为空：{json.dumps(body, ensure_ascii=False)[:300]}")
        return body


class ScriptedClient:
    """按预置脚本逐步返回，用来离线验证 agent 循环。"""

    def __init__(self, script: list[dict[str, Any]]):
        self.script = list(script)
        self.calls: list[list[dict[str, Any]]] = []

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        self.calls.append(list(messages))
        if not self.script:
            return {"choices": [{"message": {"role": "assistant", "content": "（脚本已耗尽）"}}]}
        step = self.script.pop(0)
        return {"choices": [{"message": step}]}


def tool_call(name: str, **args: Any) -> dict[str, Any]:
    """构造一条 assistant 的 tool_calls 消息（供脚本化测试使用）。"""
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [{
            "id": "call_" + name,
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
        }],
    }


def assistant_text(text: str) -> dict[str, Any]:
    return {"role": "assistant", "content": text}
