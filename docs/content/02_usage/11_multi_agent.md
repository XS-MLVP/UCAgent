
# 多 Agent：Global / Super / Sub

`multi` 启动三层 Agent：Global 接收自然语言并编排工作流；每个 Super 执行一个工作流；Sub 执行授权阶段或任务。`single` 为默认模式。TUI 和 MCP 不改变 Agent 的职责。

## 两种启动方式

新验证选用 ToffeeUT。需要启动后输入任务时，只启动 Global；已确定 DUT 时，也可在启动时指定。

```bash
# 只启动 Global，进入窗口后输入任务
ucagent --agent-mode multi --backend opencode --tui

# 在源码仓库中直接提交 Adder 验证
ucagent ./examples/Adder Adder --agent-mode multi --backend opencode \
  --application toffee-ut:ut --max-subagents 2 --tui

# 在源码仓库中用 Make 启动交互入口
make multi MULTI_BACKEND=opencode \
  MULTI_OVERRIDES="--override multi.global.policy.root=output"
```

其中 `multi.global.policy.root=output` 将 Global 会话放在项目的 `output/default/`，新任务工作区放在 `output/task-000001/workspace/` 等目录。`multi.global.policy.root` 相对项目目录解析；它与子工作流产物目录 `--output` 不同，详见 [Global Agent](13_global_agent.md)。

无初始任务时只有 Global，默认进入 TUI，不调用模型、不创建 Super/Sub。`--human` 选择 Console。`--loop-msg "任务"` 提供一次初始自然语言输入；没有指定工作流的 `--loop` 提交一次验证当前 DUT 的请求。

同时给出 DUT 和 `--application` 时，Global 自动按指定工作流复用或创建任务，不再等待输入，也不让模型重新选择工作流。此时 `--loop-msg` 是该任务的补充要求。任务结束后默认继续接收指令；加 `--exit-on-completion` 则在子任务完成、结果验收及 Global 最终回复后退出，失败返回非零退出码。

`multi.global.policy.application_selectors` 扩展 Global 的工作流目录，不在 Global 上激活业务工具、模板或阶段。启动时自动发现已安装插件、仓库插件和配置搜索路径内的插件；每个 Super 加载其任务选择的应用与插件，并只执行其中一个工作流。`multi.global.policy.allowed_workflows` 可进一步限制目录；显式任务不得超出限制。

single 复用 Agent 的执行实现，自行执行工作流。multi 由 Global 启动 Super，再由 Super 派发 Sub。

`--backend` 选择当前 single 或 Global 的后端。Super 使用 `multi.super.agent.backend.key_name` 或启动 profile，Sub 使用 `multi.sub.agent.backend.key_name`。省略的 Agent 字段继承父级设置。`--max-subagents` 范围为 1—128；`multi.global.policy.max_parallel_supers` 控制 Super 并发。

CLI 模型执行使用经认证的会话 MCP 端点。`--mcp-server` 另外为独立启动的客户端开放工具服务。执行前须准备所选 CLI 的模型连接或登录配置。

`make multi` 的 `MULTI_*` 变量见 `make multi_help`。`MULTI_DUT` 与 `MULTI_TASK_WORKFLOW` 指定首个任务；`MULTI_WORKFLOW` 只限制可选工作流目录。`MULTI_UI=--human` 选择 Console，`MULTI_OVERRIDES` 传递配置覆盖；可用 `make -n multi ...` 预览完整命令。工作流目录、profile、界面导航和产物管理见 [Global Agent](13_global_agent.md)。

## 架构与职责

```mermaid
flowchart TB
    U[用户 · TUI / Console / CLI 任务] --> A[Global：自然语言与工作流编排]
    A -->|ListDUTs / ListWorkflows| D[DUT 来源与工作流目录]
    A -->|StartSuper| P[Master：查找、续跑或准备工作区]
    P --> S[Super AgentSession]
    S -->|经校验的工作流结果| A
    S -->|SubAgentTool：规划与选角色| Q[MultiAgentService：队列 · 依赖 · 并发 · 预算]
    Q --> W[Sub AgentSession × N]
    S --> F[同一个 get_backend 工厂与执行契约]
    W --> F
    F --> L[LangChain backend：独立模型图与消息]
    F --> C[外部 backend：独立 CLI 进程与会话]
    L --> T[绑定会话身份的受限工具]
    C <-->|MCP| E[应用注入的会话专属端点]
    E --> T
    T --> R[SubmitTaskResult · 等待执行收拢]
    R --> G[StageDriver + 原 StageManager / Checker]
    G -->|验收结果唤醒| S
```

