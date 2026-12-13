
# 架构与工作原理

工作流定义 Agent 的任务、阶段和验收标准。Agent 调用工具产生结果，阶段管理器用 Checker 验收产物。下列目录均位于 `ucagent/`：`core/` 实现 Agent，`launcher/` 负责启动，`runtime/` 托管实例，`interfaces/` 提供交互界面和网络接入。

## 目录职责

| 目录 | 职责 |
| --- | --- |
| `core/agent/` | 任务配置、自有组件构造、执行、消息与统计 |
| `core/backends/` | LangChain、命令行与 blank 后端；`assets/` 保存客户端配置模板 |
| `core/interaction/` | 增强执行、反思与自适应工具编排 |
| `core/stage/` | 阶段推进、Check/Complete、历史、人工及模型审核 |
| `core/checkers/` | Checker 生命周期、诊断与 BatchTask |
| `core/multi_agent/` | Global/Super/Sub 角色契约、委派、授权及验收协调 |
| `core/workflow/` | 内部工作流接力的契约与链状态 |
| `core/tools/` | 通用文件、Shell、规划、记忆、上下文和技能工具 |
| `core/workspace/` | 任务文档、模板、技能、指令文件与权限恢复 |
| `core/plugins.py` | 插件声明、发现、校验与能力注册 |
| `core/locales/` | 框架语言配置，中文默认配置为 `zh.yaml` |
| `launcher/` | 入口编排、启动请求与计划、工作区来源、日志和运行组件连接 |
| `launcher/presets/` | 应用模式预设，包括 `zh/master.yaml` |
| `runtime/` | Host 生命周期、操作调度与取消、服务管理、会话与输出缓冲 |
| `runtime/control/` | Controller、命令参数与分派、插件命令注册 |
| `interfaces/cli/` | CLI 语法、管理操作和启动数据转换 |
| `interfaces/terminal/` | Console 与结果展示，`tui/` 提供可视化终端 |
| `interfaces/server/` | HTTP、MCP、Master、Web Terminal、页面、静态资源和波形查看器接入 |
| `applications/` | 独立应用及其工作流、指导文档、模板、技能和领域实现 |
| `util/` | 配置加载、文件策略、日志等共享基础能力 |

`core/` 包含具体后端和工具。`ucagent/setting.yaml` 提供框架默认配置；应用负责声明各自工作流的阶段、产物目录和资源。核心根据选中的工作流准备任务资源。

## 目录依赖方向

实线表示主要源码依赖，虚线表示核心通过插件机制发现、加载应用。启动层选择服务和界面实现并注入运行时。

```mermaid
flowchart TB
    LAUNCHER["launcher/<br/>启动准备与组装"] --> IFACE["interfaces/<br/>CLI、终端和网络接入"]
    LAUNCHER --> RUNTIME["runtime/<br/>控制、调度与生命周期"]
    LAUNCHER --> CORE["core/<br/>完整 Agent 能力"]
    CORE -. 动态加载 .-> APPS["applications/<br/>工作流应用"]
    IFACE --> RUNTIME
    IFACE --> CORE
    RUNTIME --> CORE
    APPS --> CORE
    CORE --> UTIL["util/<br/>公共基础能力"]
    LAUNCHER --> UTIL
    RUNTIME --> UTIL
    IFACE --> UTIL
```

`tests/test_dependency_boundaries.py` 检查图中的包依赖边界，覆盖绝对导入、相对导入和函数内导入。检查针对包边界，允许动态加载插件。

服务构造器和结果格式化回调由启动层或界面层传入，共享会话无需导入界面层。核心负责加载插件；运行控制层负责注册插件命令。

## 从启动到执行与退出

