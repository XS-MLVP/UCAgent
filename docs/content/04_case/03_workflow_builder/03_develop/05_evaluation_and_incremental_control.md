# 母工作流评估、增量与控制台二次开发

本篇说明如何修改母工作流的评估模块、增量修复状态机、受控部署以及“工作流构建与评估控制台”。修改主要集中在 `tools/workflow_evaluation_control/` 和根目录的评估/增量配置文件上，而不是改动单次评估报告或子工作流源码。

## 二次开发目标

常见修改包括新增报告类型或 check ID、调整严重程度规则、增加审批动作、调整增量 run/batch/attempt 模型、扩展候选 stager/deployer、改动备份恢复策略，以及扩展控制台页面或结构化编辑能力。扩展时应确保 JSON 规范一致、审批来源可追溯、正式文件可恢复，且 API 访问路径严格受限。

## 母工作流修改入口

- `eval_*.yaml`、`inc.yaml` 和相应 GuideDoc：Agent 阶段与任务边界。
- `tools/workflow_evaluation_control/json_store.py`：结构化文件 schema、CRUD 和原子持久化。
- `approvals.py`：finding/suggestion 决策和 fingerprint。
- `incremental.py`、`incremental_runs.py`：候选、部署、历史和 run 身份。
- `review_server.py`、`design_editor.py` 及前端资源：控制台 API 与 UI。
- `uc_tools.py`、`uc_checkers.py`：向母 Agent 暴露受控操作和验收。
- evaluation split、review UI、write boundary 回归：行为保护。

## 报告模型

各评估模块会把 checks 和 findings 按 run 写入 `eval/*_report.json`；`eval/summary.json` 只汇总各分项最新一次 run，查历史需要看分项报告。用户审批和建议都有稳定 ID、状态与来源，审批记录还会保存理由和决定时间。