- `core/agent/session.py` 组合 owner 和 backend，统一执行轮次；复用唯一 StageManager，不重复准备工作区。
- `core/multi_agent/global_agent` 管理工作流目录、启动契约与结果验收；应用和 runtime 负责 Super 进程的生命周期。
- `core/multi_agent/super_agent` 管理阶段授权、角色、Sub 任务、队列、依赖和预算；不启动 CLI、不直接访问 LangChain 图。
- `core/multi_agent/mode.py` 统一解析公开模式与内部角色。
- `AgentBackendBase` 提供 `run_turn / cancel / wait_idle / close` 和能力声明。一次只执行一轮，取消通知不等于实际退出。
- LangChain backend 管理模型图、中间件、上下文与模型取消；`UCAgentCmdLineBackend` 管理 argv、进程组、私有文件与端点生命周期。CLI 的启动、恢复、MCP 配置和公开事件字段由 YAML/模板声明；新增 CLI 无需新增 Python 后端类。
- `launcher` 注入端点工厂，`interfaces/server/worker_mcp.py` 实现传输，runtime 管理统一退出；core 不反向导入外层包。

六个 CLI 共用 `UCAgentCmdLineBackend`。每个客户端在 `ucagent/core/backends/assets` 中对应一份 `config_<client>.yaml`，声明启动、续接与认证 MCP 接入方式。

支持这些设置的客户端从 `common.agent.cli_backend.context_size` 和 `common.agent.openai.max_tokens` 读取上下文窗口和输出上限。两项分别默认读取可选环境变量 `OPENAI_CONTEXT_SIZE` 和 `OPENAI_OUTPUT_SIZE`。Codex 的输出上限由模型服务控制。自定义服务需要支持客户端使用的协议，Codex 使用 Responses API，Claude 使用 Anthropic Messages API。

## 配置与角色

把以下配置写入 `--config` 指定的文件，Global 启动 Super 时会使用该文件。需要给某个 Super 单独指定文件时，可设置 `multi.global.launch_profiles.<name>.config`，也可用 `multi.global.policy.target_configs.<workflow>` 为工作流指定优先级更高的文件。

```yaml
runtime_options:
  agent_mode: multi
common:
  agent:
    backend:
      key_name: opencode
multi:
  global:
    policy: {}
    launch_profiles:
      standard:
        super:
          agent:
            backend:
              key_name: codex
          delegation:
            max_subagents: 2
  super:
    delegation:
      default_role: analyst
      delegation_scope: auto
      stage_roles:
        review: reviewer
      limits:
        supervisor_backend_turns: 0
        worker_backend_turns: 0
        supervisor_model_rounds: 0
        worker_model_rounds: 0
        supervisor_tool_calls: 0
        worker_tool_calls: 0
        supervisor_timeout_seconds: 0
        worker_timeout_seconds: 0
        planning_revisions: 0
        tool_error_streak: 8
        backend_error_streak: 3
        task_max_attempts: 2
  sub:
    roles:
      analyst:
        system: 根据授权任务生成产物并提交结果。
        allowed_tools:
        - ReadTextFile
        - EditTextFile
        agent:
          backend:
            key_name: langchain
      reviewer:
        system_file: prompts/reviewer.md
        allowed_tools:
        - ReadTextFile
        - EditTextFile
vmanager:
  checker_repeat_failures: 8
```

用 `multi.sub.roles.<role>.agent.backend.key_name` 为 Sub 角色选择后端。提示词来源可选 `system` 或相对任务工作区的 `system_file`。角色选择顺序为任务 `role` → `stage_roles` → `default_role`。

累计工具调用、模型轮次、后端轮次、规划次数和 Super/Sub 总时长都是可选保险丝，`0` 表示关闭。连续工具错误、后端错误及相同 Checker 诊断达到阈值后会停止本次执行并显示异常类别与计数。自动工作流中的 Sub 工具错误或重复 Checker 诊断，当前阶段每类有一次自动补救机会。框架保留原有额度和已验收步骤，在下一次规划时向 Super 提供失败证据，或补交已完成子树的结果。补救后同类问题再次触发停止时，等待操作员处理。`task_max_attempts` 限制同一逻辑工作目标的累计执行次数，换计划名或重启不会清零；耗尽后由操作员追加。单次工具调用自身的超时仍按工具配置生效。

工具权限取角色白名单与工作流工具交集，生命周期工具由框架绑定身份。Super 仅有规划/状态和有限只读工具；Sub 不能再委派或全局跳阶段。每个 Sub 都有独立工具对象、backend、会话及取消状态。

