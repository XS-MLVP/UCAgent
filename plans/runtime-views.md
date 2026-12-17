
# UCAgent 运行视图层实施方案

> 设计提案，基于 `data-api` 分支的 `57f98e1f`。首批使用方是现有 single / multi 模式的 TUI 和 Web。第 4 节定义读取契约，第 6 节列出实施顺序和验收条件。

## 1. 目标与取舍

建议在 `ucagent/runtime/views/` 建立**运行视图层（Runtime Views）**。这里的「视图」指一次查询返回的结构化数据。它负责确定查的是谁、哪些数据可见、实时状态和已保存记录如何合并，以及数据缺失时界面能作何判断。颜色、文案、组件和刷新时机由界面决定。

用一个需求检验分层是否有效。假设要让 single 的任务面板、Super 详情页和 Web 显示「当前阶段已失败几次」。目前阶段数据已有 `fail_count`，界面应直接读取相同阶段行。若某个来源尚未投影它，补该来源的投影和契约测试即可。若要显示从未保存过的每次失败耗时，仍需由阶段记录的维护者提供原始事实。视图层不能推算缺失的证据。

本期优先实现读取，包括快照、列表、历史、事件和操作状态。写操作沿用 `RuntimeSession`、`Controller`、`AgentSessions` 和 Master 的既有入口。迁移过程中把混在页面内的控制编排交还这些入口。查询和命令可以复用目标身份，查询成功本身不赋予写权限。

本期不接入新客户端，不改 CLI 默认启动方式，不新增独立服务、数据库、事件总线、通用查询语言或公开版本化 API。不调整 Checker、调度、验收、项目格式和历史留存。保留现有 HTTP 路径、响应结构和认证方式。工作区选择参数统一为 `sub_workspace`，误拼的 `sub_worspace` 返回 HTTP 400，避免误选宿主。

## 2. 先区分四条使用路径

| 使用方 | 当前入口与数据来源 | 本期迁移目标 |
| --- | --- | --- |
| single TUI | `VerifyApp`、`TaskPanel`、`StatusBar` 分别读取会话、控制器、Agent 配置和统计 | 同一刷新周期共享一份面板数据。轻量操作查询和文件扫描相互独立 |
| single Web 及代理下的 CMD 页面 | `agent.html` 通过 CMD API 查当前实例，也能选择已保存工作区。`complete.html` 浏览工作区摘要 | 统一目标选择、阶段和统计取数。保留 Web 的命令会话、文件权限与响应格式 |
| multi TUI 和独立 attach | `GlobalApp` 读会话和 Master 增量，`AgentScreen` 通过两个 TUI View 合并实时与历史数据 | 任务范围、Sub 合并、执行身份和事件选择移到运行视图层。attach 无需启动 Global |
| Web Master 管理 single / multi 项目 | `projects.html`、`master.html`、`task.html`、`history.html` 读管理记录，经代理访问 CMD 或 Web Console | 复用项目、注册实例、受管任务与执行历史的查询和投影。保留现有管理权限和代理路径 |

需要特别区分三个概念。

- **已保存工作区**由 `WorkspaceAccess.select()` 解析。它来自磁盘上的工作区记录，可用的文件管理能力遵循现有规则。
- **Sub** 是某次 Super 执行中的委派对象。它的统计、重试、事件和控制权限属于这次执行，不能用目录路径代替其身份。
- **Web Master 的项目任务**可以启动一个 Global。Global 还会连接项目自己的 Master。外层项目进程与项目内的 Super 列表可能来自不同管理实例。查询对象绑定具体实例，禁止用进程级全局单例按 `task_id` 跨项目查找。

现有 Web 没有与 Global TUI 完全对等的原生对话页。Web Console 中承载的终端继续走原终端路径。迁移覆盖现有 Web 能力，不把补做全新页面作为完成条件。

## 3. 代码归属与依赖方向

```text
single TUI / CMD HTTP     → LocalViews      → Controller、WorkspaceQueries、EventBuffer
Global TUI                → GlobalViews     → AgentSessions、GlobalInbox
Super / Sub TUI、attach   → TaskViews       → 受当前访问范围约束的 TaskClient
Web Master HTTP           → ManagementViews → TaskStore、TaskQueue

TaskClient 的 HTTP 实现   → Master API      → ManagementViews 或受管任务的 CMD 代理
```

