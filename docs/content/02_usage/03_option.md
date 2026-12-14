
# 参数说明

## 参数与选项

UCAgent 的使用方式为：

```bash
ucagent [application] <workspace> <dut_name> [options]
ucagent [workspace] --agent-mode multi [options]
ucagent [workspace] --as-master [options]
ucagent attach <session_dir> --agent <agent_id>
ucagent clean-project [--workspace <project-dir>]
ucagent prepare-workspace --application <app[:workflow]> --source <dir> --workspace <dir> --dut <name>
```

新建直接任务默认选择 `toffee-ut:ut`，也可用 `ucagent toffee-ut <workspace> <dut>` 显式选择。使用 `ucagent --list-apps` 查看可用应用。工作目录与应用或子命令同名时，使用带 `./` 的路径消除歧义。

应用前缀使用 `--list-apps` 列出的应用 ID；指定工作流用 `--application toffee-ut:ut`。未知前缀会占用工作区位置，可能导致多余参数错误。UnitTest 已退役，请按[迁移说明](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UnitTest/README.md)准备新工作区。

`prepare-workspace` 要求所选工作流声明了工作区准备钩子。`--options '<JSON 对象>'` 传入该工作流支持的准备参数（`toffee-ut:ut` 请省略或传 `{}`），`--timeout <秒数>` 设置准备超时（默认 900 秒）。

