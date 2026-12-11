# -*- coding: utf-8 -*-
"""MCP 服务器：把同一批工具以 MCP 协议暴露给任意 MCP 客户端（Claude Desktop / Cursor / VS Code）。

运行：
    python -m unity_agent.mcp_server

然后在 MCP 客户端配置里指向该命令（stdio）。
"""
from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from mcp.server.mcpserver import MCPServer

from .bridge import UnityBridge

# 避免 httpx 把每条请求打到 stderr，污染 stdio 与日志
logging.getLogger("httpx").setLevel(logging.WARNING)

server = MCPServer(
    "unity-agent",
    instructions=(
        "通过本地桥接操作 Unity 编辑器。先观察场景再修改；修改后可用 get_compile_errors 与 capture_camera 验证。"
    ),
)

_bridge = UnityBridge()


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


@server.tool(description="检查 Unity 桥接是否在线，返回 Unity 版本与当前场景")
def unity_ping() -> str:
    return _json(_bridge.ping())


@server.tool(description="读取场景层级树；path 留空表示整个场景，depth 控制展开层数")
def get_scene_tree(path: str = "", depth: int = 2) -> str:
    return _json(_bridge.call("scene.hierarchy", {"path": path, "depth": depth}))


@server.tool(description="按名字片段查找场景对象，返回路径、位置与组件")
def find_objects(name_contains: str, limit: int = 20) -> str:
    return _json(_bridge.call("object.find", {"nameContains": name_contains, "limit": limit}))


@server.tool(description="读取单个对象的详细信息")
def get_object(path: str) -> str:
    return _json(_bridge.call("object.info", {"path": path}))


@server.tool(description="设置对象的世界坐标")
def set_position(path: str, x: float, y: float, z: float) -> str:
    return _json(_bridge.call("object.setTransform", {"path": path, "position": f"{x},{y},{z}"}))


@server.tool(description="修改组件上的序列化属性，value 统一用字符串传入")
def set_component_property(path: str, component: str, property: str, value: str) -> str:
    return _json(_bridge.call("component.set", {
        "path": path, "type": component, "property": property, "value": value,
    }))


@server.tool(description="检查当前工程是否有编译错误")
def get_compile_errors() -> str:
    return _json(_bridge.call("compile.errors"))


@server.tool(description="用指定相机渲染 PNG 并保存，返回文件路径")
def capture_camera(camera: str = "", width: int = 960, height: int = 540, save_path: str = "") -> str:
    return _json(_bridge.call("camera.capture", {
        "camera": camera, "width": width, "height": height, "savePath": save_path,
    }))


@server.tool(description="比较两张 PNG 的像素差异，返回差异比例")
def compare_images(path_a: str, path_b: str, threshold: float = 0.02) -> str:
    return _json(_bridge.call("image.diff", {
        "pathA": path_a, "pathB": path_b, "threshold": threshold,
    }))


def main() -> None:
    asyncio.run(server.run_stdio_async())


if __name__ == "__main__":
    main()
