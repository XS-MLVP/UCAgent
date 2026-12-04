
# 多 Agent 开发架构

本页面向维护调度、授权、后端和验收代码的开发者。用户启动和工具调用契约以 [多 Agent](../02_usage/11_multi_agent.md) 与 [Global Agent](../02_usage/13_global_agent.md) 为准；通用分层见 [架构与工作原理](02_architecture.md)。

## 角色、进程与源码所有权

```text
Global 宿主：持久对话、目录、任务复用与结果通知
  └─ 共享 Master：准备、启动队列、生命周期、历史与结果验收
  └─ Super 子进程：一个工作流、StageManager、规划和委派
       └─ Sub 执行会话：授权范围、角色工具、后端与提交
```

这是职责树，不是“一角色必有一个 Python 进程”。Super 是独立任务进程；Sub 的会话由 Super 调度，命令行后端再启动各自的 CLI 进程。LangChain 与命令行后端使用同一授权/验收边界，不以自然语言承诺代替隔离。

| 代码位置 | 所有权 |
| --- | --- |
| `ucagent/core/multi_agent/mode.py` | 公开 single/multi 与内部 Super 身份校验 |
| `ucagent/core/multi_agent/global_agent/` | 工作流目录、启动契约、角色工具、产物回执验证 |
| `ucagent/runtime/agent_sessions.py` | 持久会话引用、兼容任务发现、任务操作与通知 |
| `ucagent/runtime/task_contracts.py` / `agent_view.py` | 与传输无关的任务客户端契约、Global/独立 TUI 共用的状态投影 |
| `ucagent/runtime/task_queue.py` | 同一份任务记录的排队顺序、会话并行与资源容量规则 |
| `ucagent/runtime/task_store.py` / `workflow_evidence.py` | 管理记录的恢复式提交、历史与预算；退出证据复核及不可变产物发布 |
| `ucagent/runtime/agent_events.py` / `events.py` | Global 输入及结果通知的串行交付、统一 EventBuffer 归档 |
| `ucagent/interfaces/server/api_master/` | Web/Multi 共用的 HTTP 路由、执行器与准备/relaunch 协调；`task_client.py` 实现 HTTP 适配 |
| `ucagent/interfaces/server/api_cmd/` | 统一运行状态、事件、操作、暂停、指导与审核接口 |
| `ucagent/core/multi_agent/super_agent/service.py` | 计划、Sub 调度、取消、执行结束后的验收 |
| `ucagent/core/multi_agent/super_agent/supervisor.py` | StageDriver、阶段授权 lease、独占写入与 step token |
| `ucagent/core/multi_agent/super_agent/worker.py` | Sub 工具绑定、输入输出边界和提交前条件 |
| `ucagent/core/agent/session.py` / `ucagent/core/backends/cmdline.py` | 后端执行会话、客户端端点/配置/进程生命周期 |

应用层连接这些现有组件并注入端点和启动能力；核心模块不导入运行层或界面层来创建网络服务。公开 multi 的跨工作流选择属于 Global；`core/workflow/` 中的内部接力引擎不参与这条公开启动链，见 [工作流接力](../02_usage/12_workflow_handoff.md)。

## Master 与 runtime 的边界

`AgentSessions` 接收 `TaskClient`，不构造 HTTP 路径、解析响应外壳或捕获 requests 异常。HTTP 适配器将连接失败映射为 `TaskUnavailable`，任务不存在映射为 `TaskNotFound`。Global 和独立 TUI 使用同一个状态投影；运行快照不能覆盖任务身份、进程状态和验收证据，也不能把另一个 client 的运行状态合并到当前执行。

Master 保留唯一任务集合、启动锁和执行器；`TaskQueue` 接收这份集合来排序和判断容量，没有第二份队列或任务库。`TaskStore` 和 `WorkflowEvidence` 不持有 Master 对象，只接收明确的数据与历史根目录。Master 的监控循环负责进程/服务探测，列表与详情查询读取当前快照；Global 每轮通知和列表投影各进行一次批量读取。详情可查询目标任务的 CMD，不会触发全部任务探测。列表状态可能滞后一个监控周期。

源文件清单和通用复制共用排除规则；普通隐藏文件参与摘要。Master 入队时校验并保存清单，准备前后重新比对，复制时再校验实际写入字节。选中的配置文件由已解析的业务配置摘要覆盖，模型供应商切换仍可复用业务进度。源码变更导致明确失败，需要按更新后的输入重新提交；不在旧业务指纹下悄悄替换内容。

