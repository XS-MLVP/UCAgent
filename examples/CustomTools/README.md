
### 添加自定义工具

自定义工具允许你在 UCAgent 的流程中插入特定业务逻辑。下面的步骤概括了从编写到验证的完整流程，确保工具可被代理自动发现并调用。

#### 开发要求

创建工具类时需要：
- 从 `ucagent` 导入并继承 `UCTool`，设置唯一的 `name` 和明确的 `description`。
- 实现 `_run` 并返回字符串或结构化数据。MCP 要求 `args_schema` 是 Pydantic `BaseModel` 子类；无参数工具使用 `EmptyArgs`。

#### 示例实现

```python
#coding=utf-8
"""Custom tools for UCAgent."""

from pydantic import BaseModel
from ucagent import EmptyArgs, UCTool


class MyCustomTool(UCTool):
    """A custom tool that performs a specific task."""
    name: str = "MyCustomTool"
    description: str = "This tool performs a custom operation defined by the user."
    args_schema: type[BaseModel] = EmptyArgs

    def _run(self, run_manager=None) -> str:
        """Return a sample result for a call with no arguments."""
        return "MyCustomTool has been executed successfully."
```

#### 测试与验证

在本目录用新工作区加载 [`my_tools.py`](my_tools.py)。仓库文件可直接用于本地和 MCP 调用；无参数工具通过 `EmptyArgs` 声明 schema。`tools.yaml` 用 `applications: []` 选择框架模式，并定义 `exercise_tool` 阶段。以下命令以本目录为输入，无需模型连接：

```bash
workspace=$(mktemp -d)
ucagent run . --root "$workspace" --dut demo --config tools.yaml --no-loop --override runtime_options.agent_model_enabled=False --ui tui \
  --append-py-path "$PWD" --ex-tools my_tools.MyCustomTool
```

`--append-py-path` 加入 Python 模块搜索目录，`--ex-tools` 按模块路径和类名加载工具。

在 TUI 控制台执行 `tool_list MyCustomTool` 确认工具已注册，再执行 `tool_invoke MyCustomTool`，应返回 `MyCustomTool has been executed successfully.`。通过 MCP 调用时，启动命令另加 `--mcp restricted --mcp-port -1`。在控制台输入 `mcp_server_status`，等 `state` 为 `ready` 后，将 `endpoint.url` 加上 `/mcp` 作为客户端地址。

`make mcp_tool` 以 `output/` 为管理根，通过 `--config ./tools.yaml` 加载任务并注册自定义工具。每次启动都会新建任务。要继续已停止的任务，使用原任务目录和工具参数。以下示例使用 Make 的默认 DUT 名 `fish`，请换成实际任务路径。

```bash
ucagent resume --path 'output/task-1@fish@ucagent@yaml' --ui tui --no-loop \
  --override runtime_options.agent_model_enabled=False --mcp restricted --mcp-port -1 \
  --append-py-path "$PWD" --ex-tools my_tools.MyCustomTool
```

`make clean` 会删除整个 `output/`，请先停止实例并备份需要保留的结果。带参数的工具示例见[定制工具指南](../../docs/content/03_develop/05_customize.md)。
