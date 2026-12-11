# -*- coding: utf-8 -*-
"""Unity 编辑器命令桥接的 Python 客户端。

Unity 侧见 Assets/Editor/UnityToolBridge.cs：只监听 127.0.0.1，协议为
POST /command  {"id": "...", "op": "...", "args": "{...}"}
"""
from __future__ import annotations

import json
import uuid
from typing import Any

import httpx


class BridgeError(RuntimeError):
    """Unity 侧返回 ok=false，或桥接不可达。"""


class UnityBridge:
    def __init__(self, url: str = "http://127.0.0.1:7877/command", timeout: float = 25.0):
        self.url = url
        self.timeout = timeout

    def call(self, op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "id": uuid.uuid4().hex[:8],
            "op": op,
            "args": json.dumps(args or {}, ensure_ascii=False),
        }
        try:
            response = httpx.post(self.url, json=payload, timeout=self.timeout)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise BridgeError(f"Unity 桥接不可达（{self.url}）：{exc}") from exc

        body = response.json()
        if not body.get("ok"):
            raise BridgeError(body.get("error") or "unknown unity error")
        return body.get("data")

    def ping(self) -> dict[str, Any]:
        return self.call("ping")

    def is_alive(self) -> bool:
        try:
            return bool(self.ping().get("pong"))
        except BridgeError:
            return False
