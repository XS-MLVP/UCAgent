
# 定制工具

工具让 Agent 能解析文件、统计数据、运行仿真或访问领域服务。继承 `UCTool` 可获得调用计数、超时、进度反馈和 MCP 转换支持；产物的验收规则放在 [Checker](07_checkers.md) 中。

## 一个可运行的工具

将下面的代码保存为可导入的 `my_tools.py`：

```python
"""Example tool that greets a named recipient."""

from pydantic import BaseModel, Field
from ucagent import UCTool


class HelloArgs(BaseModel):
    """Arguments accepted by the Hello tool."""

    who: str = Field(min_length=1, description="Name of the recipient")


class HelloTool(UCTool):
    """Return a greeting for a named recipient."""

    name: str = "Hello"
    description: str = "Return a greeting for the specified recipient."
    args_schema: type[BaseModel] = HelloArgs

    def _run(self, who: str, run_manager=None) -> dict:
        """Build the greeting without external side effects."""
        return {"greeting": f"Hello, {who}!"}
```

工具应有唯一 `name`、明确 `description` 和带字段说明的 `args_schema`。返回字符串或结构化数据均可；Agent 需要继续使用字段时，优先返回字典。不要在构造函数中执行实际任务。

## 注册和调用

在启动 UCAgent 的环境中确保模块可导入，例如使用 `--append-py-path <module-directory>`。然后在项目配置中注册：

```yaml
ex_tools:
  - my_tools.HelloTool
```

临时注册可以使用 `--ex-tools my_tools.HelloTool`。配置和 CLI 传入的外部工具会合并装配；而不同配置文件层之间的 `ex_tools` 列表仍遵循整体替换规则。工具类或工厂需要支持零参调用。

内置短名由 `ucagent.core.tools` 导出（当前通过 `ucagent/core/tools/__init__.py` 的延迟导出映射维护）。项目自定义工具通常写完整模块路径即可；需要运行期上下文、包内资源或独立分发时，再使用[插件](09_plugins.md)。

在 `my_tools` 可导入的环境中运行以下单元测试，验证本地调用和 MCP 转换：

```python
from my_tools import HelloTool
from ucagent import to_mcp_tool

tool = HelloTool()
assert tool.invoke({"who": "UCAgent"}) == {"greeting": "Hello, UCAgent!"}
mcp_tool = to_mcp_tool(tool)
assert mcp_tool.name == "Hello"
```

启动配置了该工具的任务后，可在 Console 或 TUI 中查看和调用它：

```text
tool_list Hello
tool_invoke Hello {"who":"UCAgent"}
```

## 文件路径与权限

文件工具应以任务工作区为根目录，用 `BaseReadWrite` 校验路径和权限：

```python
"""Example workspace-aware text statistics tool."""

from pathlib import Path
from pydantic import BaseModel, Field
from ucagent import BaseReadWrite
from ucagent import UCTool


class TextLengthArgs(BaseModel):
    """Workspace-relative text file to inspect."""

    path: str = Field(description="Workspace-relative UTF-8 text file path")


class TextLength(UCTool, BaseReadWrite):
    """Count characters in a validated workspace file."""

    name: str = "TextLength"
    description: str = "Count characters in a UTF-8 text file inside the workspace."
    args_schema: type[BaseModel] = TextLengthArgs

    def _run(self, path: str, run_manager=None) -> dict:
        """Validate the input file and return its character count."""
        ok, error, real_path = self.check_file(path)
        if not ok:
            return {"error": error, "next_action": "provide an existing workspace-relative file"}
        try:
            text = Path(real_path).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            return {"error": str(exc), "next_action": "provide a readable UTF-8 text file"}
        return {"path": path, "characters": len(text)}
```

`TextLength` 使用前需要工作区上下文。独立测试时，先执行 `tool = TextLength()`，再用已有的工作区路径调用 `tool.init_base_rw(workspace, write_dirs=[], un_write_dirs=[])`。接入工作流时，通过[插件工具工厂](09_plugins.md)取得工作区和读写策略并完成初始化；`ex_tools` 不会自动注入这些值。

`get_real_path` 用于解析工作区相对路径；`check_file` 校验路径并返回 `(ok, error, real_path)`。写入类工具通过 `for_write=True` 应用目录写入策略，允许新建文件时再传 `allow_missing=True`。路径校验本身不会创建文件，工具还需自行处理父目录创建、已有文件及失败回滚。

## 通过 MCP 暴露

`to_mcp_tool` 要求 `args_schema` 是 Pydantic `BaseModel` 的子类，且不支持 LangChain 的注入参数。single 模式的 MCP 服务会暴露工作流中已注册且符合工具筛选配置的外部工具：

- `--mcp-server`：包含文件操作工具组。
- `--mcp-server-no-file-tools`：省略该组。基础 `ReadTextFile`、外部工具和启用的 `RunSkillScript` 仍可能可用。自定义工具和脚本必须自行检查读写范围。
- 默认端点：`http://127.0.0.1:5000/mcp`，可用 `--mcp-server-host`、`--mcp-server-port` 更改。

控制台也可以执行 `start_mcp_server [host] [port]`。只有工作流不要求被省略的工具时，才能使用 `--mcp-server-no-file-tools` 或 `start_mcp_server --no-file-ops [host] [port]`；校验规则见 [MCP 接入](../01_start/03_mcp_mode.md)。

为已注册 `Hello` 的任务启动 MCP 服务后，用随 UCAgent 安装的 MCP SDK 连接：

```python
"""Call the Hello tool on a running UCAgent MCP server."""

import asyncio
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    """Discover tools and invoke Hello within the client session."""
    async with streamable_http_client("http://127.0.0.1:5000/mcp") as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print(await session.list_tools())
            print(await session.call_tool("Hello", {"who": "UCAgent"}))


if __name__ == "__main__":
    asyncio.run(main())
```

## 长任务与排查

通过 MCP 调用且带有 `Context` 时，工具可在 `_run` 中调用 `self.put_alive_data(message)` 上报进度；构造时设置 `sync_block_log_to_client=True` 还可向客户端推送日志。本地直接调用和 LangChain 调用不一定具备该上下文，重要结果仍应通过返回值或产物文件交付。

`common.agent.call_time_out` 控制默认的单次调用超时预算。MCP 超时会发出取消信号，但无法强制打断同步执行的 `_run`。耗时循环应定期检查 `self.is_force_exit()`，并为子进程和网络请求单独设置超时及清理逻辑。

工具未出现时，先检查模块导入、零参构造、`ex_tools`、忽略列表和 `args_schema`；调用失败时，再检查输入路径、权限、依赖和超时。测试应覆盖成功、缺文件、非法路径和错误输入，且验证本地调用与 MCP 转换。

完整工作流中的工具实现见 [Mini 示例](08_mini_example.md)；独立扩展的上下文和交付方式见[插件开发与发布](09_plugins.md)。
