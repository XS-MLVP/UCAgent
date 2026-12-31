
# 命令行参数

用 `ucagent --help` 列出命令，`ucagent 命令 --help` 查看对应选项，`ucagent run --app ID --help` 查看应用帮助。源码和安装包都读取调用目录的 `config.yaml`。

## 选择命令

| 命令 | 用途 |
| --- | --- |
| `run SOURCE` / `plan SOURCE` | 运行工作流，或仅预览 JSON 而不分配任务。目录名默认用作 DUT 名，发行默认工作流为 `toffee-ut:ut`。 |
| `run ARCHIVE --dut NAME` | 解压本地或 HTTP(S) 的 `.tar.gz` 归档，省略 `--root`。 |
| `global` / `master [ROOT]` | 打开 [Global 会话](13_global_agent.md)或 [Web Master](07_web_master.md)。 |
| `desktop [ARGS...]` | 使用当前解释器和 UCAgent 打开当前项目并启动 Global。`--project DIR` 选择其他项目，`--connect HOST[:PORT]` 连接已有实例。`--help` 显示客户端参数。 |
| `tasks` / `attach TASK` / `attach --path PATH` | 列出任务编号，接入当前执行或浏览保存状态。 |
| `pause TASK` / `continue TASK` | 暂停或继续仍在运行的执行。 |
| `cancel TASK` / `stop TASK` / `resume TASK` | 取消等待中的工作、停止当前执行或重启已退出的任务。角色限制见[任务生命周期](00_lifecycle.md)。 |
| `delete TASK` / `clean-workspace PATH` | 永久删除受管任务或清理工作区。 |
| `config init [FILE]` | 创建示例配置，已有文件不会被覆盖。 |
| `config show [PATH]` / `config explain [PATH]` | 查看公开配置值或追溯来源，PATH 为点分字段名。 |
| `config validate [FILE]` / `config test FILE` | 只读校验配置，或在临时工作区演练配置。 |
| `apps` / `plugins` / `plugin show ID` / `plugin validate ID` | 发现应用与插件、查看说明或检查依赖。 |
| `doctor` / `upgrade` / `hook message KEY` | 检查安装、从主分支升级或输出工作区钩子消息。 |

## 命令示例

每行独立执行。接入和续跑时，将 `task-1` 替换为已有任务编号。

```bash
ucagent plan Adder --app toffee-ut
ucagent run Adder --app toffee-ut:ut --ui tui --mcp full
ucagent run Adder --app toffee-ut --multi --no-skills --loop
ucagent run ./Example --root ./work --config job.yaml
ucagent global --start Adder --single
ucagent global --message "List tasks" --once
ucagent master
ucagent tasks
ucagent attach task-1
ucagent resume task-1 --preview
ucagent config explain skill.enabled --role single
```

`config validate FILE` 只校验配置。对可信配置可运行 `config test FILE`，在临时目录按顺序初始化启用的阶段，对初始化成功的阶段各执行一次 `Check`。入口命令失败时显示 `BLOCKED` 并继续下一阶段。阶段命令和 Checker 可能产生外部副作用。演练不启动模型对话、监听服务或 `Complete`。阶段受阻、缺少必需输入或产物、批次未完成时退出码非零。演练通过也不代表正式任务已完成。

设置文件可以省略 `stage`。YAML 工作流在排除 `ignore: true` 的子树后必须仍有可执行阶段。使用本地 Checker 时可运行 `ucagent config test task.yaml --append-py-path ./checkers`，相对导入目录在进入临时工作区前按启动目录解析。

按编号续跑时，用 `resume TASK --preview` 查看设置。`--preview` 和 `--reload-config` 仅适用于编号形式。已知任务目录时，用 `plan --path TASK_DIR` 预览，用 `resume --path TASK_DIR` 续跑，可附加适用的工作流参数，省略 SOURCE 和 `--root`。

## 如何判断配置是否生效

帮助和下表中的 `--[no-]skills` 表示两种互斥写法。输入 `--skills` 开启，输入 `--no-skills` 关闭，省略则继承配置。工作流默认开启技能。其他成对开关遵循同一规则。Global 的 Single 专属选项仅用于 `--start SOURCE --single` 指定的首个任务。`--once` 等一次性操作仅在本次明确请求时执行。

| 设置 | Web Launch | Global | 任务 TUI |
| --- | --- | --- | --- |
| 技能与执行偏好 | 未编辑的字段继承配置，预览显示部分开关的来源 | 搭配 `--start SOURCE` 设置首任务的技能，`--backend` 作用于 Global 自身 | 输入 `config_explain skill.enabled` 查看当前会话的值和来源 |
| 查看任务 | 提交前预览 | `--once` 在首轮对话或提交后退出 | 通过 `attach` 查看当前或已保存的执行 |
| 续跑 | 使用 Resume Task | `/resume TASK` 只传本次修改 | 在外部终端运行 `ucagent resume TASK --preview` |