Global 启动外部 CLI Super 时会关闭内部 embedding 工具。阶段 LLM 辅助审核由 StageManager 使用 `vmanager.llm_suggestion` 单独配置。

最小三层启动配置见 [multi-agent.yaml](../../examples/multi-agent.yaml)。阶段和验收条件由选定的插件工作流提供。

### 参数归属、继承和覆盖

| 配置位置 | 字段及职责 |
| --- | --- |
| `common.agent` | backend 定义、`model_type`、`connection`、各 provider、`embed`、`cli_backend`、`conversation_summary`、`rate_limiter`、`langfuse`、`cmd_timeout`、`call_time_out`、工具心跳限制、`session`、`loop_settings`、`recursion_limit` |
| `single.agent` | 公共 Agent 字段在 single 中的局部覆盖 |
| `single.direct` | `interaction_mode`、`force_todo`、`use_todo_tools`、`autonomous_stage_work`、`max_stalled_rounds` |
| `single.launch` / `multi.global.launch` / `multi.super.launch` | `no_embed_tools`、`loop`、`loop_msg`、`exit_on_completion` |
| `multi.global` | `agent`；发现、资源和并发策略 `policy`；启动模板 `launch_profiles`；`prompts` |
| `multi.super` | `agent`；并发、角色选择、执行额度和任务契约 `delegation`；`prompts` |
| `multi.sub` | `agent`、`roles`、`prompts`；每个角色可声明 `agent` 局部覆盖、提示词、工具白名单和自定义命令 |

`stage`、`mission`、`tools`、`skill`、文件权限、模板及应用 `runtime_options` 仍属于工作流。服务地址、TUI 布局和 Master 启动表单属于宿主，均不作为 Agent 公共字段继承。`vmanager.checker_repeat_failures` 属于共享阶段验收引擎。

文件加载顺序保持：包默认 → 用户配置 → 语言 → 所选工作流 → 工作区配置 → 显式配置文件 → 启动覆盖。每个作用域保留来源层次及覆盖顺序，再按字段解析作用域：

- single：`common.agent` → `single.agent`。
- Global：`common.agent` → `multi.global.agent`。
- Super：继承的公共默认 → 自身工作流/配置对公共字段的明确声明 → 父 Global 的明确覆盖 → `multi.super.agent` → profile 的 Super 覆盖 → 针对该作用域的显式启动覆盖。
- Sub：Super 的公共设置 → 父级明确覆盖 → `multi.sub.agent` → `roles.<name>.agent`。

跨文件启动时，父级公共配置提供默认值；子任务在工作流、工作区、配置文件或 CLI 中明确声明的公共字段可以覆盖这些默认值，框架自带默认不会重置已继承值。随后按顺序叠加父层及当前层的专属覆盖。每个实例使用独立副本。字段缺省表示继承，明确的 `false`、`0`、空列表保留各自含义；字典递归合并，列表整体替换。`connection` 中的空值/null 表示继承；要明确清空连接值，使用对应 provider 的字段。连接简写在所属作用域的每个来源层应用；同一来源同时声明简写与 provider 原生字段时，原生字段优先。后加载文件或后续启动覆盖可以通过任一种写法覆盖前层的值。父级声明的 Super/Sub 设置、角色、提示词、delegation 与 launch 也会传入独立子配置；子配置中的同作用域声明继续按加载顺序覆盖。

`no_embed_tools: null` 保留启动入口的默认行为：single CLI 关闭内部 embedding 工具，multi 按 backend 能力选择，直接 Python 构造保留 embedding 工具。显式 `true` / `false` 优先。Global 的 `launch.loop_msg` 可触发初始请求，但显式 `launch.loop: false` 或 `--no-loop` 优先。YAML 与 CLI 的 `exit_on_completion` 使用相同的默认界面选择逻辑。启动和 ToDo 开关未传入时继承对应作用域配置；`--no-*` 可以明确关闭配置中已启用的选项。

`common.agent.recursion_limit` 控制 LangChain 单次图执行的递归预算，默认 100000。Sub 不消费顶层执行循环的 `loop_settings` 或 embedding 工具配置；禁止在 `multi.sub.agent` 和角色覆盖中显式声明这两项，Sub 的执行预算由 Super 的 delegation 控制。继承的公共值在配置解释中标为不适用。

