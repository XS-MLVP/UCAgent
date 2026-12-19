# 评估、审批与增量修复问题

## 明显配置错误未被评估发现

**现象**：配置中引用了未定义变量、引用了未来阶段文件或 Checker 检查了错误对象，但评估报告里没有对应 finding。

**原因类型**：评估指南只列出少量表面规则；评估 Agent 仅按关键字搜索而没做阶段数据流核对；读取或证据预算耗尽；或者不同评估分项互相推诿责任域。

**处理**：先带上使用的 `WS` 查看 `eval/flow_report.json` 的最新 run、`checks` 和静态审计证据。顺着变量定义到使用、阶段输入到输出、引用时序以及 Checker 到目标产物的链路逐一排查；能稳定复现的漏报应补入通用回归，不要只针对某个变量名打补丁。

## 用户怎样批准和提出建议

可以在控制台操作，也可以在母目录用同一个 `WS` 执行 `make eval-list` 查看条目。执行 `make eval-approve`、`make eval-reject`、`make eval-defer` 时传入 `ID` 和 `REASON`，执行 `make eval-suggest` 时传入 `TITLE` 和 `DESCRIPTION`。批准理由写清修改边界和验收目的；新建 suggestion 后仍需显式批准才会进入增量流程。

## 增量第一阶段读了很久

先核对 `tmp/inc_runs/current.json` 是否指向当前轮次，再查看 `<run_dir>/context/incremental_context_report.json`。认知阶段只读 `inc.yaml` 指定的核心文件，由 `IncrementalContextInventory` 生成固定路径与哈希索引；详细源码留到部署阶段再按批准批次读取，每次只读当前任务需要的片段，避免压缩后重复全文扫描。

## 增量流程没有完成全部审批

核对当前有效批准与 `eval/applied_changes.json` 中的逐文件映射，`all_current_approvals_deployed` 会列出尚未覆盖的当前批准 ID。一次 `make check` 通过无法证明所有批准都已落实；如果某项已有部署确实无需再改，核对实际文件哈希和本轮命令回执。

## 部署后 `make check` 失败但流程等待

查看本轮 `checks/` 目录里的 `make_check` 回执。若失败仍在批准范围内，从当前正式文件新开 attempt，修复、部署并复检，不需要二次审批。若失败超出批准范围或受外部依赖阻塞，检查报告状态是否为 `failed` 或 `blocked`，且附带 open finding、`blocking_reason_code` 和 `make_check_receipt`；这一分支结束时不会自动回滚旧文件，需要还原时通过控制台版本管理恢复。

## 修复后旧 finding 仍在

各分项报告会保留历史 run 记录。修复后使用相同的 `WS` 重跑对应的 `make run_eval_tools`、`make run_eval_checkers`、`make run_eval_flow` 或 `make run_eval_env`；如果只重跑了单项，再跑一遍 `make aggregate_eval` 刷新 `eval/summary.json`，根据最新 run 的证据判断问题是否消除。

## 修复得异常快

对照查看 `eval/applied_changes.json`、正式文件 diff、本轮部署回执和命令返回码。有时 Agent 只更新了报告却没真正部署，以磁盘上的正式文件和检查回执为准。

## 评估 Agent连续失败

先区分是报告 Checker 报错，还是目标本身存在 finding。翻看最后一次工具调用、JSON store 报错、required check id 和 report status：如果工具只接收单条 record 而 Agent 传了整份文档，去修指南示例；如果缺证据，就补充源码或命令输出，不要为了过关降低 Checker 门槛。

## finding 质量判断

一条有效的 finding 应当可复现、对应具体需求、附带源码或返回码证据、严重程度合理且修改范围明确。泛泛而谈“可能有风险”、把格式偏好标成 critical、引用不存在路径或动辄建议重写整套系统的属于低质量 finding；审批前先把同根因的重复项合并。

## 候选计划与构建计划

`wfgen/workflow_implementation_plan.md` 服务于初次构建；增量批次清单写在 `eval/incremental_report.json` 的当前 run 里，候选副本放在 `tmp/inc_runs/<run_id>/batches/<batch_id>/attempts/<attempt_id>/candidate/`。查看报告时先确认 `tmp/inc_runs/current.json` 里的 run ID。

## 只读正式文件与提前结束

deployer 通过同目录临时文件和 `os.replace()` 替换目标，因此正式文件本身只读不会阻碍部署，但父目录缺写权限或备份失败会阻断。遇到提前结束时，结合当前批准、增量报告、`eval/applied_changes.json` 和实际命令回执，判断停在了计划、部署还是验证阶段；部署备份路径记录在 `backup.path`，一般位于本轮 `history/` 下。