配置覆盖详见[加载顺序](../03_develop/03_workflow.md)。例如，下面的命令可追溯外部命令行客户端的附加参数，并隐藏参数原文。

```bash
export UC_ENV_CMD_BACKEND_EX_ARGS="-m deepseek-flash"
ucagent config explain common.agent.cli_backend.extra_args --role single
```

`environment` 记录加载时变量是否已设置，`overridden` 表示存在后续声明或后端专用覆盖，`cleared` 表示生效参数为空。

## 各命令支持的选项

组合参数前先看适用命令。管理根默认是 `./workspace`，密码和注册密钥文件均只写一个非空行。

### 工作流与输入

| 参数 | 适用命令 | 功能 |
| --- | --- | --- |
| `--root DIR` | run, plan, global, resume, attach, tasks, pause, continue, stop, cancel, delete, config | 管理根目录，默认 ./workspace |
| `--dut NAME` | run, plan, global | 指定 DUT 名，默认使用输入目录名 |
| `--app ID[:FLOW]` | run, plan, global, config | 选择应用或工作流，可重复 |
| `--plugin ID` | run, plan, global | 加载普通扩展，可重复 |
| `--name NAME` | run, plan, global | 附加任务名称 |
| `--prepare JSON` | run, plan, global | 传入工作流准备参数的 JSON 对象 |
| `--output DIR` | run, plan, global | 指定产物目录，默认取工作流声明 |
| `--extract-dir DIR` | run | 设置归档解压基目录 |
| `--single` | run, plan, global | 使用 Single 执行 |
| `--multi` | run, plan, global | 使用 Super 与 Sub 执行 |

### 配置与诊断

| 参数 | 适用命令 | 功能 |
| --- | --- | --- |
| `--config FILE` | run, plan, global, master, resume, config, apps, plugins, plugin | 替换调用目录的 `config.yaml`，续跑时选择配置叠加文件 |
| `--override PATH=VALUE` | run, plan, global, master, resume, config, config test, apps, plugins, plugin | 设置本次请求的配置项，可重复。同一标量不能指定冲突值 |
| `--role {single,global,super,sub}` | config | 选择查看配置的角色 |
| `--version` | ucagent | 显示版本号并退出 |
| `--pip-args ARGS` | upgrade | 向 pip install 传递附加参数 |

### 会话与执行

| 参数 | 适用命令 | 功能 |
| --- | --- | --- |
| `--start SOURCE` | global | 提交首个工作流，默认 Multi |
| `--once` | global | 首轮对话或首次提交后退出，需配合 `--message` 或 `--start` |
| `--message TEXT` | global, resume | Global 对话、首任务指令或本次续跑指导 |
| `--loop-msg TEXT` | run, plan | 循环启动指令 |
| `--backend NAME` | run, plan, global, resume | 选择当前角色的模型后端 |
| `--model NAME` | run, plan, global, resume | 设置当前角色的连接模型，不改写外部客户端参数 |
| `--[no-]skills` | run, plan, global | 启用或关闭工作流技能 |
| `--skill-path DIR` | run, plan, global | 附加技能目录，需启用技能 |
| `--[no-]loop` | run, plan, global, resume | 启用或关闭自动执行 |
| `--[no-]exit-on-completion` | run, plan, global, resume | 启用或关闭完成后自动退出 |
| `--max-subs N` | run, plan, global, resume | 限制并行 Sub 数量，仅 Multi，范围 1–128 |
| `--embed-tools {auto,on,off}` | run, plan, global, resume | 自动选择、启用或关闭嵌入工具 |
| `--interaction-mode {standard,enhanced,advanced}` | run, plan, global | 设置 Single 交互方式 |
| `--[no-]force-todo` | run, plan, global | 是否要求 Single 使用待办清单 |
| `--[no-]todo-tools` | run, plan, global | 启用或关闭 Single 待办工具 |
| `--[no-]context-tools` | run, plan, global | 启用或关闭上下文管理工具，对应 `tools.context_management` |
| `--seed N` | run, plan, global | 指定随机种子 |
| `--sys-tips TEXT` | run, plan | 设置 Single 或 Super 的任务提示 |

### 阶段、模板与工具

| 参数 | 适用命令 | 功能 |
| --- | --- | --- |
| `--from-stage N` | run, plan, resume | 指定起始阶段索引，从 0 开始 |
| `--skip N` | run, plan | 跳过指定阶段，索引从 0 开始。同一阶段不能同时指定 `--unskip` |
| `--unskip N` | run, plan | 启用指定阶段 |
| `--ref [N:]FILES` | run, plan | 按阶段添加逗号分隔的文件，可重复。默认第 0 阶段，`--ref=-1:FILE` 用于全部阶段 |
| `--protect PATH` | run, plan, global | 保护工作区路径，每个路径传一次 |
| `--template-dir DIR` | run, plan | 指定任务模板目录 |
| `--template-values FILE` | run, plan | 从文件提供模板变量 |
| `--gen-instruct-file FILE` | run, plan, global | 在工作区内生成指令文件 |
| `--ex-tools TOOLS` | run, plan | 加载附加工具 |
| `--append-py-path DIR` | run, plan, global, config test | 增加 Python 导入目录 |
| `--guide-doc-path PATH` | run, plan, global | 附加指导文档 |
| `--icmd COMMAND` | run, plan, global | 按顺序执行启动命令 |

