
# 通过 LangChain 直连模型

`--backend langchain` 让 UCAgent 直接调用模型服务的 API，并在当前进程中运行工作流工具。你需要模型名称、服务地址和访问凭据。使用 OpenCode 的读者请按[客户端配置](../01_start/00_installation.md#3-配置模型后端)连接模型。

第 1 节适用于使用该后端的工作流。后面用 ToffeeUT 演示如何启动和控制一个任务。

## 1. 配置模型 {#1-配置模型}

推荐使用环境变量：

```bash
export OPENAI_MODEL="<model_name>"
export OPENAI_API_KEY="<api_key>"
export OPENAI_API_BASE="https://<provider>/v1"
```

可选的上下文和输出上限分别使用 `OPENAI_CONTEXT_SIZE`、`OPENAI_OUTPUT_SIZE`，取值应符合所选模型，具体作用见[环境变量说明](03_option.md)。可把上述 `export` 行保存在仅自己可读的 `~/.ucagent_env` 中，在每个启动终端加载：

```bash
source ~/.ucagent_env  # 加载自己保存的模型配置；不会自动创建该文件
```

不要把含真实凭据的文件提交到仓库。

UCAgent 使用 OpenAI 兼容接口。LangChain 后端的 `OPENAI_API_MODE` 默认为 `auto`：首次调用模型前会先探测服务端是否支持 Responses API，只有明确不支持时才回退到 Chat Completions；需要固定协议时，可将其设为 `responses` 或 `chat_completions`。`OPENAI_REASONING_EFFORT` 默认为 `xhigh`，该值会原样传给服务端，请按当前模型支持的选项填写。

需要语义检索或记忆工具时，再配置嵌入模型：

```bash
export EMBED_MODEL="<embedding_model>"
export EMBED_OPENAI_API_KEY="$OPENAI_API_KEY"
export EMBED_OPENAI_API_BASE="$OPENAI_API_BASE"
```

single 模式默认关闭嵌入工具。要启用，在启动命令后追加 `--no-embed-tools false`，或将 `single.launch.no_embed_tools` 设为 `false`。

也可以把同样的键写入项目 `config.yaml`：

```yaml
common:
  agent:
    openai:
      model_name: "<model_name>"
      openai_api_key: "<api_key>"
      openai_api_base: "https://<provider>/v1"
      api_mode: auto
      reasoning_effort: xhigh
    embed:
      model_name: "<embedding_model>"
      openai_api_key: "<api_key>"
      openai_api_base: "https://<provider>/v1"
      dims: 4096
```

配置文件支持 `$(NAME: default)` 形式的环境变量占位。分层加载顺序见[工作流配置](../03_develop/03_workflow.md#3-配置加载和模板变量)；CLI 覆盖方式和其他模型提供商见[参数说明](./03_option.md)。

## 2. 准备工作区

按所选工作流的要求准备[任务工作区](15_workspaces.md)。运行[文档生成示例](../03_develop/08_mini_example.md)时，完成模型配置后可直接回到该示例。以下 ToffeeUT 示例按[单任务指南](../01_start/02_normal_mode.md)准备 RTL、规格和 `workspace/task-1@Adder@toffee-ut@ut/` 工作区。

## 3. 直接使用 CLI

用 LangChain 后端启动已经准备好的工作区：

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --agent-mode single \
  --backend langchain --tui --loop
```

省略 `--loop` 时，打开 TUI 后输入 `loop` 开始。

常用参数：

- `--config <path>`：指定项目配置；不指定时使用分层默认配置。
- `--output <name>`：修改工作区下的输出目录；本例默认使用 `ut_project`。
- `--human` / `-hm`：打开普通交互 Console；阶段是否需要人工审核由阶段设置决定。
- `--tui`：打开终端界面。浏览器入口见[界面与显示选项](./03_option.md#界面与显示)。
- `--skip <index>`、`--unskip <index>`：按运行时索引跳过或恢复阶段；用 `task_status` 查看阶段索引。
- `--no-write <path ...>`：保护工作区内的路径；相对路径以启动目录为基准。详见[参数说明](./03_option.md)。

## 4. TUI 中的常用动作

```text
task_status
current_tips
```

需要人工处理阶段失败时，先暂停并等待当前操作结束。按 Checker 诊断修复问题后，再逐条执行以下命令并等待结果。`Check` 通过后记录阶段日志，再调用 `Complete`：

```text
tool_invoke Check
tool_invoke SetCurrentStageJournal {"journal":"已修复检查报告中的问题，并通过 Check","mode":"append"}
tool_invoke Complete
```

如果检查没有输出，先查看日志；若仍有活动模型或工具操作，用 `Ctrl+C` 或 [HTTP 操作接口](10_runtime_control.md#4-http-查询和控制)请求取消并等待结束。参考文件、技能证据和人工审核等完成条件，以及检查诊断命令，见[人工介入与阶段审核](./02_assit.md)。

### 模型请求失败与重试

当 LangChain 自动循环遇到不可重试的 HTTP 4xx 错误时，会立即停止当前循环并保留原始错误方便排查。历史对话和当前阶段状态都会保留，阶段仍需按正常流程通过 `Check`、`Complete` 与人工审核后才会推进。修正服务地址、模型或凭据，或者修好对话中的工具消息后，再输入 `loop` 即可恢复。

对于 HTTP 408、409、429、5xx 以及未分类的连接或运行错误，系统仍按配置的次数和间隔自动重试。如果手动补齐了缺失的工具调用结果，也可以再次发起请求让模型基于已记录的失败信息继续处理；若后续请求依然被拒绝且没有新的恢复进展，循环会再次停止。

## 5. 产物和下一步

输出目录由工作流决定。本例的 ToffeeUT 规格、用例和运行回执在 `<workspace>/ut_project/` 下，详见[核对结果与交付](../01_start/06_summary.md)。

- 想让外部 Code Agent 参与：阅读 [MCP 接入](../01_start/03_mcp_mode.md)。
- 想集中管理多个任务：阅读 [Master 模式](../01_start/04_master_mode.md)。
- 想修改阶段、工具或 Checker：从[定制开发入门](../03_develop/01_quick_start.md)开始。
