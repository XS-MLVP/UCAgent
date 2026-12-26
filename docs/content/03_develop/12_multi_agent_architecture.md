
# 多 Agent 开发架构

本页面向维护调度、授权、后端和验收代码的开发者。用户启动和工具调用契约以 [多 Agent](../02_usage/11_multi_agent.md) 与 [Global Agent](../02_usage/13_global_agent.md) 为准；通用分层见 [架构与工作原理](02_architecture.md)。

## 角色、进程与源码所有权

```text
CLI / Make          Web Launch          Global（可选的跨工作流编排）
    └───────────────────┴──────────────────┘
                        ↓
         同一管理根的 Master 管理准备、排队、派发、历史和验收
              ├─ Single 进程执行一个工作流
              └─ Super 进程执行一个工作流
                   └─ Sub 会话执行授权范围内的子任务
```

Single 和 Super 分别持有一个 RuntimeHost 和一份 StageManager 状态。TUI、Console 和浏览器通过运行视图读取同一次执行，按会话保存目录和事件游标。Super 调度 Sub 会话，命令行后端还可启动自己的子进程。关闭界面或 Global 不会停止已有任务。

| 代码位置 | 所有权 |
| --- | --- |
| `ucagent/core/agent/mode.py` | 公开 single/multi 模式与内部 Super 身份校验 |
| `ucagent/core/task/` | 应用工作流目录、启动 Profile、业务摘要、输入引用和回执契约 |
| `ucagent/core/orchestration/` | Global 的请求、策略、DUT 选择和会话工作流 |
| `ucagent/runtime/management/settings.py` | 预览和派发共用配置覆盖顺序，Master 最后绑定执行身份 |
| `ucagent/runtime/global_session/sessions.py` | 持久会话引用、兼容任务发现、任务操作与通知 |
| `ucagent/runtime/task_contracts.py` / `agent_view.py` | 与传输无关的任务客户端接口、Global 与直接接入任务的 TUI 共用的状态视图 |
| `ucagent/runtime/management/` | `MasterManagement` 持有同一管理根的写锁、队列、准备作业、监控循环和证据验收状态 |
| `ucagent/runtime/task_queue.py` | 同一份任务记录的排队顺序、会话并行与资源容量规则 |
| `ucagent/runtime/task_store.py` / `workflow_evidence.py` | 管理记录的恢复式提交、历史与预算；退出证据复核及只读产物发布 |
| `ucagent/runtime/global_session/events.py` / `ucagent/runtime/events.py` | Global 输入/结果串行投递、有界恢复窗口和实时事件缓冲 |
| `ucagent/interfaces/server/api_master/` | HTTP 路由、文件选择、启动选项、进程和容器适配、续跑检查。`task_client.py` 实现 HTTP 客户端 |
| `ucagent/interfaces/server/api_cmd/` | 统一运行状态、事件、操作、暂停、指导与审核接口 |
| `ucagent/core/multi_agent/super_agent/service.py` | 计划、Sub 调度、取消、执行结束后的验收 |
| `ucagent/core/multi_agent/super_agent/supervisor.py` | StageDriver、阶段授权 lease、独占写入与 step token |
| `ucagent/core/multi_agent/super_agent/sub.py` | Sub 工具绑定、输入输出边界和提交前条件 |
| `ucagent/core/agent/session.py` / `ucagent/core/backends/cmdline.py` | 后端执行会话、客户端端点/配置/进程生命周期 |

启动层负责组装这些组件并注入服务端点和启动能力，核心模块不会反向导入运行层或界面层来起网络服务。Global 可以编排 Single 和 Multi 工作流，见[工作流接力](../02_usage/12_workflow_handoff.md)。

## 工作区路径与所有权

`util/workspace_identity.py` 分配编号并校验身份。`launcher/preparation.py` 持有执行锁，分开传递 `launch_root` 和运行目录。Single 和 Super 使用任务目录的 `.ucagent/workspace.json`，Global 使用 `global/.ucagent/global.json`。