| Agent | 模型名 | API 地址 | API 密钥 |
| --- | --- | --- | --- |
| single | `SINGLE_MODEL_NAME` | `SINGLE_API_BASE` | `SINGLE_API_KEY` |
| Global | `GLOBAL_MODEL_NAME` | `GLOBAL_API_BASE` | `GLOBAL_API_KEY` |
| Super | `SUPER_MODEL_NAME` | `SUPER_API_BASE` | `SUPER_API_KEY` |
| Sub | `SUB_MODEL_NAME` | `SUB_API_BASE` | `SUB_API_KEY` |

这些变量向对应作用域的 `agent.connection` 提供默认值；公共连接位于 `common.agent.openai`、`anthropic`、`google_genai`。环境替换发生在 YAML 加载时。例如 `export UC_ENV_CMD_BACKEND_EX_ARGS="-m deepseek-flash"` 给包配置的 `common.agent.cli_backend.extra_args` 赋值，后层配置或作用域仍可覆盖。某个 backend 的 `backend.<name>.args.extra_args` 优先于该 Agent 的通用 CLI 参数。

```bash
ucagent ./workspace DUT --agent-mode single --override single.agent.cmd_timeout=1800
ucagent ./project --agent-mode multi --override multi.super.agent.backend.key_name=codex --override multi.sub.agent.call_time_out=900
ucagent ./project --agent-mode multi --explain-config sub
```

`--explain-config [single|global|super|sub]` 只加载配置，不创建 Agent 运行资源或启动模型；输出最终执行字段、适用范围、作用域和来源文件，并展示当前层的 launch、direct/policy/delegation 及角色覆盖；密钥、消息正文及任意 backend/provider 参数脱敏。省略作用域时查看当前 Agent。该命令查看当前所选配置；尚未选择的子任务 workflow/profile 覆盖不在预览内。Python 调用方可从 `ucagent` 导入 `resolve_agent_config(cfg, scope)` 和 `explain_agent_config(cfg, scope)`；运行时代码统一读取 `cfg.agent`。

## 规划、连续执行与验收

<a id="role-tool-matrix"></a>

### 角色工具矩阵

| 调用者 | `Check` | `Complete` | `CompleteSubStage` | `SubmitTaskResult` |
| --- | --- | --- | --- | --- |
| single Agent | 检查当前阶段，可推进批次 | 最终验收并推进阶段 | 不提供 | 不提供 |
| multi Global / Super | 不作为模型业务工具提供 | 不作为模型业务工具提供 | 不提供 | 不提供 |
| multi 单阶段 Sub | 同一 Sub 连续检查所有批次 | 不提供 | 不提供 | 检查及收尾证据就绪后显式提交 |
| multi 子树 Sub | 检查授权的当前子阶段 | 不提供 | 用最新 `step_token` 验收并推进当前子阶段 | 授权子阶段全部完成后显式提交 |
| multi 文件任务 Sub | 不提供 | 不提供 | 不提供 | 按输入/输出契约提交 |

`Check` 不自动提交。`SubmitTaskResult` 成功只表示已提交、等待执行退出和验收，不表示阶段完成。框架在所有写入者停止后复核产物，再执行适用的根阶段门禁；纯分组节点不追加父 Checker。开发者状态机与所有权见 [多 Agent 开发架构](../03_develop/12_multi_agent_architecture.md)。

Super 必须真实调用模型，通过 `SubAgentTool` 提交计划。框架不会自行分析生成替代计划。提交后收拢当前执行，等待任务验收事件再唤醒 Super；等待期间不轮询模型。普通文字回复会在同一会话与原预算内续跑，不能当作业务完成。`PauseWorkflow` 按问题类别暂停；恢复动作与预算规则见下文。普通聊天不会重新进入规划循环。

```json
{"plan_id":"stage-one","scope":"auto","tasks":[{"id":"work","instruction":"完成当前授权阶段","role":"analyst"}]}
```

Sub 的实际 ID 由框架在接受计划时分配，格式为 `stage-NNN-<阶段名>-sub-NNN`，例如 `stage-003-build-dut-sub-002`。阶段编号是当前工作流展开后的阶段索引加 1；阶段名来自工作流定义，转为小写并将非英数字分隔符归一为 `-`，最多 40 字符，无可用英文/数字时用 `task`。末尾编号是该 Super 工作区内、该阶段累计派发的 Sub 序号，从 `001` 开始；入队即分配，即使之后因预算未启动或被取消也不回收编号。子树委派使用起始阶段的编号和名称，推进子阶段不改 ID；同一 Sub 的内部重试保留 ID，新计划派发或恢复时新建的收尾 Sub 使用下一编号。计数随现有 checkpoint 保存，重开 Super 不归零；不同 Super 通过各自 `task_id` 区分。

