
## 自定义 Checker 示例

UCAgent 内置了常用的 Checker，但在真实项目中往往需要额外的业务规则。本示例演示如何编写自定义 Python Checker、将其注入到 UCAgent，并通过 MCP 流程完成验证。

示例目录结构：

- [`my_checker.py`](my_checker.py)：示例 Checker 实现，定义了 `MyChecker` 类。
- [`joke.yaml`](joke.yaml)：任务配置，用 `my_checker.MyChecker` 注册 Checker。
- [`Makefile`](Makefile)：启动示例的入口。
- `joke.md`：运行时在编号任务根目录编写的待检查文本。

`--append-py-path`将指定目录或 Python 文件所在的目录加入模块搜索路径，使任务配置能导入自定义实现。在本目录运行 `ucagent config test joke.yaml --append-py-path .` 可先演练检查器。临时任务没有 `joke.md`，预期输出 `JOKE_UNREADABLE` 并退出 1。


### Checker 要求

- 从 `ucagent` 导入并继承 `Checker`。自定义 `__init__` 必须调用 `super().__init__()`，再保存 YAML 传入的参数。
- 实现 `do_check(self, is_complete=False, **kwargs)` 并用 docstring 说明检测目标。返回 `(通过与否, 结果)`；第一项是 `bool`，第二项可用字符串、字典或列表描述结果。


[`MyChecker.do_check`](my_checker.py) 每次重读 `joke.md`，检查是否包含 `Jimmy`（不区分大小写）以及去掉首尾空白后是否为 100–200 个字符。修复指引放在 `error_code`、`error`、`artifact` 和 `next_action` 中，便于从 `failure_summary` 定位问题。

### 使用步骤

1. 安装 UCAgent 后，在 `examples/CustomChecker/` 用新工作区启动 TUI 和 MCP 服务：

    ```bash
    workspace=$(mktemp -d)
    ucagent run . --root "$workspace" --dut fish --config ./joke.yaml --append-py-path "$PWD" \
      --no-loop --override runtime_options.agent_model_enabled=False --embed-tools off --ui tui --mcp full --mcp-port -1
    ```

2. 在控制台执行 `tool_invoke Check`，应看到 `JOKE_UNREADABLE`。用 `mcp_server_status` 查询地址，等 `state` 为 `ready` 后，把 `endpoint.url` 加 `/mcp` 交给[外部客户端](../../docs/content/01_start/03_mcp_mode.md)。
3. 让客户端按 `CurrentTips` 的要求用 `EditTextFile` 创建编号任务根目录下的 `joke.md`。再次调用 `Check`：缺少 Jimmy 时返回 `JOKE_CHARACTER_MISSING`，长度不符时返回 `JOKE_LENGTH`。修正后用 `SetCurrentStageJournal` 记录工作，再调用 `Complete`。

`make mcp_joke` 以 `output/` 为管理根，加载 `joke.yaml`。每次启动都会创建新任务，原文件和状态保留在原任务目录。要继续已停止的任务，在本目录执行以下命令，将路径换成启动时显示的实际目录。

```bash
ucagent resume --path 'output/task-1@fish@ucagent@yaml' --append-py-path "$PWD" \
  --no-loop --override runtime_options.agent_model_enabled=False --embed-tools off --ui tui --mcp full --mcp-port -1
```

`make clean` 会删除整个 `output/`，请先停止实例并备份需要保留的结果。