`runtime/executions.py` 保存本机执行快照与私有回环端点。`runtime/management/continuation.py` 发现同根编号 Single，核对目录身份与当前执行，复用任务历史和 CMD 代理。`interfaces/terminal/remote.py` 为在线任务提供终端会话。`SavedTaskViews` 只读查询指定执行和 Sub 尝试，`SavedGlobalViews` 读取离线 Global 树。

`runtime/task_workspaces.py` 为 Single 和 Super 构造同一种准备作业。CLI 在启动流程中等待准备完成，Make 转发 CLI 参数，Master 将准备作业放入现有任务队列。Web 的 `api_master/manual_launch.py` 负责表单与 DUT 来源适配，任务分配、准备、进程执行及恢复继续复用共享实现。

Master 将管理记录写入 `.ucagent/master_db/`，将自身控制状态写入 `.ucagent/master/`。任务详情返回当前可用操作，连接和控制请求须核对执行标识。详见[任务工作区](../02_usage/15_workspaces.md)。

`tests/test_workspace_discovery.py` 和 `tests/test_workspace_attachment.py` 覆盖发现、锁、跨入口恢复、历史和管理根隔离。`tests/test_manual_launch.py` 覆盖 Web 表单、准备与队列。

## Master 与 runtime 的边界

`GlobalSession` 只通过 `TaskClient` 通信，不拼接 HTTP 路径、解析响应外壳或捕获 `requests` 异常（HTTP 适配器会把连接失败映射为 `TaskUnavailable`，任务不存在映射为 `TaskNotFound`）。Global 和直接接入任务的 TUI 共用同一套状态视图；运行快照只用于展示，不会覆盖任务身份、进程状态或验收证据，也不会混入其他 client 的状态。

`WorkflowSelection` 单独表示工作流执行方式与编排关系。任务列表和详情按执行角色给出 `agent_mode`，`submission_source` 记录提交来源。关联 Global 时必须同时提供 `owner_session_id` 和 `request_id`。

| 入口 | 执行方式 | 当前启动路径 |
| --- | --- | --- |
| CLI 或 Make | Single | Master 准备和调度 Single，前台等待或接入 |
| CLI 或 Make | Multi | Master 直接启动 Super，无需 Global |
| Web Launch | Single | Master 排队并启动 Single |
| Web Launch | Multi | Master 排队并启动 Super，直接提交的任务没有 Global 会话 |
| Global | Multi | 按会话与请求提交 Super，可关联前序产物 |
| Global | Single | 按会话与请求提交 Single，共用回执验收与输入绑定 |

直接启动的 Super 共享并行上限，每个任务单独记录重试预算。Global 的 Super 并行上限按会话计算，启动预算按会话与请求计算。具名资源在同一管理根内共享，暂停后需等待 Sub 收拢才能释放。

`MasterManagement` 独占管理根的写锁。独立宿主可以不打开端口，直接使用以下操作。

| 操作 | 管理服务负责的行为 |
| --- | --- |
| `submit()` | 在同一把启动锁下查重、预留工作区、持久化排队记录 |
| `dispatch()` 和 `start_local_process()` | 调度准备作业或调用宿主的启动函数。按需通过进程工厂启动本地子进程，保留 Single 文件日志或 Super 的有界诊断 |
| `start_monitor()` 和 `refresh()` | 运行宿主提供的探测函数，检查本地进程组是否退出，发布准备结果，核验待处理证据，再派发排队任务 |
| `stop_task()` | 在启动锁内核对执行标识，按当前状态取消排队、通知准备作业或停止运行中的进程 |
| `retry_preparation()` | 核对执行和目录身份，归档未完成的文件，沿用任务编号分配新执行 |
| `remove_task()` | 移除可删除的任务记录，保留历史和任务目录。取消排队中的续跑时恢复原执行 |

