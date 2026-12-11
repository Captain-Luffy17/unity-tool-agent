# unity-tool-agent

**把 Unity 编辑器变成 LLM 可以调用的工具集** —— 让模型真的能"动手"改场景，而不是只会说"我已经改好了"。

[![tests](https://github.com/Captain-Luffy17/unity-tool-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/Captain-Luffy17/unity-tool-agent/actions/workflows/tests.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![mcp](https://img.shields.io/badge/MCP-2.x-6E4AFF)
![unity](https://img.shields.io/badge/Unity-2022.3%20LTS-black?logo=unity)

- **MCP 服务器**：同一批工具可被 Claude Desktop / Cursor / VS Code 直接调用
- **Agent 循环**：OpenAI 兼容 function calling，支持并行工具调用、错误回灌、步数预算
- **离线可评测**：9 个任务，跑完**回查 Unity 里的真实状态**判定成败，输出成功率 / 工具准确率 / 平均步数

![demo](docs/demo.png)

> 左边是原始场景；右边是 agent 通过 `find_objects` + 3 次 `set_position` 把三个箱子抬高 3 米（注意影子与地面的间隙）。
> 这张图由 `scripts/make_demo.py` 自动生成：先截图 → 跑真实任务 → 再截图 → 拼图 → **把场景恢复原状**。

## 它解决什么问题

LLM 只能输出文本。你说"把箱子抬高"，它只会回一句"好的，已抬高"——
**场景里什么都没发生，而且它无法验证自己成功没有。**

这个项目在模型和 Unity 之间加了一层：

```mermaid
flowchart LR
    U(["用户指令<br/>『把箱子抬高 3 米』"]) --> L["LLM<br/>(任意 OpenAI 兼容模型)"]

    L -- "tool_call: find_objects" --> A["agent loop<br/>unity_agent/agent.py"]
    A -- "POST /command" --> B["UnityToolBridge<br/>(C# · 127.0.0.1:7877)"]
    B -- "主线程队列" --> R["ToolCommandRouter<br/>场景 / 变换 / 组件 / 截图"]
    R --> S[("Unity 场景")]
    B -- "ok / data / error" --> A
    A -- "tool result" --> L
    L -- "最终回答（基于真实返回值）" --> U

    M["MCP 客户端<br/>Claude / Cursor / VS Code"] -. "同一批工具<br/>MCP 协议" .-> B
```

模型每一步都必须"先调工具、再根据返回值说话"，所以：
**它必须真的去看、真的去改、真的去查编译结果**，不能凭空编造。

### 哪一层是 MCP

| 模块 | 是否属于 MCP | 说明 |
| --- | --- | --- |
| `unity/Assets/Editor/*.cs` | ❌ | Unity 侧的"手"，直接执行场景操作 |
| `unity_agent/agent.py` | ❌ | 用 function calling 直接驱动工具，不依赖 MCP |
| `unity_agent/mcp_server.py` | ✅ **是 MCP 服务器** | 把同一批工具按 MCP 协议暴露，任何 MCP 客户端都能连 |
| `evals/` | ❌ | 评测这套工具与 agent 好不好用 |

也就是说：**MCP 是"接口标准"，不是"能力本身"**。项目里 MCP 那层只有约 100 行，
真正的工作量在桥接（主线程安全 / 看门狗）与评测（回查世界状态）。

## 一次真实执行（评测任务 `raise-pallette`）

```
用户: 把名为 Pallette 的物体抬到 y = 3，其他坐标保持不变。

[1] set_position({"path": "Pallette", "x": -4.37, "y": 3, "z": 9.26}) -> ok
    {"path":"Pallette","position":"-4.37,3,9.26","before":"-4.37,1.172,9.26"}

回答：已把 Pallette 抬到 y=3，水平位置保持不变。
```

注意工具返回值里的 `before` —— 这是路由层主动返回的，让模型能确认"改前是什么"，也让人能审计。

## 结构

```
unity-tool-agent/
├── unity/Assets/Editor/        # C# 侧，直接拖进任意 Unity 项目的 Assets 下即可
│   ├── UnityToolBridge.cs      # 回环 TCP + 最小 HTTP/1.1，命令回主线程执行
│   └── ToolCommandRouter.cs    # 9 个 op 的实现（手写 JSON，零第三方依赖）
├── unity_agent/                # Python 侧
│   ├── bridge.py               # 桥接客户端
│   ├── tools.py                # 8 个语义化工具（OpenAI function 格式）
│   ├── llm.py                  # OpenAI 兼容客户端 + 离线脚本化客户端
│   ├── agent.py                # tool-calling 循环
│   ├── mcp_server.py           # MCP stdio 服务器
│   └── cli.py                  # 命令行入口
├── evals/                      # 评测集与执行器
├── scripts/
│   └── make_demo.py            # 自动生成 docs/demo.png（截图 → 跑任务 → 再截图 → 拼图 → 还原）
├── tests/                      # 离线测试（含真实 MCP 协议握手）
└── .github/workflows/tests.yml # CI：Linux/Windows × py3.10/3.12
```

## 快速开始

### 1. 装 C# 侧

把 `unity/Assets/Editor/` 整个复制到你 Unity 项目的 `Assets/Editor/` 下。
打开 Unity 后桥接会自动启动（域重载后有看门狗重试），日志在 `Temp/agent-bridge/bridge.log`。
菜单 `Tools > Agent Bridge > Restart` 可手动重启，端口默认 `7877`，可用环境变量 `UNITY_TOOL_BRIDGE_PORT` 覆盖。

> 桥接只监听 `127.0.0.1`，不对外网暴露。

验证：

```bash
curl -s -X POST http://127.0.0.1:7877/command -d '{"op":"ping","args":"{}"}'
# {"ok":true,"id":null,"data":{"pong":true,"protocol":"1.0","unity":"2022.3.62f2c1",...}}
```

### 2. 装 Python 侧

```bash
pip install -r requirements.txt      # 或 pip install -e .
python -m unity_agent.cli --list-tools
python -m unity_agent.cli --dry-run   # 检查桥接与 API Key
```

### 3. 跑一句话任务

```bash
export AI_API_KEY=sk-xxx                       # PowerShell: $env:AI_API_KEY="sk-xxx"
export AI_BASE_URL=https://api.deepseek.com/v1
export AI_MODEL=deepseek-chat

python -m unity_agent.cli "场景里一共有多少个 SpawnPoint？把名字列出来。"
```

### 4. 跑评测

```bash
python evals/run_evals.py                      # 脚本化 LLM，离线验证管线
python evals/run_evals.py --provider openai    # 接真实模型
python evals/run_evals.py --json-out out.json  # 导出详细轨迹
```

> `evals/tasks.json` 里的对象名（Pallette / Hesco / Lobby/Camera）来自我自己的 FPS 项目场景。
> 换成你自己的场景时，改这里即可；任务格式是通用的。

### 5. 接 MCP 客户端

```bash
python -m unity_agent.mcp_server
```

在 MCP 客户端配置里以 stdio 方式指向该命令即可，例如 VS Code / Claude Desktop：

```json
{
  "mcpServers": {
    "unity-tool-agent": {
      "command": "python",
      "args": ["-m", "unity_agent.mcp_server"],
      "cwd": "D:/path/to/unity-tool-agent"
    }
  }
}
```

### 6. 重新生成演示图

```bash
python scripts/make_demo.py     # 需要 Unity 桥接在线 + Pillow
```

## 工具清单

| 工具 | 底层 op | 说明 |
| --- | --- | --- |
| `get_scene_tree` | `scene.hierarchy` | 读场景层级（可指定根节点与深度） |
| `find_objects` | `object.find` | 按名字片段查找对象 |
| `get_object` | `object.info` | 读位置 / 旋转 / 缩放 / 组件 |
| `set_position` | `object.setTransform` | 设置世界坐标（带 Undo） |
| `set_component_property` | `component.set` | 改序列化属性（`m_Enabled`、`m_Convex` …） |
| `get_compile_errors` | `compile.errors` | 读编辑器日志里的编译错误 |
| `capture_camera` | `camera.capture` | 相机渲染 PNG 落盘 |
| `compare_images` | `image.diff` | 两图逐像素比较，返回差异比例 |

设计上有意把**底层命令**（`scene.hierarchy`）和**给模型的工具**（`find_objects`）分成两层：
工具名字要贴着"模型要做出的决定"，而不是"API 怎么调用"。
工具描述写的是"什么时候该用"，不是"它做什么"——这直接决定了工具选择准确率。

## 评测口径

评测不看模型的话说得漂不漂亮，而是**回 Unity 里查世界状态**：

| 任务 | 判定方式 |
| --- | --- |
| `raise-pallette` | `object.info` 的 `position` 必须等于 `-4.37,3,9.26`（容差 0.05） |
| `disable-animator` | `component.get` 的 `m_Enabled` 必须为 `false` |
| `move-two-boxes` | 两个对象坐标都要对，且工具调用次数 ≥ 2 |
| `error-recovery` | 必须至少有 1 次失败调用，且回答里明确说"找不到" |
| `restore-scene` | 三个对象全部复位，且必须先 `find_objects` 再逐个改 |

当前结果（脚本化 LLM，验证管线本身）：

```
success=9/9 (100%)  tool_accuracy=9/9  avg_steps=1.7
```

## 离线测试

```bash
python tests/test_smoke.py          # 工具层兜底 + agent 循环 + function calling 请求构造
python tests/test_mcp_protocol.py   # 用官方 mcp 客户端做真实 stdio 握手、tools/list、tools/call
```

两条都不联网、不需要 API Key；`test_mcp_protocol.py` 在检测不到 Unity 时会跳过需要场景的用例，
因此可以直接在 CI 里跑（见 `.github/workflows/tests.yml`，覆盖 Linux/Windows × Python 3.10/3.12）。

`test_mcp_protocol.py` 的意义在于：它用**官方 MCP 客户端**连接本仓库的服务器，
验证的是协议层（initialize / tools/list / JSON Schema / tools/call），而不是"我自己觉得它像 MCP"。

## 设计取舍

- **为什么自己写桥接**：现成插件版本不可控、工具粒度不可调；而自定义桥接只有 300 行 C#，且能保证"命令必在主线程执行"这一条硬约束。
- **为什么 JSON 手写**：Unity 项目里加第三方序列化库会污染工程依赖；这里的输出结构简单，手写更可控。
- **为什么保留脚本化 LLM**：让"agent 循环 + 工具路由"可以被离线单测，不受模型随机性与网络影响。

## 已知限制

- 只支持单场景、单步操作，没有事务回滚；批量修改中途失败会留下部分变更。
- 工具参数是扁平结构，复杂引用（Prefab / ScriptableObject）暂不支持。
- `capture_camera` 依赖场景里有 Camera，且编辑模式渲染不执行运行时逻辑。
- 评测集只有 9 条，且缺少"需要多步规划"的任务（例如"按 y 从低到高依次抬高 0.5"）。

## 环境

- Unity 2022.3 LTS（C# 侧只用到 `UnityEditor` / `UnityEngine` 公共 API，理论上 2021+ 均可）
- Python 3.10+，`mcp>=2.0`、`httpx>=0.27`
