
# 命令行参数

## 参数与选项

先用 `ucagent --help` 查看当前版本支持的参数。下面是命令格式：方括号表示可省略，尖括号中的内容替换为实际值。

```text
ucagent [application] <workspace> <dut> [options]
ucagent [workspace] --agent-mode multi [options]
ucagent [workspace] --as-master [options]
ucagent attach <workspace> [--agent <task_id> [--sub <sub_id>]] [--execution <execution_id>]
ucagent clean-workspace [--workspace <workspace-dir>]
ucagent prepare-workspace --application <app[:workflow]> --source <dir> --workspace <dir> --dut <name>
```

新建直接任务默认选择 `toffee-ut:ut`，也可用 `ucagent toffee-ut <workspace> <dut>` 显式指定；可用 `ucagent --list-apps` 查看当前支持的应用。当工作目录与某个应用或子命令同名时，请使用带 `./` 的路径避免歧义。

用 `--source <dir> --prepare-only` 创建[编号 Single 任务](../01_start/02_normal_mode.md)。独立子命令 `prepare-workspace` 只把输入准备到指定目录，不分配任务编号，要求工作流声明准备钩子。`clean-workspace` 用于彻底删除一个已停止的工作区（默认目标目录为 `workspace/`），详见[工作区清理](15_workspaces.md#清理工作区与开发缓存)。

### 输入

`workspace` 指定工作区，`dut` 是直接启动时的目标名。目标目录里放哪些文件由[工作流](../04_case/applications.md)决定。例如，[文档生成示例](../03_develop/08_mini_example.md)读取项目的 `README.md`；[ToffeeUT 单元验证](../01_start/02_normal_mode.md)使用待测电路的源码、依赖和规格。

### 输出

`--output` 指定工作流的产物目录。省略时采用工作流的 `output` 设置，未声明时使用 `output/`。例如，文档生成示例写入 `documents/`，[ToffeeUT 默认工程](../04_case/toffee_ut/project.md#paths)位于 `ut_project/`。

### 任务与工作区

| 参数      | 必填 | 说明                                                         | 示例     |
| :-------- | :--: | :----------------------------------------------------------- | :------- |
| workspace | 位置参数；交互 multi/Master 可省略 | 任务工作区，也可传本地 `.tar.gz` 或 HTTP(S) 压缩包 URL；省略时使用启动目录下的 `workspace/` | ./workspace |
| dut | 直接任务必填；交互 multi 可省略 | 任务目标名，在硬件工作流中通常是待测设计的名称 | Adder |

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --workspace-base | | path | /tmp/ucagent_workspace_base | 压缩包工作区的解压基目录；有效工作区为 `<base>/<archive-name>/workspace` |
| --output                |      | dir                        | 工作流 `output` 声明 | 输出目录名                                                      |

### 配置与工作流

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --config                |      | path                       | 无         | 配置文件路径，如 `--config config.yaml`                         |
| --plugin | | id/path（可多次） | 配置值 | 加载无工作流的普通插件 |
| --application | | app[:workflow]（可多次） | 配置值 | 加载应用；单应用可用默认流程，多应用须显式指定唯一流程 |
| --override              |      | A.B.C=VALUE[,X.Y=VAL2,...] | 无         | 以点号路径覆盖配置，可重复使用；值按 Python 字面量解析，布尔值写 `True/False`，未解析的值作为字符串 |
| --explain-config | | [current/single/global/super/sub] | 关闭；省略作用域用 `current` | 显示脱敏后的配置及来源，不执行任务。仍需正常启动参数，例如 `ucagent ./workspace Adder --explain-config` |

### 执行与模型

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --interaction-mode   | -im  | standard/enhanced/advanced | standard | 交互模式；enhanced 含规划与记忆管理，advanced 含自适应策略    |
| --seed               |      | int                        | 随机     | 随机种子（未指定则自动随机）                                  |
| --sys-tips           |      | str                        | 空       | 覆盖系统提示词                                                |
| --loop / --no-loop   | -l   | flag                       | 关闭     | 初始化时提交自动执行循环（可配合 --loop-msg） |
| --loop-msg           |      | str                        | 空       | 进入循环时注入的首条消息                                      |
| --agent-mode | | single / multi | 未指定 | 选择单 Agent 或 Global→Super→Sub 三层模式；覆盖配置。详见[多 Agent](11_multi_agent.md)与 [Global Agent](13_global_agent.md) |
| --source | | 路径 | 未指定 | 新任务的 DUT 来源目录 |
| --prepare-only | | flag | 否 | 准备 Single 任务目录后退出 |
| --prepare-options | | JSON 对象 | 未指定 | 传给新建 Single 或首个 Super 的工作区准备参数 |
| --task-name | | str | 未指定 | 为新建 Single 或首个 Super 指定自定义任务名 |
| --max-subs | | int | 未指定 | 每个 Super 的 Sub 并发上限，范围 1—128 |
| --backend               |      | str                        | 无         | 指定后端（覆盖配置文件设置）                                    |
| --icmd               |      | str（可多次）              | []       | 启动时执行的初始命令，可多次使用                              |
| --exit-on-completion / --no-exit-on-completion | -eoc | flag                       | 关闭     | 在当前模式的任务收尾条件满足后自动退出；multi 条件见 [Global Agent](13_global_agent.md) |

### 界面与显示

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --stream-output      | -s   | flag                       | 关闭     | 流式输出到控制台                                              |
| --human              | -hm  | flag                       | 关闭     | 启动普通 Console 交互入口                                   |
| --tui                |      | flag                       | 关闭     | 启用终端 TUI 界面                                              |
| --web-console        |      | [host[:port]] [password]   | 关闭     | 启用浏览器 Web UI（独立模式）。默认 `localhost:8000`。**注意：仅提供 Web 界面，不提供本地命令行交互** |
| --web-terminal       |      | [host[:port]] [password]   | 关闭     | 启动 Web Terminal 服务器。默认 `127.0.0.1:8818`。**同时提供 Web 终端和本地命令行交互** |

`--web-console` 提供独立 Web 会话；`--web-terminal` 可与本地终端同时使用。例如：

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --tui --web-console '127.0.0.1:8000 mysecret'
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --human --web-terminal '127.0.0.1:8818 mysecret'
```

Master 的 Dashboard、Launch、Task 和 Agent 页面见 [Web Master 使用指南](07_web_master.md)。

### 阶段与历史

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --force-stage-index |      | int             | 未指定 | 默认恢复已保存进度；显式指定索引（含 0）回退时，重置该阶段及之后的已保存数据 |
| --ref               |      | str（可多次）   | []     | 指定阶段需读取的参考文件，格式：`[stage_index:]file_path1[,file_path2]` |
| --skip              |      | int（可多次）   | []     | 跳过指定阶段索引，可重复提供                  |
| --unskip            |      | int（可多次）   | []     | 取消跳过指定阶段索引，可重复提供              |
| --no-history         |      | flag                       | 关闭     | 禁用从工作目录加载历史记录                                    |

### 文档、模板与文件保护

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --template-dir          |      | path                       | 无         | 自定义模板目录                                                  |
| --template-overwrite    |      | flag                       | 否         | 渲染模板到 workspace 时允许覆盖已存在内容                       |
| --template-cfg-override |      | path（可多次）             | []         | 从 YAML 文件覆盖模板配置，可多次使用                            |
| --no-write          | -nw  | path1 path2 ... | 无     | 禁止写入指定文件或目录；路径必须位于 workspace 内，非通配路径必须已存在 |
| --gen-instruct-file     | -gif | file                       | AGENTS.md | 在 workspace 下生成外部 Agent 的引导文件（存在则覆盖）          |
| --guide-doc-path         |      | path（可多次）             | 无         | 选择自定义 guide_doc 目录或追加文件                   |

### 工具与技能

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --force-todo / --no-force-todo     | -fp  | flag      | 否     | 在 standard 模式下也启用 ToDo 工具，并在每轮提示中附带 ToDo 信息 |
| --use-todo-tools / --no-use-todo-tools | -utt | flag      | 否     | 启用 ToDo 相关工具（不限于 standard 模式）                       |
| --use-skill / --no-use-skill | | flag                       | 开启       | 显式启用/关闭技能 SKILL；未指定时使用配置值，内置配置默认开启 |
| --extra-skill-path      |      | path                       | 无         | 除默认 SKILL 外，额外使用指定路径下的 SKILL；不能与 `--no-use-skill` 同时使用 |
| --ex-tools       | -et  | name1[,name2...] | 无     | 逗号分隔的外部工具类名列表（如：SqThink），可多次使用 |
| --no-embed-tools |      | `true_or_false`（可省略值） | `true` | 禁用内置的检索/记忆类嵌入工具；裸参数或 `true` 表示禁用，传 `false` 才启用 |
| --append-py-path    | -app | path（可多次）  | []     | 添加 Python 路径或文件用于模块加载            |
| --enable-context-manage-tools |      | flag      | 关闭   | 为提供消息管理节点的 LangChain 后端启用 `ArbitContextSummary` |

ToDo 工具用于记录计划，不替代阶段验收。步骤索引从 1 开始，新建计划需要 2–20 步；工具用途见[工具列表](../03_develop/06_tool_list.md)。

### MCP 与 HTTP 服务

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --mcp-server               |      | flag      | 否        | 启动 MCP Server（含文件工具）     |
| --mcp-server-no-file-tools |      | flag      | 否        | 启动 MCP Server 并省略文件操作工具组；仍须满足[工作流必需工具](../01_start/03_mcp_mode.md) |
| --mcp-server-host          |      | host      | 127.0.0.1 | Server 监听地址                   |
| --mcp-server-port          |      | int       | 5000      | Server 端口；使用 -1 自动选择可用端口 |
| --export-cmd-api    |      | [ip[:port]][ passwd] | 关闭 | 启动 CMD API 服务器，默认 `127.0.0.1:8765`，可指定密码启用 HTTP Basic Auth |

### Master 管理与连接

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --as-master         |      | [ip[:port]]   | 关闭   | 作为 Master API 服务器启动；不指定地址则使用默认值                |
| --master            |      | host[:port] [key] | [] | 连接到 Master API 服务器，可指定 access_key，可多次使用           |
| --client-id         |      | str           | 无     | 连接 Master 时使用的客户端标识（配合 --master 使用）              |
| --as-master-key     |      | str           | 无     | 客户端注册时需提供的访问密钥（配合 --as-master 使用）             |
| --as-master-password|      | str           | 无     | HTTP Basic Auth 密码保护 Master API（配合 --as-master 使用）      |
| --as-master-persist |      | [path]         | ./workspace | 指定 Master 的持久管理目录（配合 --as-master 使用）   |

### 日志与记录

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --log      |      | flag      | 否     | 启用日志                         |
| --log-file |      | path      | 自动   | 日志输出文件；相对路径按启动工作区解析 |
| --msg-file |      | path      | 自动   | 消息日志文件；相对路径按启动工作区解析 |

### 检查与管理操作

| 选项 | 简写 | 取值/类型 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| --list-apps             |      | flag                       | 否         | 列出可发现的应用 ID、类型和简介后退出 |
| --list-plugins          |      | flag                       | 否         | 列出可发现的扩展 ID、类型（`application` 或 `plugin`）和简介后退出 |
| --plugin-help           |      | id/path                    |            | 显示应用或插件的说明和自定义帮助后退出 |
| --validate-plugin       |      | name/path（可多次）        | []         | 校验插件清单、兼容性、依赖、命令和资源后退出                    |
| --emulate-config        |      | flag                       | 否         | 遍历配置中的阶段并执行检查                                |
| --version     |      | flag        |        | 输出版本并退出                                          |
| --upgrade     |      | [pip_args]  | 否     | 从 GitHub main 分支升级 UCAgent，可选传递 pip 额外参数  |
| --check       |      | flag        | 否     | 检查默认配置、语言目录、模板与 guide_doc 是否存在后退出 |
| --hook-message|      | str         | 无     | Hook continue/complete key 用于自定义提示处理（Code Agent 使用） |

### 示例

打开 Global，等待输入任务：

```bash
ucagent --agent-mode multi --backend opencode --tui
```

以下示例均使用[准备好的 ToffeeUT 工作区](../01_start/02_normal_mode.md)，按需选择一条。用 LangChain 直连模型并开始执行：

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --backend langchain --tui --loop
```

为手动连接的外部客户端启动 [MCP 服务](../01_start/03_mcp_mode.md)，自动选择端口：

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --backend blank \
  --mcp-server --mcp-server-port -1 --tui
```

临时覆盖配置：

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --config config.yaml \
  --override 'runtime_options.ut_reference_model=True' \
  --override 'common.agent.conversation_summary.max_tokens=16384'
```

`--override` 在 YAML 加载后处理，取值可使用 Python 字面量（如 `True` 或 `['toffee-ut:ut']`）。在 shell 中为整个 `键=值` 参数加引号；多个覆盖项可分别传入。YAML 布尔值写作 `true/false`。配置优先级和列表替换规则见[工作流配置](../03_develop/03_workflow.md#3-配置加载和模板变量)。

## 环境变量说明

UCAgent 在加载配置文件时解析环境变量占位符。使用已登录的 OpenCode 时，通常沿用[客户端的模型配置](../01_start/00_installation.md#3-配置模型后端)。后加载配置中的字面值会替换前层解析出的值。

### 模型配置

| 环境变量名 | 说明 | 默认值 |
| :-------- | :--- | :----- |
| `OPENAI_MODEL` | OpenAI 对话模型名称 | 无（需配置） |
| `OPENAI_API_KEY` | OpenAI API 密钥 | 无（需配置） |
| `OPENAI_API_BASE` | OpenAI API 基础 URL | 无（需配置） |
| `OPENAI_CONTEXT_SIZE` | 支持此选项的命令行客户端的上下文窗口大小（token 数），也是 LangChain 摘要的默认触发阈值 | 命令行客户端默认值，LangChain 为 `204800` |
| `OPENAI_OUTPUT_SIZE` | 模型单次响应的输出上限（token 数） | 未设置 |
| `OPENAI_API_MODE` | LangChain 后端使用的 OpenAI API 模式：`auto`、`responses` 或 `chat_completions` | `auto` |
| `OPENAI_RESPONSES_PROBE_TIMEOUT` | 首次模型工作前 Responses API 能力探测超时秒数，必须为正数 | `10` |
| `OPENAI_REASONING_EFFORT` | LangChain 后端的思考程度；按当前 OpenAI 或兼容模型服务支持的字符串原样传递 | `xhigh` |
| `OPENAI_TEMPERATURE` | OpenAI 模型 temperature 参数 | 未设置 |
| `OPENAI_TOP_P` | OpenAI 模型 top_p 参数 | 未设置 |
| `ANTHROPIC_MODEL` | Anthropic Claude 模型名称 | `claude-3-7-sonnet-20250219` |
| `ANTHROPIC_API_KEY` | Anthropic API 密钥 | 无（需配置） |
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
| `SUMMARY_MAX_CTX_TOKEN` | 触发压缩的预估上下文 token 上限；`0` 表示禁用该触发条件 | `204800` |
| `SUMMARY_MAX_SUM_TOKEN` | 每次生成摘要的输出 token 上限，必须大于 `0` | `8192` |
| `SUMMARY_MAX_KEEP_MSG` | 独立触发压缩的上下文消息数上限；`0` 表示禁用该触发条件 | `100` |
| `SUMMARY_TAIL_KEEP_MSG` | 传递给 LLM 的最近消息保留数 | `1` |

`SUMMARY_MAX_CTX_TOKEN` 和 `SUMMARY_MAX_KEEP_MSG` 是两个独立的触发阈值，只要满足其中之一就会触发压缩。调用模型前的上下文 token 数为预估值；运行过程中如果模型服务返回了实际 usage，LangChain 后端会用最近一次的真实输入 token 数来校准后续估算。

在 `status` 命令输出中，`ProviderTokens` 以 `input/output/total` 格式显示服务端累计 token，`Context` 显示当前预估值与阈值，`Compression` 显示最近一次压缩的原因及压缩前后的规模变化。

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
| `HUMAN_CHECK_CK` | 在 `formal:formal` 工作流中启用人工检查点审核 | `false` |
| `UC_ENV_CMD_BACKEND_EX_ARGS` | 新建会话与恢复会话共用的额外命令行后端参数 | 无 |
| `UC_ENV_CMD_BACKEND_EX_ARGS_N` | 仅用于新建会话的额外参数 | 无 |
| `UC_ENV_CMD_BACKEND_EX_ARGS_C` | 仅用于恢复会话的额外参数 | 无 |

`single.direct.max_stalled_rounds` 默认为 `0`（关闭）。用 `--override single.direct.max_stalled_rounds=VALUE` 设为正整数可限制 `--loop` 的连续停滞轮数。计数与恢复规则见[循环停滞保护](../03_develop/03_workflow.md#9-循环停滞保护)。

### 应用配置

工作流专用选项由[各应用](../04_case/applications.md)定义。例如，ToffeeUT 的测试种子、并发数、超时和仿真器见 [ToffeeUT 配置参考](../04_case/toffee_ut/options.md)。