默认启动的 `MasterApiServer` 管理自身创建的 Runtime。独立宿主也可先配置任务来源和执行器，启动 `MasterManagement` 的监控，再通过 `MasterApiServer(management=...)` 接入。每个管理根同时只能有一组监听器发布连接信息。停止外接 HTTP 服务会保留原监控、队列和写锁。宿主在监听器停止后关闭管理服务，等待监控和准备作业退出后释放写锁。本机 CLI 通过 `ensure_master` 发现或启动后台服务，Web 监听器借用该服务的管理实例。

`tests/test_management_runtime.py` 覆盖无监听器运行、真实本地子进程、重试、归档和并发限制。`tests/test_api_master_websocket.py` 覆盖外接服务的关闭、重新接入及发布失败清理。

Global 每轮最多读取 100 条变更和 100 个活动引用后再逐个查验最新状态，列表查询则只读取当前页，详情和待恢复请求只查目标任务的 CMD（因此列表状态可能滞后一个监控周期）。

`GlobalSession` 通过 `ContinueWorkflowTask` 继续存活的 Super，通过 `ResumeWorkflowTask` 请求 Master 重启已退出的 Super。待完成请求绑定当前 client 和原中断点，异步命令按 operation ID 轮询而不重复提交；成功恢复后不会自动吞掉新中断。取消操作会撤销待完成续跑；Global 重启时会把未完成的续跑标记为中断等待新请求。实际的启动、停止与配额仍由 Master 独占。

源文件清单与通用复制共用排除规则，普通隐藏文件也会纳入摘要。Master 在入队时校验并保存清单，在准备前后重新比对，并在复制时核对实际写入的字节数；配置文件由已解析的业务配置摘要覆盖，因此切换模型供应商时仍可复用既有进度。一旦源码变更，任务会直接报错并要求重新提交，不会沿用旧指纹静默替换内容。

持久化边界如下：

- `TaskStore` 使用 `management.sqlite3` 的 WAL/FULL 事务，同时提交改变的记录、索引计数与变更事件。读取不会隐式提交待完成的修改。私有启动材料保持独立的受限文件和摘要引用；日志、回执及已验收产物保持原位置，不声称与外部文件形成一个数据库事务。
- inbox 保留全部待处理输入、最近 20 条终态及每轮最多 2000 字符的最近 assistant 回复；历史只保留 ID/请求/终态去重记录。保存与日志开关独立，通知不会因输出淘汰而重新投递。
- `EventBuffer` 在分页前划分 Message 和 Console，`Transcript` 按执行保存两路有界记录。可选文本文件由现有日志入口和 runtime 输出补充入口写入；通过 actor 上下文分流至独立 handler，显式延迟标记防止消息、终端回显和 system/raw 重复写入。两类 multi 文件均轮转，Sub 结束释放 handler。

## 多 Agent 运行视图

- `GlobalViews` 从当前 `GlobalSession` 读取任务树、计数和对话。初始页和增量都按工作流、源目录校验范围。任务翻页位置与变更水位分开保存，即使整批变更都被过滤，也要推进来源游标。已显示的任务移出范围后，界面移除该行并重读当前页。
- `TaskViews` 让 Global 和 `ucagent attach` 共用 Super/Sub 详情和事件查询。执行由 `task_id` 和 `client_id` 确定，Sub 还需 `sub_id` 和 `sub_attempt`。重试后不能沿用旧尝试的统计或游标。暂时断连时可冻结同一身份的上次快照并标为只读。权限失败和记录删除必须向调用方报告。
- `ManagementViews` 绑定当前 Master 的 `TaskStore` 和 `TaskQueue`，按页读取项目下的任务、执行历史和子项。每个 Master 独立查询自己的记录。服务端仍负责认证、发布、进程探测和退出后的日志收尾。

`final` 表示展示快照已结束，`partial` 表示展示数据有缺失。只要所属 Super 仍在运行，Sub 页就会继续检查是否有新尝试，即使上一次尝试已标记为 `final`。只有 Master 确认 `history_complete` 且子项加载成功后，只读 Super 页才可停止补查最终历史。展示字段不能覆盖执行身份或验收结论。

## 事件归属与展示契约

