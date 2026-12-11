# -*- coding: utf-8 -*-
"""生成 README 用的演示图：agent 改场景前 / 改后的对比。

用法（需要 Unity 桥接在线 + Pillow）：
    python scripts/make_demo.py

流程：
1. 记录三个箱子的原始高度并截图 before；
2. 用脚本化 LLM 跑一次真实任务：「把所有 Pallette 箱子抬高 1.5 米」；
3. 截图 after；
4. 用 Pillow 拼成左右对比图 docs/demo.png；
5. 把场景恢复原状。
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from unity_agent import UnityBridge, run_task  # noqa: E402
from unity_agent.llm import ScriptedClient, assistant_text, tool_call  # noqa: E402

OUT_DIR = ROOT / "docs"
CAPTURE_DIR = ROOT / "out" / "demo"
CAMERA = "Lobby/Camera"
TARGETS = ["Pallette", "Pallette Box", "Pallette Box (1)"]
RAISE = 3.0


def frame_camera(bridge: UnityBridge, state: dict[str, list[float]]) -> dict[str, str]:
    """把相机临时摆到侧低角度（能看到垂直位移），返回原变换以便还原。"""
    before = bridge.call("object.info", {"path": CAMERA})

    xs = [v[0] for v in state.values()]
    zs = [v[2] for v in state.values()]
    cx, cz = sum(xs) / len(xs), sum(zs) / len(zs)
    target = (cx, 2.0, cz)
    cam = (cx + 1.0, 8.5, cz - 28.0)

    dx, dy, dz = target[0] - cam[0], target[1] - cam[1], target[2] - cam[2]
    yaw = math.degrees(math.atan2(dx, dz))
    pitch = -math.degrees(math.atan2(dy, math.hypot(dx, dz)))

    bridge.call("object.setTransform", {
        "path": CAMERA,
        "position": f"{cam[0]},{cam[1]},{cam[2]}",
        "rotation": f"{pitch},{yaw},0",
    })
    print(f"camera -> pos {cam}  rot ({pitch:.1f}, {yaw:.1f}, 0)")
    return {"position": before["position"], "rotation": before["rotation"]}


def restore_camera(bridge: UnityBridge, original: dict[str, str]) -> None:
    bridge.call("object.setTransform", {
        "path": CAMERA,
        "position": original["position"],
        "rotation": original["rotation"],
    })


def snapshot(bridge: UnityBridge) -> dict[str, list[float]]:
    state = {}
    for name in TARGETS:
        info = bridge.call("object.info", {"path": name})
        state[name] = [float(v) for v in info["position"].split(",")]
    return state


def apply(bridge: UnityBridge, state: dict[str, list[float]]) -> None:
    for name, (x, y, z) in state.items():
        bridge.call("object.setTransform", {"path": name, "position": f"{x},{y},{z}"})


def build_script(state: dict[str, list[float]]) -> list[dict]:
    """构造脚本化 LLM 的响应序列。

    注意 tool_call() 返回的是一条完整的 assistant 消息，而同一个消息里要放多个调用时，
    需要自己拼 tool_calls 列表，不能把多条消息塞进 tool_calls。
    """
    calls = []
    for index, (name, (x, y, z)) in enumerate(state.items()):
        calls.append({
            "id": f"call_{index}",
            "type": "function",
            "function": {
                "name": "set_position",
                "arguments": json.dumps({"path": name, "x": x, "y": round(y + RAISE, 3), "z": z},
                                        ensure_ascii=False),
            },
        })

    return [
        tool_call("find_objects", name_contains="Pallette"),
        {"role": "assistant", "content": None, "tool_calls": calls},
        assistant_text(f"三个箱子都已抬高 {RAISE} 米。"),
    ]


def compose(before: Path, after: Path, out: Path, caption: str) -> None:
    from PIL import Image, ImageDraw

    left = Image.open(before).convert("RGB")
    right = Image.open(after).convert("RGB")
    width, height = left.size
    bar = 44
    canvas = Image.new("RGB", (width * 2 + 12, height + bar), "white")
    canvas.paste(left, (0, bar))
    canvas.paste(right, (width + 12, bar))

    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, width, bar - 6], fill=(46, 50, 58))
    draw.rectangle([width + 12, 0, width * 2 + 12, bar - 6], fill=(20, 78, 140))
    draw.text((14, 13), "BEFORE  (no agent)", fill="white")
    draw.text((width + 26, 13), f"AFTER  ({caption})", fill="white")

    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    print(f"saved {out}  ({canvas.width}x{canvas.height})")


def main() -> int:
    bridge = UnityBridge()
    if not bridge.is_alive():
        print("[!] Unity bridge is down; cannot generate the demo image.", file=sys.stderr)
        return 2

    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    original = snapshot(bridge)
    print("original:", json.dumps(original, ensure_ascii=False))

    camera_backup = frame_camera(bridge, original)

    before_png = CAPTURE_DIR / "before.png"
    after_png = CAPTURE_DIR / "after.png"
    bridge.call("camera.capture", {"camera": CAMERA, "width": 720, "height": 405,
                                   "savePath": str(before_png)})

    client = ScriptedClient(build_script(original))
    result = run_task("把所有名字里带 Pallette 的箱子都抬高 1.5 米。", client, bridge, max_steps=6)
    print("answer:", result.answer)
    print("steps:", result.tool_names)

    bridge.call("camera.capture", {"camera": CAMERA, "width": 720, "height": 405,
                                   "savePath": str(after_png)})

    print("after:", json.dumps(snapshot(bridge), ensure_ascii=False))

    compose(before_png, after_png, OUT_DIR / "demo.png", f"agent raised all 3 crates by {RAISE:g}m")

    apply(bridge, original)
    restore_camera(bridge, camera_backup)
    print("restored:", json.dumps(snapshot(bridge), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