上图表示调用关系。源码依赖仍为 `interfaces → runtime → core`。Runtime 只认识 `TaskClient` 协议。具体的 `MasterTaskClient` 由现有装配逻辑注入，Master 服务端的本地查询直接读自己的存储，避免向自身发 HTTP 请求。

| 拟议位置 | 负责什么 | 复用与限制 |
| --- | --- | --- |
| `runtime/views/contracts.py` | 定义跨调用方共享的目标身份、摘要、详情和分页类型 | 使用现有字典形状和 `TypedDict`，对需要作为键的执行身份用冻结的 dataclass。HTTP 参数仍由现有模型验证 |
| `runtime/views/local.py` | `LocalViews` 组织本实例、阶段、工具、变更文件、操作与选定工作区的查询 | 复用 `Controller`、`WorkspaceQueries`、`WorkspaceAccess`、`EventBuffer` |
| `runtime/views/global_session.py` | `GlobalViews` 组织当前会话的任务页、变更、计数、子节点和对话状态 | 作用域判断留在 `AgentSessions`，收件箱锁和队列读取留在 `GlobalInbox` |
| `runtime/views/tasks.py` | `TaskViews` 处理 Super/Sub 详情、实时与历史选择、事件和日志 | 提取 `tui/agent_view.py` 中的通用算法。保留已存在的 `runtime/agent_view.py` 作为基础投影来源 |
| `runtime/views/management.py` | `ManagementViews` 组织 Master 本地任务分页、历史、子节点及管理摘要 | 接收现有存储和队列，复用 `task_summary`、`project_task_status`、`project_sub_status`。服务运行状态与上线探测仍归 Master |
| `runtime/task_contracts.py` 和 `interfaces/server/api_master/task_client.py` | 补全取数协议和对应 HTTP 实现 | 路径、认证、响应解包、HTTP 错误翻译都在适配器中。协议不暴露通用 `request(method, path)` |
| `interfaces/terminal/tui/` 和 `interfaces/server/` | UI 状态、渲染、定时器、参数解析、传输和序列化 | 不复制状态优先级、任务可见性或 Sub 合并算法 |

按使用方逐个落地这些模块。不要先创建一个包含所有方法的 `Facade`，也不要给现有的每个方法都包一层。只涉及单一事实且已有清晰查询入口的功能，直接复用其实现。

### 3.1 装配与生命周期

- `RuntimeHost` 已拥有控制器、执行器和事件缓冲。为该实例创建轻量的 `host.views`，供 `RuntimeSession` 和 `ControlApiServer` 共用。保留独立构造 `ControlApiServer(controller, ...)` 的路径，使用其已有的执行器和输出缓冲，不能为查询补造第二个 Host。
- `launcher/global_agent.py` 在 Host 创建后才挂载 `AgentSessions`。Global 查询对象在会话就绪后创建，不能在 Host 构造时永久缓存「没有 Global」。single 直接启动时不初始化 Master 客户端。
- Global 和 attach 分别提供受会话约束的任务访问、按会话目录发现的 Master 访问。将 `DiskRunProvider` 的发现逻辑放在接口侧。两者使用相同的任务投影，保留各自的授权来源。
- `MasterApiServer` 使用自身的 `TaskStore` 和 `TaskQueue` 构造本地管理查询对象。现有锁、事务、脱敏和退出清理的所有权不迁移。查询对象不启动线程，不持有 UI，不负责关闭底层资源。
- 共享查询对象不保存「当前选中任务」、滚动位置、分页位置或上次事件游标。跨请求的页面缓存属于具体页面或浏览器会话。两个界面同时查看同一任务时互不消费对方的数据。

## 4. 读取契约

以下是建议的 Python 内部接口。方法名表达查询目的，路径列对应当前已有的 HTTP 接入点。TUI 直接调用 Python。接口不要求每个使用方都看到相同的字段集合。