读写报告和审批统一通过结构化接口进行。扩展字段时，同步更新文档 schema、校验逻辑、模板和控制台。在控制台里隐藏一条版本记录与删除其归档文件是两个独立操作，详见[恢复与删除历史](#恢复与删除历史)。

## 增量运行身份

`run_inc` 和 `run_inc_cli` 会调用 `start-inc-run` 创建 `tmp/inc_runs/<run_id>/`、`run.json` 和 `current.json` 指针。候选目录、命令回执和部署证据都绑定这个 run ID；每次部署前仍会重新核对当前审批，不沿用旧报告或上一轮候选。

## 候选与部署

`IncrementalCandidateStager` 把正式文件复制到本轮 attempt 的 `candidate/` 目录。部署器随后校验候选与预期改动效果、备份旧版本，并用同目录临时文件原子替换正式文件。最终的静态审计、`make check` 与专项测试都在部署后的 `workflow/` 上执行。

被替换的旧版本归档在 `tmp/inc_runs/<run_id>/history/<change_id>/before/<target>`，`eval/applied_changes.json` 记录目标路径、备份路径、哈希、时间和 run ID。执行显式恢复时，被替换的当前正式版本则会另存到 `tmp/change_history/<restore_id>/before/<target>`（该目录下也可能留有早先归档）。

## 状态机终止条件

- 没有有效批准：按执行规范记录 `no_change`，不扩大修改范围；若已有部署且文件未改动仍需复检。当前部署 Checker 会拒绝空的 `eval/applied_changes.json` 部署清单。
- 部署校验拒绝候选：修复候选或说明阻塞原因，不替换正式文件。
- 正式 `make check` 失败且在批准范围内：新建 attempt，从当前正式文件重新复制、修复、部署，再跑审计和回归，没有固定重试上限。
- 正式回归与专项验证通过：记录 `fix_applied_pending_recheck`，交由后续评估复核。
- 超出批准范围或受外部依赖阻断：记录 `failed` 或 `blocked`、open finding 和真实命令回执后结束本轮，此分支不会自动回滚。

如果反复跑同一条失败命令，且状态、文件和证据都没有任何变化，就属于空转，应及时停下并转入修复或阻塞分支。

## 控制台扩展

后端入口在 `tools/workflow_evaluation_control/review_server.py`，结构化设计编辑逻辑在 `design_editor.py`。新增页面字段时，先扩展服务端 schema 和校验规则，再做前端展示。文件路径一律基于允许清单和工作区根来解析，不直接接收浏览器传入的任意绝对路径。

## 测试重点

- 报告按 run 保留历史，并检出过期的 `expected_revision`。
- 当前格式的文件可读取，格式错误能准确报错定位。
- 未批准条目不会进入增量快照。
- 两次增量 run 之间不共享候选。
- 部署前保留旧版本，恢复后文件哈希一致。
- 隐藏版本保留文件和审计记录；删除历史归档保留审计元数据。
- 非法路径、符号链接和越界目标被拒绝。
- 已部署回归失败时不会停留在 pending 状态。

## 结构化文件模型

评估控制通过固定允许清单管理 `eval/` 和 `res/`。文档自带 `schema_version` 和 `revision`；支持记录级 CRUD 的文档分别使用 `runs`（评估和增量）、`items`（审批和建议）、`entries`（部署）或 `events`（审计）。Agent 写入时提交单条 record，用户资源则作为只读输入。

每条报告 run 包含 `run_id`、`contract_version`、`status`、时间戳、`checks` 和 `findings`，也可以记录目标信息与 `metrics`。finding 带有稳定 ID、fingerprint、严重程度、证据、影响和建议。审批记录保留来源报告、run ID、条目 ID 和 fingerprint；审批是否依然有效，以当前来源条目的 fingerprint 为准。

## JSON 加载与验证代码分析

源码位置：`tools/workflow_evaluation_control/json_store.py`，符号 `load_document()` 与 `validate_document()`。

```python
value = json.loads(path.read_text(encoding="utf-8"))
return validate_document(relative, value)
```

这个加载入口把“文件不存在”“JSON 格式错误”和“schema 不合法”三类错误分开报告。`validate_document()` 根据 `relative` 路径匹配对应的结构规则，拦截 Agent 随意创建未知 eval 文件的行为。如果新增文档类型，需要同步更新：
- 允许清单与 base document；
- 校验规则、collection 名和 record ID 规则；
- 模板、CLI 和控制台。

由于每次加载都会做 schema 校验，历史文件被手工改坏时会在读取阶段立刻暴露，而不会拖到下一次写入时被静默覆盖。报错信息保留行列号以便定位修复，不过正常写入还是应走结构化工具。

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

写入流程先在 `tmp/json_store/` 创建临时文件，写入后执行 `flush` 和 `fsync`，再用 `os.replace()` 原子替换目标文件。写入期间函数会临时放开父目录与旧文件的用户写权限，写完恢复父目录 mode，并清除除 `eval/user_suggestions.json` 之外评估文件的 group/other 写位，从而避免读到写了一半的 JSON。

这种只读保护依赖目录级原子替换来更新，并不妨碍受控写入；但不要为了省事去全局 `chmod -R 777`，那样会破坏审计边界。异常分支要确保清理 `temporary` 并恢复权限。

## CRUD 与并发代码分析

源码位置：`tools/workflow_evaluation_control/json_store.py`，符号 `mutate_document()`。

调用方可以传入 `expected_revision`，与当前加载到的 `revision` 不一致时直接拒绝。`create` 拒绝重复 ID，`update` 和 `delete` 要求记录已存在，`upsert` 则兼容两种情况（控制台草稿用的是文件 fingerprint，详见下文）。

每次成功修改都会递增 `revision`、原子替换文档并追加审计事件，`list`/`get` 返回记录的深拷贝。需要注意的是，`mutate_document()` 并没有把“读—改—写—写审计”包成跨文件锁或事务。如果后续要设计批量并发写入，记得专门测试并发更新和部分失败，避免发生丢更新。

## 审批新鲜度分析

源码位置：`tools/workflow_evaluation_control/approvals.py`，符号 `_fingerprint()`、`decide_item()` 和 `approval_is_current()`。

`_fingerprint()` 优先取条目显式提供的 `fingerprint`，缺省时对排序后的 JSON 计算 SHA-256。审批记录会记下来源 run 和指纹。控制台的 `review_state()` 按来源报告和条目 ID 展示历史决定；到了部署阶段，`approval_is_current()` 会再核对一遍当前来源指纹。因此重新评估之后，即使界面上还看得到旧审批，只要来源条目消失或指纹变了，旧批准就不能授权部署，需要核对新条目并重新审批。

批准、拒绝和暂缓属于用户决策，Agent 不能自批自己的 finding。界面可以提供默认操作以减少输入，但要允许用户修改。批量审批只针对用户勾选的条目，并逐条记录来源，避免搞出无法追溯具体问题的“打包批准”。

## 增量候选与 run 身份

在增量模型里，`batch` 表示一组相关批准，`attempt` 表示这组批准的一次修订尝试。候选副本放在 `tmp/inc_runs/<run_id>/batches/<batch_id>/attempts/<attempt_id>/candidate/`，同级 `checks/` 保存该 attempt 的检查结果；最终审计和命令回执放在本轮根的 `checks/` 下。stager 只负责复制指定正式文件并记录源哈希，逐文件授权留给 deployer 核验。

三层身份各有分工：`run_id` 隔离不同轮次的候选，避免混用；`batch` 归拢一批相关批准；`attempt` 区分同批内的修复重试。报告、候选、证据和历史都要带上这些身份，不要用一个常驻 `tmp/candidate/` 目录把所有轮次混在一起。

## 部署器代码分析

源码位置：`tools/workflow_evaluation_control/incremental.py`，符号 `deploy_incremental_changes()`。

部署器先依次校验 `workflow_root`、mapping、change ID、固定 manifest 路径、run 身份与当前审批。每条 mapping 必须包含工作区相对 `source`、工作流根相对 `target`、`approval_ids` 以及至少 20 个字符的 `rationale`，且每个传入的批准至少要覆盖一项文件映射。投影审计则会拦截可能引入新确定性高风险 finding 的候选。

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

这段校验用来拦截过期审批、伪造 ID 或已变更的 finding；同时要求每条 mapping 明确引用覆盖它的批准，让 `applied_changes.json` 能说清每个文件为什么允许修改。

## 备份、原子替换和回滚

源码位置：`tools/workflow_evaluation_control/incremental.py`，符号 `_atomic_copy()`、`_archive_target()` 和 `_rollback_targets()`。

`_atomic_copy()` 在目标父目录创建临时文件，用 `copy2` 保留元数据后执行 `os.replace`，因为不是原地覆写，所以原目标文件可以是只读的。`_archive_target()` 在替换前把旧文件备份到本次 `history/before` 下的相对路径并算好 SHA-256；如果是新增文件，则记为 `existed=False`。

部署过程中一旦文件复制或记录持久化失败，代码会按逆序恢复已有文件并删掉本次新增文件。部署成功之后再跑 `make check` 失败，则交给增量工作流继续走修复/重跑分支，不触发这个自动回滚。

## 恢复与删除历史

`restore_incremental_backup()` 先查找记录、校验归档根和哈希，并在恢复前另存一份当前正式版本。`delete_incremental_backup()` 对指定归档核对路径和哈希后删除备份字节，同时保留原哈希、路径、删除时间和原因。

控制台版本列表里的删除由 `delete_repair_items()` 实现，它只是打上 `console_deleted_at` 标记并追加审计记录，隐藏列表项而不动正式文件和备份；真正删除历史文件是另一个显式操作。两个操作都需要填写理由，回归测试时要分别验证记录字段和磁盘文件状态。

## 增量状态机和 make check

`verify_and_report_increment` 会用 `StaticEvaluationAudit` 和 `EvaluationCommandRunner(command='make_check')` 检查正式工作流，回执里记下返回码、输出尾部和正式文件指纹。

遇到超范围或外部执行阻塞时，在报告写入 `blocking_reason_code`（`outside_approved_scope` 或 `external_execution_block`）和 `make_check_receipt`，并保留 open finding。只要部署证据有效、正式 YAML 可解析且回执匹配当前文件指纹，`IncrementalRegressionChecker` 就会放行这种结束状态，并置 `repair_succeeded: false`。

为防空转，流程要对比状态、候选哈希、检查返回码和新证据——如果连续执行同一命令而这些值全都没变，就应转入修复或阻塞，不要把阶段提示当成新任务反复跑检查。

## 控制台后端与结构编辑

`review_server.py` 将 workspace 绑定到 handler，只暴露固定 API。`design_editor.py` 为允许清单内的文件提供 schema、draft、跨文件校验和保存：保存前服务端会重算原文件 SHA-256 并逐文件原子替换；处于 `running` 或 `invalid` 状态时禁止保存，fingerprint 冲突则返回 HTTP 400 和 `revision conflict`。

工作流文件树读取 API 同样要限制路径范围、符号链接、文件大小和二进制类型。对于没有固定 schema 的文件，只提供原文只读展示，不要猜测字段再拼写回接口。新增受监控文件时，同步更新白名单、artifact parser、前端 renderer 和 API 回归。

## 故障场景与测试

核心回归要覆盖以下故障场景（均在临时 workspace 中运行，不触碰真实业务）：
- 损坏 JSON、revision 冲突、重复 ID、审批过期；
- 候选越界、目标越界、备份哈希不符、第二个 run 误用旧候选；
- 批量部署中途失败、回滚失败、只读目标、历史恢复与删除、部署后回归失败。

控制台侧还需覆盖：两个工作区端口冲突、已有健康服务探测、非法路径返回 400、未保存草稿、结构校验失败、批量审批和显式删除。HTTP 200 只说明接口通了，测试里需要重新读取 JSON 和目标文件来断言业务状态确实正确。

## 五个评估工作流的逐项责任

评估套件拆成五份独立 YAML，用来收紧各自的阅读范围、报告写入对象和工具权限，避免静态评估误启动高开销的子工作流。

| 配置与 stage | 输入/输出 | 必查内容 | 明确禁止 |
| --- | --- | --- | --- |
| `eval_tools.yaml` / `evaluate_tool_contracts` | 读工具源码、注册、spec、fixture、需求和 `res/`；写 `eval/tools_report.json` | 工具是否齐备，注册及适配层是否符合 UCAgent 调用规范，业务实现与 spec 是否一致，用例与直接调用能否证明行为和需求覆盖 | 不启动子工作流，不修改 `workflow/`，不因文件存在就认定工具可用。 |
| `eval_checkers.yaml` / `evaluate_checker_contracts` | 读 Checker 源码、config args、fixture、stage 产物规范与 `res/`；写 `eval/checkers_report.json` | Checker 存在、协议/docstring、class import、构造参数与注册一致，正例通过且单错负例失败，判定是否证明需求，是否引用未来文件或形成无法通过的门槛 | 不为了让现有产物通过而降低业务语义，不直接修改 Checker。 |
| `eval_flow.yaml` / `evaluate_flow_contracts` | 读 config/inc、workflow spec、Tool/Checker/GuideDoc 索引和需求；写 `eval/flow_report.json` | YAML 可解析之外，还查占位符声明，reference/output 具体且按时可达，Tool/Checker/GuideDoc 可加载，阶段输出支撑后阶段，文档符合真实签名 | 不只搜索 `{INPUT}` 一种表象，查清所有未声明变量与引用闭包；不启动子流程。 |
| `eval_env.yaml` / `evaluate_environment_contracts` | 读 Makefile、setup.py、`ucagent_setup.sh`、requirements、schema 和环境文档；写 `eval/env_report.json` | Make 目标和变量优先级，setup 受控更新，requirements 区分 Python/非 Python，路径可移植，秘密不落盘，端口冲突可处理，权限不阻断原子替换 | 不把本机绝对路径跑通当成可迁移，不擅自修改用户的 `res/checkers.json`。 |
| `eval_run.yaml` / `evaluate_requested_runtime` | 读 `eval/run_request.json`、目标输入和既有静态证据；写 `eval/run_report.json` | 使用 `ChildWorkflowSupervisor` 启动指定子流程，记录阶段、耗时、失败、产物变化、卡住和终止证据 | `run_eval` 不启动运行评估；单独执行 `run_eval_runtime_default` 或 `run_eval_runtime_inc`。 |

五类评估共用同一套严重程度排序：导致 UCAgent 无法启动、陷入死循环、破坏/越界替换正式文件或无法回滚的问题风险最高；产物偏离需求却宣称完成紧随其后；确定性检查失效、关键证据缺失和环境不可重现通常归为高/中风险；不影响结果的文案与可选改进归为低风险。

## 增量工作流四阶段逐项说明

| `inc.yaml` stage | 主要输入 | 工具与产物 | Checker 与通过语义 |
| --- | --- | --- | --- |
| `understand_generated_workflow` | `tmp/inc_runs/current.json`、配置、固定规范和本轮批准与部署记录 | `IncrementalContextInventory` 创建、更新和验证 `<run_dir>/context/incremental_context_report.json`。 | `generated_workflow_context_complete` 检查本轮目录、认知报告和固定文件证据；无需全文读取全部源码。 |
| `plan_approved_changes` | 当前批准、认知报告与相关结构化记录 | 在 `eval/incremental_report.json` 写轻量批次清单：批次 ID、批准、目标组件、同步文件类别和专项验证。 | 本阶段未注册 Checker，不复制候选或预读整套实现。 |
| `deploy_approved_changes` | 当前批准、批次计划、直接相关源码、spec、注册、测试及文档 | 用 `IncrementalCandidateStager` 复制既有文件，在候选修改，再由 `IncrementalChangeDeployer` 验证映射、备份并部署，写 `eval/applied_changes.json`。 | `approved_changes_deployed` 核对部署证据；`applied_changes_have_approval` 验证授权及当前批准覆盖。 |
| `verify_and_report_increment` | 正式文件、`eval/applied_changes.json`、本轮检查及批准验收条件 | 静态审计、正式 `make check`、专项测试；按失败原因重试或记录终止证据，写 `eval/incremental_report.json`。 | `incremental_make_check_passed` 核对回执；`incremental_report_complete`、`incremental_guide_complete`、`incremental_static_audit_covered` 与 `all_current_approvals_deployed` 核对报告、指南、审计和授权。 |

批准决定了本轮的修改边界。同一批准范围内的反复修复不需要重新申请审批，但每次替换都会保留备份和证据；一旦修复必须越出批准范围，就写失败或阻塞报告并等待新的批准。

## 控制台子系统的二次开发地图

“工作流构建与评估控制台”把评估审批、构建设计和版本管理整合在一起。其中构建设计支持编辑三份固定 YAML 的允许字段，以及 `wfgen/workflow_implementation_plan.md` 末条阶段记录的五节正文（阶段名和编号只读），其余无编辑规范的文件只读展示。版本管理则区分恢复、隐藏记录与删除归档三个操作。

模块分工如下：
- `review_server.py`：HTTP 路由、workspace 绑定、错误码与静态资源；
- `json_store.py` 与 `approvals.py`：评估与审批数据存取；
- `design_editor.py`：`wfgen/input_example_manifest.yaml`、`wfgen/workflow_build.yaml`、`wfgen/requirements_manifest.yaml` 等允许字段的 editor schema、draft 与交叉校验；
- artifact reader：解析实施计划标记、YAML 大纲、JSON 报告和 `workflow/` 文件树。

服务端在每次保存时重新执行完整校验，不信任浏览器端做过的字数或跨文件检查。新增可编辑字段时，同步更新允许字段清单、值类型、增删规则、字数/统计派生值、跨文件引用、revision 冲突处理和保存回归，不要为了省事放开原始全文覆盖。新增只读监控文件时，同步更新允许清单、parser、导航大纲、文件大小限制以及非法路径/符号链接回归。

## 继续阅读

评估和增量控制里的每条不变量都需要确定性回归来兜底。请继续阅读[测试与回归](06_testing.md)，查看各回归脚本分别守护哪些责任边界。