生产者通过 source/kind/message_role 区分消息与系统输出。Web 与 TUI 共用 `runtime/transcript.py` 的 Message 和 Console 分类，两路都排除 HTTP 访问记录。Web 在同一面板内切换，TUI 分区显示。分类不依赖正文中的 `[INFO]`。Sub 使用 sub_id/sub_attempt；私有 MCP 显式归 Sub，共享服务归宿主。

工具事件的 `text` 只是展示文本，原始正文保存在 `content` 中。MCP 适配器优先调用工具的 `format_mcp_message`，未定义时对结果使用 `display_result`，其余字典或列表通过 `format_message_value` 格式化（字符串保持原文，MCP 实际返回值不变）。展示字段不能替代协议数据或验收证据；日志路径与保留边界见 [Global Agent](../02_usage/13_global_agent.md#消息与日志的本地保存)。

## 多层状态不能合并为一个 done

| 层次 | 通过或结束的意义 | 尚不能推出 |
| --- | --- | --- |
| BatchTask | 当前批产物通过，可推进下一批 | 全阶段完成 |
| Sub 提交 | 结果已提交，准备停止当前执行 | 子进程/工具已退出、产物最终通过 |
| Sub 验证 | 授权输入输出检查通过 | 整个授权范围的最终门禁通过 |
| StageDriver 收尾 | 所有写入端停止后，授权范围通过适用验收 | Super 进程已退出或 Global 已接收结果 |
| Super 回执 | 框架记录工作流完成及产物摘要 | Master 已复核 task/client 身份、退出结果和文件 |
| Global 请求完成 | 子任务终态与结果通知处理结束 | 进程必须退出；还取决于退出选项 |

UI 快照、调度状态和业务回执各自反映不同层面的状态，应保留各自的字段与语义，不要通过改名或相互复制来抹平差异。用户侧证据位置与退出条件见 [Global Agent](../02_usage/13_global_agent.md)。

## 授权与阶段推进

StageDriver 为当前委派建立 lease，记录授权根、子阶段序列和预期阶段位置，并在独占所有权下调用 StageManager——迟到的请求无法越过失效的授权或已经切换的当前阶段。

- `Check` 在当前授权步骤执行校验和 `BatchTask` 切换；正常进入下一批时继续使用同一 Sub，不回退给 Super 重新规划。
- `CompleteSubStage` 只能推进当前授权的子阶段，调用必须携带最新 `step_token` 并按返回的新 tips/token 继续；旧 token 会返回 `STALE_STEP_TOKEN`，不能盲目重放。
- `step_token` 用于子阶段授权，与 HTTP/人工审核使用的 `control_revision` 各自防范不同范围的过期写入，不能互换。
- 单阶段 `ready` 提交要求当前检查有效、所有批次通过、适用 Skill 证据与 journal 就绪；可能改变业务结果的工具调用会使此前检查凭据失效，需要重新 `Check`。
- 子树提交要求授权子阶段全部结束；文件任务不分配阶段工具，按显式输入/输出与产物规则验证。`needs_attention` 可以报告未完成工作，但不能绕过成功验收。

工具权限与调用方以[角色工具矩阵](../02_usage/11_multi_agent.md#role-tool-matrix)为准，Sub 和监督角色均不暴露根阶段的 `Complete`。

## 提交、执行退出与最终验收

Sub 返回结果后，执行线程仍负责关闭工具与后端、校验受保护输入以及验证/发布声明产物。处于构造中、执行中、已提交未退出以及取消未退出状态的任务都会保留容量占用，调度器不能仅凭收到提交文本就提前释放名额或启动可能冲突的写入任务。

所有写入端停止后，`_accept_scope` 会重新计算产物摘要并调用 `StageDriver.finish`。普通根阶段执行原有最终门禁，纯分组根则在授权子阶段全部完成后自动收拢范围而不额外虚设父 Checker——这两种分支只是对应不同的阶段结构，业务正确性标准完全一致。

分配本次执行的 Master 在 Single 或 Super 实际退出后核对回执身份、退出码、最终心跳、阶段完成与跳过标记以及产物摘要，再发布只读验收副本。额外的心跳接收方不参与验收。下游按任务、执行和路径读取副本，读取时再次核对回执身份、成功状态和文件摘要。仅靠进程零退出码、模型口头声明“完成”或单独存在的回执都不算数，运行记录也不是供人工补写的恢复入口。

## 取消、恢复与安全边界

取消请求、后端停止、工具 drain 和阶段授权释放是四个独立事件。恢复规划必须基于最新批次状态，累计预算和已完成批次不能因更换 plan/task 名称而清零。存活的暂停任务通过 CMD 恢复；进程已退出的任务则通过共享 `/api/relaunch` 原地继续，沿用原有的 task/workspace 并绑定新 client。

- **文件范围与暂存快照**：`VerifyStage` 按原始声明统一解析阶段文件集合，读取门禁和恢复快照共用该规则。暂停快照覆盖已完成阶段及当前阶段，仅作为暂停时的比对基线，而非阶段完成凭据；启动时先恢复 `StageManager` 进度和 Super 中断状态，有中断时延迟当前 Checker 初始化直到文件比对完成。验收失效复用 `invalidate_from`，保留文件、历史及 `BatchTask` 检查点。
- **进度文件与写入方式**：恢复状态统一保存在工作流进度文件中（默认 `.ucagent/ucagent_info.json`，也遵循 `vmanager.progress_file`），其中的 `multi_agent` 字段记录 Super 预算、待处理事项、指导和暂停证据；阶段身份取稳定的 `name`（不用随批次变化的标题），已恢复问题 ID 由恢复历史生成，批次清单存放在 `stages_info[index].meta_data.batches`。`StageManager` 是唯一的原子写入入口：嵌套或重叠更新会延迟到各方都完成后统一提交最新状态，且写入方不反向获取 Super 锁（注意这只保证状态一起落盘，不会把外部工具变成事务）。
- **版本与格式边界**：运行配置、产物历史和 Master 管理记录仍由各自模块保存。

阶段/子树任务继承工作流写策略；拆分文件任务使用声明输入/输出的私有副本，并在验证后发布产物。注意目录隔离、只读约束和 MCP 授权并非操作系统沙箱，外部 CLI 原生能力仍需独立受控，且端点凭据和生成配置不能写入公开诊断。

## 修改后的验证重点

- 授权过期、错误阶段、旧 token、重复或迟到的提交不能推进阶段。
- 多批任务保持同一 Sub；失败恢复读取最新批次，过早提交不会结束可继续修复的会话。
- 子树与单阶段、纯分组与带门禁根、文件任务分别覆盖成功和拒绝路径。
- 提交后产物变更、受保护输入变更、缺失 journal/Skill、伪造回执均不能通过。
- 取消过程中不提前释放容量；所有写入结束后才收尾，CLI 未返回 session ID 时不恢复到无关会话。
- 共享 Master 的准备失败、原地 relaunch、回执身份/摘要错误、结果通知和自动退出分别验证；覆盖隐藏输入及排队/复制时变更、任务删除、批量查询、归档去重、日志尾部恢复和多文件提交故障，以及独占写锁、递增编号、迟到心跳、请求幂等与持久预算。

确定性离线后端适合验证调度与协议，不替代真实模型、MCP 客户端能力限制和 EDA 工具的集成验证。文档中的公共标识符和启动示例也应随契约测试更新。

文档回归分两层：`tests/test_docs_contracts.py` 在普通单测中验证启动示例、Make 展开命令、示例导入与中英文标识符；`tests/test_docs_i18n.py` 在安装文档依赖后验证实际站点的双语页面、导航和锚点。两者不能相互替代；修改导航或页面后还应执行 `mkdocs build -f mkdocs.yml --strict`。根包导入的分层约束由 `tests/test_dependency_boundaries.py` 检查。


## 历史存储与资源边界

| 范围 | 改造前 | 当前行为 |
| --- | --- | --- |
| Master 管理状态 | 载入整个历史集合，保存完整 JSON 文档 | SQLite 索引查询，事务只更新脏记录；总数由事务内计数维护 |
| Global 引用与通知 | 历史引用常驻，周期性遍历任务集合 | 引用与去重位置落盘，活动引用分批轮转，按变更游标处理；收件箱满时不推进游标 |
| Super 已结束计划 | 计划、Sub 与历史展示对象持续累积 | 已退出且未被当前恢复事项引用的旧计划归档；当前计划与待恢复对象保留 |
| 普通心跳 | 生成完整 mission、Sub 展示与文件变化信息 | 仅发送当前摘要；结束的 Sub 每批最多 20 条，Master 提交后确认游标，退出前排空未确认批次 |
| 操作完成记录 | 内存索引随历史增长 | 匿名磁盘 SQLite 保存结果，线程真正退出后释放运行对象；当前实例内仍可按 ID 查询 |
| 文件展示与页面 | 多页面重复扫描、隐藏页持续保留 | 最近文件扫描共享一秒缓存；Sub 文件基线存临时磁盘索引；仅活动页轮询，两个隐藏页缓存 |

Master 在调度锁内预留并发额度，按任务身份串行处理启动、认领、停止和替换。单写入方在状态锁内复制变更记录，释放状态锁后编码并提交，保留 WAL 与 `synchronous=FULL`。只清除版本仍相同的脏标记，事务失败则保留待提交记录。增量与通知查询通过独立读连接分别读取一致的已提交快照。一次心跳中的展示版本和 Sub 游标在事务成功后确认。

Global 消费 `/api/task-changes` 和工作流通知。发生变更、存在待完成控制或需要核对活跃任务时，调用 `POST /api/tasks/status-batch`，请求体示例为 `{"task_ids":["task-1","task-2"]}`。每批接受 1 至 100 个不同标识，返回 `tasks`、`missing` 和 `watermark`。只有明确列入缺失集合的任务才按删除处理。启动和重连时立即开始分批核对，每轮核对完成 30 秒后再开始下一轮。空闲轮次省去批量状态请求。

每个记录集合最多缓存 64 条干净记录且序列化总大小不超过 2 MiB，脏记录及调用方持有的活动记录不会被驱逐；SQLite 页缓存为 2 MiB，文件列表缓存最多保留 16 次查询和 2 MiB 路径数据。注意这些上限针对特定缓存而非 Python 进程总内存。在活动负载固定的前提下，历史增长会落在磁盘上而非堆内存中；不过活动任务、待消费输入、单个大产物以及显式源码发现/历史搜索仍有各自的内存开销，磁盘历史也不会自动清理。

- **分页与队列**：`/api/tasks` 通过 `after/limit` 分页（每页最多 100 条），`/api/task-changes` 使用数值游标；详情、执行历史和 Sub 历史分别位于 `/api/task/{task_id}`、`/history`、`/subs`（具体 Sub 用 `/sub/{client_id}/{sub_id}`）。`/api/runtime/status` 仅返回活动操作元数据，已完成操作通过 `/api/operations?after=...&limit=...` 分页并按 operation ID 获取完整结果。等待队列每次读取 100 条索引候选，若当前窗口无可运行项则顺延至下一窗口；Web 调整顺序只修改一个完整的连续窗口。
- **状态筛选与退出**：任务列表支持重复传入 `status`（如 `status=running&status=stopping`）在同一次分页查询中按状态并集筛选，并继续叠加其他范围条件。Global 关闭时收拢本会话的控制操作并保存任务引用，已受理的执行仍由 Master 监管。显式停止请求针对选中的执行。

CMD 的 `operation_id` 必须属于当前执行器，不能仅凭业务结果包含 `id`/`state` 字段就复用。同步指导命令会返回一个可查询的已完成操作（其结果保存指导消息的排队状态），但命令受理并不代表指导已被消费。

Super 历史保存在业务工作区的 `.ucagent/sessions/history/<history_id>.sqlite3` 中，进度文件记录对应的 `history_id`、累计指标和稳定预算身份（新工作流生成新身份，续跑沿用原身份）。归档过程仍消耗自动规划时间，人工等待和进程停止时间不计入剩余预算；原阶段和批次验收状态仍由 `StageManager` 管理，历史记录不作为批准恢复或补充预算的依据。

Multi 使用 `agent_role`、`sub_id`、`sub_attempt`、`task_ref` 和 `profile`，Super checkpoint 版本为 `3`，历史集合为 `subs`。Master、Super 和 Global 只使用当前格式的记录。遇到不兼容的数据，请保留原目录和证据，使用新管理根创建独立任务并重新验收。

`tests/test_runtime_scaling.py` 在 100、1000 和 10000 条历史记录下校验缓存、内存分配、索引查询和增量写入。`tests/test_multi_persistence.py` 覆盖事务恢复和不兼容管理目录的拒绝行为。


### 展示快照与界面资源

任务摘要、界面展示和验收证据由不同模块独立保存：

任务完成、断连和重新打开时沿用同一阶段渲染格式。断连时显示最近有效内容；正常结束后计时冻结。历史字段没有保存时显示不可用，不以零值补齐。Sub 的统计在关闭后端之前采集，父级验收后再更新阶段结果。精确的 Sub 状态通过父级 CMD 的 `/api/runtime/sub/{sub_id}` 获取，避免重复采集兄弟任务的文件和统计。

实时树、单个 Sub 查询和持久展示共用同一次 attempt 的调度事实与展示数据。采集期间发生重试、归档或执行切换时重新读取，最多尝试三次；持续冲突时实时接口返回 503，前端保留最近有效内容，不能拼接旧统计与新执行编号。文件扫描不持有调度锁。

Global 树按展开分支读取 `/api/task/{task_id}/children`，当前页之外的数据不进入节点缓存。任务与 Sub 历史支持前后游标分页；全局活动数量由范围内的活动任务聚合得到。Global 任务分页控件位于右侧 Agent 树底部，仅在存在多页时显示。Super 左栏直接展示阶段和 Sub 树，历史分页使用树内入口；Sub 页面不显示下级 Agent 区域。Super/Sub 左下角的 `ESC Back` 快捷键标签支持鼠标点击，与键盘 `ESC` 共用返回逻辑；若帮助、滚动或补全处于打开状态，先退出该状态，再返回上一界面。Sub 名称采用“阶段序号-阶段名-Sub 序号”，两个序号均从 1 开始，Sub 序号复用持久化的阶段内创建序列，翻页、重新打开和恢复执行均不重编号，当前与历史 Sub 按阶段顺序合并展示，读取错误在所属区域呈现。Web 历史链接进入 `/task/history/` 的可读详情页面。

页面回收保留当前 UI 会话内的草稿、已渲染消息尾部、Console、浏览位置与分栏尺寸，保存到会话独占的匿名临时 SQLite；内存只保留最近页面，临时数据不作为跨进程日志归档。运行记录由 runtime 单独保存。历史详情和最终展示按需读取，隐藏页面停止状态与事件轮询。恢复页面同时恢复自动跟随或手动滚动状态。只有最终展示已保存且退出心跳确认历史上报完成后，浏览缓存才停止补查。阶段与 Sub 状态不变时，后台完整展示采集间隔为 30 秒；阶段／Sub 状态变化和退出时立即采集。文件相对时间由时间戳推算，不随每次心跳重复持久化；已打开详情页的实时刷新保持不变。

对已完成但缺少展示快照的既有任务，可先停止 Master，再执行一次限定修复：

```bash
python -m ucagent.runtime.task_store repair-displays /absolute/project/.ucagent/master_db
```

该操作取得写锁、建立 `management.before-display-repair.sqlite3` 备份，优先读取注册工作区中同一执行的本地展示副本；副本不存在时，从同一执行的最终心跳恢复已保存的阶段展示字段；可重复运行，不修改验收结果和产物，不推测缺失的模型、工具或文件统计。若本地副本和原始最终心跳都已删除，则无法通过此操作还原。