持久化边界如下：

- `TaskStore` 先持久化包含 `agents.json`、`tasks.json`、`workspaces.json` 的 `pending_commit.json`，再逐个发布，重开时先完成重放。单写者锁和逐文件原子替换仍生效；预算、回执与归档各自独立持久化，不声称跨所有文件的数据库事务。外部读者应使用 API，不能把直接读取三个文件当作并发事务快照。
- Inbox 热数据保留全部待交付消息及最近 20 条终态消息；旧消息先归档至 `inbox_history/messages/`，通知去重使用 `inbox_history/events/` 索引。编号独立持久化，归档不会复用 ID。待处理上限为 1000，超过后明确拒绝新消息；不会丢弃已接收消息。旧格式列表首次打开时迁移。
- EventBuffer 每 256 条归档事件保存保留视图和字节游标检查点，重开读取检查点后的尾部；无检查点的旧日志仅首次全量扫描。未写完的最后一行先备份为 `events.jsonl.damaged-*`，再恢复并发布告警；已换行的坏记录仍报错。检查点覆盖的前缀作为已持久化内容使用。完整归档保留，历史查询仍按原事件格式分页，不自动清理磁盘历史。

## 事件归属与展示契约

生产者用事件来源、类型和消息角色区分模型交互、系统输出与 HTTP，TUI 在 `event_display.py` 统一选择 Messages / System logs / HTTP；不解析正文中的 `[INFO]` 等字样来判断类型。普通 Console 输出保留既有文本格式，模型终端回显和 `raw` 副本不再重复投影到 Console。Sub 事件携带 `worker_id/worker_attempt`；私有 MCP 服务使用显式服务归属，共享 CMD/Master 服务不能误继承当前工具的 Sub 身份。

