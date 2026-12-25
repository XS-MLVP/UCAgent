
# 架构与工作原理

UCAgent 通过工作流定义任务，由 Agent 配合工具执行，再经由阶段与 Checker 验收产物。代码按职责划分为四个核心包：`core/` 承载核心 Agent 能力，`launcher/` 负责启动编排，`runtime/` 管理运行期实例，`interfaces/` 提供 CLI、终端和网络接入。

## 目录职责

| 目录 | 职责 |
| --- | --- |
| `core/agent/` | 任务配置、自有组件构造、执行、消息与统计 |
| `core/configuration/` | 选择项目与任务文件、校验共享参数、生成脱敏的配置来源说明 |
| `core/backends/` | LangChain 和命令行后端，`assets/` 保存客户端配置模板 |
| `core/interaction/` | 增强执行、反思与自适应工具编排 |
| `core/stage/` | 阶段推进、Check/Complete、历史、人工及模型审核 |
| `core/checkers/` | Checker 生命周期、诊断与 BatchTask |
| `core/multi_agent/` | Super 与 Sub 的任务委派、阶段授权与验收协调 |
| `core/tools/` | 完整的通用文件、Shell、规划、记忆、上下文和技能工具 |
| `core/workspace/` | 任务文档、模板、技能、指令文件与权限恢复 |
| `core/plugins.py` | 插件声明、发现、校验与能力注册 |
| `core/locales/` | 框架语言配置，中文默认配置为 `zh.yaml` |
| `launcher/` | 入口编排、启动请求与计划、工作区来源、日志和运行组件连接 |
| `core/task/` | 工作流目录、任务契约、配置与结果校验 |
| `core/orchestration/` | Global 任务选择、复用与授权规则 |
| `runtime/global_session/` | Global 轮次、通知、引用与恢复 |
| `runtime/` | Host 生命周期、操作调度与取消、服务管理、会话与输出缓冲 |
| `runtime/management/` | Master 管理根、写锁、任务接纳、队列派发、准备、监控与证据验收 |
| `runtime/control/` | Controller、命令参数与分派、插件命令注册 |
| `interfaces/cli/` | CLI 语法、管理操作和启动数据转换 |
| `interfaces/terminal/` | Console 与结果展示，`tui/` 提供可视化终端 |
| `interfaces/server/` | HTTP、MCP、Master、Web Terminal、页面、静态资源和查看器转换 |
| `applications/` | 独立工作流项目及其文档、模板、技能和领域实现 |
| `util/` | 配置加载、文件策略、日志等共享基础能力 |

`core/` 直接包含了具体的后端和工具实现，提供完整的 Agent 运行能力，而不只是接口定义。插件自带的资源保存在各自的插件目录中，由核心初始化逻辑统一筛选并加载到工作区；`ucagent/setting.yaml` 则保存跨层级的全局默认配置。

## 目录依赖方向

下图箭头标示了源码层面的依赖方向。启动器（`launcher/`）负责组装具体的服务和界面实现，并将其注入运行期。

```mermaid
flowchart TB
    APP["launcher/<br/>启动准备与组装"] --> IFACE["interfaces/<br/>CLI、终端和网络接入"]
    APP --> RUNTIME["runtime/<br/>控制、调度与生命周期"]
    APP --> CORE["core/<br/>完整 Agent 能力"]
    APP --> PLUGINS["applications/<br/>具体工作流项目"]
    IFACE --> RUNTIME
    IFACE --> CORE
    RUNTIME --> CORE
    PLUGINS --> CORE
    CORE --> UTIL["util/<br/>公共基础能力"]
    APP --> UTIL
    RUNTIME --> UTIL
    IFACE --> UTIL
```

`tests/test_dependency_boundaries.py` 会校验上图中的包依赖边界（涵盖绝对导入、相对导入及函数内部导入），同时允许动态加载插件。

为了保持依赖单向流动，具体的服务构造器由启动层传入，结果格式化回调由终端或调用方注入运行会话，插件命令则由运行控制层注册——因此核心会话状态和插件加载器无需反向导入前端或控制层。

## 从启动到执行与退出

