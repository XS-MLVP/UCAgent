
# 母工作流评估、增量与控制台二次开发

本篇指导用户二次开发母工作流的评估全家桶、增量修复状态机、受控部署和“工作流构建与评估控制台”。修改对象集中在 `tools/workflow_evaluation_control/` 及根评估/增量配置，不是某次评估报告或子工作流源码。

## 二次开发目标

典型任务包括增加报告类型或 check ID、调整严重程度规则、增加审批动作、改变增量 run/batch/attempt、扩展候选 stager/deployer、修改备份恢复策略、增加控制台页面或结构化编辑文件。扩展时保持 JSON 契约一致、审批来源可追踪、正式文件可恢复和 API 路径受限。

## 母工作流修改入口

- `eval_*.yaml`、`inc.yaml` 和相应 GuideDoc：Agent阶段与任务边界。
- `tools/workflow_evaluation_control/json_store.py`：结构化文件 schema、CRUD 和原子持久化。
- `approvals.py`：finding/suggestion 决策和 fingerprint。
- `incremental.py`、`incremental_runs.py`：候选、部署、历史和 run 身份。
- `review_server.py`、`design_editor.py` 及前端资源：控制台 API 与 UI。
- `uc_tools.py`、`uc_checkers.py`：向母 Agent暴露受控操作和验收。
- evaluation split、review UI、write boundary 回归：行为保护。

## 报告模型

评估分项将 checks 和 findings 按 run 保存到 `eval/*_report.json`。`eval/summary.json` 只汇总各分项最新 run；查历史看分项报告。用户审批和建议有稳定 ID、状态与来源，审批还记录理由和决定时间。