`tasks[].id` 是计划内的依赖引用名，可由模型填写，省略时仍补为 `sub-01`、`sub-02`；它不再决定实际 Sub ID。`depends_on` 仍引用这些局部名称。提交结果和 `TaskStatus` 的 `tasks[].task_id` 返回实际 Sub ID，`task_ref` / `plan_id` 标明原引用，`plans[plan_id].task_refs` 返回引用到实际 ID 的映射；不要再拼接 `plan_id/id`。标准 Agent 快照和事件使用相同值作为 `worker_id`，其中 `task_id` 继续表示父 Super。界面与消息使用实际 ID；执行内部文件存于 `.ucagent/multi_agent/<session>/<Sub ID>/<attempt>/`，业务文件仍留在原工作区。

托管 MCP 提交需带 `CurrentTips.planning_token`。每次规划只有一个有效 token，迟到调用和重复派发不能越过当前授权。

- `auto/subtree`：一个 Sub 连续完成 3.1→3.2→…；用当前 `step_token` 调用 `CompleteSubStage`。子阶段完成或普通文字结束不会创建新任务尝试。过早 `SubmitTaskResult` 返回 `SUBSTAGES_REMAIN`，继续当前会话修复。
- `stage`：只处理当前步骤；分批阶段由同一个 Sub 通过 `Check` 连续完成全部批次，补齐 Skill 证据与日志后提交。对子树缩小 scope 必须说明 `scope_reason`。
- `task`：独立文件任务，可并行；必须声明具体 inputs/outputs，输出不重叠，依赖无环，输入生产者是显式依赖。不开放 Check、阶段日志和 Skill 完成工具。已有产物契约及最终阶段 Checker 仍执行。

`auto/stage/subtree` 委派继承工作流的 `write_dirs / un_write_dirs`；`inputs` 表示必须存在的输入，不会额外冻结工作流允许修改的文件。`outputs` 可省略或只列出部分产物，不会缩小这些委派的写入范围；产物仍由阶段 Checker 验收。例如，后续阶段可继续编辑作为输入的 API 文件，无须重复将其声明为输出。工作流禁止修改的输入仍受写入检查及结束时的内容校验保护。

`scope=task` 拆分任务必须声明具体输出，且只能写入这些输出；`inputs` 中未同时列入 `outputs` 的文件只读，需要原地修改时将同一路径列入两者。同任务的原地更新不需要自依赖；其他任务生产的输入仍必须声明依赖。Sub 的 `CurrentTips.file_access` 返回文件工具实际采用的权限；拆分任务可创建其输出所需的父目录，但不能写入未分配的其他文件。隔离任务回传已有文件时保留其原有权限。

队列不截断超额任务。A/B 通过产物验收后才能解锁依赖它们的 C。构造中、执行中、已提交但未退出、取消但未退出都占 Sub 名额。Super 不占该名额。重试、重新规划、换 plan/task ID 不能刷新同一逻辑任务的累计预算或绝对时限。

**Check 由独占 Sub 发起；子阶段通过 CompleteSubStage 完成；授权根阶段的最终 Complete 由框架在所有 Sub 退出后执行。** 这些操作始终经过同一个 StageDriver、StageManager 和 Checker。纯分组节点不追加父 Checker。Skill、人工审核、BatchTask 和签名证据门槛保持有效。`SubmitTaskResult` 或进程零退出码都不代表验收通过。最后一个子阶段推进完但尚未提交的超时任务也不能让工作流成功结束。

Sub 不暴露 `Complete`。`Check` 负责检查和批次推进，不自动提交；`CompleteSubStage` 保持最新 `step_token` 授权，仅推进子树当前步骤。单阶段必须先让全部批次通过 `Check`，再完成所需 Skill 登记和阶段日志，最后显式调用 `SubmitTaskResult`。`CurrentTips.submission` 和 `Check` 返回可提交状态与下一步；检查未通过、批次未完成或缺少收尾证据时，`ready` 提交被拒绝，当前 Sub 保持活动。业务修改或可能改变结果的工具调用会使此前的提交检查凭据失效，须再次 `Check`。文件拆分任务仍按产物契约提交；无法继续时仍可用 `needs_attention` 汇报。

正常批次推进不会返回 Super 重新规划。批次推进后发生真实执行异常时，恢复计划使用最新批次状态，不重放已完成批次。最终验收仍在 Sub 退出后执行，提交成功只表示等待验收。阶段完成后的自动摘要/清空继续停用，阈值摘要和手动摘要保持原行为。