1. 命令行入口 `ucagent`、`python -m ucagent` 和源码 `ucagent.py` 都会进入 `launcher/entry.py`，先解析 CLI 参数，并在构造 Agent 前处理管理类子命令。
2. 直接启动工作流时，`launcher/submission.py` 将请求交给管理根对应的 Master，后者负责排队、准备工作区并派发 Single 或 Super。Global 独立运行，按需向 Master 提交工作流。执行进程根据启动请求加载任务配置。其中框架提示词来自 `core/locales/<语言>.yaml`（参见[配置优先级](03_workflow.md#3-配置加载和模板变量)）。
3. `core/agent/construction.py` 负责准备选定工作流的资源，并构造阶段、工具、后端与执行状态。Python 代码通过 `from ucagent import VerifyAgent` 也会走同一条构造路径，无需引入 `launcher/`。
4. 启动层创建 `RuntimeHost` 和会话，传入服务构造器与展示回调，并将生命周期清理责任移交给 `RuntimeHost`；待 MCP 等所需服务就绪后，再执行启动命令。
5. 初始命令按配置顺序排队执行（TUI 初始化完成后会放开显示门闩），调度仍归运行时负责。无界面且不启动服务的批处理任务会自动开跑；带服务或交互界面的启动则会等待明确的执行指令。
6. 运行时驱动 Agent 执行：后端调用的工具以及阶段控制工具都会接入同一套 StageManager 和 Checker。HTTP 接口用于控制运行中的实例，MCP 接口对外暴露任务工具（注意 MCP 调用不会自动分配 HTTP 操作 ID）。
7. 退出或脱离 TUI 不会直接终止后台任务。只有当实例真正关闭时，才会等待在途操作与服务清理完毕、持久化状态并恢复资源（例如还原工作区内共享库符号链接指向的真实文件权限）。

模型初始化采用按需策略：LangChain 后端在首次发起模型请求前才初始化主模型，命令行后端则在 MCP 端点就绪后生成客户端配置；状态查询和确定性工具不会触发主模型初始化（但显式启用的 embedding 或模型审核仍按各自配置初始化）。具体用法见[运行控制](../02_usage/10_runtime_control.md)。

## 阶段执行循环

下图展示了 single 模式下公开的工具调用流程。multi 模式复用同一套阶段验收引擎，区别在于检查与提交由 Sub 触发、最终收尾由框架完成；各角色的工具权限和实现归属分别见[角色工具矩阵](../02_usage/11_multi_agent.md#role-tool-matrix)与[多 Agent 开发架构](12_multi_agent_architecture.md)。

```mermaid
flowchart TD
    A[进入当前阶段] --> B[读取任务与参考文件]
    B --> C[调用工具并生成产物]
    C --> D{Check 或 Complete}
    D --> E[检查引用、输出与 Checker]
    E --> F{检查通过？}
    F -- 否 --> G[根据诊断修复]
    G --> C
    F -- Check --> H[返回检查结果或下一批任务]
    H --> C
    F -- Complete --> I{最终验收与阶段门禁通过？}
    I -- 否 --> G
    I -- 是 --> J{还有阶段？}
    J -- 是 --> A
    J -- 否 --> K[工作流完成]
```

`Check` 本身不会推进阶段，但批量 Checker 可以在当前批次通过后推进到下一批。`Complete` 在结束阶段前会自动做一次完整验收，因此普通阶段无需先手动调用 `Check`；不过技能的“无适用工作”分支要求当前 `Check` 处于通过状态，详见[技能](../02_usage/08_skill.md)。

## 阶段如何验收

- `reference_files` 声明需要阅读的参考文件。阅读记录由 `ReadTextFile` 工具产生；外部客户端自行读取文件不会登记该记录。
- `output_files` 声明必须存在的输出路径或模式。文件存在只是第一道门禁，具体内容规则由 Checker 验证。
- `checker` 按配置顺序执行，遇到第一个失败项即中止并返回诊断信息。
- `Complete` 还需要满足当前阶段适用的技能要求与人工审核门禁。

Checker 只认实际产出，不会仅凭 Agent 口头声明“已完成”就放行。编写自定义 Checker 时，应当检查可观测的事实，并在失败时给出出错位置、期望条件和修复建议。生命周期和批次规则见[自定义 Checker](07_checkers.md)。

## 运行视图

`ucagent/runtime/views/` 为 TUI 和 Web 提供结构化查询。界面负责选择目标、保存分页和事件游标、安排刷新及渲染。视图复用现有运行资源，返回可独立使用的数据，不持有界面状态。

single TUI 和 CMD 共用 `RuntimeHost.views` 提供的 `LocalViews`。TUI 每轮调用一次 `panel()`，任务面板和状态栏共享阶段、统计、后端与工具摘要。高频 `activity()` 只读取实例和活动操作，文件扫描独立运行。Web 的 `/api/runtime/status?details=false` 仍会读取变更文件和 Sub，省略阶段结果。

CMD 用 `sub_workspace` 选择已保存工作区，每个请求解析一次目标。CMD 和 Master 续跑接口对未声明或重复的 `sub_*` 查询参数返回 HTTP 400，避免误选宿主。已保存工作区只能查询本工作区会话提交的单条命令、批次及批内结果，无法读取宿主的实时事件、工具或阶段控制版本。本地输出由会话排空，Web 事件游标独立推进。多 Agent 的查询范围见[多 Agent 架构](12_multi_agent_architecture.md)。

## 操作、阶段控制与持久化边界

- `OperationExecutor` 负责跟踪长操作的 ID、状态、结果、错误、取消标志、所属会话及父子关系。同一实例同一时间只允许运行一个顶层模型操作，但状态查询可以随时并发执行，无需等待操作结束。
- 操作取消是协作式的，只有等当前任务真正退出后才会释放模型执行名额。实例关闭统一由 `RuntimeHost` 协调：等待在途操作清理完成后，依次保存状态、同步工作区、关闭后台服务并恢复资源；界面断开或前端卸载不会触发这些清理动作。
- `StageCoordinator` 串行协调阶段状态的修改，并通过 `control_revision` 做乐观锁控制：人工审核和阶段开关操作必须携带当前观察到的版本号，过期或冲突的提交会被拒绝。审核通过并继续时，系统会先持久化审核结果，再触发后续执行。
- Check 与 Complete 的具体校验规则仍由 `StageManager` / `VerifyStage` 维护，协调层只做并发与版本控制，不会绕过 Checker、阅读记录、阶段日志、技能或人工审核门禁。
- 阶段状态、历史与工具证据沿用各自保存机制。本机 TUI 和 Web 共享运行时查询，界面回放使用有界的执行记录。进程重启后不能继续查询旧操作 ID，也不能恢复执行中的调用。

插件通过显式注册接口提供工具、Checker、资源、阶段 hook 和命令（命令扩展见[插件开发](09_plugins.md#运行控制命令)）。目前后端仍按配置动态加载类名，服务装配也保留着独立入口，这两部分暂未纳入插件贡献接口。

## 公开 API 与角色装配

`ucagent/api.py` 中的 `PUBLIC_API_NAMES` 来自 `_EXPORTS` 的所有键，列出了根包支持按需导入的公开扩展接口。依赖边界测试会把这些名称解析到对应的定义模块（详见[公开接口清单](09_plugins.md#python-导入与公共接口)）。

构造 Agent 时，框架会按角色分配工具与服务：single 模式保留业务工具；Global 持有目录发现、启动和结果汇总工具；Super 仅保留委派工具，把业务工具下放给获得授权的 Sub。进程启动器、MCP 端点和界面能力由外层注入，核心层不会反向导入这些接入代码。Global 可以跨 Single 和 Multi 任务编排工作流，详见[工作流接力](../02_usage/12_workflow_handoff.md)。

## 配置和资源的边界

`interfaces/cli/arguments.py` 定义命令语法和帮助，`interfaces/cli/options.py` 将显式参数转成启动请求，保留省略与 `false` 的区别。`core/configuration/sources.py` 选择一份任务文件，`util/config.py` 分层合并并记录来源，`core/agent/settings.py` 解析当前角色的设置。`launcher/plan.py` 根据解析结果决定启动哪些服务和模型工作。

`config explain` 为新请求解析项目配置。任务内的 `config_explain` 读取当前会话已经生效的配置。两者共用 `core/configuration/explain.py`，只输出允许公开的字段。

工作流配置里的 `{DUT}`、`{OUT}` 等变量在加载配置后就会完成替换。相比之下，guide_doc 只是供运行期读取的参考文档，正文不会自动做变量替换（即便它被列入 `reference_files`）；只有通过模板渲染流程复制到工作区的初始模板文件才会展开其中的占位符。两类资源的编写方式见[模板文件与生成产物](04_template.md)。

技能可以提升任务效率，但无论技能是否启用或目录是否存在，阶段本身都必须具备完整的任务说明、可用的普通工具路径和一致的验收标准。

Master 的页面与任务管理机制见 [Web Master 使用指南](../02_usage/07_web_master.md)。开始编写扩展时，继续阅读[定制开发入门](01_quick_start.md)和[工作流配置](03_workflow.md)。
