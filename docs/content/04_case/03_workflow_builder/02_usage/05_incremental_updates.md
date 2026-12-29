
# 增量修复与版本管理

增量流程把“批准项、候选修改、正式部署、回归证据和历史版本”串联成一次带独立身份的运行，用来对已生成的工作流做受控维护，而不是推翻重来生成所有业务文件。

## 本轮输入

本轮计划只纳入 `eval/approvals.json` 中状态为 `approved` 且来源指纹仍有效的 finding 或用户建议，部署时也会再次校验授权。`eval-suggest` 只是创建建议，仍需通过 `eval-approve` 或控制台批准才会生效。执行时先读取固定的工作流架构基线和现有审批，再按当前批次定向查阅源码和文档。

## 候选计划

`tmp/inc_runs/current.json` 指向本轮认知报告所在的运行目录。轻量批次计划写入 `eval/incremental_report.json` 的本轮记录，包括批准 ID、目标组件、预期同步的文件类别和专项验证。`wfgen/workflow_implementation_plan.md` 记录最初构建的跨阶段设计。

## 修改和检查

先通过 `IncrementalCandidateStager` 将待修改的正式文件精确复制到本次 `candidate/`。`IncrementalChangeDeployer` 检查文件授权、候选路径和语法，并在隔离目录中检查候选是否引入相关的高风险静态问题。预检通过后，部署器保存旧文件并原子替换。最终验收在正式 `workflow/` 中执行静态审计、完整 `make check` 和受影响的专项检查。

## 历史版本

部署前存在的文件备份在 `tmp/inc_runs/<run-id>/history/<change-id>/before/<target>`。`eval/applied_changes.json` 记录目标路径、文件哈希、备份和本次授权。控制台可查看这些记录，或从可用备份恢复。

恢复时，如果当前正式文件还在，会先归档到 `tmp/inc_runs/<restore_id>/history/`，再原子写回选中的旧版本；恢复后请手动运行相应检查。删除历史备份会保留哈希和删除审计记录，从列表移除部署版本记录不会删掉备份。操作说明见[控制台版本管理](../01_quickstart/04_console.md#版本管理操作)。

## 回归失败处理

部署后 `make check` 失败时，如果根因仍在批准范围内，用新的 attempt 从当前正式文件重新暂存、修复、部署和验证。初次批准已经覆盖同一范围内的重试，不需要每改一版就审批一次。超出批准范围时记录 `outside_approved_scope`，受外部执行条件阻塞时记录 `external_execution_block`，保留命令回执并结束本轮。部署过程自身写入失败时的回滚，与部署后的回归失败是两码事，后者不保证自动回滚。

## 完成检查表

- 当前有效批准项都已有部署映射；已部署且哈希未漂移的项保留现有映射并重新验证。
- `applied_changes.json` 与文件哈希一致。
- 被替换的旧版本可定位、可恢复。
- 相关工具和 Checker 的单元测试、静态审计及 `make check` 均通过。
- 没有未登记修改、工作区外临时文件或任意 shell 操作。
- 通过的修复标为 `fix_applied_pending_recheck`，由独立复评确认。

## 候选计划最小字段

按批准项或紧密相关的组件分批。每批从 `attempt-001` 开始；一个批准可以涉及多个文件，一个文件也可由多个批准共同授权。部署时为每个文件明确列出直接授权它的 `approval_ids`。

计划不等于部署记录。只有实际部署完成后，deployer 才会记录源/目标哈希、备份、时间和结果，Agent 不能提前把计划项写成 applied。

## 候选修改规则

先通过 `IncrementalCandidateStager` 复制已有正式文件并记录源哈希，再编辑候选。新增文件也放在当前 attempt 的 `candidate/`。暂存回执为该 attempt 的 `candidate_staging.json`，正式命令回执保存在本轮 `checks/` 下。

候选目录里的静态预检与正式运行路径上的回归各自取证；过了预检不能替代最终验收。

## 历史和失败退出

Builder 的 `make clean` 仅用于未受管的准备目录，保留 `tmp/inc_runs/`。如报告为 `failed` 或 `blocked`，先检查本轮 `run_id`、目标文件、真实返回码和部署记录，再根据阻塞原因处理新批准、外部依赖或历史恢复。
