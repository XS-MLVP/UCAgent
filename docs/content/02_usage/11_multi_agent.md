
# Multi 执行模式与 Super / Sub 委派

`multi` 让一个 Super 负责一条工作流，并按阶段委派 Sub。`single` 由一个 Agent 运行这条工作流。两者均可直接提交，也可由 Global 根据对话安排。

## 启动 Multi 工作流

在源码仓库中任选一条命令提交 Adder 验证。每次提交都会新建一个任务。

```bash
ucagent run examples/Adder --app toffee-ut:ut \
  --multi --backend opencode --max-subs 2 --ui tui --loop

make test_multi_Adder BACKEND=opencode
```

Master 准备[任务工作区](15_workspaces.md)并启动 Super。空工作区中的首个任务使用 `workspace/task-1@Adder@toffee-ut@ut/`。`--output` 选择工作流产物目录。通过 [Web Launch](07_web_master.md) 提交时，选择 Multi 和启动 Profile 后确认。需要对话选型或跨工作流交付时，可以在终端开启 [Global](13_global_agent.md)。

直接启动 Multi 或接入 Super 时，TUI 以 Super 为根页。从 Sub 返回所属 Super，再关闭界面回到 Super Console。用 `ucagent attach task-1 --root workspace --sub ID` 可直接进入指定 Sub。在 Super Console 输入 `q` 保留 Super 和 Sub，输入 `stop` 请求它们一起收尾。

直接启动 Multi 时，`--backend` 选择 Super 后端，Sub 后端由 `multi.sub.agent` 设置。`--max-subs` 可设为 1–128。每个外部 CLI 需准备好模型连接或登录凭据，通过带认证的会话专属 MCP 端点调用工具。`--mcp full` 可另外为独立启动的客户端开放工具服务。

## 架构与职责

```mermaid
flowchart TB
    U[用户 · TUI / Console / CLI 任务] --> A[Global：自然语言与工作流编排]
    A -->|ListDUTs / ListWorkflows| D[DUT 来源与工作流目录]
    A -->|StartWorkflowTask| P[Master：查找、续跑或准备工作区]
    U -->|CLI / Web| P
    P --> I[Single AgentSession]
    P --> S[Super AgentSession]
    P -->|任务状态和已验收结果| A
    I -->|提交回执| P
    S -->|提交回执| P
    S -->|SubAgentTool：规划与选择 profile| Q[MultiAgentService：队列 · 依赖 · 并发 · 预算]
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

- `core/agent/session.py` 组合 owner 和 backend 来统一执行轮次，并复用唯一 StageManager，避免重复准备工作区。
- `core/task` 定义目录、启动参数和回执。`core/orchestration` 负责可选的 Global 编排。Master 管理 Single 与 Super 进程并验收两者的结果。
- `core/multi_agent/super_agent` 管理阶段授权、profile、Sub 任务队列、依赖与预算，不直接启动 CLI 或访问 LangChain 图。
- `core/agent/mode.py` 统一解析公开运行模式与内部角色。
- `AgentBackendBase` 统一提供 `run_turn / cancel / wait_idle / close` 和能力声明：每次只运行一轮，收到取消通知后后台会等待实际进程退出。
- LangChain backend 管理模型图、中间件、上下文与模型取消；`UCAgentCmdLineBackend` 管理 argv、进程组、私有文件与端点生命周期。CLI 的启动、恢复、MCP 配置和公开事件字段由 YAML/模板声明，接入新 CLI 无需编写新的 Python 后端类。
- `launcher` 负责注入端点工厂，`interfaces/server/sub_mcp.py` 负责传输，`runtime` 负责统一退出；core 层不依赖外层包。

六个内置 CLI 共用 `UCAgentCmdLineBackend`，每个客户端在 `ucagent/core/backends/assets` 下通过对应的 `config_<client>.yaml` 声明启动、续接和认证 MCP 接入方式。

支持相应设置的客户端会从 `common.agent.cli_backend.context_size` 和 `common.agent.openai.max_tokens` 读取上下文窗口和输出上限（默认分别读取可选环境变量 `OPENAI_CONTEXT_SIZE` 和 `OPENAI_OUTPUT_SIZE`；Codex 的输出上限由模型服务侧控制）。自定义服务需匹配客户端协议：Codex 使用 Responses API，Claude 使用 Anthropic Messages API。

## 配置与 Sub profile

将以下设置写入 `--config` 指定的文件。直接启动 Multi 会读取 `multi.super` 和 `multi.sub`。Web Multi 或 Global 选用的 `management.profiles` 还可覆盖 Super 设置。

```yaml
runtime_options:
  agent_mode: multi
common:
  agent:
    backend:
      key_name: opencode
management:
  profiles:
    standard:
      super:
        agent:
          backend:
            key_name: codex
        delegation:
          max_parallel_subs: 2