## 外部执行、取消与输出

会话资料位于 `.ucagent/multi_agent/<session>/super/` 或 `.ucagent/multi_agent/<session>/<sub-id>/<attempt>/`。每个 CLI 独立 prompt、stdout/stderr、MCP URL/凭据和进程组。业务 cwd 不等于会话目录：独占任务使用真实工作区；并行文件任务使用声明输入/已有输出的私有副本，退出后验证并发布声明产物。

所有 CLI 共用 `UCAgentCmdLineBackend`，通过以下配置描述外部程序，不新增品牌专属 Python 文件：

| 配置 | 含义 |
| --- | --- |
| `executable / argv / new_args / resume_args` | 可执行文件、公共参数、新会话参数、续接参数；始终以 argv 执行，不经过 shell |
| `files / env` | 会话目录内的私有配置文件与进程环境；支持 MCP URL、凭据环境变量和角色工具名 |
| `startup_bash_cmd` | `cfg_bash_enable: true` 时，在 Global 或 Super 启动期间为每个选用的 backend 执行一次。多个 Sub 角色选用同一个 backend 时共享这次初始化 |
| `pre_bash_cmd / cfg_bash_cmd / cfg_bash_enable` | 首次准备会话时，在渲染 `files` 前执行 `pre_bash_cmd`。`cfg_bash_enable: true` 时在渲染后执行 `cfg_bash_cmd` |
| `output.format / output.events` | 可选的 JSONL 字段映射：正文、会话 ID、结束、错误、用量；原始字典不进入消息日志 |
| `inspect / validate` | 可选的 JSON 配置探测与验证。文件模板可以使用 `inspect` 的结果 |
| `version / versions` | 按客户端主版本选择启动参数、配置模板和输出映射。OpenCode 默认自动检测 V1 或 V2，可用 `--override common.agent.backend.opencode.args.version=2` 指定版本 |
| `common.agent.session.yield_timeout_seconds` | 已接收工具响应后，最多等多久让 CLI 保存上下文，默认 5 秒；主动取消不等待 |

客户端 YAML 中的 `output` 对应其启动参数选择的 stdout 协议。客户端的事件名和字段路径由该 YAML 声明。用 `reasoning` 指定公开推理事件的文本字段路径。通用附加参数在 `setting.yaml` 的 `common.agent.cli_backend` 下配置，可在 `common.agent.backend.<name>.args` 中为某个客户端覆盖。

参数和文件使用 Jinja 模板，可引用 `workspace / session_dir / prompt_file / session_id / mcp_url / server_name / tools / managed`。MCP token 通过 `UCAGENT_WORKER_MCP_TOKEN` 提供给子进程。`files` 渲染到私有会话目录。新 CLI 可在用户配置中直接声明这些字段和内联模板。

共享 CLI 后端统一使用短服务名 `ucagent_<12位标识>`；内部会话 ID 和私有目录仍使用完整标识，新建与续接使用相同服务名，UCAgent 工具名保持原样。所有内置及自定义 CLI 自动执行同一套命名检查，无需 YAML 配置：工具名必须非空、唯一且仅含 ASCII 字母、数字、下划线或连字符，按 `mcp__服务名__工具名` 计算的完整名称不得超过 64 个字符（当前服务名前缀为工具名保留 37 个字符）。该统一预算也覆盖现有的较短调用名格式。检查在客户端版本探测、会话配置脚本和模型启动之前执行；失败时明确报告工具名和约束，阻止不兼容名称进入客户端。

内置客户端通过 `{% include 'templates/kilo.json.j2' %}` 这样的引用加载配置模板。引用路径相对于 `ucagent/core/backends/assets`，`files` 的键指定渲染后的文件名。

在 `common.agent.backend.<name>.args` 设置脚本列表。`startup_bash_cmd` 在启动方的工作区执行，可用 `{CWD}` 和 `{ASSETS}`。每个独立启动的 Super 会初始化自身及其 Sub 角色选用的后端。会话脚本在当前 Agent 的工作区执行，还可用 `{PORT}` 和 `$UCAGENT_WORKER_SESSION_DIR`。脚本失败时，框架会在 CLI 启动模型前报告失败的命令位置。

启动时加 `--override common.agent.backend.codex.args.cfg_bash_enable=True` 可启用 Codex 的 home 配置部署。内置脚本在 `CODEX_HOME` 或 `~/.codex` 下缺少 `config.toml` 时创建基础配置。各会话的模型和 MCP 选项通过各自的启动参数提供。可以通过 `common.agent.backend.codex.args.startup_bash_cmd` 替换部署命令。