| 数据结构 | 核心字段 | 约束 |
| --- | --- | --- |
| `PanelSnapshot` | `mission`、`statistics`、`backend`、`use_skills`、`tools` | 当前实例的轻量面板数据，阶段行包含序号、进度、失败次数和计时事实 |
| `TaskSummary` | `task_id`、`client_id`、`status`、`process_status`、阶段进度、子项数、问题摘要 | 沿用 `task_summary()`。不加载整个子树、历史或启动材料 |
| `TaskSnapshot` | 身份、运行与验收状态、`connected`、`readonly`、`stream_id` 以及可用的详情 | 明确哪些字段可能缺失。缺失的历史统计不能显示为零，未附带子项的摘要不等于没有子项 |
| `TaskChanges` | `updated`、`removed`、`reload_page`、`cursor`、`has_more` | 这是 Global 内部查询的返回值。Master 原有变更响应保持不变 |
| `EventPage` | `data`、`cursor`、`has_more`，实时流还包含 `generation`、`gap`、`reset` | 历史不可用时保留现有原因与可用性字段，禁止假造实时流代次 |

类型只表达现有事实。主键、枚举值和必填字段由数据来源与契约测试约束，`TypedDict` 本身不做运行时校验。保留来源实际提供的字段，不为 single 合成 Super 身份。

### 4.1 当前实例与工作区

| Python 查询 | 数据和开销 | 现有 Web 对应入口 |
| --- | --- | --- |
| `local.activity(target, ...)` | 实例状态与活动操作元数据。无文件扫描、完整结果和历史读取 | `/api/runtime/status` 的活动操作部分 |
| `local.panel()` | 一次读取轻量 Mission、统计、后端名称、Skill 开关、工具调用摘要 | CMD 完整快照也复用这些基础字段 |
| `local.statistics(target)`、`local.mission(target, include_outcomes=...)` | 按目标选择实时或已保存数据。单独请求统计不会连带查 Mission | `/api/status`、`/api/mission` |
| `local.stage_detail(target, index)`、`local.stage_file(target, ...)` | 按需查指定阶段、日志和文件版本 | `/api/stage/{index}/task`、`file`、`file_current` |
| `local.tools(target, include_schema=...)`、`local.changed_files(target, count)` | 工具参数和文件扫描按需获取。保留当前输出目录与已保存工作区根目录的区别 | `/api/tools`、`/api/changed_files` |
| `local.snapshot(target, details=...)`、`local.sub_snapshot(sub_id)` | 组合现有完整运行快照，或只查询指定 Sub | `/api/runtime/status`、`/api/runtime/sub/{sub_id}` |
| `local.events(target, ...)` | 选择事件来源，保留现有筛选、游标、尾页和不可用语义 | `/api/events` |

**第一步**建议从 `local.panel()` 开始。当前 `TaskPanel` 通过控制器请求统计，`StatusBar` 又直接调用 `agent.status_info()`，两处独立定时刷新。改为由 `VerifyApp` 每轮读取一次，分别交给两个组件渲染。

```python
panel = self.host.views.panel()
task_panel.update_snapshot(panel)
status_bar.update_snapshot(panel)
```

将基础字段组装函数放在 `runtime/agent_view.py`，由 `LocalViews.panel()` 和现有 `runtime_agent_snapshot()` 分别调用，避免这两个模块互相导入。面板的 Mission 使用 `include_outcomes=False`，工具使用 `include_schema=False`。完整快照按原来的参数决定是否包含阶段结果。两条路径每次都只读取一次统计。

面板数据不包含 `changed_files`、历史正文、子树和完整命令结果。文件扫描继续用独立后台任务，慢扫描不阻塞输入，同一面板最多一个扫描在途。

**CMD 的目标选择**在请求入口通过 `WorkspaceAccess.select()` 完成一次，向下传递已解析的 `WorkspaceTarget`。已保存工作区不能借用宿主的实时输出、阶段开关或工具状态。活动操作沿用按工作区筛选会话的规则。选中的已保存工作区仍可执行现有允许的文件操作和有限命令。

