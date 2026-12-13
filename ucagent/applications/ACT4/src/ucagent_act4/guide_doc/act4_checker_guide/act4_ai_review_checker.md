
# 特权生成的阶段 AI 审查

在 `{OUT}/intermediate/{DUT}/reports/{DUT}_ai_review.yaml` 记录阶段判断。使用 `schema_version: 1`、`reviewer: ai`。键名 `01_coverpoints` 至 `07_final_report` 是七个审查段的 ID；只更新当前段，保留已完成段及当时的证据。

## 填写与验收

- 使用阶段任务列出的检查名，逐项填写状态、置信度、证据、结论及 `workflow_blocking` 布尔值。检查名不可重复；`artifacts` 列出实际产物，`commands` 只列已执行命令。
- `approved` 要求每项 `passed`、`confirmed` 且无限制。非 `passed` 或非 `confirmed` 的项必须填写 `limitation`，可选验证未运行可写 `not_run`、`unverified`、`workflow_blocking: false`，阶段用 `approved_with_limitations`。
- 阻塞检查或阻塞问题要求 `review_status: blocked`，即使某项误填 `workflow_blocking: false` 也不能用 `blocked` 表示非阻塞限制。修复问题后重新 `Check`，再 `Complete`。
- `06_contribution` 的 `local_ci_reproduction` 记录已执行的命令及处置；下一阶段才执行的命令须记录为未运行。实测范围以原生收据为准，见 [`guide_doc/act4_privileged_suite_workflow_guide.md section 10.1`](../act4_privileged_suite_workflow_guide.md#101-选择相关配置与原生验证)。

报告检查结构和一致性。`commands`、`evidence` 和 `confidence: confirmed` 需要原始日志及产物支撑，不能代替执行证据或人工审批。

## 完整示例：`01_coverpoints`

下例假定列出的文件与检查结果均来自本轮示例工作区。填写时使用实际 suite 和证据；进入下一阶段后在同一个 `stages` 映射下追加审查段。

```yaml
schema_version: 1
suite: Sstc
reviewer: ai
stages:
  01_coverpoints:
    review_status: approved
    summary: The pinned Sstc sources and timer access coverage agree for the selected target.
    checks:
      - name: reference_sources
        status: passed
        confidence: confirmed
        evidence: [act4_assets/intermediate/Sstc/inputs/receipt.json]
        conclusion: The original timer access rules come from the selected ISA snapshot.
        workflow_blocking: false
      - name: suite_boundary
        status: passed
        confidence: confirmed
        evidence: [riscv-arch-test/testplans/priv/Sstc.yaml]
        conclusion: The plan retains permitted and denied timer register accesses.
        workflow_blocking: false
      - name: testplan_reconstruction
        status: passed
        confidence: confirmed
        evidence: [act4_assets/intermediate/Sstc/Sstc_testplan.md]
        conclusion: The derived plan describes stimulus and expected results for both access cases.
        workflow_blocking: false
      - name: coverage_assets
        status: passed
        confidence: confirmed
        evidence: [act4_assets/intermediate/Sstc/reports/act4_coverage_check/Sstc.asset-consistency.json]
        conclusion: The draft distinguishes access type, privilege and observed result in the static design.
        workflow_blocking: false
      - name: switch_capability_audit
        status: passed
        confidence: confirmed
        evidence: [act4_assets/intermediate/Sstc/reports/Sstc_switch_capability_audit.yaml]
        conclusion: The selected configuration supplies the required timer capability.
        workflow_blocking: false
      - name: file_manifest_baseline
        status: passed
        confidence: confirmed
        evidence: [act4_assets/intermediate/Sstc/reports/Sstc_file_manifest.yaml]
        conclusion: The protected source inventory matches the pre-edit baseline.
        workflow_blocking: false
    limitations: []
    blocking_issues: []
    artifacts: [act4_assets/intermediate/Sstc/Sstc.csv, act4_assets/intermediate/Sstc/Sstc_coverage_intent.yaml]
    commands: []
```