1. 已安装的 `ucagent`、`python -m ucagent` 和源码入口 `python3 ucagent.py` 均调用 `ucagent.launcher.entry:main`。入口解析 CLI 参数，并在构造 Agent 前处理管理请求。
2. CLI 转换得到启动数据。`launcher` 建立 `LaunchRequest`，准备工作区和日志，再调用核心任务配置。`core/locales/<语言>.yaml` 提供框架提示词，`launcher/presets/<语言>/` 提供启动预设。[配置优先级](03_workflow.md#3-配置加载和模板变量)
3. `core/agent/construction.py` 准备选定工作流的资源，构造阶段、工具、后端和执行状态。Python 调用者可用 `from ucagent import VerifyAgent` 直接走同一套 Agent 构造逻辑。
4. 启动层创建 RuntimeHost 和会话，传入服务构造器与展示回调，由运行时负责清理。MCP 和其他已请求的服务就绪后，才执行任务的启动命令。
5. 启动命令按顺序执行。若使用 TUI，运行时等界面就绪后再执行这些命令。无界面、无服务的普通任务默认执行；服务和交互模式等待明确的模型执行指令，例如 `--loop` 或 Console 的 `loop`。
6. 运行时调度 Agent；后端调用工具，阶段工具进入同一 StageManager 和 Checker。HTTP 控制运行实例，MCP 暴露同一任务工具；MCP 调用不自动生成 HTTP 操作 ID。
7. TUI 脱离不关闭任务。实例关闭时等待操作与服务清理，保存状态并恢复资源；工作区内共享库符号链接的真实目标恢复原始权限。

LangChain 在首次执行模型任务前准备模型；命令行后端用运行时提供的 MCP 端点配置客户端。查询和确定性工具不初始化主模型；显式启用的嵌入或审核模型仍需各自的配置。具体用法见[运行控制](../02_usage/10_runtime_control.md)。

## 阶段执行循环

下图描述 single 的公开工具调用。multi 复用同一阶段验收引擎，但由 Sub 检查/提交、框架收尾；工具权限见 [角色工具矩阵](../02_usage/11_multi_agent.md#role-tool-matrix)，实现所有权见 [多 Agent 开发架构](12_multi_agent_architecture.md)。

```mermaid
flowchart TD
    A[进入当前阶段] --> B[读取任务与参考文件]
    B --> C[调用工具并生成产物]
    C --> D{Check 或 Complete}
    D --> E[执行适用的阶段与产物检查]
    E --> F{检查通过？}
    F -- 否 --> G[根据诊断修复]
    G --> C
    F -- Check --> H[返回检查结果或下一批任务]
    H --> C
    F -- Complete --> I{适用的审核已通过？}
    I -- 否 --> G
    I -- 是 --> J{还有阶段？}
    J -- 是 --> A
    J -- 否 --> K[工作流完成]
```

`Check` 只检查当前阶段，批量 Checker 可以在一批通过后提供下一批。`Complete` 会执行最终检查，无需先调用一次 `Check`。技能的“无适用工作”分支另要求当前 `Check` 通过，详见[技能](../02_usage/08_skill.md)。

## 阶段如何验收

- `reference_files` 声明需要阅读的参考文件；`ReadTextFile` 登记阅读记录。外部客户端自行读取文件不会登记。
- `checker` 按配置顺序执行，首个失败即结束本轮 Checker 检查。
- `output_files` 中的每个路径模式都必须匹配到工作区中的产物。Checker 通过后核对输出路径。
- 调用 `Complete` 前，用 `SetCurrentStageJournal` 记录阶段日志。`Complete` 同时校验适用的技能记录、模型审核和人工审核。

Checker 不会因为 Agent 声称“已完成”而自动通过。自定义 Checker 应验证可观察的事实，并在失败时返回具体位置、期望条件和下一步。生命周期和批次规则见[自定义 Checker](07_checkers.md)。

## 操作、阶段控制与持久化边界

- `OperationExecutor` 为长操作保存 ID、状态、结果、错误、取消标志、会话和父子关系；同一实例只允许一个顶层模型操作。状态查询不需要等待模型操作结束。
- 取消采用协作机制，操作实际结束后才释放模型槽位。关闭由 `RuntimeHost` 发起，等待操作清理后保存状态、同步工作区、关闭服务并恢复资源；前端卸载不承担这些职责。
- `StageCoordinator` 协调阶段写入并维护 `control_revision`；人工审核和阶段开关按观察到的版本提交，拒绝冲突和过期操作。审核通过并继续时，先保存审核结果，再提交后续执行。
- Check/Complete 的业务规则仍属于 `StageManager` / `VerifyStage`。协调层不会绕过 Checker、阅读记录、阶段日志、技能或人工审核门禁。
- 阶段状态、历史与工具证据各自持久化，运行时操作记录和输出缓冲主要在内存中。进程重启后不能恢复一条正在执行的长操作；终端会话记录和多 Agent 的会话接入由各自机制管理。

插件可注册工具、Checker、资源、阶段钩子和命令；命令扩展见[插件开发](09_plugins.md#运行控制命令)。后端按配置加载，接口服务由启动层装配。

## 公开 API 与角色装配

`ucagent/api.py` 的 `PUBLIC_API_NAMES` 取自 `_EXPORTS` 的全部键，列出根包按需加载的公开扩展接口。依赖边界检查将这些名称解析到其定义模块。[公开接口清单](09_plugins.md#python-导入与公共接口)

构造 Agent 时按角色选择工具和服务：single 保留业务工具；Global 使用工作流目录、启动和结果工具；Super 使用委派工具，由获准的 Sub 使用业务工具。进程启动、MCP 端点和界面能力由启动层注入。公开 multi 的跨工作流编排由 Global 负责；可选的内部接力分支见[工作流接力](../02_usage/12_workflow_handoff.md)。

## 配置和资源的边界

工作流配置加载后会渲染 `{DUT}`、`{OUT}` 等变量。guide_doc 指导文件按原文复制；工作区初始模板则渲染后写入。`reference_files` 只声明需要阅读的文件。两类资源的编写方式见[模板文件与生成产物](04_template.md)。

技能可以加速任务，但关闭技能或缺少技能目录时，阶段仍必须具备完整任务说明、普通工具路径和相同的验收标准。

Master 的页面与任务管理机制见 [Web Master 使用指南](../02_usage/07_web_master.md)。开始编写扩展时，继续阅读[定制开发入门](01_quick_start.md)和[工作流配置](03_workflow.md)。
