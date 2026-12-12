
# FAQ

## 模型和配置

### 如何切换模型？

可用环境变量临时切换：

```bash
export OPENAI_MODEL="<model_name>"
export OPENAI_API_KEY="<api_key>"
export OPENAI_API_BASE="https://<provider>/v1"
```

也可以在项目 `config.yaml` 中修改 `common.agent.openai.model_name` 等字段，或用 `--config <path>` 指定另一份配置。配置优先级见[工作流配置](../03_develop/03_workflow.md#3-配置加载和模板变量)；模型环境变量见[参数说明](./03_option.md)。

### `--no-embed-tools` 应该怎么用？

当前 CLI 默认已经禁用嵌入/检索工具。裸写 `--no-embed-tools` 或传 `true` 都是禁用；需要开启时使用：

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

先确认旧的 UCAgent 和外部 Code Agent 都已退出，再用相同 workspace、DUT 和配置重新启动。输入 `status` 确认阶段后，再输入 `loop` 或让外部 Agent 继续。除非明确要重新开始，不要删除 `.ucagent/` 或输出产物。

### 如何运行长时间验证？

使用已经配置好的命令行后端，按[Global Agent](13_global_agent.md)启动、记录日志并继续任务；需要远程管理时使用 [Web Master](07_web_master.md)。关闭浏览器页面不会停止托管任务，但退出 Global 的 `/quit` 会回收子进程。接入自有客户端时，可参考[自定义 CLI 后端示例](https://github.com/XS-MLVP/UCAgent/blob/main/examples/CustomBackend/README.md)，确认其会话续接与 MCP 配置。

### Check 失败怎么办？

先读取 Checker 返回的 `artifact`、`location`、`observed`、`expected` 和 `next_action`。必要时使用：

```text
tool_invoke StdCheck {"lines":-1}
tool_invoke KillCheck
```

这些 `tool_invoke` 调用也占用模型操作槽位；若当前操作仍在运行并返回 `busy`，应先通过 `Ctrl+C` 或 [HTTP 接口](10_runtime_control.md)取消对应操作并等待结束。修复后重新运行测试、`Check` 和 `Complete`。测试基础设施失败应先修复到 Pass；可复现且断言正确的 DUT 失败才记录为 Bug。

### 为什么启动时找不到 `config.yaml`？

`config.yaml` 是项目配置文件，不是 pip 安装必然提供的文件。可以：

- 创建 `<workspace>/config.yaml`，并显式传 `--config <workspace>/config.yaml`；也可把项目设置写入 `<workspace>/.ucagent/setting.yaml`；
- 使用源码仓库中的配置和 Makefile；
- 不传 `--config`，使用分层默认配置。

### `--no-write` 为什么不生效？

目标必须位于 workspace 内。普通文件或目录需要已经存在；通配符路径可以匹配尚未创建的目标。该选项限制 UCAgent 工具写入，不会阻止你在外部 shell 中手动修改文件。

## 工具和术语

### 如何选择文本文件工具？

当前文本文件工具使用：

- `EditTextFile`：创建、覆盖或追加完整文本文件；
- `ReplaceStringInFile`：替换已有文件中唯一的一段文本；
- `DeleteTextLines`：一次删除多个完整行块。

先用 `ReadTextFile` 获取当前内容；需要并发保护时同时传 `include_sha256=true`，再把返回的哈希作为编辑工具的 `expected_sha256`。

### 如何区分 CK、TC 和 Bug？

CK 表示功能检测点，TC 表示测试用例。动态 Bug 条目应同时关联准确的 FG/FC/CK 和失败 TC；测试基础设施失败不应记录为 DUT Bug。

### MCP 连接失败怎么排查？

若尚未调用模型或任务已经停止，先按[运行排障](14_troubleshooting.md)区分配置预检、后端执行和业务验收失败，不要直接归因为网络中断。

手动连接客户端时，检查以下设置。

1. MCP 已成功启动；UnitTest 使用 `--mcp-server`，不能使用 `--mcp-server-no-file-tools`。必需工具校验见 [MCP 接入](../01_start/03_mcp_mode.md)；
2. 客户端地址是 `http://<host>:<port>/mcp`；
3. 客户端端口和 `--mcp-server-port` 一致；
4. 远程场景的 `--mcp-server-host`、防火墙和权限允许连接。

内置命令行后端自动使用私有 MCP 端点。若端点或客户端配置校验失败，查看该会话的后端错误。

### 如何自定义阶段或工具？

修改阶段见[工作流配置](../03_develop/03_workflow.md)；新增工具见[定制工具](../03_develop/05_customize.md)，可用能力见[工具列表](../03_develop/06_tool_list.md)。独立分发扩展时，按[应用与插件开发](../03_develop/09_plugins.md)组织。