```yaml
common:
  agent:
    backend:
      key_name: client_a
      client_a:
        clss: ucagent.core.backends.UCAgentCmdLineBackend
        args:
          executable: cli-a
          argv: ["{{ executable }}", --config, "{{ session_dir }}/mcp.json"]
          new_args: [run, --json]
          resume_args: [run, --json, --session, "{{ session_id }}"]
          files:
            mcp.json: |
              {"mcpServers":{"ucagent":{"url":{{ mcp_url | tojson }},"headers":{"Authorization":"Bearer {env:UCAGENT_WORKER_MCP_TOKEN}"}}}}
          output:
            format: jsonl
            events:
              - {match: {event: start}, session: conversation}
              - {match: {event: message}, text: body.text}
              - {match: {event: done}, done: true}
```

上例是接口示意；命令参数、MCP 配置格式、凭据替换语法和事件字段应按目标 CLI 填写。MCP 统一工具调用，不统一 CLI 的启动与恢复参数。提示词默认经 stdin 传入，同时提供 `prompt_file`。支持纯文本 CLI，无需实现 JSONL；这类客户端可通过 `session_dir` 内独立的历史存储及 `resume_args` 续接，不能在共享目录中无隔离地使用“最近会话”。缺少续接配置或需要的 session ID 时明确报错，不创建替代会话冒充恢复。

内置客户端配置限制该会话可用的原生工具与 MCP 权限。端点按工作流或角色发布工具。调整自定义客户端配置时，应以实际 CLI 版本校验权限。

提交后先等 MCP 响应收拢，再让通用 CLI 后端结束本轮；CLI 取消作用于其进程组。实际模型请求、子进程、在途工具未退出时继续显示 pending，不提前释放资源。Console 的退出宽限与强退见[运行控制](10_runtime_control.md)。

默认 `log/ucagent-log.log` 记录调度事件，`log/ucagent-msg.log` 记录消息；可用 `--log-file/--msg-file` 覆盖。事件关联 backend/session/task/attempt。消息沿用现有 text 正文过滤，外部事件原始字典不灌入模型或消息正文；未知 CLI 事件留在私有 stdout。必要的 planning_token/step_token 保留在实际协议中。

`TaskStatus` 提供累计 backend 轮次、受管工具次数与剩余时间。CLI 不可观测的内部模型轮次显示 null，不伪造为 0。`SubAgentTool.call_count` 是实际工具调用数，worker 数量另看 `metrics.worker_starts`。

LangChain Super/Sub 的 Langfuse callback 独立、共享同一个 run/session 关联，收拢后再关闭共享客户端；保留 HTTP 客户端隔离及非法工具 JSON 在原会话修复的行为。CLI 只记录能取得的公开文本、工具事件及用量，不能仅凭 MCP 获取它的完整内部模型上下文。

## 验收边界

自动化测试覆盖两种三层启动入口、独立子进程和 MCP 传输、真实 Checker 与产物回执、结果返回 Global 后退出，以及 Super/Sub 的依赖调度、连续子阶段和取消。端到端进程测试使用离线 CLI 决策脚本，不能替代真实模型或实际 Adder/EDA 验证。

Sub 队列重启恢复、嵌套 Sub 和 multi 与 Master 联用尚不支持。

跨工作流串联由 Global 在上游验收后创建后续 Super，见[工作流接力](12_workflow_handoff.md)。


## 分类处理、暂停与恢复

Super 可以在规划时调用 `ReportStageIssue`，把疑似阶段定义、Checker 或验收约定的问题连同证据和建议发给 Global。Global 在 `AgentStatus.stage_issues` 查看记录。上报后，Super 可以继续派发，也可以在确需外部决定时另行调用 `PauseWorkflow`。

处理策略按问题类别定义，不匹配具体工具名或错误字符串：

| 类别 | 统一措施 | 恢复条件 |
| --- | --- | --- |
| `repairable` 可修复失败 | 失败及 Checker 反馈返回 Super，在原预算内重新规划 | 新执行通过验收 |
| `capability` 能力不匹配 | 核对实际授权工具声明的能力；条件已满足时要求继续使用可用能力 | 缺失条件重新检查通过 |
| `environment` 环境或输入缺失 | 展示未满足条件和具体处理动作 | 可验证条件检查通过；未验证项仍明确标注 |
| `input` 用户决定 | 保留现场并提出具体问题 | 收到回复 |
| `review` 人工审核 | 使用原有审核入口和版本校验 | 审核通过，普通回复不能替代审核 |
| `budget` 执行额度耗尽 | 暂停，展示累计消耗和追加建议 | 操作员明确追加对应额度 |
| `operator` 主动暂停 | 收拢执行，保留文件与进度 | 操作员继续 |