multi:
  super:
    delegation:
      default_profile: analyst
      delegation_scope: auto
      stage_profiles:
        review: reviewer
      limits:
        super_backend_turns: 0
        sub_backend_turns: 0
        super_model_rounds: 0
        sub_model_rounds: 0
        super_tool_calls: 0
        sub_tool_calls: 0
        super_timeout_seconds: 0
        sub_timeout_seconds: 0
        planning_revisions: 0
        tool_error_streak: 8
        backend_error_streak: 3
        task_max_attempts: 2
  sub:
    profiles:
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

`agent_role` 区分 `single`、`super`、`sub` 和编排会话 `global`；Sub 的能力配置通过 `profile` 声明，可用 `ListSubProfiles` 查看。运行时标识使用 `sub_id`，单次执行尝试编号为 `sub_attempt`，计划内的依赖引用名使用 `task_ref`。

为 Sub profile 选择后端时，在 `multi.sub.profiles.<profile>.agent.backend.key_name` 中指定；提示词可在 `system`（内联文本）或 `system_file`（相对任务工作区的路径）之间二选一。运行时按任务指定的 `profile` → `stage_profiles` → `default_profile` 的顺序匹配。

执行限额与熔断规则如下：

- **可选安全阈值**：累计工具调用数、模型轮次、后端轮次、规划次数和 Super/Sub 总时长均可在配置中设置，`0` 表示不限制（单次工具调用的自身超时仍按工具配置生效）。
- **错误熔断与自动补救**：连续工具错误、后端错误或重复相同 Checker 诊断达到阈值时，当前执行会停止并给出异常类别和计数。在自动工作流中，当前阶段对 Sub 工具错误和重复 Checker 诊断各有一次自动补救机会——框架会保留现有额度和已验收步骤，把失败证据交给 Super 重新规划，或补交已完成子树的结果；若补救后同类问题再次触发熔断，则交由操作员处理。
- **逻辑任务重试上限**：`task_max_attempts` 限制同一逻辑目标的累计执行次数，改换计划名或重启不会清零；次数用尽后需操作员手动追加额度。

工具权限取 profile 白名单与当前工作流工具的交集，生命周期工具由框架按会话身份自动绑定：Super 拥有规划、状态查询和有限的只读工具，Sub 不具备再次委派或全局跳阶段权限。每个 Sub 拥有各自独立的工具实例、backend、会话和取消状态。

使用外部 CLI 的 Super 默认关闭内部 embedding 工具；阶段级 LLM 辅助审核由 StageManager 通过 `vmanager.llm_suggestion` 单独控制。

工作流启动配置示例见 [multi-agent.yaml](../../examples/multi-agent.yaml)，具体阶段与验收条件由选定的插件工作流提供。

### 参数归属、继承和覆盖

| 配置位置 | 字段及职责 |
| --- | --- |
| `common.agent` | backend 定义、`model_type`、`connection`、各 provider、`embed`、`cli_backend`、`conversation_summary`、`rate_limiter`、`langfuse`、`cmd_timeout`、`call_time_out`、工具心跳限制、`session`、`loop_settings`、`recursion_limit` |
| `single.agent` | 公共 Agent 字段在 single 中的局部覆盖 |
| `single.direct` | `interaction_mode`、`force_todo`、`use_todo_tools`、`autonomous_stage_work`、`max_stalled_rounds` |
| `single.execution` / `global.execution` / `multi.super.execution` | `embed_tools`、`loop`、`loop_msg`、`exit_on_completion` |
| `global` | 编排会话的 `agent`、`execution`、`prompts` 和会话限制 `policy` |
| `management.catalog` / `management.profiles` / `management.target_configs` | 共享工作流目录、启动预设和各工作流的任务文件 |
| `management` | 同根的来源目录、任务槽位、具名资源和执行上限 |
| `multi.super` | `agent`；并发、profile 选择、执行额度和任务规范 `delegation`；`prompt` |
| `multi.sub` | `agent`、`profiles`、`prompt`；每个 profile 可声明 `agent` 局部覆盖、提示词、工具白名单和自定义命令 |

工作流自身的 `stage`、`mission`、`tools`、`skill`、文件权限、模板以及应用 `runtime_options` 仍归属工作流；服务地址、TUI 布局和 Master 启动表单属于入口配置，不会作为 Agent 公共字段向下继承；`vmanager.checker_repeat_failures` 则由共享阶段验收引擎使用。