现有 `/api/status` 的实时结果是映射，已保存结果是文本。建议从 `WorkspaceQueries.status()` 抽出生成键值行的部分供视图层使用，HTTP 边界按原顺序生成文本。保留现有 `/api/changed_files` 的 `file/timestamp/delta_seconds` 映射。ANSI、日期排版、浏览器文本转义只在接口或渲染端处理。

`details=false` 只省去阶段结果等部分开销。当前完整快照仍会读取变更文件和 Sub。Web 的高频状态刷新可先使用已有的 `?details=false`，另行保留完整 Mission 请求。不得把该路径当作无扫描的 `activity()`，也不要因此让 single TUI 的高频刷新走完整快照。

### 4.2 Global 范围与任务树

| 查询 | 契约 |
| --- | --- |
| `global_views.inbox_state()` | 在 `GlobalInbox` 的锁内一次读取排队数、当前操作 ID 和最后一条请求的状态及必要错误信息。只统计 `queued` 为排队，运行中的回合单列 |
| `global_views.counts()` | 复用 `agent_counts()`，按工作流目录和允许的源目录计算，禁止把当前页行数当成全局统计 |
| `global_views.tasks(after, before, limit)` | 复用 `list_agents()`，保留 `agents`、`cursor`、`first`、`has_more`、`has_previous` 和 `watermark` |
| `global_views.changes(after, visible_ids)` | 返回可见行的更新、已显示行的移除、是否需重读当前页及下一变更游标。不向 UI 透出范围外的任务 |
| `global_views.children(task_id, after, before, limit)` | 只读展开节点的一页轻量子项和 `complete`。使用已有 `/children` 语义，不读取整个 Super 详情 |
| `global_views.conversation(after, generation)` | 从 Global 的 activity 事件选择本实例的用户输入和可展示的模型消息。返回原事件游标，保留流式片段 |

**增量刷新算法**

1. 初次或翻页时读取一个任务页，保存当前页的翻页游标和其 `watermark`。两种游标分开存放。列表按照 Master 页边界和现有 Global 范围过滤，不能因为本页过滤后为空而丢失下一页。
2. 在 `AgentSessions` 增加对外的作用域内变更查询，内部复用 `_visible()` 和 `_status()`。同一规则覆盖初始页与增量。先检查行是否仍在范围内，之后才更新已显示的任务。
3. 已显示任务删除或移出范围时移除该行并重读当前页。新增可见任务可能改变页边界时也重读。不可见且未展示的行不返回身份或内容。即使整批都被过滤，也要推进到服务端返回的变更游标。
4. 主动请求某个任务、详情或日志必须经过当前访问来源的授权检查。`visible_ids` 只用于决定页面差异，不作为凭证。对子项读取复用本轮已校验的父记录，避免每个节点额外发起一次实时状态请求。
5. 页切换时丢弃旧请求的响应。请求失败时保留最后有效页和旧游标，显示失败状态。单个子节点失败只影响该节点。UI 决定哪些节点展开、哪些在屏幕内，保留现有限制并发和隐藏页面停止轮询的行为。

### 4.3 Super、Sub 和历史详情

`TaskViews` 的输入来自已授权的访问来源。Global 使用会话的范围约束，attach 使用其已发现的 Master。对外提供以下查询。

| 查询 | 选择规则 |
| --- | --- |
| `initial_snapshot(...)` | 优先使用打开页面时传入的树节点或已保存快照。历史 Sub 信息不足时只补查精确记录，不等待实时详情 |
| `super_snapshot(task_id, ...)` | 读取当前任务，按需获取一次实时状态，再把当前页 Sub 摘要与实时子项合并 |
| `sub_snapshot(task_id, client_id, sub_id)` | 锁定所属执行，优先取这一个 Sub。执行已更换或目标已归档时读取精确历史，不使用同名的新 Sub |
| `events(stream, view, after, generation, ...)` | 用已选定的执行和尝试读取指定通道。事件刷新不重新计算完整详情 |
| `logs(stream, channel, ...)` | 精确定位执行、Sub 和尝试。准备日志只属于 Super。禁用、缺失、截断和可用分别返回 |