工具事件的 `text` 是显示投影，`content` 保存原始正文。MCP 适配优先使用工具的 `format_mcp_message`；未定义时对结果使用既有 `display_result`，剩余字典/列表通过 `format_message_value` 渲染。字符串保持原文，MCP 实际返回值不变。显示字段不能替代协议数据或验收证据；事件归档路径与截断边界见 [Global Agent](../02_usage/13_global_agent.md#消息与日志的本地保存)。

## 多层状态不能合并为一个 done

| 层次 | 通过或结束的意义 | 尚不能推出 |
| --- | --- | --- |
| BatchTask | 当前批产物通过，可推进下一批 | 全阶段完成 |
| Sub 提交 | 结果已提交，准备停止当前执行 | 子进程/工具已退出、产物最终通过 |
| Sub 验证 | 授权输入输出检查通过 | 整个授权范围的最终门禁通过 |
| StageDriver 收尾 | 所有写入者停止后，授权范围通过适用验收 | Super 进程已退出或 Global 已接收结果 |
| Super 回执 | 框架记录工作流完成及产物摘要 | Master 已复核 task/client 身份、退出结果和文件 |
| Global 请求完成 | 子任务终态与结果通知处理结束 | 进程必须退出；还取决于退出选项 |

UI 快照、调度状态和业务回执应保留各自含义，不通过改名或复制状态字段让它们“看起来一致”。用户侧证据位置与退出条件见 [Global Agent](../02_usage/13_global_agent.md)。

## 授权与阶段推进

StageDriver 为当前委派建立 lease，记录授权根、子阶段序列和预期阶段位置。它在独占所有权下调用原有 StageManager；迟到请求不能越过失效授权或已经改变的当前阶段。

- `Check` 在当前授权步骤执行原有检查和 BatchTask 转换。正常下一批继续使用同一 Sub，不返回 Super 重新规划。
- `CompleteSubStage` 只能推进当前授权后代。调用必须携带最新 `step_token`；返回后按新的 tips/token 继续，旧 token 返回 `STALE_STEP_TOKEN`，不能盲目重放。
- `step_token` 用于子阶段授权，不等于 HTTP/人工审核使用的 `control_revision`。二者解决不同范围的过期写入问题，不能互换。
- 单阶段 `ready` 提交要求当前检查有效、所有批次通过、适用 Skill 证据与 journal 就绪。可能改变业务结果的工具调用会使此前检查凭据失效，需要重新 `Check`。
- 子树提交要求授权子阶段全部结束；文件任务不获得阶段工具，按显式输入/输出与产物契约验证。`needs_attention` 可以报告未完成工作，但不绕过成功验收。

工具是否提供、由谁调用，以 [角色工具矩阵](../02_usage/11_multi_agent.md#role-tool-matrix) 为准。不要为了统一工具名而重新给 Sub 或监督角色暴露根阶段 `Complete`。

## 提交、执行退出与最终验收

Sub 返回结果后，执行线程仍负责关闭工具与后端、检查受保护输入以及验证/发布声明产物。构造中、执行中、已提交未退出和取消未退出都保留容量占用。调度器不能因为收到提交文本就提前释放名额或启动冲突写入者。

全部写入者停止后，`_accept_scope` 重新计算产物摘要，再调用 `StageDriver.finish`。普通根阶段执行原有最终门禁；纯分组根在授权后代均完成后收拢范围，不凭空增加父 Checker。两种分支对应不同阶段结构，而不是两套业务正确性标准。

`SubmitTaskResult.handoff` 随任务尝试保存，仅在任务 `verified`、计划 `completed` 且范围验收 `complete=true` 后发布。`SubAgentTool` 校验 `handoff_from` 的真实来源 ID；后续 Sub 的初始消息和 `CurrentTips` 携带选定要点、来源任务/阶段和产物摘要对比。要点仍是 Sub 报告，不改变 Checker 或文件权限。

checkpoint 保存最近 128 条交接及未完成任务需要的引用，每条最多 12 个产物摘要；规划展示最近 8 条。恢复时核对工作流和阶段身份，阶段失效或重新验收后旧交接不可复用，当前文件状态在查询时重新比较。`accepted_stage_handoffs` 使用准确的工作区相对路径读取验收快照，保留已删除产物的缺失状态，不猜测输出目录前缀。回归测试覆盖选择性交接、验收前拒绝、重启恢复及产物缺失/变化。

Master 在 Super 实际退出后验证框架回执中的 task/workspace/client 身份、工作流、阶段和产物，并保存不可变验收快照。Global 引用该结果。进程零退出码、模型“完成”回复或单独存在的回执均不充分。运行记录不是供用户手工补写的恢复接口。

## 取消、恢复与安全边界

取消请求、后端停止、工具 drain 和阶段授权释放是不同事件。恢复规划必须基于最新批次状态；预算累计和已完成批次不能因为换 plan/task 名称而被重置。存活暂停任务通过 CMD 恢复；进程已退出的任务通过同一个 `/api/relaunch` 原地继续，保持 task/workspace，换 client。

阶段/子树任务继承工作流写策略；拆分文件任务使用声明输入/输出的私有副本并在验证后发布产物。目录隔离、只读约束和 MCP 授权不等于操作系统安全沙箱；外部 CLI 原生能力须独立受控。端点凭据和生成配置不能写入公开诊断。

## 修改后的验证重点

- 授权过期、错误阶段、旧 token、重复/迟到提交不能推进阶段。
- 多批任务保持同一 Sub；失败恢复读取最新批次，提交过早不会结束可继续修复的会话。
- 子树与单阶段、纯分组与带门禁根、文件任务分别覆盖成功和拒绝路径。
- 提交后产物变更、受保护输入变更、缺失 journal/Skill、伪造回执均不能通过。
- 取消过程中不提前释放容量；所有写入结束后才收尾，CLI 不回报 session ID 时不恢复到不相关会话。
- 共享 Master 的准备失败、原地 relaunch、回执身份/摘要错误、结果通知和自动退出分别验证；覆盖隐藏输入及排队/复制时变更、任务删除、批量查询、归档去重、日志尾部恢复和多文件提交故障，以及单写者锁、递增编号、迟到心跳、请求幂等与持久预算。

确定性离线后端适合验证调度与协议，不替代真实模型、MCP 客户端能力限制和 EDA 工具的集成验证。文档中的公共标识符和启动示例也应随契约测试更新。

文档回归分两层：`tests/test_docs_contracts.py` 在普通单测中验证启动示例、Make 展开命令、示例导入与中英文标识符；`tests/test_docs_i18n.py` 在安装文档依赖后验证实际站点的双语页面、导航和锚点。两者不能相互替代；修改导航或页面后还应执行 `mkdocs build -f mkdocs.yml --strict`。根包导入的分层约束由 `tests/test_dependency_boundaries.py` 检查。