使用结构化接口读写报告和审批。扩展字段时同步文档 schema、校验、模板和控制台。控制台隐藏一条版本记录和删除其归档文件是两种不同的操作，见[恢复与删除历史](#恢复与删除历史)。

## 增量运行身份

`run_inc` 和 `run_inc_cli` 通过 `start-inc-run` 创建 `tmp/inc_runs/<run_id>/`、`run.json` 和 `current.json` 指针。候选、回执和部署证据使用本轮 ID；每次部署仍要读取并核对当前审批，不能用旧报告或上一轮候选代替。

## 候选与部署

`IncrementalCandidateStager` 将正式文件复制到本轮 attempt 的 `candidate/`。部署器验证候选和投影后的语义，保存旧版本并以同目录临时文件原子替换正式文件。最终的静态审计、`make check` 与相关专项测试针对部署后的 `workflow/`。

部署的旧版本保存在 `tmp/inc_runs/<run_id>/history/<change_id>/before/<target>`；`eval/applied_changes.json` 记录目标、备份、哈希、时间与 run 身份。显式恢复时，被恢复操作替换的当前版本另存 `tmp/change_history/<restore_id>/before/<target>`；该目录也可包含旧档。

## 状态机终止条件

- 没有有效批准：执行契约要求记录 `no_change`，不得扩大范围；已有部署且未漂移时仍须重新验证。当前部署 Checker 会拒绝空的 `eval/applied_changes.json` 部署清单。
- 部署校验拒绝候选：修复候选或说明阻塞，不替换正式文件。
- 正式 `make check` 失败且在批准范围内：创建新 attempt，从当前正式文件复制、修复、部署，再运行审计和回归，无固定重试次数。
- 正式回归与专项验证通过：记录 `fix_applied_pending_recheck`，由后续评估复核。
- 超出批准范围或外部依赖阻断：记录 `failed` 或 `blocked`、open finding 和真实命令回执后结束本轮；此分支不自动回滚。

反复执行同一失败命令且状态、文件和证据没有变化属于空转，应停止循环并进入明确的修复或阻塞分支。

## 控制台扩展

后端入口位于 `tools/workflow_evaluation_control/review_server.py`，结构化设计编辑逻辑位于 `design_editor.py`。新增页面字段时，先扩展服务端 schema 和校验，再实现前端呈现。文件路径必须从允许清单和工作区根解析，禁止接受浏览器传入的任意绝对路径。

## 测试重点

- 报告按 run 保留历史，并检出过期的 `expected_revision`。
- 当前格式的文件可读取，格式错误能定位。
- 未批准条目不能进入增量快照。
- 两次增量 run 不共享候选。
- 部署前保存旧版本，恢复后哈希一致。
- 隐藏版本保留文件和审计；删除历史归档保留审计元数据。
- 非法路径、符号链接和越界目标被拒绝。
- 已部署回归失败不会停在 pending。

## 结构化文件模型

评估控制使用固定允许清单管理 `eval/` 和 `res/`。文档包含 `schema_version` 和 `revision`；支持记录 CRUD 的文档使用 `runs`（评估和增量）、`items`（审批和建议）、`entries`（部署）或 `events`（审计）。Agent 写入时传单条 record；用户资源是只读输入。

报告 run 包含 `run_id`、`contract_version`、`status`、时间与 `checks`、`findings`，并可记录目标信息和 `metrics`。finding 包含稳定 ID、fingerprint、严重程度、证据、影响和建议。审批记录保留来源报告、run ID、条目 ID 和 fingerprint；是否仍有效以当前来源条目的 fingerprint 为准。

## JSON 加载与验证代码分析

源码位置：`tools/workflow_evaluation_control/json_store.py`，符号 `load_document()` 与 `validate_document()`。

```python
value = json.loads(path.read_text(encoding="utf-8"))
return validate_document(relative, value)
```

看似简单的加载函数把“文件不存在”“JSON 格式错误”和“schema 不合法”分开报告。`validate_document()` 根据 relative path 选择对应结构规则，拒绝 Agent任意创建未知 eval 文件。开发者新增文档类型时必须同时更新允许清单、base document、校验、collection 名、record id、模板、CLI 和控制台。

加载阶段始终验证意味着历史文件损坏会在读取时立即暴露，而不是在下一次 mutation 时悄悄覆盖。错误消息保留行列号，方便用户修复手工损坏，但正常流程仍应通过结构化工具写入。

## 原子写入与权限代码分析

源码位置：`tools/workflow_evaluation_control/json_store.py`，符号 `_atomic_write()`。

```python
tmp_root = workspace / "tmp/json_store"
fd, temporary = tempfile.mkstemp(dir=tmp_root)
json.dump(value, stream, indent=2, ensure_ascii=False)
stream.flush()
os.fsync(stream.fileno())
os.replace(temporary, path)
```

JSON 临时文件放入 `tmp/json_store/`，写入后 flush/fsync，再以 `os.replace()` 原子替换目标。函数临时增加父目录及旧文件的用户写权限，恢复父目录的 mode，并清除除 `eval/user_suggestions.json` 外的评估文件的 group/other 写位。替换保证单个 JSON 文件不被读成半写状态。

只读不是“永久锁死”：受控存储和部署器可以通过目录级原子替换更新。开发者不能为方便手工编辑而全局 `chmod -R 777`，那会破坏审计边界。异常分支必须清理 temporary 并恢复权限。

## CRUD 与并发代码分析

源码位置：`tools/workflow_evaluation_control/json_store.py`，符号 `mutate_document()`。

调用方可传 `expected_revision`，与加载时的 `revision` 不一致则拒绝。create 拒绝重复 ID，update/delete 要求记录存在，upsert 支持两者。设计控制台的草稿使用文件 fingerprint，见下文。

成功修改递增 revision、原子替换文档，再追加审计；list/get 返回记录的深拷贝。`mutate_document()` 没有覆盖整个读改写及审计的锁或跨文件事务。设计批量写入时，应测试并发更新和部分失败，不能假定已有原子替换会防止丢失更新。

## 审批新鲜度分析

源码位置：`tools/workflow_evaluation_control/approvals.py`，符号 `_fingerprint()`、`decide_item()` 和 `approval_is_current()`。

`_fingerprint()` 优先使用条目的显式 `fingerprint`，否则按排序后的 JSON 计算 SHA-256。审批记录保存 source run 和 fingerprint；`approval_is_current()` 通过当前来源条目对比指纹。即使 ID 相同，来源消失或指纹改变时也需要重新批准。

批准、拒绝和暂缓是用户决策，Agent不能自行批准自己的 finding。默认回复可以减少输入，但控制台必须允许用户修改。批量审批只应用于用户选中的记录，并为每项保存来源，不应创建一个无法追踪到具体问题的“大批准”。

## 增量候选与 run 身份

batch 表示一组相关批准，attempt 表示该批修订。副本位于 `tmp/inc_runs/<run_id>/batches/<batch_id>/attempts/<attempt_id>/candidate/`，同级 `checks/` 供 attempt 使用；最终审计和命令回执在本轮根的 `checks/`。stager 只复制明确指定的正式文件并记源哈希，逐文件授权由 deployer 验证。

run id 解决旧候选混用问题；batch 表示一组相关批准；attempt 表示同一批的修复重试。报告、候选、证据和历史都要携带这些身份。不能使用一个长期 `tmp/candidate/` 目录覆盖所有轮次。

## 部署器代码分析

源码位置：`tools/workflow_evaluation_control/incremental.py`，符号 `deploy_incremental_changes()`。

部署器先验证 `workflow_root`、mapping、change ID、固定 manifest 路径、run 身份与当前审批。每个 mapping 包含工作区相对 `source`、工作流根相对 `target`、`approval_ids` 和至少 20 字符的 `rationale`；每个传入的批准须覆盖至少一项文件映射。投影审计阻止候选引入新的确定性高风险 finding。

```python
approved = {
    str(item["id"]): item
    for item in approvals["items"]
    if item.get("id") and approval_is_current(workspace, item)
}
if not approval_ids or any(item not in approved for item in approval_ids):
    raise IncrementalDeploymentError(
        "every deployment requires a current provenance-bound approval; legacy or stale approvals must be renewed"
    )
```

这个检查防止旧审批、伪造 id 或已改变 finding 被部署。mapping 还要引用覆盖它的批准，使 applied changes 能回答“这个文件为什么允许修改”。

## 备份、原子替换和回滚

源码位置：`tools/workflow_evaluation_control/incremental.py`，符号 `_atomic_copy()`、`_archive_target()` 和 `_rollback_targets()`。

`_atomic_copy()` 在目标父目录创建临时文件，`copy2` 保留元数据，再 `os.replace`。原目标可以是只读文件，因为不是原地写内容。`_archive_target()` 把替换前文件保存到本次 history/before 相对路径并计算 SHA-256；新建文件记录 `existed=False`。

部署事务中遇到文件或记录持久化错误时，代码尝试逆序恢复已有文件并删除本次新增文件。部署完成后的 `make check` 失败由增量工作流处理，不属于这个自动回滚分支。

## 恢复与删除历史

`restore_incremental_backup()` 查找记录、验证归档根与哈希，并在恢复前另存当前正式版本。`delete_incremental_backup()` 对指定归档核对路径和哈希，删除备份文件，但保留原哈希、路径、删除时间和理由。

控制台的版本列表删除由 `delete_repair_items()` 标记 `console_deleted_at` 并追加审计；它只隐藏版本，不改正式文件或备份。历史文件删除是单独的显式操作。两者都要求理由，回归应分别核对记录和磁盘文件。

## 增量状态机和 make check

`verify_and_report_increment` 使用 `StaticEvaluationAudit` 和 `EvaluationCommandRunner(command='make_check')` 检查正式工作流。回执记录返回码、输出尾部和正式文件指纹。超范围或外部执行阻塞时，在报告写 `blocking_reason_code`（`outside_approved_scope` 或 `external_execution_block`）和 `make_check_receipt`，并保留 open finding。部署证据有效、正式 YAML 可解析且回执匹配当前文件指纹时，`IncrementalRegressionChecker` 允许这种终止，返回 `repair_succeeded: false`。

防空转条件应比较状态、候选哈希、检查返回码和新证据。如果连续执行同一命令而这些值都不变，流程应进入修复或阻塞，不再把阶段提示当成新请求重复验证。

## 控制台后端与结构编辑

`review_server.py` 将 workspace 绑定到 handler，只公开固定 API。`design_editor.py` 为允许文件提供 schema、draft、跨文件校验和保存。保存时在服务端重新核对原文件 SHA-256，并逐文件原子替换；`running` 或 `invalid` 状态禁止保存，fingerprint 冲突由 HTTP 400 返回 `revision conflict`。

工作流文件树阅读 API也要限制路径、符号链接、大小和二进制类型。无固定 schema 的文件只读显示原文；不能为了漂亮界面猜字段后写回。新增监控文件时同时更新白名单、artifact parser、前端 renderer 和 API 回归。

## 故障场景与测试

需要覆盖：损坏 JSON、revision 冲突、重复 id、审批过期、候选越界、目标越界、备份哈希不符、第二个 run 使用旧候选、批量部署中途失败、回滚失败、只读目标、历史恢复与删除、部署后回归失败。每个测试在临时 workspace 中运行，不碰真实业务。

对于控制台还要测试两个工作区端口冲突、已有正确服务探测、非法路径 400、未保存草稿、结构校验失败、批量审批和显式删除。HTTP 200 只证明 API响应，不证明业务状态正确，测试必须重新读取 JSON 和目标文件断言。

## 五个评估工作流的逐项责任

评估全家桶使用五份独立 YAML，拆分目的是限制阅读范围、写入报告和工具权限，避免任何一次静态评估都启动高成本子工作流。

| 配置与 stage | 输入/输出 | 必查内容 | 明确禁止 |
| --- | --- | --- | --- |
| `eval_tools.yaml` / `evaluate_tool_contracts` | 读工具源码、注册、spec、fixture、需求和 `res/`；写 `eval/tools_report.json` | 工具是否齐备，注册及适配层是否符合 UCAgent 调用协议，业务实现与 spec 是否一致，用例与直接调用能否证明行为和需求覆盖 | 不启动子工作流，不修改 `workflow/`，不因文件存在就认定工具可用。 |
| `eval_checkers.yaml` / `evaluate_checker_contracts` | 读 Checker 源码、config args、fixture、stage 产物契约与 `res/`；写 `eval/checkers_report.json` | Checker 存在、协议/docstring、class import、构造参数与注册一致，正例通过且单错负例失败，判定是否证明需求，是否引用未来文件或形成无法通过的门槛 | 不为了让现有产物通过而降低业务语义，不直接修 Checker。 |
| `eval_flow.yaml` / `evaluate_flow_contracts` | 读 config/inc、workflow spec、Tool/Checker/GuideDoc 索引和需求；写 `eval/flow_report.json` | YAML 可解析只是起点；还要查占位符声明，reference/output 具体且按时可达，Tool/Checker/GuideDoc 可加载，阶段输出支撑后阶段，文档符合真实签名 | 不只搜索 `{INPUT}` 一种表象，应检查所有未声明变量与引用闭包；不启动子流程。 |
| `eval_env.yaml` / `evaluate_environment_contracts` | 读 Makefile、setup.py、`ucagent_setup.sh`、requirements、schema 和环境文档；写 `eval/env_report.json` | Make 目标和变量优先级，setup 受控更新，requirements 区分 Python/非 Python，路径可移植，秘密不落盘，端口冲突可行动，权限不阻断原子替换 | 不将本机绝对路径成功当作可迁移，不自行修改用户的 `res/checkers.json`。 |
| `eval_run.yaml` / `evaluate_requested_runtime` | 读 `eval/run_request.json`、目标输入和既有静态证据；写 `eval/run_report.json` | 使用 `ChildWorkflowSupervisor` 启动指定子流程，记录阶段、耗时、失败、产物变化、卡住和终止证据 | `run_eval` 不启动运行评估；单独执行 `run_eval_runtime_default` 或 `run_eval_runtime_inc`。 |

严重度的共享次序是：会令 UCAgent 无法启动、陷入无限重试、破坏/越界替换正式文件或无法回滚的问题为最高风险；产物偏离用户语义却宣称完成紧随其后；确定性检查失效、重要证据缺失和安装不可重现通常是高/中风险；不影响结果的文字和可选改善才是低风险。

## 增量工作流四阶段逐项说明

| `inc.yaml` stage | 主要输入 | 工具与产物 | Checker 与通过语义 |
| --- | --- | --- | --- |
| `understand_generated_workflow` | `tmp/inc_runs/current.json`、配置、固定契约和本轮批准与部署记录 | `IncrementalContextInventory` 创建、更新和验证 `<run_dir>/context/incremental_context_report.json`。 | `generated_workflow_context_complete` 检查本轮目录、认知报告和固定文件证据；无需全文读取全部源码。 |
| `plan_approved_changes` | 当前批准、认知报告与相关结构化记录 | 在 `eval/incremental_report.json` 写轻量批次清单：批次 ID、批准、目标组件、同步文件类别和专项验证。 | 本阶段未注册 Checker，不复制候选或预读整套实现。 |
| `deploy_approved_changes` | 当前批准、批次计划、直接相关源码、spec、注册、测试及文档 | 用 `IncrementalCandidateStager` 复制既有文件，在候选修改，再由 `IncrementalChangeDeployer` 验证映射、备份并部署，写 `eval/applied_changes.json`。 | `approved_changes_deployed` 核对部署证据；`applied_changes_have_approval` 验证授权及当前批准覆盖。 |
| `verify_and_report_increment` | 正式文件、`eval/applied_changes.json`、本轮检查及批准验收条件 | 静态审计、正式 `make check`、专项测试；按失败原因重试或记录终止证据，写 `eval/incremental_report.json`。 | `incremental_make_check_passed` 核对回执；`incremental_report_complete`、`incremental_guide_complete`、`incremental_static_audit_covered` 与 `all_current_approvals_deployed` 核对报告、指南、审计和授权。 |

批准限定修复范围。同一批准范围内的迭代不需要重新审批，每次替换都必须保存版本和证据。若需越出批准范围，写失败或阻塞报告并等待新的批准。

## 控制台子系统的二次开发地图

“工作流构建与评估控制台”提供评估与审批、构建设计和版本管理。构建设计可编辑三份固定 YAML 的允许字段，以及 `wfgen/workflow_implementation_plan.md` 末条阶段记录的五节正文；阶段名和编号是只读的。其他无编辑契约的文件只读浏览。版本管理分别提供恢复、隐藏记录与删除归档。

`review_server.py` 负责 HTTP 路由、workspace 绑定、错误码和静态资源；`json_store.py` 和 `approvals.py` 负责评估数据；`design_editor.py` 负责 `wfgen/input_example_manifest.yaml`、`wfgen/workflow_build.yaml`、`wfgen/requirements_manifest.yaml` 等允许字段的 editor schema、draft 和交叉校验；artifact reader 解析实施计划标记、YAML 大纲、JSON 报告和 `workflow/` 文件树。服务端必须重新校验每次保存，不能信任浏览器已做过字数和跨文件检查。

新增可编辑字段时，需同步允许字段、值类型、新建/删除规则、字数/统计派生值、跨文件引用、revision 冲突和保存回归。不得开放原始全文覆盖来绕过结构视图。新增只读监控文件时，需更新允许清单、parser、导航大纲、文件大小限制和非法/符号链接路径回归。

## 继续阅读

评估和增量控制的每个不变量都需要确定性回归。请继续阅读[测试与回归](06_testing.md)，了解每个现有回归脚本保护的责任边界。