Sub 使用 `SubmitTaskResult(status="needs_attention", summary=..., issue=...)` 报告未完成工作。
`issue` 包含 `kind`、`summary`、`next_action`，以及可选的 `conditions`、`evidence_ids`。实际调用证据由运行时生成；无法验证的判断标为 Agent 报告，不将模型文字当作权限或环境故障的证明。`ready` 仍需阶段 Checker 验收。

```json
{
  "status": "needs_attention",
  "summary": "必需输入尚未提供，其他已完成工作保留",
  "issue": {
    "kind": "environment",
    "summary": "缺少 inputs/requirements.md",
    "next_action": "提供该输入，然后重新检查并继续",
    "conditions": [{"kind": "file_exists", "value": "inputs/requirements.md"}],
    "evidence_ids": []
  }
}
```

内置条件检查包括 `file_exists`、`file_writable`（工作区写策略）、`tool_available`、`capability_available`。条件的 `value` 分别为工作区相对文件路径、工具名或能力名。工具可声明 `capabilities`；Sub 的 `CurrentTips` 返回实际可用的能力与工具。可信扩展可通过 `service.requirement_checks.register(name, check)` 注册只读条件检查，回调接收 `(service, record, value)` 并返回布尔值；未知检查显示“尚未核实”，不执行任意检查命令。

Super 的输入语义分开：

- 普通文本或 `MessageSuper`：补充指导，在下一次规划边界送达，不自动恢复暂停任务。
- `chat "问题"`：只读讨论；不提交计划、不改变暂停原因、不消耗阶段规划次数。单次模型调用仍受执行时间和调用次数限制。
- TUI 状态卡的 `Resume`（继续）、`Reply`（回复）、`Add budget`（追加额度）、`Review`（审核）：提交对应操作；也可使用 `/resume`、`/reply 回复内容`、`/budget`。
- Console 的 `workflow_recovery`：读取当前问题、额度与可用操作；`workflow_recover` 接收结构化恢复请求。例如：

```text
workflow_recover {"issue_id":"从当前状态读取的ID","action":"grant","grant":{"planning_revisions":3,"worker_tool_calls":100},"message":"按补充要求继续"}
```

追加额度作用于当前阶段或具体逻辑任务；消耗不清零，历史追加保留。重新命名计划不能刷新预算。人工等待不消耗 Sub 的执行时限，工具自身超时仍有效。重复提交同一个恢复请求只启动一次；旧问题 ID 不能恢复新问题。恢复前必须等待旧执行退出，不能同时写入同一任务。

暂停后保留工作区和已验收进度。直接继续和重启后继续使用相同的文件变化判断：声明的输入、产物未变时继续原阶段；仅当前阶段文件变化时在当前阶段重新检查；已完成阶段的文件变化时，从最早受影响阶段重新验收，清除该阶段及后续阶段的旧审核、读取和 Skill 完成证据。现有文件和批次进度保留，由原 Checker 核对后继续。恢复结果说明变化文件和重新验收的起点；文件无法读取时保持暂停并指出修复动作。重启恢复已进入阶段时不重复执行阶段进入命令和钩子，Checker 在文件比较后恢复运行状态。Global 的 `ContinueSuper` 自动处理原进程恢复或原工作区重新启动。

Super 的预算、人工待办和指导持久化在原工作区；重新启动会恢复这些状态，不会自动批准审核或重置额度。Global 与 Web 共用 Master 的启动、队列、relaunch、日志与结果历史；TUI 的布局、页面和交互不变。默认会话和续跑规则见 [Global Agent](13_global_agent.md)。


### 计划与指导历史

`TaskStatus()` 返回当前保留的计划；指定 `plan_id` 仍可读取归档计划。`TaskHistory(kind="plans"|"workers"|"instructions"|"recovery", after="", limit=20)` 分页查询历史，返回 `cursor/has_more`；用 `entry_id` 读取完整记录。规划上下文仅携带近期指导的有界摘录，`truncated=true` 时应先读取完整指导再行动。归档不会重置累计预算，当前恢复事项引用的 Worker 不会提前释放。存储与停机导入说明见 [开发架构](../03_develop/12_multi_agent_architecture.md#历史存储与资源边界)。
