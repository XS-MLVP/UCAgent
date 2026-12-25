
# Custom Tools

Tools let an Agent parse files, compute statistics, run simulations, or call domain services. Extend `UCTool` for call counting, timeouts, progress updates, and MCP conversion. Put artifact validation rules in [Checkers](07_checkers.md).

## A Runnable Tool

Save the following code as an importable `my_tools.py`:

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

Give each tool a unique `name`, a clear `description`, and an `args_schema` that describes each field. Return a dictionary if the Agent needs to reuse individual fields. Keep task execution out of the constructor.

## Registration and Invocation

Ensure the module is importable in the UCAgent startup environment, for example by using `--append-py-path <module-directory>`. Then register it in the project configuration:

```yaml
ex_tools:
  - my_tools.HelloTool
```

To register a tool for one launch, pass `--ex-tools my_tools.HelloTool`. Tools from the CLI are added to the ones in the resolved configuration; between configuration files, a later `ex_tools` list replaces the entire earlier list. Tool classes and factories must be callable without arguments.

`ucagent.core.tools` exports the short names of built-in tools through the lazy mapping in `ucagent/core/tools/__init__.py`. Use full import paths for project tools. Use [plugins](09_plugins.md) when a tool needs runtime context, package resources, or independent distribution.

Run this unit test where `my_tools` is importable to verify local calls and MCP conversion:

```python
from my_tools import HelloTool
from ucagent import to_mcp_tool

tool = HelloTool()
assert tool.invoke({"who": "UCAgent"}) == {"greeting": "Hello, UCAgent!"}
mcp_tool = to_mcp_tool(tool)
assert mcp_tool.name == "Hello"
```

After starting a task with the tool registered, inspect and call it in the Console or TUI:

```text
tool_list Hello
tool_invoke Hello {"who":"UCAgent"}
```

## File Paths and Permissions

Use the task workspace as the root for file tools and validate paths and permissions with `BaseReadWrite`:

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

`TextLength` needs workspace context before use. To test it on its own, create `tool = TextLength()` and call `tool.init_base_rw(workspace, write_dirs=[], un_write_dirs=[])` with an existing workspace path. To integrate it with a workflow, initialize it in a [plugin tool factory](09_plugins.md) using the provided workspace and read/write policy. `ex_tools` does not inject those values.

`get_real_path` resolves workspace-relative paths. `check_file` validates a path and returns `(ok, error, real_path)`. Write tools pass `for_write=True` to enforce the write policy, and pass `allow_missing=True` if they support creating files. Path validation does not create files; the tool must handle parent directories, existing files, and rollback on failure.

## Exposure via MCP

`to_mcp_tool` requires `args_schema` to be a subclass of Pydantic `BaseModel` and does not support LangChain-injected arguments. In single mode, MCP exposes registered external tools that pass the workflow's tool filters:

- `--mcp-server`: Includes the file operations tool group.
- `--mcp-server-no-file-tools`: Omits this group. The basic `ReadTextFile`, external tools and an enabled `RunSkillScript` may still be available. Custom tools and scripts must enforce their own read and write boundaries.
- The default endpoint is `http://127.0.0.1:5000/mcp`. Use `--mcp-server-host` or `--mcp-server-port` to change it.

The console can also execute `start_mcp_server [host] [port]`. Use `--mcp-server-no-file-tools` or `start_mcp_server --no-file-ops [host] [port]` only when the workflow does not require the omitted tools; see [MCP Integration](../01_start/03_mcp_mode.md) for validation rules.

Start MCP for a task with `Hello` registered, then connect with the MCP SDK installed with UCAgent:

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

## Long Tasks and Debugging

On an MCP call with a `Context`, report progress from `_run` via `self.put_alive_data(message)`, and pass `sync_block_log_to_client=True` at construction to forward logs to the client. Direct local and LangChain calls may not have this context, so always deliver important results in the return value or an artifact.

`common.agent.call_time_out` sets the default call budget. An MCP timeout requests cancellation but cannot forcibly interrupt synchronous `_run` code. Check `self.is_force_exit()` periodically in long loops and configure explicit timeouts and cleanup for subprocesses and network requests.

If a tool is missing, check its import path, zero-argument construction, `ex_tools`, tool filters, and `args_schema`. If a call fails, check paths, permissions, dependencies, and timeouts. Test a successful call, missing files, paths outside the workspace, and invalid inputs. Verify local calls and MCP conversion.

For tool implementations in a complete workflow, see [Mini Example](08_mini_example.md); context and delivery methods for independent extensions are covered in [Plugin Development and Release](09_plugins.md).