把 `_merge_sub_history()`、连接状态判定和同一执行内的字段补全从 `tui/agent_view.py` 提取到运行视图层。TUI 保留页面适配器，只持有上次快照、历史页缓存、翻页位置、事件游标和交互入口。缓存和前一次快照作为显式输入参与合并，输出不得修改传入的数据。

| 身份或版本 | 用在哪里 | 必须避免的错误 |
| --- | --- | --- |
| `task_id` | 一个 Master 内的逻辑任务 | 将其视作每次运行都唯一 |
| `task_id + client_id` | 一次 Super 执行、归档详情 | relaunch 后把旧 Mission、工具或回复合进新执行 |
| 再加 `sub_id` | 某执行中的逻辑 Sub、历史索引 | 用名字、树节点顺序或当前页下标匹配 |
| 再加 `sub_attempt` | 某次尝试的统计、日志与事件流 | 重试后继承前一次尝试的统计或事件游标 |
| `revision`、`control_revision` | 分别描述展示快照、阶段控制版本 | 把展示版本用于批准当前阶段 |
| `generation + cursor` | 一个执行流内某一事件通道的增量位置 | 用任务变更游标、另一个通道或上次进程的游标继续读取 |

**合并顺序**

1. 先确定 Master 记录中的任务和执行，以 `project_task_status()` 保护任务身份、进程状态、工作流、验收证据及已验收阶段。只允许相同身份的运行快照和保存快照补充展示字段。
2. 对子项按 `(client_id, sub_id)` 合并。保留现有尝试号和终态优先规则。新尝试缺少详情时清空旧尝试的统计、工具、文件和 Mission，禁止从父级补齐。继续用 `label_sub_agents()` 排序和命名。
3. 连接失败时，同一身份可保留上次成功快照并明确标为断开、只读，冻结计时。无快照则返回明确错误。目标不存在、没有权限和暂时连不上分别处理，不能把授权失败转成可继续访问的缓存命中。
4. `final` 描述最终展示，`partial` 描述展示缺失，`history_complete` 由 Master 的 `presentation_complete()` 决定。Super 只读且最终展示和历史确认均已到达、子项无错误时，才停止相应的历史补查。单次收到 `final` 仍可能有晚到的 Sub。
5. `status` 使用现有 `task_status()` 规则，保留 `process_status`、`execution`、`task_outcome`、`evidence_status` 的不同含义。受管验证任务是否成功验收，以 Master 的 `task_outcome=succeeded` 且 `evidence_status=accepted` 为准。`accepted`、`completed` 或某个 Sub 的 `verified` 均不能独自证明整项任务通过。

**需要补齐的传输接口**

在 `TaskClient` 中补声明已有的 `counts()`、`sub_status()`。给 `history()` 补齐反向翻页参数。为 `/children`、实时及历史事件、日志提供具名方法，如 `children_page()`、`events_page()`、`log_tail()`。视图层决定选择实时流还是归档，`MasterTaskClient` 负责拼路径、鉴权、解包和网络错误处理。同步更新测试中的模拟客户端。

保留 `TaskClient.status()` 返回已投影任务的现有约定。`AgentSessions.agent_status(live=True)` 获取该结果后只校验范围并附加会话信息。将 `_status()` 中附加工作流和续跑信息的部分提取出来，供实时和已保存路径共用。已保存路径从 `task()` 获取原始记录后先投影再附加信息。逐个核查现有调用点，避免对实时结果再次执行 `project_task_status()` 或改变 Agent 工具可见字段。

**示例场景**　用户停留在任务 A 的执行 C1、Sub S、尝试 2。Master 在快照请求后切到 C2。旧页面发出的事件请求即便得到 C2 的空页，也不得接收 C2 的游标。应查询 C1 的历史可用性，实时事件不可用时展示 C1/S/2 的文本日志状态。用户主动打开 C2 后，界面使用新流并单独维护游标。

### 4.4 实时输出与终端会话