`clean-project` 完整删除一个已停止的项目，默认目录为 `workspace/`，详见[项目清理](15_workspaces.md#清理项目与开发缓存)。

## 输入与输出

- workspace：工作流使用的目录。例如，Adder 的单元测试输入可放在 `workspace/Adder/`。
  - `workspace/<DUT_DIR>/README.md`：DUT 验证需求与目标
  - `workspace/<DUT_DIR>/*.md`：其他参考文件
  - `workspace/<DUT_DIR>/*.{v,sv}`：RTL 源文件，连同所需的 include 和其他依赖
  - 其他与验证相关的文件（例如：提供的测试实例、需求说明等）
- dut_name: 待测设计的名称，即 <DUT_DIR>，例如：Adder

### 输出

- 工作流在工作区准备 `guide_doc/`，并按阶段生成文档、用例与运行结果。`--output` 可覆盖工作流声明的输出目录；默认单元测试工作流使用 `ut_project`，运行证据写入 `ut_project/results/`。

> 对输出的详细解释可以参考[结果分析与流程总结](../01_start/06_summary.md#工作区结构)

### 任务与工作区

| 参数      | 必填 | 说明                                                         | 示例     |
| :-------- | :--: | :----------------------------------------------------------- | :------- |
| workspace | 位置参数；交互 multi/Master 可省略 | 项目工作区，也可传本地 `.tar.gz` 或 HTTP(S) 压缩包 URL；省略时使用启动目录下的 `workspace/` | ./workspace |
| dut | 普通任务必填；交互 multi 可省略 | DUT 名称；multi 的直接任务启动需指定 | Adder |

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --workspace-base | | path | /tmp/ucagent_workspace_base | 压缩包工作区的解压基目录；有效工作区为 `<base>/<archive-name>/workspace` |
| --output | | dir | 工作流 `output`，未声明时为 `output` | 输出目录名 |

### 配置与工作流

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --config | | path | 自动查找 `config.yaml`，找不到时忽略 | 指定配置文件路径，如 `--config ./config.yaml` |
| --plugin | | id/path（可多次） | 配置值 | 加载无工作流的普通插件 |
| --application | | app[:workflow]（可多次） | 配置值 | 加载应用；单应用可用默认流程，多应用须显式指定唯一流程 |
| --override              |      | A.B.C=VALUE[,X.Y=VAL2,...] | 无         | 以点号路径覆盖配置，可重复使用；值按 Python 字面量解析，布尔值写 `True/False`，未解析的值作为字符串 |
| --explain-config | | [current/single/global/super/sub] | 关闭；裸参数用 `current` | 显示指定作用域的最终 Agent 配置及来源，隐藏敏感值，不启动执行 |

### 执行与模型

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --interaction-mode   | -im  | standard/enhanced/advanced | standard | 交互模式；enhanced 含规划与记忆管理，advanced 含自适应策略    |
| --seed               |      | int                        | 随机     | 随机种子（未指定则自动随机）                                  |
| --sys-tips           |      | str                        | 空       | 覆盖系统提示词                                                |
| --loop / --no-loop | -l | flag | single 的启动循环关闭 | 控制是否在初始化时提交 `loop`（可配合 `--loop-msg`）；其他启动策略见[运行控制](10_runtime_control.md) |
| --loop-msg           |      | str                        | 空       | 进入循环时注入的首条消息                                      |
| --agent-mode | | single / multi | single | 选择单 Agent 或 Global→Super→Sub 三层模式。详见[多 Agent](11_multi_agent.md)与 [Global Agent](13_global_agent.md) |
| --max-subagents | | int | 5（multi） | 每个 Super 的 Sub 并发上限，仅用于 multi；范围 1—128 |
| --backend | | str | `opencode` | 指定后端（覆盖配置文件设置） |
| --icmd               |      | str（可多次）              | []       | 启动时执行的初始命令，可多次使用                              |
| --exit-on-completion / --no-exit-on-completion | -eoc | flag | single 关闭 | 在当前模式的任务收尾条件满足后自动退出；multi 条件见 [Global Agent](13_global_agent.md) |

### 界面与显示

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --stream-output      | -s   | flag                       | 关闭     | 流式输出到控制台                                              |
| --human              | -hm  | flag                       | 关闭     | 启动普通 Console 交互入口                                   |
| --tui                |      | flag                       | 关闭     | 启用终端 TUI 界面                                              |
| --web-console | | [host:port [password]] | 关闭 | 在浏览器中运行终端；不提供本地交互。裸参数默认从 `localhost:8000` 起选端口 |
| --web-terminal | | [host[:port] [password]] | 关闭 | 在当前实例启动 Web Terminal，可与本地终端同时使用。当前裸参数从 `localhost:8000` 起选端口 |

实际监听地址见启动日志。

需要固定端口时显式写出 `host:port`。如需 HTTP Basic Auth，将地址和密码作为同一个带引号的参数传入。例如：

```bash
ucagent toffee-ut workspace/Adder Adder --tui --web-console '127.0.0.1:8000 mysecret'
ucagent toffee-ut workspace/Adder Adder --human --web-terminal '127.0.0.1:8818 mysecret'
```

Master 的 Dashboard、Launch、Task 和 Agent 页面见 [Web Master 使用指南](07_web_master.md)。

### 阶段与历史

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --force-stage-index |      | int             | 未指定 | 默认恢复已保存进度；显式指定索引（含 0）回退时，重置该阶段及之后的已保存数据 |
| --ref | | str（可多次） | [] | 阶段需读取的参考文件，格式为 `[stage_index:]file_path1[,file_path2]`；省略索引时用于第 0 阶段，`-1` 用于全部阶段 |
| --skip              |      | int（可多次）   | []     | 跳过指定阶段索引，可重复提供                  |
| --unskip            |      | int（可多次）   | []     | 取消跳过指定阶段索引，可重复提供              |
| --no-history         |      | flag                       | 关闭     | 禁用从工作目录加载历史记录                                    |

### 文档、模板与文件保护

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --template-dir          |      | path                       | 无         | 自定义模板目录                                                  |
| --template-overwrite    |      | flag                       | 否         | 渲染模板到 workspace 时允许覆盖已存在内容                       |
| --template-cfg-override |      | path（可多次）             | []         | 从 YAML 文件覆盖模板配置，可多次使用                            |
| --no-write | -nw | path1 path2 ... | 无 | 保护工作区内指定路径；相对启动目录解析，非通配路径必须已存在，通配模式建议加引号 |
| --gen-instruct-file     | -gif | file                       | AGENTS.md | 在 workspace 下生成外部 Agent 的引导文件（存在则覆盖）          |
| --guide-doc-path | | path（可多次） | 无 | 指定自定义 `guide_doc` 源目录或追加文件，按所选工作流的文档复制策略处理；指定多个目录时取最后一个有效目录 |

### 工具与技能

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --force-todo / --no-force-todo     | -fp  | flag      | 否     | 在 standard 模式下也启用 ToDo 工具，并在每轮提示中附带 ToDo 信息 |
| --use-todo-tools / --no-use-todo-tools | -utt | flag      | 否     | 启用 ToDo 相关工具（不限于 standard 模式）                       |
| --use-skill / --no-use-skill | | flag                       | 开启       | 显式启用/关闭技能 SKILL；未指定时使用配置值，内置配置默认开启 |
| --extra-skill-path | | path | 无 | 加载额外的技能并启用技能支持；不能与 `--no-use-skill` 同时使用。见[技能](08_skill.md) |
| --ex-tools | -et | name1[,name2...] | 无 | 逗号分隔的可导入工具类名（如 `my_tools.MyCustomTool`），可多次使用 |
| --no-embed-tools | | `true_or_false`（可省略值） | single 默认禁用嵌入工具 | 裸参数或 `true` 禁用嵌入检索与记忆工具；`false` 启用 |
| --append-py-path    | -app | path（可多次）  | []     | 添加 Python 路径或文件用于模块加载            |
| --enable-context-manage-tools |      | flag      | 关闭   | 启用上下文管理工具；适用于 API 模式等需要显式管理上下文的场景 |

ToDo 工具用于记录计划，不替代阶段验收。步骤索引从 1 开始，新建计划需要 2–20 步；工具用途见[工具列表](../03_develop/06_tool_list.md)。

### MCP 与 HTTP 服务

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --mcp-server | | flag | 否 | 启动 MCP 服务，提供配置允许的工具（包括启用的文件工具） |
| --mcp-server-no-file-tools |      | flag      | 否        | 启动 MCP Server 并省略文件操作工具组；仍须满足[工作流必需工具](../01_start/03_mcp_mode.md) |
| --mcp-server-host          |      | host      | 127.0.0.1 | Server 监听地址                   |
| --mcp-server-port | | int | 5000 | 使用 `-1` 自动分配端口；用 `mcp_server_status` 确认实际监听地址 |
| --export-cmd-api | | [host[:port] [password]] | 关闭 | 启动 CMD API 服务器，默认 `127.0.0.1:8765`，可指定密码启用 HTTP Basic Auth |

### Master 管理与连接

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --as-master | | [host[:port]] | 关闭 | 启动 Master API 服务器，默认 `0.0.0.0:8800` |
| --master | | host[:port] [key] | [] | 连接到 Master API 服务器，默认端口 `8800`；可指定访问密钥，可多次使用 |
| --client-id         |      | str           | 无     | 连接 Master 时使用的客户端标识（配合 --master 使用）              |
| --as-master-key     |      | str           | 无     | 客户端注册时需提供的访问密钥（配合 --as-master 使用）             |
| --as-master-password|      | str           | 无     | HTTP Basic Auth 密码保护 Master API（配合 --as-master 使用）      |
| --as-master-persist |      | [path]         | ./workspace | 指定 Master 的持久管理目录（配合 --as-master 使用）   |

### 日志与记录

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --log      |      | flag      | 否     | 启用日志                         |
| --log-file |      | path      | 自动   | 日志输出文件；相对路径按项目根解析 |
| --msg-file |      | path      | 自动   | 消息日志文件；相对路径按项目根解析 |

### 检查与管理操作

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --list-apps             |      | flag                       | 否         | 列出可发现的应用 ID、类型和简介后退出 |
| --list-plugins          |      | flag                       | 否         | 列出可发现的扩展 ID、类型（`application` 或 `plugin`）和简介后退出 |
| --plugin-help           |      | id/path                    |            | 显示应用或插件的说明和自定义帮助后退出 |
| --validate-plugin       |      | name/path（可多次）        | []         | 校验插件清单、兼容性、依赖、命令和资源后退出                    |
| --emulate-config | | flag | 否 | 在临时工作区按 `--config <path>` 遍历阶段并运行 Checker |
| --version     |      | flag        |        | 输出版本并退出                                          |
| --upgrade     |      | [pip_args]  | 否     | 从 GitHub main 分支升级 UCAgent，可选传递 pip 额外参数  |
| --check | | flag | 否 | 检查默认配置、语言资源、启动预设和后端资源是否存在后退出 |
| --hook-message | | str | 无 | 输出 Code Agent 的 Hook 提示 |

`--hook-message` 的值格式为 `[config_file.yaml::]continue_prompt_key[|stop_prompt_key]`；包含 `|` 时给整个值加引号。

### 示例

直接运行已准备的 DUT：

```bash
ucagent toffee-ut workspace/Adder Adder --backend langchain --tui --loop
```

使用命令行后端，通过 MCP 调用验证工具：

```bash
ucagent toffee-ut workspace/Adder Adder --backend opencode \
  --no-embed-tools --mcp-server --mcp-server-port -1 --tui --loop
```

临时覆盖配置：

```bash
ucagent toffee-ut workspace/Adder Adder --config config.yaml \
  --override 'runtime_options.ut_reference_model=True' \
  --override 'common.agent.conversation_summary.max_tokens=16384'
```

`--override` 在 YAML 加载后处理，取值可使用 Python 字面量（如 `True` 或 `['toffee-ut:ut']`）。在 shell 中为整个 `键=值` 参数加引号；多个覆盖项可分别传入。YAML 布尔值写作 `true/false`。配置优先级和列表替换规则见[工作流配置](../03_develop/03_workflow.md#3-配置加载和模板变量)。

## 环境变量说明

环境变量用于解析配置中的 `$(NAME: default)` 占位符。后加载的配置文件中若给某个键写了字面值，该值会替换内置配置解析出的值。

### 模型配置

| 环境变量名 | 说明 | 默认值 |
| :-------- | :--- | :----- |
| `UC_MODEL_TYPE` | LangChain 模型提供商，可选 `openai`、`anthropic`、`google_genai` | `openai` |
| `OPENAI_MODEL` | OpenAI 对话模型名称 | 无（需配置） |
| `OPENAI_API_KEY` | OpenAI API 密钥 | 无（需配置） |
| `OPENAI_API_BASE` | OpenAI API 基础 URL | 无（需配置） |
| `OPENAI_CONTEXT_SIZE` | 支持此选项的命令行客户端的上下文窗口大小；未设 `SUMMARY_MAX_CTX_TOKEN` 时也用作 LangChain 的摘要触发阈值 | 命令行客户端默认值，LangChain 为 `204800` |
| `OPENAI_OUTPUT_SIZE` | 模型单次响应的输出上限（token 数） | 未设置 |
| `OPENAI_API_MODE` | LangChain 后端使用的 OpenAI API 模式：`auto`、`responses` 或 `chat_completions` | `auto` |
| `OPENAI_RESPONSES_PROBE_TIMEOUT` | 首次模型工作前 Responses API 能力探测超时秒数，必须为正数 | `10` |
| `OPENAI_REASONING_EFFORT` | LangChain 后端的思考程度；按当前 OpenAI 或兼容模型服务支持的字符串原样传递 | `xhigh` |
| `OPENAI_TEMPERATURE` | OpenAI 模型 temperature 参数 | 未设置 |
| `OPENAI_TOP_P` | OpenAI 模型 top_p 参数 | 未设置 |
| `ANTHROPIC_MODEL` | Anthropic Claude 模型名称 | `claude-3-7-sonnet-20250219` |
| `ANTHROPIC_BASE_URL` | LangChain 的 Anthropic 服务地址（`common.agent.anthropic.base_url`） | 占位地址，须改为实际服务地址 |
| `ANTHROPIC_AUTH_TOKEN` | UCAgent 的 Anthropic API 密钥（`common.agent.anthropic.api_key`） | 无（需配置） |
| `GOOGLE_GENAI_MODEL` | Google Gemini 模型名称 | `gemini-2.5-pro` |
| `GOOGLE_GENAI_API_KEY` | Google 生成式 AI API 密钥 | 无（需配置） |

### 嵌入模型配置

| 环境变量名 | 说明 | 默认值 |
| :-------- | :--- | :----- |
| `EMBED_MODEL` | 向量嵌入模型名称 | 无（需配置） |
| `EMBED_OPENAI_API_KEY` | 嵌入模型 OpenAI API 密钥 | 无（需配置） |
| `EMBED_OPENAI_API_BASE` | 嵌入模型 OpenAI API 基础 URL | 无（需配置） |

### Langfuse 监控配置

| 环境变量名 | 说明 | 默认值 |
| :-------- | :--- | :----- |
| `ENABLE_LANGFUSE` | 是否启用 Langfuse 追踪监控 | `false` |
| `LANGFUSE_PUBLIC_KEY` | Langfuse 公钥 | 无（需配置） |
| `LANGFUSE_SECRET_KEY` | Langfuse 密钥 | 无（需配置） |
| `LANGFUSE_URL` | Langfuse 服务地址 | `http://localhost:3000` |

### 对话摘要配置

| 环境变量名 | 说明 | 默认值 |
| :-------- | :--- | :----- |
| `SUMMARY_MAX_CTX_TOKEN` | 触发压缩的预估上下文 token 上限；`0` 表示禁用该触发条件 | 沿用 `OPENAI_CONTEXT_SIZE`（默认 `204800`） |
| `SUMMARY_MAX_SUM_TOKEN` | 每次生成摘要的输出 token 上限，必须大于 `0` | `8192` |
| `SUMMARY_MAX_KEEP_MSG` | 独立触发压缩的上下文消息数上限；`0` 表示禁用该触发条件 | `100` |
| `SUMMARY_TAIL_KEEP_MSG` | 传递给 LLM 的最近消息保留数 | `1` |

`SUMMARY_MAX_CTX_TOKEN` 和 `SUMMARY_MAX_KEEP_MSG` 是两个独立触发条件，任意一个超限都会压缩。上下文 token 在模型调用前属于预估值；运行过程中若模型服务返回 usage，LangChain 后端会使用最近一次实际输入 token 校准后续估算。`status` 中的 `ProviderTokens` 以 `input/output/total` 显示服务端累计 token，`Context` 显示当前预估值与阈值，`Compression` 显示最近一次压缩的原因和前后规模。

### LLM 限流配置

| 环境变量名 | 说明 | 默认值 |
| :-------- | :--- | :----- |
| `ENABLE_LLM_RATE_LIMIT` | 是否启用 LLM 请求限流 | `false` |
| `LLM_MAX_RPS` | LLM 最大每秒请求数 | `10` |

### LLM 辅助建议配置

| 环境变量名 | 说明 | 默认值 |
| :-------- | :--- | :----- |
| `ENABLE_LLM_FAIL_SUGGESTION` | 是否启用阶段失败智能建议 | `false` |
| `FAIL_SUGGESTION_MODEL` | 失败建议使用的模型名称 | 无（需配置） |
| `FAIL_SUGGESTION_API_KEY` | 失败建议 API 密钥 | 无（需配置） |
| `FAIL_SUGGESTION_API_BASE` | 失败建议 API 基础 URL | 无（需配置） |
| `FAIL_SUGGESTION_MFCOUNT` | 触发失败建议的最小失败次数 | `3` |
| `FAIL_SUGGESTION_TEMPERATURE` | 失败建议模型 temperature 参数 | 未设置 |
| `FAIL_SUGGESTION_TOP_P` | 失败建议模型 top_p 参数 | 未设置 |
| `ENABLE_LLM_PASS_SUGGESTION` | 是否启用阶段通过智能评审 | `false` |
| `PASS_SUGGESTION_MODEL` | 通过评审使用的模型名称 | 无（需配置） |
| `PASS_SUGGESTION_API_KEY` | 通过评审 API 密钥 | 无（需配置） |
| `PASS_SUGGESTION_API_BASE` | 通过评审 API 基础 URL | 无（需配置） |
| `PASS_SUGGESTION_TEMPERATURE` | 通过评审模型 temperature 参数 | 未设置 |
| `PASS_SUGGESTION_TOP_P` | 通过评审模型 top_p 参数 | 未设置 |

### 流程控制配置

| 环境变量名 | 说明 | 默认值 |
| :-------- | :--- | :----- |
| `HUMAN_CHECK_CK` | `formal:formal` 工作流的检测点人工审核开关 | `false` |
| `UC_ENV_CMD_BACKEND_EX_ARGS` | 命令行后端执行时的额外参数 | 无 |

`single.direct.max_stalled_rounds` 默认为 `0`（关闭）。用 `--override single.direct.max_stalled_rounds=VALUE` 设为正整数可限制 `--loop` 的连续停滞轮数。计数与恢复规则见[循环停滞保护](../03_develop/03_workflow.md#9-循环停滞保护)。

### 单元测试配置

`toffee-ut:ut` 在 YAML 的 `runtime_options` 中配置单元测试运行，例如 `ut_run_seed`（未设时可由 `RunToffee` 传入，或使用任务种子）、`ut_workers`（默认 `1`）和 `ut_timeout`（默认 `1200` 秒）。仿真器选择、构建配置和结果路径见[单元测试：仿真器与运行结果](15_simulators.md)。
