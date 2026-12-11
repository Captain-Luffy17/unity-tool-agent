# -*- coding: utf-8 -*-
"""Agent 可用的工具集合。

工具设计原则（决定了 agent 的任务完成率）：
1. 语义化命名，而不是暴露底层 op 名；
2. 每个工具只做一件事，参数尽量扁平；
3. 描述里写清"什么时候该用"，而不只是"它做什么"；
4. 返回结构化 JSON，错误统一抛出 BridgeError 由循环层转成可读文本回灌给模型。
"""
from __future__ import annotations

import json
from typing import Any, Callable

from .bridge import UnityBridge

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_scene_tree",
            "description": "读取场景层级树。用于先了解场景里有哪些对象，再决定后续操作。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "根节点路径，留空表示整个场景"},
                    "depth": {"type": "integer", "description": "展开层级，1=只看根节点", "default": 2},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_objects",
            "description": "按名字（不区分大小写、支持部分匹配）查找场景对象，返回路径、位置和组件列表。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name_contains": {"type": "string", "description": "名字片段，例如 SpawnPoint"},
                    "limit": {"type": "integer", "default": 20},
                },
                "required": ["name_contains"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_object",
            "description": "读取单个对象的详细信息（位置、旋转、缩放、组件）。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_position",
            "description": "设置对象的世界坐标。只改位置，不动旋转和缩放。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "x": {"type": "number"},
                    "y": {"type": "number"},
                    "z": {"type": "number"},
                },
                "required": ["path", "x", "y", "z"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_component_property",
            "description": "修改组件上的序列化属性。property 用 Unity 的序列化名（例如 MeshCollider 的凸包是 m_Convex、触发器是 m_IsTrigger、启用状态是 m_Enabled）。注意：float 需要传字符串。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "component": {"type": "string", "description": "组件类型名，如 MeshCollider / Animator"},
                    "property": {"type": "string", "description": "序列化属性名，如 m_Enabled"},
                    "value": {"type": "string", "description": "属性值，统一用字符串传入"},
                },
                "required": ["path", "component", "property", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_compile_errors",
            "description": "检查当前工程是否有编译错误。改完脚本后必须调用它确认没弄坏工程。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "capture_camera",
            "description": "用指定相机渲染一张 PNG 并保存到磁盘，返回文件路径。用于视觉验证。",
            "parameters": {
                "type": "object",
                "properties": {
                    "camera": {"type": "string", "description": "相机对象的层级路径，留空则用 MainCamera"},
                    "width": {"type": "integer", "default": 960},
                    "height": {"type": "integer", "default": 540},
                    "save_path": {"type": "string", "description": "保存路径，留空自动生成到 Temp/agent-capture"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_images",
            "description": "比较两张 PNG 的像素差异，返回差异比例。用于判断两次渲染是否一致。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path_a": {"type": "string"},
                    "path_b": {"type": "string"},
                    "threshold": {"type": "number", "default": 0.02},
                },
                "required": ["path_a", "path_b"],
            },
        },
    },
]


def _set_position(bridge: UnityBridge, path: str, x: float, y: float, z: float) -> dict[str, Any]:
    return bridge.call("object.setTransform", {"path": path, "position": f"{x},{y},{z}"})


def _compare_images(bridge: UnityBridge, path_a: str, path_b: str, threshold: float = 0.02) -> dict[str, Any]:
    return bridge.call("image.diff", {"pathA": path_a, "pathB": path_b, "threshold": threshold})


def _capture_camera(bridge: UnityBridge, camera: str = "", width: int = 960, height: int = 540,
                    save_path: str = "") -> dict[str, Any]:
    return bridge.call("camera.capture", {
        "camera": camera, "width": width, "height": height, "savePath": save_path,
    })


DISPATCH: dict[str, Callable[..., dict[str, Any]]] = {
    "get_scene_tree": lambda b, path="", depth=2: b.call("scene.hierarchy", {"path": path, "depth": depth}),
    "find_objects": lambda b, name_contains, limit=20: b.call("object.find", {"nameContains": name_contains, "limit": limit}),
    "get_object": lambda b, path: b.call("object.info", {"path": path}),
    "set_position": _set_position,
    "set_component_property": lambda b, path, component, property, value: b.call("component.set", {
        "path": path, "type": component, "property": property, "value": value,
    }),
    "get_compile_errors": lambda b: b.call("compile.errors"),
    "capture_camera": _capture_camera,
    "compare_images": _compare_images,
}

TOOL_NAMES = [schema["function"]["name"] for schema in TOOL_SCHEMAS]


def dispatch(bridge: UnityBridge, name: str, args: dict[str, Any]) -> str:
    """执行一次工具调用，返回给模型看的文本结果（永远是字符串，便于回灌）。"""
    if name not in DISPATCH:
        return json.dumps({"error": f"未知工具 {name}，可用工具：{', '.join(TOOL_NAMES)}"}, ensure_ascii=False)

    # 模型可能把数字传成字符串，这里做一次温和的类型归一
    cleaned = dict(args)
    for key in ("depth", "limit", "width", "height"):
        if key in cleaned and isinstance(cleaned[key], str):
            try:
                cleaned[key] = int(cleaned[key])
            except ValueError:
                pass
    if "threshold" in cleaned and isinstance(cleaned["threshold"], str):
        try:
            cleaned["threshold"] = float(cleaned["threshold"])
        except ValueError:
            pass
    for key in ("x", "y", "z"):
        if key in cleaned and isinstance(cleaned[key], str):
            try:
                cleaned[key] = float(cleaned[key])
            except ValueError:
                pass

    try:
        result = DISPATCH[name](bridge, **cleaned)
    except TypeError as exc:
        return json.dumps({"error": f"参数不正确：{exc}"}, ensure_ascii=False)
    except Exception as exc:  # BridgeError 等
        return json.dumps({"error": str(exc)}, ensure_ascii=False)

    return json.dumps(result, ensure_ascii=False)