- `EventBuffer.read()` 继续负责先按归属筛选、再分页。`sub_id=None` 表示全部，空字符串表示仅父级，具体 Sub 还要携带尝试号。`recent`、`tail`、`reset`、`gap`、`has_more` 与现有 HTTP 含义一致。
- `activity`、`system`、`raw` 和已有组合查询保留各自用途。视图层返回来源、类型、消息身份、正文及截断标志。TUI 的 Messages/Console 分配和 Web 标签、ANSI 展示、滚动与清屏留在界面。
- single TUI 的 `RuntimeSession.drain_output()`、`drain_messages()` 和 `completed_output()` 是会话消费操作。保留这些通道，避免同一条消息同时从会话和事件缓冲进入组件。Web 仍独立读游标，不能清空本地会话队列。
- Global 收件箱、实时事件和可选文本日志的保留范围不同。收件箱只保留全部未结束输入和最近 20 条终态记录，每轮最近回复最多 2,000 字符。历史事件不可用时如实说明，不能将日志解析成完整对话或当作验收证据。

### 4.5 Web Master 的本地查询

| 页面与入口 | 计划提取的逻辑 | 留在接口和管理服务的工作 |
| --- | --- | --- |
| `projects.html`、`/api/projects` | 读取项目身份、已登记任务与错误摘要。一个项目损坏不隐藏其他项目 | 允许目录、注册、启动、重启、控制锁及进程所有权 |
| `master.html`、`/api/agents` | 注册实例分页结果和关联任务的结构化字段。在线状态与任务执行状态分别返回 | 代理链接、ANSI 输出、网络地址、心跳接收与存活判定 |
| `task.html`、`/api/tasks`、`/api/task-changes` | 索引筛选、等待队列顺序、正反向分页、边界探测、摘要、计数和水位 | 路由参数、认证、管理操作与现有发布锁 |
| `history.html`、`/history`、`/execution/{client_id}`、`/subs`、`/sub/{client_id}/{sub_id}` | 精确身份查询、展示记录校验、只读状态和 Sub 归属 | 原有外层 `task`、`sub`、`history`、`subs` 响应结构与 HTML 渲染 |
| `/children`、`/events`、`/logs` | 子项摘要、历史可用性、日志目标与通道校验 | 下载流、媒体类型、已退出进程的日志收尾 |

表中任务子路径均位于 `/api/task/{task_id}` 下。CMD 的 `/api/tasks` 指当前工作流阶段，Master 的同名路径指受管任务。两者在内部应分别使用阶段查询和受管任务查询，禁止按 URL 名称强行合并。

`history.html` 目前展开整个 `display_snapshot` 覆盖基础记录。迁移时让服务端按身份和字段白名单准备展示数据，保留既有响应结构。页面从基础记录读身份与验收，从展示字段读 Mission、统计、工具和文件，去掉无条件整对象覆盖。保留缺失历史字段的提示和文本转义。

Master 的 `_save_db()`、`TaskStore.sub_page()` 中已有发布或刷新步骤，日志路由也会处理已退出进程的残余输出。提取时先用测试锁定这些步骤的时序，保留已有事务边界。新投影函数只处理分离出来的数据，不新增存储写入、进程探测或任务推进。

## 5. 控制边界与失败处理

| 交互意图 | 执行入口和约束 |
| --- | --- |
| single 的命令、补全、确认及 Ctrl-C | 保留 `RuntimeSession.execute_line()`、命令注册表及 `cancel_foreground()`。运行列表可以显示其他会话的任务，前台取消仍限本会话 |
| Global 输入和中断 | 输入走 `AgentSessions.submit_input()`。将页面直接读取 `inbox.active` 再取消的代码收回到会话方法。用观察到的操作 ID 核对并取消同一回合，不能误取消下一回合或 Super |
| Global 暂停、继续和结束 Super | 保留 `pause_super()`、`continue_super()`、`cancel_super()`，由原入口处理操作去重、排队和重新启动。页面切换和退出 TUI 不触发这些动作 |
| Super 指导、命令、暂停和审核 | 复用 `TaskClient.guide()`、`recover()`、`pause_task()`，补充具名命令与审核接口。暂停保持现有 `expected_client_id` 校验。审核使用阶段序号和 `expected_revision`，成功后再按 `issue_id` 恢复 |
| Sub 交互 | 当前可操作的 Sub 只向父 Super 传递带上下文的指导。历史 Sub 只读。暂停、审核和恢复仍在父级执行 |
| Web 操作 | 沿用 CMD 会话、工作区限制和 Master 的启动、停止、重排及删除处理。保留操作 ID、确认、错误码及 HTTP 状态码。任务页只读不代表 Global 无权发起续跑 |

