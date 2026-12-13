
# 评估、审批与增量修复问题

## 明显配置错误未被评估发现

**现象**：例如阶段使用不存在的变量、引用未来文件或 Checker 检查错误对象，但评估报告没有 finding。

**原因类型**：评估指导只列少量表面规则；评估 Agent 只搜索关键字没有进行阶段数据流核对；证据预算耗尽；某分项认为问题属于其他责任域。

**处理**：先核对 `eval/flow_report.json` 的最新 run、`checks` 和静态审计证据，以及使用的 `WS`。检查变量定义与使用、阶段输入与输出、引用时序、Checker 与产物的对应关系；能稳定复现的漏报应补通用回归，而不是硬编码某个变量名。

## 用户怎样批准和提出建议

通过控制台，或在母目录用同一 `WS` 执行 `make eval-list` 查看条目；`make eval-approve`、`make eval-reject`、`make eval-defer` 需传 `ID` 与 `REASON`，`make eval-suggest` 需 `TITLE` 与 `DESCRIPTION`。批准理由写修改边界与验收目的。新 suggestion 创建后仍须明确批准才进入增量。

## 增量第一阶段读了很久

确认 `tmp/inc_runs/current.json` 指向当前轮，并查看 `<run_dir>/context/incremental_context_report.json`。认知阶段只读 `inc.yaml` 指定的核心文件，由 `IncrementalContextInventory` 生成固定路径和哈希索引；详细源码在部署阶段按批准批次读取。只取当前任务需要的区间，避免压缩后重复全文扫描。

## 增量流程没有完成全部审批

检查有效批准与 `eval/applied_changes.json` 的逐文件映射；`all_current_approvals_deployed` 会列出未覆盖的当前批准 ID。一项 `make check` 通过不能证明所有审批都已落实。若已有部署无需更改，核对实际哈希和本轮回执。

## 部署后 `make check` 失败但流程等待

核对本轮 `checks/` 中 `make_check` 回执。失败仍在批准范围内时，从当前正式文件新建 attempt、修复、部署并复检，无须再次批准。超出批准范围或外部依赖阻塞时，检查报告是否为 `failed` 或 `blocked`，并包含 open finding、`blocking_reason_code` 和 `make_check_receipt`。本轮结束时不会自动恢复旧文件；如需恢复，使用控制台的版本管理。

## 修复后旧 finding 仍在

历史 run 保留在分项报告。修复后用相同的 `WS` 重跑对应的 `make run_eval_tools`、`make run_eval_checkers`、`make run_eval_flow` 或 `make run_eval_env`；选择单项时，再运行 `make aggregate_eval` 更新 `eval/summary.json`。以新 run 的证据判断问题是否仍复现。

## 修复得异常快

查看 `eval/applied_changes.json`、正式文件差异、本轮部署回执和命令返回码。只更新报告不代表已部署；判断是否修复应看实际文件和检查证据。

## 评估 Agent连续失败

先区分报告 Checker失败与目标 finding。读取最后工具调用、JSON store 错误、required check id 和 report status。若工具只接受 record 而 Agent传整个文档，应修指导示例；若证据缺失，应补源码或命令，不能直接降低 Checker。

## finding 质量判断

高质量 finding 可复现、引用需求、有源码或返回码、严重程度有理由且建议范围明确。低质量 finding 只说“可能有风险”、把格式偏好定为 critical、引用不存在路径或建议重写整个系统。审批前合并同根因重复项。

## 候选计划与构建计划

`wfgen/workflow_implementation_plan.md` 属于初次构建；增量批次清单写入 `eval/incremental_report.json` 的当前 run，候选文件位于 `tmp/inc_runs/<run_id>/batches/<batch_id>/attempts/<attempt_id>/candidate/`。检查报告时先用 `tmp/inc_runs/current.json` 确认 run ID。

## 只读正式文件与提前结束

deployer 通过同目录临时文件和 `os.replace()` 部署；文件本身只读不妨碍替换，但目录权限或备份失败会阻断。若提前结束，结合当前批准、增量报告、`eval/applied_changes.json` 和实际命令回执定位停在计划、部署还是验证。部署旧版路径记录在 `backup.path`，通常位于本轮 `history/`。
