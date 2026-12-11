# -*- coding: utf-8 -*-
"""Agent 工具调用评测。

用法（仓库根目录）：
    python Tools/unity-agent/evals/run_evals.py                  # 用脚本化 LLM（离线，验证管线）
    python Tools/unity-agent/evals/run_evals.py --provider openai # 接真实模型（读环境变量）

指标：
    success rate   通过所有检查的任务占比
    tool accuracy  任务要求的关键工具是否真的被调用
    avg steps      平均工具调用次数（越低越高效）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# Windows 默认 stdout 编码可能是 cp1252/cp936，中文输出会抛 UnicodeEncodeError
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unity_agent import BridgeError, UnityBridge, run_task  # noqa: E402
from unity_agent.llm import OpenAICompatClient, ScriptedClient  # noqa: E402


def parse_vector(value: str) -> list[float]:
    return [float(part) for part in value.split(",")]


def vectors_close(actual: str, expected: str, tolerance: float) -> bool:
    try:
        a, b = parse_vector(actual), parse_vector(expected)
    except (AttributeError, ValueError):
        return False
    return len(a) == len(b) and all(abs(x - y) <= tolerance for x, y in zip(a, b))


def evaluate(task: dict, result, bridge: UnityBridge) -> list[str]:
    failures: list[str] = []

    used = result.tool_names
    for required in task.get("tools_required", []):
        if required not in used:
            failures.append(f"未调用必需工具 {required}")

    min_calls = task.get("min_tool_calls")
    if min_calls and len(result.steps) < min_calls:
        failures.append(f"工具调用次数不足：{len(result.steps)} < {min_calls}")

    min_failed = task.get("min_failed_calls")
    if min_failed:
        failed = sum(1 for step in result.steps if not step.ok)
        if failed < min_failed:
            failures.append(f"预期至少 {min_failed} 次失败调用，实际 {failed}")

    for keyword in task.get("answer_contains", []):
        if keyword.lower() not in result.answer.lower():
            failures.append(f"回答缺少关键词：{keyword}")

    any_keywords = task.get("answer_any", [])
    if any_keywords and not any(k.lower() in result.answer.lower() for k in any_keywords):
        failures.append(f"回答未包含任一预期表述：{any_keywords}")

    for check in task.get("checks", []):
        try:
            data = bridge.call(check["op"], check.get("args", {}))
        except BridgeError as exc:
            failures.append(f"检查 {check['op']} 失败：{exc}")
            continue

        actual = data
        for key in check.get("path", "").split("."):
            if not key:
                continue
            actual = actual.get(key) if isinstance(actual, dict) else None

        expected = check["expect"]
        tolerance = float(check.get("tolerance", 0))

        if isinstance(expected, str) and tolerance > 0:
            if not vectors_close(str(actual), expected, tolerance):
                failures.append(f"状态不符：{check['args']} 期望 {expected}，实际 {actual}")
        elif str(actual).lower() != str(expected).lower():
            failures.append(f"状态不符：{check['args']} 期望 {expected}，实际 {actual}")

    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=["mock", "openai"], default="mock")
    parser.add_argument("--tasks", default=str(Path(__file__).with_name("tasks.json")))
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()

    bridge = UnityBridge()
    if not bridge.is_alive():
        print("[!] Unity 桥接不可达。请确认编辑器已打开并启动 Tools/FPS/Agent Bridge。")
        return 2

    tasks = json.loads(Path(args.tasks).read_text(encoding="utf-8"))["tasks"]
    rows: list[dict] = []

    for task in tasks:
        for setup in task.get("setup", []):
            try:
                bridge.call(setup["op"], setup.get("args", {}))
            except BridgeError as exc:
                print(f"[!] {task['id']} setup 失败：{exc}")

        if args.provider == "mock":
            client = ScriptedClient(task.get("script", []))
            provider = "mock"
        else:
            client = OpenAICompatClient(
                base_url=os.environ.get("AI_BASE_URL", "https://api.deepseek.com/v1"),
                model=os.environ.get("AI_MODEL", "deepseek-chat"),
                api_key=os.environ.get("AI_API_KEY", ""),
            )
            provider = "openai"

        result = run_task(task["instruction"], client, bridge, max_steps=args.max_steps)
        failures = evaluate(task, result, bridge)

        rows.append({
            "id": task["id"],
            "passed": not failures,
            "failures": failures,
            "steps": len(result.steps),
            "tools": result.tool_names,
            "answer": result.answer,
            "stop": result.stop_reason,
        })

        mark = "PASS" if not failures else "FAIL"
        print(f"[{mark}] {task['id']:<22} steps={len(result.steps)} tools={','.join(result.tool_names)}")
        for failure in failures:
            print(f"        - {failure}")

    total = len(rows)
    passed = sum(1 for row in rows if row["passed"])
    steps = sum(row["steps"] for row in rows)
    tool_ok = sum(1 for row in rows if not any("未调用必需工具" in f for f in row["failures"]))

    print()
    print(f"provider={provider}  success={passed}/{total} ({passed / total:.0%})  "
          f"tool_accuracy={tool_ok}/{total}  avg_steps={steps / total:.1f}")

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"details -> {args.json_out}")

    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
