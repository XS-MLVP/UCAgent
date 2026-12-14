
# 多 Agent 开发架构

本页面向维护调度、授权、后端和验收代码的开发者。用户启动和工具调用契约以 [多 Agent](../02_usage/11_multi_agent.md) 与 [Global Agent](../02_usage/13_global_agent.md) 为准；通用分层见 [架构与工作原理](02_architecture.md)。

## 角色、进程与源码所有权

```text
Global 宿主：持久对话、目录、任务复用与结果通知
  └─ 共享 Master：准备、启动队列、生命周期、历史与结果验收
     └─ Super 任务进程：一个工作流、StageManager、规划和委派
        └─ Sub 执行会话：授权范围、角色工具、后端与提交
```

这棵树表示职责委托。Global 通过任务客户端调用 Master；Master 服务可由 Global 宿主创建，也可由同项目的独立 Web Master 宿主提供。Master 启动独立的 Super 任务进程；Super 在自身进程中调度 Sub 会话，命令行后端再启动各自的 CLI 进程。LangChain 与命令行后端遵守相同的工作流授权和验收规则。

| 代码位置 | 所有权 |
| --- | --- |
| `ucagent/core/multi_agent/mode.py` | 公开 single/multi 与内部 Super 身份校验 |
| `ucagent/core/multi_agent/global_agent/` | 工作流目录、启动契约、角色工具、产物回执验证 |
| `ucagent/runtime/agent_sessions.py` | 持久会话引用、兼容任务发现、任务操作与通知 |
| `ucagent/runtime/task_contracts.py` / `ucagent/runtime/agent_view.py` | 与传输无关的任务客户端契约、Global/独立 TUI 共用的状态投影 |
| `ucagent/runtime/task_queue.py` | 同一份任务记录的排队顺序、会话并行与资源容量规则 |
| `ucagent/runtime/task_store.py` / `ucagent/runtime/workflow_evidence.py` | 管理记录的事务提交、历史与预算；退出证据复核及验收快照发布 |
| `ucagent/runtime/agent_events.py` / `ucagent/runtime/events.py` | Global 输入/结果串行投递、有界恢复窗口和实时事件缓冲 |
| `ucagent/interfaces/server/api_master/` | Web/Multi 共用的 HTTP 路由、执行器与准备/relaunch 协调；`task_client.py` 实现 HTTP 适配 |
| `ucagent/interfaces/server/api_cmd/` | 统一运行状态、事件、操作、暂停、指导与审核接口 |
| `ucagent/core/multi_agent/super_agent/service.py` | 计划、Sub 调度、取消、执行结束后的验收 |
| `ucagent/core/multi_agent/super_agent/supervisor.py` | StageDriver、阶段授权 lease、独占写入与 step token |
| `ucagent/core/multi_agent/super_agent/worker.py` | Sub 工具绑定、输入输出边界和提交前条件 |
| `ucagent/core/agent/session.py` / `ucagent/core/backends/cmdline.py` | 后端执行会话、客户端端点/配置/进程生命周期 |

`launcher` 连接这些组件并注入端点工厂和任务客户端；core 不导入运行层或界面层来创建网络服务。公开 `multi` 的跨工作流选择属于 Global，受管 Super 禁用 `runtime_options.workflow_handoff_enabled`。同进程接力由 `ucagent/launcher/workflow_handoff.py`、`ucagent/runtime/workflow_handoff.py` 和 `ucagent/core/workflow/` 实现，是另一条内部执行路径，见[公开工作流接力](../02_usage/12_workflow_handoff.md)。

## 项目路径与所有权