查询不得触发模型、Checker、启动、恢复、审批或新建阅读证据。阶段文件的显式 `sync_history` 行为要单独保留在原操作路径，不能由普通浏览触发。审核成功但随后恢复失败时，保留已完成的审核事实并刷新问题状态，不自动重放两步操作。

当前并非所有远端写操作都接收执行身份参数。本次重构保留已具备的校验，不把 UI 当前显示的只读标记当作服务端校验。若需扩大写入保护范围，应单独定义请求变更、最终接收端校验与代理切换测试。

### 5.1 数据与错误契约

- 共享数据只返回可序列化的副本。新投影按用途列出字段，嵌套对象同样检查。普通视图不透传 `cfg`、后台对象、服务口令、环境变量、原始启动参数或未筛选的任务字典。`public_data()` 可分离数据，不能代替脱敏。Master 专用的命令查看继续走现有脱敏路径。
- 精确沿用已有错误类型及 HTTP 映射。任务不存在使用 `TaskNotFound`，暂不可达使用 `TaskUnavailable`，采集期间 Sub 变化产生的 `SubSnapshotChanged` 仍返回可重试的 503。维持路径错误、审核冲突和认证失败的原有响应。禁止在 Runtime 创建 HTTP 异常。
- 「成功查询到空页」「历史不可用」「部分数据未到达」「连接失败」分别表达。历史事件不可用按现有 `available=false` 和说明返回，不能用成功的空列表掩盖通信失败。只对有明确相同身份和可见权限的数据保留上次结果。
- 查询结果不承诺跨进程原子快照。按来源使用已有锁取得所需副本，锁外做远程 I/O 和展示计算。不可跨网络等待持有新增的全局锁。对不再匹配目标、页面或尝试号的异步返回丢弃整份结果，包括游标。

## 6. 分步实施与验收

建议按下表顺序交付。先建立数据契约和查询实现，再切换现有使用方。每一步随改动更新直接调用方与测试，避免长期保留两套实现或增加运行开关。

| 步骤 | 主要改动 | 完成条件 |
| --- | --- | --- |
| 0　记录现状 | 用当前测试夹具补充同源对照用例。覆盖实时、已保存、断开、重试、历史不完整和跨项目同名任务 | 明确每种来源的字段、缺失值、命令权限及调用次数。测试不依赖真实模型 |
| 1　实现本地视图 | 新增 `contracts.py`、`local.py`，从 `runtime/agent_view.py` 提取可共用的面板字段，接入已有控制器和工作区查询 | 单独调用可获得稳定结构。轻量查询不读历史、不扫文件，修改返回值不影响下一次读取 |
| 2　实现多 Agent 视图 | 补齐 `TaskClient`，提取会话变更、收件箱快照、Super/Sub 合并与事件选择。以现有页面适配器作为首个内部调用者 | 不导入 Textual 或 FastAPI 即可测试核心查询。Global 与 attach 对同一执行的共同字段一致，范围外数据不可见 |
| 3　实现管理视图 | 从 `api_master/routes.py` 提取任务列表、历史分页和子项选择，复用 `TaskStore`。管理服务保留发布时序和敏感数据处理 | 真实存储的首尾页、搜索、队列重排和反向翻页与当前行为一致。读取列表不轮询所有子进程 |
| 4　迁移 single TUI 和 CMD Web | 改 `tui/app.py`、两个面板组件、`api_cmd/server.py`、`stage_routes.py` 及对应页面请求。文件路由复用既有访问服务 | 相同来源的统计、阶段和工具数据一致。面板每轮只查一次统计。保存工作区与宿主隔离，终端脱离重连无重复消息 |
| 5　迁移 multi TUI 与 attach | 改 `global_app.py`、`agent_view.py`、`agent_screen.py`、`cli/attach.py`。移除页面直连 Master、私有范围判断和直接遍历收件箱 | 页面仅选择目标、保存局部状态和渲染。慢状态请求不阻塞事件。切页、重启、审核、恢复和旧执行只读用例通过 |
| 6　迁移 Web Master 并收尾 | 切换项目、注册实例、任务、历史和日志读取。检查 `history.html`、`task.html`、`projects.html`、`master.html` 和 CMD 代理路径 | HTTP 与 JS 契约测试通过，真实 single/multi 项目独立启动、停止与重开。清除重复算法，更新权威开发架构文档 |

