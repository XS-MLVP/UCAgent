
# FAQ

## 模型和配置

### 如何切换模型？

先看启动命令中的 `--backend`。切换方式取决于谁在连接模型：

- **OpenCode（快速开始）**：在 OpenCode 中用 `/models` 选择模型并确认能收到回复。要为下一次启动明确指定模型，在启动终端按[命令行后端设置](../01_start/03_mcp_mode.md#32-使用命令行后端)传入完整的模型 ID。
- **LangChain 直连**：按[模型 API 配置](01_direct.md#1-配置模型)设置 `OPENAI_MODEL`、`OPENAI_API_BASE` 和 `OPENAI_API_KEY`，或用 `--config <path>` 指定项目配置。
- **手动连接的 MCP 客户端**：在启动该客户端的环境里选模型。

### `--no-embed-tools` 应该怎么用？

普通文件操作不需要嵌入模型。single 模式默认关闭嵌入和检索工具，单写 `--no-embed-tools` 或传 `true` 也会关闭它们。需要语义检索时，先[配置嵌入模型](01_direct.md#1-配置模型)，再在启动命令后追加 `--no-embed-tools false`。

## 运行和恢复

### 如何同时运行多个独立项目？

给每个项目指定独立的[工作区](15_workspaces.md)。例如，第一个 Global 已使用 `./workspace` 时，在另一个终端执行 `ucagent global workspace_B --backend opencode --tui`。两个项目可以分别暂停和恢复。其他方式见[多实例并发执行](../04_case/01_multirun.md)。

### 为什么启动提示 active controller 或工作区身份冲突？

同一管理根下可以有一个 Global 和多个并行任务。一个任务目录只允许一个执行进程。任务运行中可直接连接，续跑前先停止原执行，并保持原模式和 DUT。请保留锁文件和身份文件。

### UCAgent 中途退出，如何恢复？

先确认是界面关闭还是任务进程已退出。仍在运行的任务可从原入口查看，避免重复启动。

- **Global**：从原管理根重新启动 Global，输入 `/agents` 核对任务编号和进程状态。Single 或进程存活的 Super 用 `/continue task-1`，已退出的 Super 用 `/resume task-1`。重跑已完成的 Super 时还要[指定起始阶段](00_lifecycle.md#super-resume)。若任务在等人工审核或追加额度，先[处理暂停原因](11_multi_agent.md#分类处理暂停与恢复)。
- **single**：确认旧进程和外部客户端已停止，沿用原工作区、目标名、工作流、配置、`--backend` 和 `--output`。如果想先检查进度再续跑，请使用 `--tui` 或 `--human` 并去掉 `--loop`；进入后输入 `task_status` 核对恢复的阶段，再输入 `loop` 或让外部客户端继续。详见[恢复原则](02_assit.md#8-恢复原则)。

### 长时间运行的任务，关闭界面后还会继续吗？

关闭 [Web Master](07_web_master.md) 标签页、离开任务 TUI 或在 Global 首页输入 `/quit`，都不会停止已提交的任务。用 `ucagent attach <任务目录>` 重新接入。需要结束执行时，在 Tasks 里选择对应任务并点击 **Stop**。Global 的退出与接入方式见[从另一终端查看](13_global_agent.md#从另一终端查看)。

### Check 失败怎么办？

在 Global 中打开对应任务，查看失败阶段和诊断，按[多 Agent 恢复流程](11_multi_agent.md#分类处理暂停与恢复)处理。以下命令用于 **single 控制台**。

先查看 `failure_summary` 中的 `error_code`、`next_action` 和文件位置。没有结构化摘要时直接读原始检查结果。需要完整结果时重新检查：

```text
tool_invoke Check {"stage_args":{"full_output":true}}
```

若返回 `busy`，先等待当前操作结束；需要取消时用 `Ctrl+C` 或 [HTTP 操作接口](10_runtime_control.md#4-http-查询和控制)。修复后重新运行受影响的步骤，执行 `Check`，记录阶段日志，再调用 `Complete`。需要人工审核时见[人工介入与阶段审核](02_assit.md)。

### 为什么启动时找不到 `config.yaml`？

pip 安装包不一定附带项目 `config.yaml`。未传 `--config` 时，UCAgent 会在启动目录及默认搜索路径中查找 `config.yaml`，找不到时会自动回退到其他配置层；只有显式指定的文件不存在时才会报错。你可以通过以下方式提供配置：

- 创建 `<workspace>/config.yaml`，并显式传 `--config <workspace>/config.yaml`；
- 使用源码仓库中的配置和 Makefile；
- 把自动加载的工作区设置写入 `<workspace>/.ucagent/setting.yaml`。

### `--no-write` 为什么不生效？

UCAgent 相对启动目录解析 `--no-write`，目标必须位于工作区内。普通文件或目录必须已存在；若要保护命中模式的将来路径，请给 glob 加引号，让 UCAgent 处理。启动时，该选项既限制工具写入，也对匹配的现有文件应用文件系统只读保护；实例正常关闭时恢复原权限。

## 工具和术语

### 如何选择文本文件工具？

当前文本文件工具使用：

- `EditTextFile`：创建、覆盖或追加完整文本文件；
- `ReplaceStringInFile`：替换已有文件中唯一的一段文本；
- `DeleteTextLines`：一次删除多个完整行块。

先用 `ReadTextFile` 获取当前内容；需要并发保护时同时传 `include_sha256=true`，再把返回的哈希作为编辑工具的 `expected_sha256`。

### ToffeeUT 报告里的 CK、TC 和 Bug 有什么区别？

CK 是要检查的行为，TC 是用来检查它的测试用例。用例失败时，要先排除测试环境或判据错误，再对照需求和本轮证据判断是否存在设计缺陷。详见[核对 ToffeeUT 结果与交付](../01_start/06_summary.md)。

### MCP 连接失败怎么排查？

如果还没有发起模型调用或任务已经停止，请先按[运行排障](14_troubleshooting.md)排查配置预检、后端执行与业务验收问题，避免直接归因为网络中断。

手动连接客户端时，检查以下设置。

1. 用 `mcp_server_status` 确认服务就绪。需要文件工具的工作流（例如 `toffee-ut:ut`）使用 `--mcp-server`；配置要求见 [MCP 接入](../01_start/03_mcp_mode.md)。
2. 客户端连接 `http://<host>:<port>/mcp`，其中端口取服务实际监听值。使用 `--mcp-server-port -1` 或默认端口被占用时，实际端口可能与启动示例不同。
3. 远程连接时确认监听地址（`--mcp-server-host`）、防火墙和访问权限。

内置命令行后端自动使用私有 MCP 端点。若端点或客户端配置校验失败，查看该会话的后端错误。

### 如何自定义阶段或工具？

修改阶段见[工作流配置](../03_develop/03_workflow.md)；新增工具见[定制工具](../03_develop/05_customize.md)，可用能力见[工具列表](../03_develop/06_tool_list.md)。独立分发扩展时，按[应用与插件开发](../03_develop/09_plugins.md)组织。