`util/project.py` 解析项目根并读写 `.ucagent/project.json`；`launcher/preparation.py` 持有项目控制锁直到退出，派生执行目录和日志路径，将 `project_root` 与任务 workspace 分开传递。single 直接使用项目根，Global 使用 `output/default/global/`，内部 Super 保留自己的任务工作区，不再声明顶层项目。源码发现排除项目日志及受管输出树；准备复制时允许[显式选择已有业务工作区](../02_usage/15_workspaces.md#配置输入与日志)作为来源。

`api_master/projects.py` 将项目根登记到现有工作区存储，复用 launch/relaunch 和任务执行器，校验相同的项目身份和控制锁，不另建调度器。独立 Web Master 将管理记录写入 `.ucagent/master_db/`，自己的控制状态写入 `.ucagent/master/`，避免覆盖业务项目的阶段检查点。目录、配置和使用限制以[项目工作区](../02_usage/15_workspaces.md)为准。

`tests/test_project_workspaces.py` 覆盖默认路径、独占锁、CLI/Web 互开、single/single、multi/multi 及混合项目的独立生命周期、本地插件发现和 Global→Super→Sub 完成链；`tests/test_project_page.js` 覆盖页面登记与执行控制。

## Master 与 runtime 的边界

`AgentSessions` 接收 `TaskClient`，不构造 HTTP 路径、解析响应外壳或捕获 requests 异常。HTTP 适配器将连接失败映射为 `TaskUnavailable`，任务不存在映射为 `TaskNotFound`。Global 和独立 TUI 使用同一个状态投影；运行快照不能覆盖任务身份、进程状态和验收证据，也不能把另一个 client 的运行状态合并到当前执行。

Master 保留唯一任务集合、启动锁和执行器；`TaskQueue` 使用这份集合排序，判断会话并发与命名资源容量。Master 收到 `waiting_human` 且 `workers_drained=true` 的心跳后可释放这些配额；工作区仍由原执行持有。`TaskStore` 和 `WorkflowEvidence` 接收明确的数据及历史根目录。Master 的监控循环负责进程和服务探测；查询列表时只读取所选页，列表状态可能滞后一个监控周期。Global 每轮读取最多 100 条变更及 100 个活动引用，再查询所涉任务；详情和待完成的续跑可查询目标任务的 CMD，无需探测全部进程。

`ContinueSuper` 的进程选择和后续恢复由 `AgentSessions` 负责，复用现有通知循环推进。待完成请求绑定当前 client 和原中断；异步命令按 operation ID 查询，不重复提交。成功恢复后不自动处理新中断；取消撤销待完成续跑，Global 重开时将未完成续跑标记为中断，等待新请求。Master 仍独占实际启动、停止与资源配额。

源文件清单和通用复制共用排除规则；普通隐藏文件参与摘要。Master 入队时校验并保存清单，准备前后重新比对，复制时再校验实际写入字节。选中的配置文件由已解析的业务配置摘要覆盖，模型供应商切换仍可复用业务进度。源码变更导致明确失败，需要按更新后的输入重新提交；不在旧业务指纹下悄悄替换内容。

持久化边界如下：

- `TaskStore` 使用 `management.sqlite3` 的 WAL/FULL 事务，同时提交改变的记录、索引计数与变更事件。读取不会隐式提交待完成的修改。私有启动材料保持独立的受限文件和摘要引用；日志、回执及已验收产物保持原位置，不声称与外部文件形成一个数据库事务。旧 JSON 数据仅由显式停机导入命令读取。
- inbox 保留全部待处理输入、最近 20 条终态及每轮最多 2000 字符的最近 assistant 回复；历史只保留 ID/请求/终态去重记录。保存与日志开关独立，通知不会因输出淘汰而重新投递。
- EventBuffer 仅保留有界实时事件，不写输出归档或恢复检查点。可选文本文件由现有日志入口和 runtime 输出补充入口写入；通过 actor 上下文分流至独立 handler，显式延迟标记防止消息、终端回显和 system/raw 重复写入。两类 multi 文件均轮转，Sub 结束释放 handler。

## 事件归属与展示契约

生产者通过 `source`、`kind` 和 `message_role` 区分消息与系统输出。Super/Sub TUI 用 `event_display.py` 将事件送到 Messages 或 Console，HTTP 不展示；归属依据结构化字段，例如 `worker_id` 和 `worker_attempt`。私有 MCP 归所属会话，共享服务归宿主。事件用 `id` 和 `time` 标识；分页的 `generation`、`cursor` 和 `gap` 用于处理重启与缓冲淘汰。

工具事件的 `text` 是显示投影，`content` 保存原始正文。MCP 适配优先使用工具的 `format_mcp_message`；未定义时对结果使用既有 `display_result`，剩余字典/列表通过 `format_message_value` 渲染。字符串保持原文，MCP 实际返回值不变。显示字段不能替代协议数据或验收证据；日志路径与保留边界见 [Global Agent](../02_usage/13_global_agent.md#消息与日志的本地保存)。

## 多层状态不能合并为一个 done

| 层次 | 通过或结束的意义 | 尚不能推出 |
| --- | --- | --- |
| BatchTask | 当前批产物通过，可推进下一批 | 全阶段完成 |
| Sub 提交 | 结果已提交，准备停止当前执行 | 子进程/工具已退出、产物最终通过 |
| Sub 验证 | 授权输入输出检查通过 | 整个授权范围的最终门禁通过 |
| StageDriver 收尾 | 所有写入者停止后，授权范围通过适用验收 | Super 进程已退出或 Global 已接收结果 |
| Super 回执 | 框架记录工作流完成及产物摘要 | Master 已复核 task/client 身份、退出结果和文件 |
| Master 验收 | 退出、阶段与产物证据均通过复核，可供 Global 引用 | Global 已处理结果通知 |
| Global 请求完成 | 子任务终态与结果通知处理结束 | 进程必须退出；还取决于退出选项 |

UI 快照、调度状态和业务回执应保留各自含义，不通过改名或复制状态字段让它们“看起来一致”。用户侧证据位置与退出条件见 [Global Agent](../02_usage/13_global_agent.md)。

## 授权与阶段推进

StageDriver 为当前委派建立 lease，记录授权根、子阶段序列和预期阶段位置。它在独占所有权下调用原有 StageManager；迟到请求不能越过失效授权或已经改变的当前阶段。

- `Check` 在当前授权步骤执行原有检查和 BatchTask 转换。正常下一批继续使用同一 Sub，不返回 Super 重新规划。
- `CompleteSubStage` 只能推进当前授权后代。调用必须携带最新 `step_token`；返回后按新的 tips/token 继续。仍持有有效 lease 时，使用旧 token 返回 `STALE_STEP_TOKEN`。
- `step_token` 用于子阶段授权，不等于 HTTP/人工审核使用的 `control_revision`。二者解决不同范围的过期写入问题，不能互换。
- 单阶段 `ready` 提交要求当前检查有效、所有批次通过、适用 Skill 证据与 journal 就绪。可能改变业务结果的工具调用会使此前检查凭据失效，需要重新 `Check`。
- 子树提交要求授权子阶段全部结束；文件任务不获得阶段工具，按显式输入/输出与产物契约验证。`needs_attention` 可以报告未完成工作，但不绕过成功验收。

工具是否提供、由谁调用，以 [角色工具矩阵](../02_usage/11_multi_agent.md#role-tool-matrix) 为准。不要为了统一工具名而重新给 Sub 或监督角色暴露根阶段 `Complete`。

## 提交、执行退出与最终验收

Sub 返回结果后，执行线程仍负责关闭工具与后端、检查受保护输入以及验证/发布声明产物。构造中、执行中、已提交未退出和取消未退出都保留容量占用。调度器不能因为收到提交文本就提前释放名额或启动冲突写入者。

全部写入者停止后，`_accept_scope` 重新计算产物摘要，再调用 `StageDriver.finish`。普通根阶段执行原有最终门禁；纯分组根在授权后代均完成后收拢范围，不凭空增加父 Checker。两种分支对应不同阶段结构，而不是两套业务正确性标准。

Super 实际零退出后，Master 要求收到最终退出心跳，并验证回执中的 task/workspace/client 身份、工作流、阶段和产物。Master 校验字节后发布只读验收快照，Global 以该结果作为交接来源，读取或复制时再校验摘要。

## 取消、恢复与安全边界

取消请求、后端停止、工具 drain 和阶段授权释放是不同事件。恢复规划必须基于最新批次状态；预算累计和已完成批次不能因为换 plan/task 名称而被重置。存活暂停任务通过 CMD 恢复；进程已退出的任务通过同一个 `/api/relaunch` 原地继续，保持 task/workspace，换 client。

阶段文件集合由 VerifyStage 按原始声明统一解析，读取门禁和恢复快照共用该规则。现有暂停快照覆盖已完成阶段及当前阶段；它是暂停时的比较基线，不是阶段完成时的验收版本。启动先恢复 StageManager 进度及 Super 中断状态，有中断时延迟当前 Checker 初始化，直到恢复请求完成文件比较。验收失效复用 `invalidate_from`，保留文件、历史及 BatchTask 检查点。阶段进入动作与进程运行态重建分开；Global 的现有通知循环统一跟踪 CMD operation，传输层不重复轮询。

任务恢复状态统一保存在现有工作流进度文件中，默认 `.ucagent/ucagent_info.json`，也遵循 `vmanager.progress_file`。`multi_agent` 保存 Super 预算、待处理事项、指导和暂停文件证据；工作流身份复用原字段，阶段身份取各阶段记录的稳定 `name`，不使用随批次变化的显示标题；已恢复问题 ID 从恢复历史生成。批次清单保存在 `stages_info[index].meta_data.batches`，以 Checker 序号和批次名定位，在阶段元数据恢复后加载。StageManager 是唯一原子写入入口；嵌套或重叠的阶段、批次、恢复更新结束后统一提交，保留各方最新发布的状态，写入方不反向获取 Super 锁。这只保证状态一起提交，不将外部工具执行变成事务。运行配置、产物历史和 Master 管理记录仍由各自模块保存。检测到独立 Super 或批次恢复文件的工作区会在写入进度前明确拒绝；应使用对应版本继续或另建工作区，不自动迁移、覆盖运行数据。

阶段/子树任务继承工作流写策略。拆分文件任务的写权限仅覆盖声明的输出：使用 MCP 后端时，任务在私有目录中读取声明输入和已有输出的副本，验证后发布声明产物；LangChain 文件任务则在原工作区中通过受限文件工具写入。目录隔离、只读约束和 MCP 授权不等于操作系统沙箱。端点凭据和生成配置不能写入公开诊断。

## 修改后的验证重点

- 授权过期、错误阶段、旧 token、重复/迟到提交不能推进阶段。
- 多批任务保持同一 Sub；失败恢复读取最新批次，提交过早不会结束可继续修复的会话。
- 子树与单阶段、纯分组与带门禁根、文件任务分别覆盖成功和拒绝路径。
- 提交后产物变更、受保护输入变更、缺失 journal/Skill、伪造回执均不能通过。
- 取消过程中不提前释放容量；所有写入结束后才收尾，CLI 不回报 session ID 时不恢复到不相关会话。
- 共享 Master 的准备失败、原地 relaunch、回执身份/摘要错误、结果通知和自动退出分别验证；覆盖隐藏输入及排队/复制时变更、任务删除、批量查询、归档去重、日志尾部恢复和多文件提交故障，以及单写者锁、递增编号、迟到心跳、请求幂等与持久预算。

确定性离线后端适合验证调度与协议，不替代真实模型、MCP 客户端能力限制和 EDA 工具的集成验证。文档中的公共标识符和启动示例也应随契约测试更新。

文档回归分两层：`tests/test_docs_contracts.py` 在单元测试中验证启动示例、Make 展开命令、示例导入与中英文标识符；`tests/test_docs_i18n.py` 在安装文档依赖后验证实际站点的双语页面、导航和锚点。修改导航或页面后还应执行 `mkdocs build -f mkdocs.yml --strict`。分层约束由 `tests/test_dependency_boundaries.py` 检查。


## 历史存储与资源边界

| 范围 | 当前行为 |
| --- | --- |
| Master 管理状态 | SQLite 索引查询，事务只更新脏记录；总数由事务内计数维护 |
| Global 引用与通知 | 引用与去重位置落盘，活动引用分批轮转，按变更游标处理；收件箱满时不推进游标 |
| Super 已结束计划 | 已退出且未被当前恢复事项引用的旧计划归档；当前计划与待恢复对象保留 |
| 普通心跳 | 发送当前摘要；结束的 Sub 每批最多 20 条，Master 提交后确认游标，退出前排空未确认批次 |
| 操作完成记录 | 匿名磁盘 SQLite 保存结果，线程退出后释放运行对象；当前实例内仍可按 ID 查询 |
| 文件展示与页面 | 最近文件扫描共享一秒缓存；Sub 文件基线存临时磁盘索引；仅活动页轮询，保留两个隐藏页的界面对象 |

每个记录集合最多缓存 64 条干净记录，序列化数据总量上限 2 MiB；脏记录与调用方仍持有的活动记录不受淘汰。数据库页缓存为 2 MiB。文件列表缓存最多 16 个查询、2 MiB 路径数据；这不是 Python 总堆/RSS 的硬限额。固定活动负载下，历史增长应体现在磁盘，而非常驻对象数。活动任务、尚未消费的输入、单个大产物及显式源码发现/历史搜索仍有实际资源成本；磁盘历史不会自动删除。

Master 的任务列表 `/api/tasks` 支持 `after` 或 `before` 及 `limit`，每页最多 100 条摘要；`/api/task-changes` 使用数值游标。详情位于 `/api/task/{task_id}`，同一路径追加 `/history`、`/workers` 查询执行或 Sub 历史，追加 `/execution/{client_id}` 或 `/worker/{client_id}/{worker_id}` 查指定记录。CMD 的 `/api/runtime/status` 只附活动操作元数据，完成历史使用 `/api/operations?after=...&limit=...`，详情使用 `/api/operations/{operation_id}`。等待队列每轮按索引读取最多 100 条候选；无可执行候选时在下一周期继续后面的窗口。Web 调整顺序只作用于一个完整的连续窗口。

任务列表支持重复的 `status` 参数，例如 `status=running&status=stopping`，在同一次分页查询中按状态并集筛选；其他范围条件继续同时生效。Global 退出时合并查询活动状态，按 `task_id/client_id` 记录已受理的结束请求，每 0.5 秒检查收尾进度；传输结果不确定时允许重试，已在结束中的执行不重复提交。退出前仍等待活动控制调用和任务收尾。

CMD 的 `operation_id` 必须属于当前执行器，不能仅凭业务结果包含 `id/state` 就复用它。同步指导命令返回可查询的已完成操作，其结果另存指导消息的排队状态；命令受理与指导被消费仍是两件事。

Super 历史位于业务工作区 `.ucagent/multi_agent/history/<history_id>.sqlite3`。进度记录保存 `history_id`、累计指标及稳定的预算身份。新工作流生成新身份，续跑沿用原身份；归档期间仍消耗自动规划时间，人工等待和进程停止时间不计入剩余预算。原阶段/批次验收状态保持由 StageManager 管理。历史不是批准恢复或补充预算的依据。

升级时先停止 Global、Master 和全部 Super，备份管理目录与任务进度文件，再显式运行：

```bash
python -m ucagent.runtime.task_store import-json /absolute/project/.ucagent/master_db
python -m ucagent.runtime.task_store import-session /absolute/session/default
python -m ucagent.runtime.task_store import-super /absolute/workspace/.ucagent/ucagent_info.json
```

自定义统一进度文件时，向 `import-super` 传实际进度 JSON。Master/Global 导入使用现有写入锁、临时数据库、完整性检查和原子发布；Master 保留原 JSON，Global 将旧清单保存为 `session.pre-import.json`。若 Global 数据库已发布而清单尚未更新，可重复同一导入命令完成发布。Super 导入将检查点转换为带历史 ID 和预算引用的格式，保留原阶段与预算余额，并在文件名后追加 `.pre-import.json` 保存备份；旧进程不使用此导入锁，必须先停止。未完成的旧 Master `pending_commit.json` 必须先用原版本完成恢复。运行时不自动转换旧状态。

规模回归见 `tests/test_runtime_scaling.py`：100、1000、10000 条历史下验证缓存、Python 分配量、索引查询工作量、单记录增量写入、迁移锁与发布故障恢复；操作归档另覆盖 2000 次完成调用。这些确定性检查不能替代真实模型/CLI 后端的长时间浸泡测试。


### 展示快照与界面资源

任务摘要、执行展示和验收记录分别保存。Master 的 `displays` 集合按 `task_id/client_id` 保存阶段完整标题、失败次数、用时、统计、工具调用和最近文件；摘要接口不携带这些详情。Super 在运行期间保存最新展示，在执行停止且资源释放前保存最终展示，本地副本位于 `.ucagent/display/<client_id>.json`。Master 持久化后返回版本确认；过期版本和最终快照之后的普通更新不能覆盖历史。展示记录不参与任务验收。

任务完成、断连和重新打开时沿用同一阶段渲染格式。断连时显示最近有效内容；正常结束后计时冻结。未保存的历史字段显示不可用。Sub 在执行收拢后、释放执行对象前保存统计，父级验收后再更新相关阶段结果。通过父级 CMD 的 `/api/runtime/worker/{worker_id}` 可读取单个 Sub，避免采集其他 Sub 的文件和统计。

实时树、单个 Sub 查询和持久展示共用同一次 attempt 的调度事实与展示数据。采集期间发生重试、归档或执行切换时重新读取，最多尝试三次；持续冲突时实时接口返回 503，前端保留最近有效内容，不能拼接旧统计与新执行编号。文件扫描不持有调度锁。

Global 树按展开分支读取 `/api/task/{task_id}/children`，当前页之外的数据不进入节点缓存。任务与 Sub 历史支持前后游标分页；全局活动数量由范围内的活动任务聚合得到。Global 任务分页控件位于右侧 Agent 树底部，仅在存在多页时显示。Super 左栏直接展示阶段和 Sub 树，历史分页使用树内入口；Sub 页面不显示下级 Agent 区域。Super/Sub 左下角的 `ESC Back` 快捷键标签支持鼠标点击，与键盘 `ESC` 共用返回逻辑；若帮助、滚动或补全处于打开状态，先退出该状态，再返回上一界面。Sub 名称采用“阶段序号-阶段名-Sub 序号”，两个序号均从 1 开始，Sub 序号复用持久化的阶段内创建序列，翻页、重新打开和恢复执行均不重编号，当前与历史 Sub 按阶段顺序合并展示，读取错误在所属区域呈现。Web 历史链接进入 `/task/history/` 的可读详情页面。

页面回收保留当前 UI 会话内的草稿、已渲染消息尾部、Console、浏览位置与分栏尺寸，保存到会话独占的匿名临时 SQLite；内存只保留最近页面，临时数据不作为跨进程日志归档。原有日志开关继续决定重启后的日志可用性。历史详情和最终展示按需读取，隐藏页面停止状态与事件轮询。恢复页面同时恢复自动跟随或手动滚动状态。只有最终展示已保存且退出心跳确认历史上报完成后，浏览缓存才停止补查。阶段与 Sub 状态不变时，后台完整展示采集间隔为 30 秒；阶段／Sub 状态变化和退出时立即采集。文件相对时间由时间戳推算，不随每次心跳重复持久化；已打开详情页的实时刷新保持不变。

对 Master 当前任务记录中已完成、但缺少展示快照的执行，可停掉 Master 后运行：

```bash
python -m ucagent.runtime.task_store repair-displays /absolute/project/.ucagent/master_db
```

该操作取得写锁、建立 `management.before-display-repair.sqlite3` 备份，优先读取注册工作区中同一执行的本地展示副本；副本不存在时，从同一执行的最终心跳恢复已保存的阶段展示字段；可重复运行，不修改验收结果和产物，不推测缺失的模型、工具或文件统计。若本地副本和原始最终心跳都已删除，则无法通过此操作还原。