每个作用域先按[配置加载顺序](../03_develop/03_workflow.md#3-配置加载和模板变量)合并，再按角色继承。即使共享字段来自后加载的文件，更具体的角色字段仍可覆盖它。

- single：`common.agent` → `single.agent`。
- Global：`common.agent` → `global.agent`。
- Super 从 `common.agent` 继承，依次应用 `multi.super.agent`、所选启动 Profile 的 `super.agent` 和显式 Super 启动覆盖。
- Sub 从 Super 的可继承声明出发，依次应用 `multi.sub.agent` 和 `multi.sub.profiles.<name>.agent`。

字段继承和合并遵循以下规则：

- **跨文件继承**。若子任务另选配置文件，Single 继承公共设置，Multi 还继承 Super/Sub 声明。显式指定的角色覆盖只传给对应的执行器。目标工作流、工作区和配置文件可覆盖同一作用域的值。`global.agent`、`GLOBAL_*` 和 `make global GLOBAL_BACKEND=…` 只选择编排会话自身的模型或后端。要共用连接请配置 `common.agent`。
- **缺省与合并**：每个实例使用独立配置副本。省略字段表示继承，明确写入的 `false`、`0` 和空列表会生效；字典递归合并，列表整体替换。
- **连接配置**：`connection` 中的空值或 `null` 表示继承，如需明确清空连接字段请设置对应的 provider 原生字段。连接简写在所属作用域的每个来源层生效；同一来源中原生 provider 字段优先级高于简写，后加载文件或启动覆盖则两种写法均可覆盖前层。
- **子配置传递**：父级声明的 Super/Sub 设置、profile、提示词、`delegation` 与 `execution` 配置也会传递到独立子配置中，子配置内的同作用域声明继续按加载顺序覆盖。

`embed_tools: auto` 在 Single 下关闭嵌入工具，在 Global 和 Super 下按后端是否支持模型轮次决定。显式选择用 `--embed-tools on` 或 `--embed-tools off`，YAML 中写成带引号的 `"on"` 或 `"off"`。Global 的 `global.execution.loop_msg` 或 `--message` 可触发首轮对话，`global.execution.loop: false` 或 `--no-loop` 可阻止自动启动。

`common.agent.recursion_limit` 控制 LangChain 单次图执行的递归预算（默认 `100000`）。由于 Sub 的执行预算由 Super 的 delegation 控制，Sub 不会使用顶层循环的 `loop_settings` 或构造 embedding 工具，因此在 `multi.sub.agent` 和角色覆盖中不允许显式声明这两项（继承自父级的公共值在配置解释中会标为不适用）。

| Agent | 模型名 | API 地址 | API 密钥 |
| --- | --- | --- | --- |
| single | `SINGLE_MODEL_NAME` | `SINGLE_API_BASE` | `SINGLE_API_KEY` |
| Global | `GLOBAL_MODEL_NAME` | `GLOBAL_API_BASE` | `GLOBAL_API_KEY` |
| Super | `SUPER_MODEL_NAME` | `SUPER_API_BASE` | `SUPER_API_KEY` |
| Sub | `SUB_MODEL_NAME` | `SUB_API_BASE` | `SUB_API_KEY` |

以上环境变量用于填充对应作用域的 `agent.connection`（公共连接位于 `common.agent.openai`、`anthropic`、`google_genai`）。环境变量替换发生在 YAML 加载阶段：例如 `export UC_ENV_CMD_BACKEND_EX_ARGS="-m deepseek-flash"` 会设置包配置的 `common.agent.cli_backend.extra_args`，后续配置文件或作用域覆盖仍可替换它。另外，特定 backend 的 `backend.<name>.args.extra_args` 优先级高于通用的 CLI 参数。

```bash
ucagent run ./workspace/DUT --root ./workspace --single --override single.agent.cmd_timeout=1800
ucagent run examples/Adder --root ./project --multi --override multi.super.agent.backend.key_name=codex --override multi.sub.agent.call_time_out=900
ucagent config explain --role sub --root ./project
```

`ucagent config explain [PATH] [--role single|global|super|sub]` 只加载并解析配置，不创建运行时资源或启动模型：它会输出最终生效字段、适用范围、作用域和来源文件，以及当前层的 `execution`、direct/policy/delegation 和 profile 覆盖（密钥、消息正文及任意 backend/provider 参数会脱敏；省略作用域则默认查看当前 Agent；尚未选定的未来子任务 workflow/profile 不在预览范围内）。Python 调用方也可直接从 `ucagent` 导入 `resolve_agent_config(cfg, scope)` 和 `explain_agent_config(cfg, scope)`，运行时统一读取 `cfg.agent`。

## 规划、连续执行与验收

<a id="role-tool-matrix"></a>

### 角色工具矩阵

| 调用者 | `Check` | `Complete` | `CompleteSubStage` | `SubmitTaskResult` |
| --- | --- | --- | --- | --- |
| single Agent | 检查当前阶段，可推进批次 | 最终验收并推进阶段 | 不提供 | 不提供 |
| Global / Super | 不作为模型业务工具提供 | 不作为模型业务工具提供 | 不提供 | 不提供 |
| multi 单阶段 Sub | 同一 Sub 连续检查所有批次 | 不提供 | 不提供 | 检查及收尾证据就绪后显式提交 |
| multi 子树 Sub | 检查授权的当前子阶段 | 不提供 | 用最新 `step_token` 验收并推进当前子阶段 | 授权子阶段全部完成后显式提交 |
| multi 文件任务 Sub | 不提供 | 不提供 | 不提供 | 按输入/输出契约提交 |

`Check` 不会自动提交阶段；`SubmitTaskResult` 返回成功表示结果已提交、正在等待子任务退出和验收，阶段真正通过还需等所有子任务停止后由框架复核产物并执行根阶段门禁（纯分组节点不额外执行父 Checker）。状态机与所有权细节见[多 Agent 开发架构](../03_develop/12_multi_agent_architecture.md)。

Super 必须实际调用模型并通过 `SubAgentTool` 提交计划。提交后当前规划轮次结束，系统在后台等待任务验收事件再唤醒 Super（等待期间不会轮询模型）。如果模型只返回普通文字，会在同一会话和原预算内继续执行；只有通过 `SubAgentTool` 或 `PauseWorkflow` 才会结束本次规划动作。

```json
{"plan_id":"stage-one","scope":"auto","tasks":[{"task_ref":"work","instruction":"完成当前授权阶段","profile":"analyst"}]}
```

计划受理时，框架会为每个 Sub 分配实际 ID（如 `stage-003-build-dut-sub-002`），命名规则为 `stage-NNN-<阶段名>-sub-NNN`：

- **阶段编号与名称**：编号为工作流展开后的阶段索引加 1；阶段名取自工作流定义，转为小写并将非英数字字符归一为 `-`（最多 40 字符，无可用字符时回退为 `task`）。子树委派沿用起始阶段的编号和名称，推进子阶段时不改 ID。
- **累计序号**：末尾三位数字为该 Super 工作区内该阶段累计派发的 Sub 序号（从 `001` 起），入队即分配，即便后续未启动或取消也不回收；同一 Sub 内部重试沿用原 ID，新计划派发或恢复新建的收尾 Sub 使用下一序号。计数随检查点保存，重启 Super 不归零（不同 Super 以各自的 `task_id` 区分）。
- **`task_ref` 与实际 ID 映射**：`tasks[].task_ref` 是计划内的依赖引用名（省略时补为 `sub-01`、`sub-02`），供 `depends_on` 引用。提交结果与 `TaskStatus` 的 `tasks[].sub_id` 返回实际 Sub ID，`plans[plan_id].task_refs` 提供引用名到实际 ID 的映射（界面与消息统一使用实际 ID，请勿自行拼接 `plan_id/task_ref`）。内部执行文件放在 `.ucagent/sessions/<session>/<Sub ID>/<sub_attempt>/`，业务文件仍留在原工作区；标准快照与事件以 `sub_id` 标识 Sub，以 `task_id` 标识父 Super。

托管 MCP 提交需要携带 `CurrentTips.planning_token`，每次规划只有一个有效 token，避免迟到或重复调用越权派发。

三种委派 `scope` 的行为如下：

- `auto/subtree`：由一个 Sub 连续完成 3.1→3.2→…，每次用当前 `step_token` 调用 `CompleteSubStage`（完成子阶段或返回普通文字都不会新建任务尝试）。过早调用 `SubmitTaskResult` 会返回 `SUBSTAGES_REMAIN`，留在当前会话继续修复。
- `stage`：只处理当前步骤。遇到分批阶段时，由同一个 Sub 通过 `Check` 连续完成所有批次，补齐 Skill 证据和日志后再提交。若要对子树缩小 scope，必须填写 `scope_reason`。
- `task`：可并行的独立文件任务。必须声明具体 `inputs`/`outputs`，保证输出不重叠、依赖无环且显式依赖输入生产者。该模式下不开放 `Check`、阶段日志和 Skill 完成工具，仍执行已有产物规则及最终阶段 Checker。

不同 scope 的文件权限也有所区分：

- **`auto/stage/subtree`**：继承工作流的 `write_dirs / un_write_dirs`。`inputs` 仅声明必须存在的输入文件，`outputs` 可省略或只列部分产物，都不会缩小工作流原本的写入范围（例如后续阶段仍可继续编辑作为输入的 API 文件）。工作流禁止修改的文件仍受写入检查和结束校验保护。
- **`scope=task`**：必须声明具体输出且只能写入这些输出（含自动创建所需的父目录）；出现在 `inputs` 中但未列入 `outputs` 的文件只读，原地修改需同时列入两者（单任务原地更新无需自依赖，但其他任务产出的输入仍需声明依赖）。实际生效的权限可通过 `CurrentTips.file_access` 查看，隔离任务回传已有文件时会保留原有权限。

工作流需要独立复核时，可用 `multi.super.delegation.isolated_stages` 给指定阶段绑定一组文件任务。以下配置引用已有的 `task_contracts`，每个契约分别声明互不重叠的输出和允许的角色。

```yaml
multi:
  super:
    delegation:
      isolated_stages:
        review:
          inputs: [case.json, evidence/rule.md]
          contracts: [first, second]
```

该阶段只接受一份 `scope=task` 计划，每个命名契约恰好出现一次，任务之间不能声明依赖。省略 `inputs` 时框架填入清单，显式输入必须精确匹配。每个执行尝试都得到独立副本，只能看到登记输入和自己的输出。重试沿用原任务预算。未配置的阶段保留原有行为。

若工具阶段需要一个完整工程，可通过 `multi.super.delegation.scoped_stages` 将原生独占子任务绑定到指定目录和角色。工作流在阶段派发前准备这个目录。

```yaml
multi:
  super:
    delegation:
      scoped_stages:
        measure:
          directory: experiments/baseline
          profile: observer
write_dirs: [experiments/baseline/results]
un_write_dirs: [experiments/baseline/inputs]
```

每个这样的阶段使用一个 `scope=stage` 子任务，省略输入输出声明。不同阶段的目录不能重叠，路径不能含链接。用含阶段目录前缀的普通路径填写 `write_dirs` 和 `un_write_dirs`，不使用通配符。框架将写权限和保护项投影到当前子目录，未授予的写权限仍然无效。子任务的文件工具只看到当前目录，验收和生命周期仍由父阶段控制。这是原生工具的工作区边界，操作系统沙箱由运行环境另行配置。

任务队列会排队执行超出并发上限的任务，不会直接截断；当 A 和 B 通过产物验收后，才会解锁依赖它们的 C。处于构造中、执行中、已提交待退出或取消待退出的 Sub 都会占用并发名额（Super 本身不占名额）。重试、重新规划或更换 plan/task ID 都不会重置同一逻辑任务的累计预算或绝对时限。

**`Check` 由独占 Sub 发起，子阶段通过 `CompleteSubStage` 完成，授权根阶段的最终 `Complete` 则由框架在所有 Sub 退出后执行。** 所有操作始终共用同一套 StageDriver、StageManager 和 Checker（纯分组节点不追加父 Checker），Skill、人工审核、BatchTask 和签名证据门槛同样生效。需要注意：`SubmitTaskResult` 成功、进程零退出码或推进完最后一个子阶段但超时未提交，都不算阶段验收通过。

在 Sub 内，`Check` 负责检查与批次推进，不自动提交；`CompleteSubStage` 使用最新 `step_token` 推进子树当前步骤。单阶段任务需要先让全部批次通过 `Check`，补齐 Skill 登记和阶段日志后再显式调用 `SubmitTaskResult`（可提交状态和下一步见 `CurrentTips.submission` 和 `Check` 返回）。只要检查未过、批次未完或缺少收尾证据，`ready` 提交会被拒绝，当前 Sub 保持活动；如果随后又修改了文件或调用了可能改变结果的工具，需重新运行 `Check`。文件拆分任务按各自输入/输出规范提交；遇到阻塞时可上报 `needs_attention`。

正常的批次推进不会返回 Super 重新规划；只有在推进后出现真实执行异常时，恢复计划才会基于最新批次状态续跑，而不会重放已完成批次。最终验收仍在 Sub 退出后进行。阶段完成后的自动摘要与清空继续停用，阈值摘要和手动摘要保持原行为。

## 外部执行、取消与输出

会话资料存放在 `.ucagent/sessions/<session>/super/` 或 `.ucagent/sessions/<session>/<sub_id>/<sub_attempt>/`。每个 CLI 拥有独立的 prompt、stdout/stderr、MCP URL/凭据和进程组。业务 `cwd` 与会话目录分开：独占任务直接在真实工作区执行，并行文件任务则在声明输入和已有输出的私有副本上执行，退出后校验并发布声明产物。

所有外部 CLI 共用 `UCAgentCmdLineBackend`，通过配置文件描述启动和协议细节，无需新增专属 Python 类：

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

客户端 YAML 中的 `output` 对应其启动参数选择的 stdout 协议，用于声明事件名、字段路径以及公开推理文本的 `reasoning` 路径。通用附加参数配置在 `setting.yaml` 的 `common.agent.cli_backend` 下，可在 `common.agent.backend.<name>.args` 中按客户端覆盖。

参数和配置文件支持 Jinja 模板，可用变量包括 `workspace / session_dir / prompt_file / session_id / mcp_url / server_name / tools / managed`；MCP token 通过 `UCAGENT_SUB_MCP_TOKEN` 注入子进程，`files` 渲染到私有会话目录。新 CLI 可直接在用户配置中声明这些字段与内联模板。

共享 CLI 后端的命名与校验规则如下：

- **服务名与长度限制**：后端统一使用短服务名 `ucagent_<12位标识>`（内部会话 ID 与私有目录保持完整标识，新建与续接共用同一服务名，UCAgent 工具名不变）。
- **前置合法性检查**：所有内置及自定义 CLI 会自动检查工具名——要求非空、唯一，仅含 ASCII 字母、数字、下划线或连字符，且完整名称 `mcp__服务名__工具名` 不超过 64 个字符（当前服务名前缀为工具名留出 37 个字符；已有较短格式也受此预算约束）。检查在版本探测、配置脚本和模型启动前执行，不合法时直接报错阻断。

内置客户端通过类似 `{% include 'templates/kilo.json.j2' %}` 的语法加载模板（路径相对于 `ucagent/core/backends/assets`，`files` 的键指定渲染后的文件名）。

脚本列表配置在 `common.agent.backend.<name>.args` 中：`startup_bash_cmd` 在启动方工作区运行（支持 `{CWD}` 和 `{ASSETS}`），每个独立启动的 Super 会初始化自身及其 Sub 选用的后端；会话脚本在当前 Agent 工作区运行（额外支持 `{PORT}` 和 `$UCAGENT_SUB_SESSION_DIR`）。脚本执行失败时，会在启动模型前报出出错命令的位置。

启动时传入 `--override common.agent.backend.codex.args.cfg_bash_enable=True` 可启用 Codex 的 home 配置部署：内置脚本会在 `CODEX_HOME` 或 `~/.codex` 下缺少 `config.toml` 时创建基础配置（各会话的模型和 MCP 选项仍通过启动参数传入，也可通过 `common.agent.backend.codex.args.startup_bash_cmd` 替换部署命令）。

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
              {"mcpServers":{"ucagent":{"url":{{ mcp_url | tojson }},"headers":{"Authorization":"Bearer {env:UCAGENT_SUB_MCP_TOKEN}"}}}}
          output:
            format: jsonl
            events:
              - {match: {event: start}, session: conversation}
              - {match: {event: message}, text: body.text}
              - {match: {event: done}, done: true}
```

以上 YAML 仅为接口示意，实际使用时请按目标 CLI 修改命令参数、MCP 格式、凭据语法和事件字段（MCP 只统一工具调用，不统一各 CLI 的启动和恢复参数）。提示词默认通过 stdin 传入，同时提供 `prompt_file`。纯文本输出（非 JSONL）的 CLI 也可接入：可通过 `session_dir` 内的独立历史目录配合 `resume_args` 续接，但不能在共享目录里盲目使用“最近会话”；缺少续接配置或所需 session ID 时会直接报错。

内置客户端配置限制了该会话可用的原生工具和 MCP 权限（端点按工作流或角色发布工具），包括禁用委派的直连 Super：Codex 使用显式会话 ID 与只读原生沙箱，并由 UCAgent 在 MCP 侧强制文件边界检查；OpenCode 使用专用 Agent 与会话级工具权限（两者均禁用继承的外部 MCP 端点）。调整自定义客户端配置时，请按实际 CLI 版本核对原生权限和 MCP 权限模型。

提交后，系统先等 MCP 响应收拢，再结束通用 CLI 后端的当前轮次；取消 CLI 时信号作用于其整个进程组。只要实际模型请求、子进程或在途工具尚未退出，状态就保持 pending，不会提前释放资源（Console 的停止超时见[运行控制](10_runtime_control.md)）。

启用 `--log` 后（`make global` 默认开启），`<project>/log/global/ucagent-log.log` 记录调度事件，`<project>/log/global/ucagent-msg.log` 记录消息文本，可用 `--log-file/--msg-file` 覆盖。事件关联 backend/session/sub_id/sub_attempt，消息正文保持文本过滤，外部事件的原始字典和未知 CLI 事件分别留在调试通道与私有 stdout 中；必要的 planning_token/step_token 会保留在实际协议内。

`TaskStatus` 返回累计 backend 轮次、受管工具次数和剩余时间；如果外部 CLI 的内部模型轮次不可观测，该字段显示 `null`。`SubAgentTool.call_count` 统计实际工具调用数，Sub 执行启动次数另见 `metrics.sub_attempt_starts`。

在 Sub 详情中，`Stage total` 统计该阶段跨历次派发的累计用时（可能与 Super 同阶段用时一致），而 `Status` 中的 `Run Time` 仅表示该 Sub 本次执行的用时。明确暂停后的等待和进程停机时间不计入阶段累计用时，恢复或重新验收时会接着原有累计值继续计时。同阶段的 Sub 在运行中和归档后均按执行时间及持久序号排序。

LangChain 版本的 Super 与 Sub 使用各自独立的 Langfuse callback，并共享同一 run/session 关联（执行收拢后再关闭共享客户端），同时保留 HTTP 客户端隔离和在原会话修复非法工具 JSON 的行为。外部 CLI 则只记录能获取到的公开文本、工具事件和用量，框架无法通过 MCP 读取 CLI 内部的完整模型上下文。

## 验收边界

Sub 显示 **Verified** 表示分配给它的子任务已经通过；要确认整个工作流是否成功完成，请核对 Master 返回的 `task_outcome=succeeded` 和 `evidence_status=accepted`，再[检查交付文件](00_lifecycle.md)。

进程重启后不会原样重放中断前的 Sub 队列，而是由 Super 根据已保存进度重新派发（若子树步骤已全部通过但缺少最终提交，恢复流程会新建一个收尾 Sub 来提交并验收已有结果）。Sub 不能继续委派。Master 负责管理执行进程，`master` 与 `--multi` 不能用于同一次启动。

跨工作流串联由 Global 在上游验收通过后启动后续 Single 或 Multi 任务，详见[工作流接力](12_workflow_handoff.md)。


## 分类处理、暂停与恢复

Super 在规划时如发现疑似阶段定义、Checker 或验收约定本身存在问题，可调用 `ReportStageIssue` 记录证据和建议。关联的 Global 会话可在 `AgentStatus.stage_issues` 查看。上报后 Super 可以继续派发，若确需外部决策，再另行调用 `PauseWorkflow`。

系统仅在同时满足以下三个条件时才允许暂停工作流：依赖对当前任务确实必需、运行时已核实缺失，且整个已授权系统内部没有恢复路径。问题类别仅用于说明原因，不能替代事实校验。

| 类别 | 统一措施 | 恢复条件 |
| --- | --- | --- |
| `repairable` 实现或派发问题 | 优先在当前 Sub 继续；有实际失败检查及新尝试时可交给 Super 调整策略 | 新执行通过验收 |
| `capability` 能力不匹配 | 当前角色有可用工具则继续，或协调其他已授权角色处理；仅当所需能力在系统内确实不可用时允许暂停 | 缺失条件重新检查通过 |
| `environment` 环境或输入缺失 | 区分内部可生成/修复的内容与必需的外部依赖，仅后者允许暂停 | 缺失条件重新检查通过 |
| `input` 输入问题 | 可选偏好由模型在约定范围内自行决定；仅当必要权威数据、凭据或授权确实缺失时允许暂停 | 补充输入并重新检查 |
| `review` 人工审核 | 通过原有的审核入口和版本校验处理 | 审核正式通过 |
| `budget` 执行额度耗尽 | 独立的执行控制，界面展示累计消耗与追加建议 | 操作员显式追加额度 |
| `operator` 主动暂停 | 收拢当前执行，保留工作区文件与进度 | 操作员恢复执行 |
| `execution` 执行熔断 | 工具/后端错误、无进展检查或反复无效求助达到阈值；符合条件的 Sub 问题先交 Super 调整策略 | 修复原因后继续 |

Sub 通过 `SubmitTaskResult(status="needs_attention", summary=..., issue=...)` 汇报未完成工作，`issue` 包含 `kind`、`summary`、`next_action` 以及可选的 `conditions`、`evidence_ids`、`input_request`：

- 只有经运行时证实的硬阻塞（如真实人工审核门禁、阶段明确声明的必需外部依赖）才能推进暂停；证据不足时返回 `submitted=false`，当前 Sub 继续处理。如果其他已授权角色能处理，或最新失败检查与工具证据支持换策略，会交由 Super 内部协调，不会直接暂停整个工作流（`ready` 提交仍需通过阶段 Checker 验收）。
- 子阶段全部通过后的普通汇总困难应在当前 Sub 内解决并提交；确有必要交回 Super 的情况以 `pending_submission` 标记，由单个 `scope=auto` 任务保留原有输入、输出、资源和累计预算来完成补交汇总（不再重跑已验收子阶段或进入下一阶段），汇总正式验收后工作流才算完成。

Super 需对照 `user_instruction`、`task_contract` 和 `delegation_guidance` 修正冲突，避免将自身施加的限制当作用户禁止要求。调用 `PauseWorkflow` 时必须提供 `coordination` 和非空 `conditions`：传入 `sub_id` 时沿用该已停止 Sub 的实际验证与权限；无 Sub 时也可直接校验阶段声明的必需外部来源或可信扩展探测。无效的暂停请求会返回 `paused=false` 并留在当前规划轮次（连续无效请求同样计入执行熔断）。

`input_request` 中的 `question`、`missing`、`impact`、`checked_sources` 仅用于向用户说明缺口本身，不能直接授予暂停权限。权威规格、私有数据和授权不能靠猜测补全，而常规实现细节和偏好也不应升级为用户依赖。下面示例只有在 `inputs/requirements.md` 是当前阶段明确声明的必需来源或真实 Checker 诊断出的前置依赖、且系统内无内部生产者时，才会获准外部暂停：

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

前置条件的核验与扩展机制如下：

- **内置条件**：支持 `file_exists`、`file_writable`（依据工作区写策略）、`tool_available` 和 `capability_available`，`value` 分别为规范的工作区相对路径、工具名或能力名。单纯的文件缺失本身不构成必要外部依赖（如阶段声明的待产出文件属于内部工作，必需外部文件即使位于可写目录也不能靠伪造替代；专用工具管理的产物优先使用发布工具和授权角色）。
- **扩展只读探测**：可通过 `service.requirement_checks.register(name, check)` 注册回调。回调接收 `(service, record, value)`（`record` 可能为空），返回包含 `satisfied: true|false|null`、可选 `required_by`、`external`、`recovery_tools` 和 `next_action` 的映射。只有在 `satisfied=false`、非空 `required_by`、`external=true` 且没有已授权恢复工具时才允许暂停；未知条件、探测失败或未核实与当前任务关联的结果均无效。Checker 诊断也可直接返回 `prerequisites`，见 [Checker 诊断](../03_develop/07_checkers.md#诊断结果)。
- **恢复复检**：恢复时只重新核验已认定的外部硬依赖（不混入待生成的内部产物），所有条件明确通过后才恢复执行。

恢复历史与停滞保护遵循以下规则：

- **恢复历史与停滞熔断**：逻辑任务的 `recovery_history` 跨派发、profile 切换和重启保留实际检查、调用身份、profile 与修复指令（可在 `CurrentTips` 和 `TaskStatus` 中查看近期记录）。对于未解决的问题，用完全相同的 profile 和指令原样重派会被直接拒绝；只有出现真实验证/批次进展、阶段变更或新的操作员指导时才允许重新评估。重复无依据求助会使用工具错误阈值触发独立的 `recovery_stalled` 熔断；Super 反复提交无变化计划或无效暂停则触发独立的 `supervisor_recovery` 计数（两者均只由真实进展、有效计划或有效暂停清零，无关的只读操作不会重置）。熔断、预算和人工审核均属于独立执行控制，各自如实报告。
- **预算与进度判定**：重新派发不会重置累计预算。若 Checker 提供 `progress: {scope, remaining}`，只有同一诊断和同一范围的剩余量创下历史新低时，才会重置无进展计数。
- **受管产物保护**：工具可声明 `managed_artifacts`，普通文件工具和拆分任务发布会保护这些正式产物并提示所属工具（例如 ToffeeUT 的 CASE 目录通过 `UTProject` 发布、通过 `ReviewUTCase` 复核，避免手写占位或误删阻塞发布；已有损坏文件不会自动清理）。该保护作用于框架文件入口，不代替操作系统沙箱，shell、Skill 脚本或后端原生写入仍需依靠各自权限与隔离约束。

Super 的四类操作入口语义如下：

- 普通文本或 `MessageWorkflowTask`：投递补充指导，在下一次规划边界生效，不会自动恢复已暂停的任务。
- `chat "问题"`：只读讨论，不提交计划、不改变暂停原因也不消耗阶段规划次数（单次调用仍受时长和次数限制）。
- Global 与 Super 界面：在 Global 首页输入 `/open TASK_ID` 打开对应 Super；遇到恢复提示时，在状态卡使用 `Resume`、`Reply`、`Add budget` 或 `Review`。前三项也可在 Super 页输入 `/resume`、`/reply 回复内容`、`/budget`。Super 页的 `/resume` 处理当前中断。Global 首页的 `/resume TASK_ID` 用于[重启已退出的 Super](00_lifecycle.md#super-resume)。
- Console 命令：`workflow_recovery` 查看当前问题、额度和可用操作；`workflow_recover` 提交结构化恢复请求，例如：

```text
workflow_recover {"issue_id":"从当前状态读取的ID","action":"grant","grant":{"planning_revisions":3,"sub_tool_calls":100},"message":"按补充要求继续"}
```

追加的额度作用于当前阶段或指定逻辑任务，已消耗额度不归零（重新命名计划也不能刷新预算），且历史追加记录会保留。等待人工处理期间不消耗 Sub 执行时限，单次工具自身超时仍有效。同一个恢复请求重复提交只会启动一次（旧 issue ID 无法恢复新问题）；恢复前系统会等待旧执行完全退出，确保同一任务不会被并发写入。

暂停或退出后，工作区文件和已验收进度都会保留。正常关闭会在执行退出后保存中断状态与文件快照，异常退出则回退到最近一次已保存的阶段边界。无论是直接续跑还是重启后续跑，都会按同一套文件比对规则确定起点：

- **声明的输入和产物未变**：继续停留在原阶段。
- **仅当前阶段文件有变化**：在当前阶段重新检查。
- **已完成阶段的文件有变化**：回退到最早受影响的阶段重新验收，并清除该阶段及后续阶段的旧审核、读取与 Skill 完成证据（已有文件和批次进度保留，由原 Checker 核对；恢复结果会列出变化文件和重新验收起点，遇到无法读取的文件则保持暂停并给出修复提示）。重启恢复已进入的阶段时，不再重复执行阶段进入命令和钩子。Global 对存活的 Super 使用 `ContinueWorkflowTask`，进程退出后使用 `ResumeWorkflowTask`。

Super 的原始任务、最近执行反馈、未验收委派、预算、人工待办和指导均持久化在原工作区中。重启后首轮规划会收到已保存的反馈和本次续跑指导（后续指导作为原始任务的补充，不会覆盖它）。取消或重启都不能跳过完成所有子阶段后的最终提交与验收，也不会自动批准审核或重置额度。Global 与 Web 共用 Master 的启动、队列、relaunch、日志和结果历史，TUI 布局与交互保持不变（默认会话与续跑规则见 [Global Agent](13_global_agent.md)）。如果启动报告缺少恢复验收证据，请保留原 checkpoint 与历史并新建独立任务重新验收，不要强行补字段绕过校验。

按任务编号或 `--path` 续跑 Super 时，省略日志开关会沿用上次执行的选择。`--log` 开启本次日志，`--no-log` 关闭本次日志，两种选择都会在下次续跑时生效。预览不会改变已保存的选择。


### 计划与指导历史

`TaskStatus()` 返回当前保留的计划，传入 `plan_id` 可继续读取已归档计划。`TaskHistory(kind="plans"|"subs"|"instructions"|"recovery", after="", limit=20)` 支持分页查询各类历史，并返回 `cursor/has_more`（配合 `entry_id` 可读完整记录）。规划上下文仅携带近期指导的有界摘录，看到 `truncated=true` 时应先读取完整指导再行动。归档操作不会重置累计预算，被当前恢复事项引用的 Sub 也会保留直至解除引用。存储与资源限制见[开发架构](../03_develop/12_multi_agent_architecture.md#历史存储与资源边界)。