**首个可评审改动**只需做步骤 0 中的面板用例与步骤 1 中的 `panel()`、`activity()`、`changed_files()`。用同一个 Host 对照现有控制器和查询返回值，再让已有快照构造使用共享字段。此时无需改页面、公开路由、多 Agent 控制或持久化格式。之后补齐本地查询，再推进多 Agent 和管理视图。

### 6.1 回归矩阵

| 验收点 | 现有测试入口（均在 `tests/`） | 需要补充的关键断言 |
| --- | --- | --- |
| 分层和装配 | `test_dependency_boundaries.py`、`test_runtime_import_boundaries.py` | 视图模块无 HTTP、Textual 依赖。两个 Host 不共享选中目标或游标 |
| single TUI | `test_task_panel.py`、`test_tui_parity.py`、`test_tui_performance.py` | 面板与状态栏复用一次统计。慢扫描不重入，失败后保留显示并可再次刷新 |
| CMD 及工作区 | `test_control_api_runtime.py`、`test_workspace_history.py`、`test_api_cmd_complete.py` | 对同一输入比较 Python 与 HTTP 的业务字段，分别检查响应格式。无 Host 构造可用，已保存目标无宿主输出 |
| Global 与 attach | `test_global_tui.py`、`test_global_agent.py`、`test_global_controls.py` | 初始页和增量范围一致。仅含隐藏任务的变更页仍推进游标。中断不波及下一回合 |
| 实时与历史 | `test_agent_session_transport.py`、`test_agent_presentation_regressions.py`、`test_agent_states.py`、`test_runtime_events.py` | 重启、空事件页、同名 Sub、重试和晚到历史均隔离。日志不可用与空输出可区分 |
| Master 和规模 | `test_master_managed.py`、`test_runtime_scaling.py`、`test_project_workspaces.py` | 万条历史下只读取当前页摘要。列表无逐任务 CMD 探测，事件轮询无额外详情调用，项目之间无串读 |
| 浏览器端 | `test_agent_requests.js`、`test_console_view.js`、`test_history_pagination.js`、`test_project_page.js` | 旧响应不覆盖新页，代理下请求正确，历史展示字段不能覆盖身份和验收结果。跨标签清屏不删除共享事件 |

建议新增 `tests/test_runtime_views.py` 覆盖查询契约和无副作用检查。多 Agent 情形复杂时拆到 `tests/test_task_views.py`。对照测试使用同一份固定输入，显式写出期望的身份、阶段、权限和错误值。只在时间戳等自然变化字段上固定时钟，不做大段易漂移的页面字符串比对。

### 6.2 交付与回退

每个步骤独立运行对应回归组。整合时执行框架测试、`node --test tests/test_*.js`、受影响 Python 文件的编译检查和 `git diff --check`。对安装态和源码态分别检查新包可导入。维护文档只更新通用架构与多 Agent 架构中实际变化的部分。

保留一次人工联合验收。用同一实例同时打开 TUI 与 CMD Web，观察阶段、统计、文件和活动命令，清空一个窗口的显示后确认另一个窗口不受影响。再从 Web Master 打开 single 和 multi 项目，检查代理、任务重启、历史只读与项目独立关闭。自动化用例未覆盖的视觉或真实浏览器行为应单独记录。

没有配置、历史格式或数据库迁移。若某一步回归，撤回该步的使用方切换与配套内部接口改动，保留此前已验证的步骤。不得回退用户任务状态或要求清理工作区。
