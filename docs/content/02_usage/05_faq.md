
# FAQ

## 模型和配置

### 如何切换模型？

使用 LangChain 的 OpenAI 或兼容接口时，可用环境变量临时切换：

```bash
export OPENAI_MODEL="<model_name>"
export OPENAI_API_KEY="<api_key>"
export OPENAI_API_BASE="https://<provider>/v1"
```

也可以修改项目 `config.yaml` 中的 `common.agent.openai.model_name` 等字段，或用 `--config <path>` 指定另一份配置。配置优先级见[工作流配置](../03_develop/03_workflow.md#3-配置加载和模板变量)；模型环境变量见[参数说明](./03_option.md)。手动启动的外部 MCP 客户端在客户端配置模型。

### `--no-embed-tools` 应该怎么用？

single 模式在内置配置下禁用嵌入/检索工具。裸写 `--no-embed-tools` 或传 `true` 都会禁用；配置好嵌入模型后，可显式开启：

```bash
--no-embed-tools false
```

嵌入工具不是普通文件工具或测试工具的前置条件。

## 运行和恢复

### 如何同时运行多个独立项目？

更换 workspace，例如 `make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B`。省略时默认为 `./workspace`；multi 在对话中指定已有源码即可，无需手动复制。只改 `multi.global.policy.root` 不会创建独立项目。Web **Projects** 同样支持 single 和 multi；single 不会多包一层 `task-*`。完整说明见[项目工作区](15_workspaces.md)。

### 为什么启动提示 active controller 或项目身份冲突？

同一项目不能同时运行两个 single/Global 控制进程。先停止原 CLI/Web 执行后续跑，或换新 workspace。重新打开时保持原模式和 single DUT；不要删除锁文件或修改项目身份文件来绕过错误。

### UCAgent 中途退出，如何恢复？

确认旧的 UCAgent 和外部 Code Agent 已退出后，用相同工作区、DUT、工作流和配置重启。若用过 `--output`，请传入原值。输入 `task_status` 确认恢复到的阶段，再输入 `loop` 或让外部 Agent 继续。详见[恢复原则](02_assit.md#8-恢复原则)。

### 如何运行长时间验证？

使用已经配置好的命令行后端，按[Global Agent](13_global_agent.md)启动、记录日志并继续任务；需要远程管理时使用 [Web Master](07_web_master.md)。关闭浏览器页面不会停止托管任务，但退出 Global 的 `/quit` 会回收子进程。接入自有客户端时，可参考[自定义 CLI 后端示例](https://github.com/XS-MLVP/UCAgent/blob/main/examples/CustomBackend/README.md)，确认其会话续接与 MCP 配置。

### Check 失败怎么办？

先查看 `failure_summary` 中 Checker 提供的 `error_code`、`next_action` 和工件位置等信息。没有结构化摘要时直接读原始 Checker 结果。如需完整结果，可重新检查：

```text
tool_invoke Check {"stage_args":{"full_output":true}}
```

若当前操作仍在运行并返回 `busy`，先用 `Ctrl+C` 或 [HTTP 操作接口](10_runtime_control.md#4-http-查询和控制)取消对应操作并等待结束。修复后逐条执行测试、`Check`、记录阶段日志和 `Complete`，需要人工审核时按[人机协同验证](02_assit.md)处理。

### 为什么启动时找不到 `config.yaml`？

pip 安装不一定附带项目 `config.yaml`。未传 `--config` 时，UCAgent 会在启动目录及默认搜索路径查找 `config.yaml`；找不到时，继续使用其他配置层。显式指定的文件找不到时会报错。可以：

- 创建 `<workspace>/config.yaml`，并显式传 `--config <workspace>/config.yaml`；也可把项目设置写入 `<workspace>/.ucagent/setting.yaml`；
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

### 如何区分 CK、TC 和 Bug？

CK 表示功能检测点，TC 表示测试用例。在 `toffee-ut:ut` 中，检测点见设计规格的 `checkpoints`。按工作区 `guide_doc/ut_results.md` 为每个失败节点保留精确 pytest node ID、同轮运行和 CASE 证据。设施失败归为验证问题并修复复验；认定 DUT 缺陷需要独立已确认的要求及同轮波形证据。

### MCP 连接失败怎么排查？

若尚未调用模型或任务已经停止，先按[运行排障](14_troubleshooting.md)区分配置预检、后端执行和业务验收失败，不要直接归因为网络中断。

手动连接客户端时，检查以下设置。

1. 用 `mcp_server_status` 确认服务就绪。需要文件工具的工作流（例如 `toffee-ut:ut`）使用 `--mcp-server`；配置要求见 [MCP 接入](../01_start/03_mcp_mode.md)。
2. 客户端连接 `http://<host>:<port>/mcp`，其中端口取服务实际监听值。使用 `--mcp-server-port -1` 或默认端口被占用时，实际端口可能与启动示例不同。
3. 远程连接时确认监听地址（`--mcp-server-host`）、防火墙和访问权限。

内置命令行后端自动使用私有 MCP 端点。若端点或客户端配置校验失败，查看该会话的后端错误。

### 如何自定义阶段或工具？

修改阶段见[工作流配置](../03_develop/03_workflow.md)；新增工具见[定制工具](../03_develop/05_customize.md)，可用能力见[工具列表](../03_develop/06_tool_list.md)。独立分发扩展时，按[应用与插件开发](../03_develop/09_plugins.md)组织。
