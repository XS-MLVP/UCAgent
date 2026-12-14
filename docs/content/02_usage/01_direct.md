
# 直接使用

项目目录和 single/multi/Web 的统一规则见[项目工作区](15_workspaces.md)。

使用 `--backend langchain` 时，UCAgent 在一个终端内直接连接模型，并在进程内绑定验证工具。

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

UCAgent 使用 OpenAI 兼容接口。LangChain 后端的 `OPENAI_API_MODE` 默认为 `auto`：首次模型工作前探测 Responses API，服务端明确不支持时才回退到 Chat Completions。需要固定协议时设置为 `responses` 或 `chat_completions`。`OPENAI_REASONING_EFFORT` 默认是 `xhigh`，值会原样传给服务端，请按模型支持的值填写。

需要语义检索或记忆工具时，再配置嵌入模型：

```bash
export EMBED_MODEL="<embedding_model>"
export EMBED_OPENAI_API_KEY="$OPENAI_API_KEY"
export EMBED_OPENAI_API_BASE="$OPENAI_API_BASE"
```

single 模式默认关闭嵌入工具；可通过 `single.launch.no_embed_tools` 配置，或在启动时显式传入以下参数开启：

```bash
--no-embed-tools false
```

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

按[普通模式](../01_start/02_normal_mode.md)准备 RTL、规格和 `workspace/Adder/` 工作区。ToffeeUT 在工作流的构建阶段生成原生 DUT 包。

## 3. 直接使用 CLI

用 LangChain 后端启动已经准备好的工作区：

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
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

需要人工处理阶段失败时，先暂停并等待当前操作结束。按 Checker 诊断修复，再逐条调用并等待结果。`Check` 通过后记录阶段日志，再调用 `Complete`：

```text
tool_invoke Check
tool_invoke SetCurrentStageJournal {"journal":"已修复检查报告中的问题，并通过 Check","mode":"append"}
tool_invoke Complete
```

如果检查没有输出，先查看日志；若仍有活动模型或工具操作，用 `Ctrl+C` 或 [HTTP 操作接口](10_runtime_control.md#4-http-查询和控制)请求取消并等待结束。参考文件、技能证据和人工审核等完成条件，以及检查诊断命令，见[人机协同验证](./02_assit.md)。

### 模型请求失败与重试

LangChain 自动循环遇到不可重试的 HTTP 4xx 请求错误时，会立即停止本次循环，
保留原始错误供检查。修正服务地址、模型/凭据或对话中的工具消息后，再输入 `loop`。
HTTP 408、409、429、5xx 以及未分类的连接/运行错误仍按现有重试次数和间隔处理。
若实际补齐了缺失的工具结果，可以再次尝试，让模型处理已记录的工具失败；
后续仍被拒绝且没有新的恢复进展时停止。
停止重试不清空对话，不推进阶段或绕过 Check、Complete 与人工授权。

## 5. 产物和下一步

规格、用例和运行回执都在 `<workspace>/ut_project/` 下，详见[结果分析与流程总结](../01_start/06_summary.md)。

- 想让外部 Code Agent 参与：阅读 [MCP 接入](../01_start/03_mcp_mode.md)。
- 想集中管理多个任务：阅读 [Master 模式](../01_start/04_master_mode.md)。
- 想修改阶段、工具或 Checker：从[定制开发入门](../03_develop/01_quick_start.md)开始。
