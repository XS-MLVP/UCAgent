
# 直接使用

使用 `--backend langchain` 时，UCAgent 在一个终端内直接连接模型，并在进程内绑定验证工具。

> 本文使用默认的 UnitTest 工作流，产物位于 `<workspace>/unit_test/`。

## 1. 配置模型

推荐使用环境变量：

```bash
export OPENAI_MODEL="<model_name>"
export OPENAI_API_KEY="<api_key>"
export OPENAI_API_BASE="https://<provider>/v1"
```

UCAgent 使用 OpenAI 兼容接口。LangChain 后端的 `OPENAI_API_MODE` 默认为 `auto`：首次模型工作前探测 Responses API，服务端明确不支持时才回退到 Chat Completions。需要固定协议时设置为 `responses` 或 `chat_completions`。`OPENAI_REASONING_EFFORT` 默认是 `xhigh`，值会原样传给服务端，请按模型支持的值填写。

需要语义检索或记忆工具时，再配置嵌入模型：

```bash
export EMBED_MODEL="<embedding_model>"
export EMBED_OPENAI_API_KEY="$OPENAI_API_KEY"
export EMBED_OPENAI_API_BASE="$OPENAI_API_BASE"
```

当前 CLI 的 `--no-embed-tools` 默认值就是 `true`，即默认关闭嵌入工具。需要开启时显式传入：

```bash
--no-embed-tools false
```

也可以把同样的键写入项目 `config.yaml`：

```yaml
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

配置文件支持 `$(NAME: default)` 形式的环境变量占位。分层加载顺序、CLI 覆盖方式和其他模型提供商见[参数说明](./03_option.md)。

## 2. 使用源码仓库的快速命令

在源码仓库根目录执行 `make help`，可按功能查看可用目标、常用变量和调用示例。

仓库中的 `make test_<DUT>` 会完成示例初始化、picker 导出和 UCAgent 启动。以 Adder 为例：

```bash
make test_Adder BACKEND=langchain
```

它等价于：

```bash
python3 ucagent.py output/workspace_Adder/ Adder \
  --config config.yaml -s -hm --tui --mcp-server --backend langchain --loop
```

`-l/--loop` 会立即进入自动循环；删除 `-l` 后，启动时在 TUI 输入 `loop` 才开始执行。Makefile 只存在于源码仓库；通过 pip 安装时请使用原生 CLI。

## 3. 直接使用 CLI

先准备好 `workspace/<DUT>`，其中必须包含 picker 导出的 Python DUT 包和 README，再运行：

```bash
# 源码树运行
python3 ucagent.py output/ Adder --backend langchain -s -hm --tui -l

# 安装后的命令
ucagent output/ Adder --backend langchain -s -hm --tui -l
```

常用参数：

- `--config <path>`：指定项目配置；不指定时使用分层默认配置。
- `--output <name>`：修改工作区下的输出目录；未指定时取工作流声明的 `output`（默认工作流为 `unit_test`）。
- `--human` / `-hm`：启动人工可干预模式。
- `--tui`：打开 TUI；不使用 TUI 时可用 `--web-console` 或 `--web-terminal`。
- `--skip <index>`、`--unskip <index>`：按运行时阶段索引控制阶段；索引以 `status`/`hmcheck_list` 显示为准。
- `--no-write <path ...>`：禁止写入工作区内已存在的文件或目录；通配符路径可用于不存在的目标。安全限制详见[参数说明](./03_option.md)。

## 4. TUI 中的常用动作

```text
status
current_tips
loop
```

阶段失败时，先等待当前操作结束，阅读 Checker 返回的具体文件和下一步，修复后逐条调用并等待结果：

```text
tool_invoke Check
tool_invoke Complete
```

如果检查没有输出，先查看日志；若仍有活动模型/工具操作，用 `Ctrl+C` 或 [HTTP 操作取消](10_runtime_control.md)请求取消并等待结束。下列工具调用同样占用模型操作槽位，忙碌时会被拒绝：

```text
tool_invoke StdCheck {"lines":-1}
tool_invoke KillCheck
```

完整命令参考见[人机协同验证](./02_assit.md)和[TUI](./04_tui.md)。

### 模型请求失败与重试

LangChain 自动循环遇到不可重试的 HTTP 4xx 请求错误时，会立即停止本次循环，
保留原始错误供检查。修正服务地址、模型/凭据或对话中的工具消息后，再输入 `loop`。
HTTP 408、409、429、5xx 以及未分类的连接/运行错误仍按现有重试次数和间隔处理。
若实际补齐了缺失的工具结果，可以再次尝试，让模型处理已记录的工具失败；
后续仍被拒绝且没有新的恢复进展时停止。
停止重试不清空对话，不推进阶段或绕过 Check、Complete 与人工授权。

## 5. 产物和下一步

默认产物位于 `<workspace>/unit_test/`，UnitTest 报告（若已运行测试）位于 `<workspace>/uc_test_report/`。工作流决定具体文档和测试文件名；不要预设一定会生成 Bug、波形或覆盖率文件。

- 想让外部 Code Agent 参与：阅读 [MCP 接入](../01_start/03_mcp_mode.md)。
- 想集中管理多个任务：阅读 [Master 模式](../01_start/04_master_mode.md)。
- 想修改阶段、工具或 Checker：从[定制开发入门](../03_develop/01_quick_start.md)开始。
