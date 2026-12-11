# -*- coding: utf-8 -*-
"""命令行入口：用一句自然语言让 agent 操作 Unity。

用法：
    python -m unity_agent.cli "场景里有多少个 SpawnPoint？"
    python -m unity_agent.cli "把 Pallette 抬到 y=3" --dry-run
    python -m unity_agent.cli --list-tools

需要先设置环境变量 AI_API_KEY（以及可选的 AI_BASE_URL / AI_MODEL）。
--dry-run 不调用模型，只打印工具 schema 与桥接状态，便于排查环境。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .agent import run_task
from .bridge import UnityBridge
from .tools import TOOL_SCHEMAS
from .llm import LLMError, OpenAICompatClient


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="让 LLM 通过工具操作 Unity 编辑器")
    parser.add_argument("instruction", nargs="?", help="自然语言任务描述")
    parser.add_argument("--dry-run", action="store_true", help="只检查环境，不调用模型")
    parser.add_argument("--list-tools", action="store_true", help="列出工具清单")
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--json", action="store_true", help="以 JSON 输出执行轨迹")
    args = parser.parse_args(argv)

    if args.list_tools:
        for schema in TOOL_SCHEMAS:
            fn = schema["function"]
            print(f"- {fn['name']}: {fn['description']}")
        return 0

    bridge = UnityBridge()
    alive = bridge.is_alive()

    if args.dry_run:
        print(f"bridge  : {'OK' if alive else 'DOWN'} ({bridge.url})")
        if alive:
            print(f"unity   : {bridge.ping()}")
        print(f"tools   : {len(TOOL_SCHEMAS)} 个")
        print(f"api key : {'已设置' if os.environ.get('AI_API_KEY') else '未设置（AI_API_KEY）'}")
        return 0 if alive else 2

    if not alive:
        print("[!] 连不上 Unity 桥接。请在 Unity 里确认 Tools > FPS > Agent Bridge 已启动。", file=sys.stderr)
        return 2

    if not args.instruction:
        parser.print_help()
        return 1

    api_key = os.environ.get("AI_API_KEY", "")
    if not api_key:
        print("[!] 未设置 AI_API_KEY，无法调用模型。可先用 --dry-run 检查环境。", file=sys.stderr)
        return 2

    client = OpenAICompatClient(
        base_url=os.environ.get("AI_BASE_URL", "https://api.deepseek.com/v1"),
        model=os.environ.get("AI_MODEL", "deepseek-chat"),
        api_key=api_key,
    )

    try:
        result = run_task(args.instruction, client, bridge, max_steps=args.max_steps)
    except LLMError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 3

    if args.json:
        print(json.dumps({
            "answer": result.answer,
            "stop_reason": result.stop_reason,
            "steps": [step.as_dict() for step in result.steps],
        }, ensure_ascii=False, indent=2))
        return 0

    for index, step in enumerate(result.steps, 1):
        mark = "ok" if step.ok else "ERR"
        print(f"[{index}] {step.tool}({json.dumps(step.args, ensure_ascii=False)}) -> {mark}")
        print(f"    {step.result[:300]}")

    print()
    print(f"回答：{result.answer}")
    print(f"结束原因：{result.stop_reason}，共 {len(result.steps)} 步")
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