### 界面、日志与服务

| 参数 | 适用命令 | 功能 |
| --- | --- | --- |
| `--ui {none,console,tui,web}` | run, plan, global, master | none 不读取本地输入，console 打开命令行，tui 先打开可返回 Console 的界面。仅 run 和 plan 可选 web 浏览器终端 |
| `--[no-]stream` | run, plan, global | 启用或关闭流式输出 |
| `--[no-]log` | run, plan, global, master, resume | 启用或关闭日志；`--no-log` 会清除继承的日志路径且不能与 `--log-file`/`--msg-file` 同传，省略时显式文件路径自动开启日志 |
| `--log-file FILE` | run, plan, global, master | 指定系统日志文件 |
| `--msg-file FILE` | run, plan, global, master | 指定消息日志文件 |
| `--[no-]cmd-api` | run, plan, global, master | 启用或关闭命令服务 |
| `--cmd-listen HOST:PORT` | run, plan, global, master | 命令服务的 HOST:PORT |
| `--cmd-password-file FILE` | run, plan, global, master | 从文件读取命令服务密码 |
| `--[no-]web-terminal` | run, plan, master | 启用或关闭网页终端 |
| `--no-web-terminal` | global | 关闭从配置继承的网页终端 |
| `--terminal-listen HOST:PORT` | run, plan, master | 网页终端的 HOST:PORT |
| `--terminal-password-file FILE` | run, plan, master | 从文件读取终端服务密码 |
| `--web-listen HOST:PORT` | run, plan | Web 界面监听地址 HOST:PORT |
| `--web-password-file FILE` | run, plan | 从文件读取 Web 界面密码 |
| `--mcp {full,restricted,off}` | run, plan, global | full 开放全部已配置工具，restricted 排除文件工具，off 关闭监听 |
| `--mcp-host HOST` | run, plan, global | MCP 监听主机 |
| `--mcp-port PORT` | run, plan, global | MCP 端口，-1 自动分配 |

### 管理与注册

| 参数 | 适用命令 | 功能 |
| --- | --- | --- |
| `--listen HOST:PORT` | master | Master 默认监听 `127.0.0.1:8800`，端口 0 自动分配 |
| `--key-file FILE` | master | 从文件读取注册密钥 |
| `--password-file FILE` | master | 从文件读取网页密码 |
| `--default-backend NAME` | master | 设置受管任务的默认后端 |
| `--connect-master HOST[:PORT]` | run, plan, global | 注册到 Master，可重复 |
| `--connect-key-file FILE` | run, plan, global | 若提供，按每个 `--connect-master` 的顺序一一配对 |
| `--client-id ID` | run, plan, global | 注册客户端标识 |

### 查看、恢复与清理

| 参数 | 适用命令 | 功能 |
| --- | --- | --- |
| `--path PATH` | attach, plan, resume | 指定编号任务目录用于接入、预览或续跑。仅 attach 还可指定 Global 根目录。省略 TASK 和 `--root`。 |
| `--sub ID` | attach | 选择 Super 下的 Sub |
| `--execution ID` | attach | 按客户端编号选择历史执行 |
| `--attempt N` | attach | 选择 Sub 尝试，从 1 开始，须同时指定 `--sub` 和 `--execution` |
| `--preview` | resume | 校验并预览续跑设置，不启动执行 |
| `--reload-config` | resume | 重读上次选择的配置文件，与 `--config` 互斥 |
| `--sub-backend NAME` | resume | 选择 Sub 后端 |
| `--sub-model NAME` | resume | 选择 Sub 模型 |
| `--yes` | delete | 跳过永久删除确认 |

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
| `UC_MODEL_TYPE` | LangChain 模型提供方 | `openai` |
| `ANTHROPIC_BASE_URL` | Anthropic 服务地址 | 按服务配置 |
| `ANTHROPIC_MODEL` | Anthropic Claude 模型名称 | `claude-3-7-sonnet-20250219` |
| `ANTHROPIC_AUTH_TOKEN` | Anthropic API 密钥 | 无（需配置） |
| `GOOGLE_GENAI_MODEL` | Google Gemini 模型名称 | `gemini-2.5-pro` |
| `GOOGLE_GENAI_API_KEY` | Google 生成式 AI API 密钥 | 无（需配置） |

按角色覆写模型连接时，可使用角色前缀环境变量（`SINGLE_`、`GLOBAL_`、`SUPER_`、`SUB_` 搭配 `MODEL_NAME` / `API_BASE` / `API_KEY`，如 `SUPER_MODEL_NAME`、`SUB_API_KEY`），详见[多 Agent 与后端指南](11_multi_agent.md)。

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
