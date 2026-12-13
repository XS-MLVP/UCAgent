
# 最终报告与验证状态

## 作用

在 `generate_final_human_report` 输出 `{OUT}/final.md`，使用固定标题及相对于该报告的证据链接。
以下完整示例适用于场景型路线。表驱动路线使用 `Executive conclusion`、`Coverage scope`、`Report index`、`Limitations and non-claims`、`Reproduction` 五个标题，完整示例见 `guide_doc/act4_generation_guide.md section 7`。

## 主要输入与输出

`Check` 会指出缺失的文件、链接、章节或状态差异；先对照当前实际产物修复报告，再复验。

## 提交前检查

1. 读取当前阶段要求的实际报告，每个必需路径或 glob 都应有真实文件。
2. 在 `Report index` 中逐个使用相对 Markdown 链接，说明用途及当前/历史身份；
   只写文件路径文字不能替代链接。
3. 两条路线都把已验收的审查摘要纳入 `Executive conclusion`，链接逐项审查结果，并按 `guide_doc/act4_generation_guide.md section 7` 预留报告各段的标记。
4. 场景型报告保留下面示例中的九个固定章节，从实际 validation state 复制 `contribution_ready` 和 `generation_scope.status`。
5. `Final validation state` 的 YAML 使用 `source_contribution_ready: true|false` 与
   `generation_scope_status: complete|partial`。布尔值不能写成 `1`、`0` 或引号字符串。

## 当前局限

用内联 Markdown 链接和标准 YAML fence。检查通过表示报告能定位所需文件且结构化状态一致；仍须核对引用是否代表当前输入、是否保留旧结论的时间关系，以及每项模型、覆盖和 DUT 声明是否有证据。

## 失败后修复

`final_report_index`：补齐被指出的报告链接；
`final_report_state_summary`：读取权威 YAML，修正字段类型和值后再次调用 `Check`。
权威 state=false/partial 的报告只要准确复述仍可通过这个 checker；
该 checker 不要求贡献就绪，也不代替前面阶段的 readiness gate。

检查并非通用链接检查；人工复核额外链接及锚点。需要核对状态字段时参照 `guide_doc/act4_template/privileged_validation_handoff_template.md section 2`。

## 完整报告示例

以下为 H 的示例报告，假定所链接文件均真实存在，且权威状态为 true/partial。
本例展示执行最终 `Check` 前应准备的完整正文及索引。实际命令、版本、限制和文件必须替换为本轮证据。标记区在验收时填充；各段的实际内容分别来自来源策略、补全验收、资产清单、原生验证与 PR 证据。

最终入口保存到 `{OUT}/final.md`。生成流程由最终来源检查发布经复验的 `{OUT}/changes.patch`，
相对于导入基线而非假定干净的上游 HEAD；无需变更时补丁为空。纳入来源策略及九类结果表，
应用补丁前按来源记录重建基线。根目录证据链接需指向 intermediate 子目录。

````markdown

# H Final Summary

<!-- ACT4 pr_series -->
<!-- /ACT4 pr_series -->

## Executive conclusion

The generated host subset is contribution-ready. Guest profiles remain blocked;
this is not complete architectural certification or a DUT pass.

<!-- ACT4 checklist -->
<!-- /ACT4 checklist -->

<!-- ACT4 policies -->
<!-- /ACT4 policies -->

<!-- ACT4 scope_completion -->
<!-- /ACT4 scope_completion -->

<!-- ACT4 generation_result -->
<!-- /ACT4 generation_result -->

## Final validation state

```yaml
source_contribution_ready: true
generation_scope_status: partial
```

## Workflow summary

The ISA-first plan identified host and guest profiles. Audit and repair retained evidence for both;
the delivered host subset passed the selected reference run, and guest work remains blocked.
Native contribution validation passed only for the selected configuration, not all upstream CI.

## Report index

- [Environment preparation](intermediate/H/environment/summary.md): measured tool availability.
- [Contribution patch](changes.patch): declared source changes only.
- [Post-generation review](intermediate/H/review-results/final.md): individual findings, repairs and pending work.
- [Validation state](intermediate/H/reports/H_validation_state.yaml): current readiness and scope.
- [AI review](intermediate/H/reports/H_ai_review.yaml): cumulative stage conclusions.
- [File manifest](intermediate/H/reports/H_file_manifest.yaml): source inventory and integrity evidence.
- [Switch audit](intermediate/H/reports/H_switch_capability_audit.yaml): allowed and blocked controls.
- [Native inputs](intermediate/H/inputs/receipt.json): pinned plan and normative sources.
- [Native validation](intermediate/H/native-validation/receipt.json): isolated contribution validation and limitations.
- [VM contract](intermediate/H/H_vm_resource_contract.yaml): generated and blocked profiles.
- [Experimental manifest](intermediate/H/experimental/H_experimental_assets.yaml): isolated work.
- [Coverage check](intermediate/H/reports/act4_coverage_check/H.asset-consistency.json): static source checks.
- [Mapping check](intermediate/H/reports/act4_norm_mapping_check/H.asset-consistency.json): rule linkage.
- [Generator check](intermediate/H/reports/act4_generator_check/H.asset-consistency.json): source consistency.
- [Test asset check](intermediate/H/reports/act4_test_asset_check/test-assets.json): selected run evidence.

## Coverage scope

Host source generation and reference-model evidence are available. No Sail/RVVI
coverage hits, external DUT execution or remote CI pass are claimed.

## Evidence chronology

Earlier not-run findings are historical and superseded only for targets with new
evidence in the current validation state. Guest limitations remain current.

## Limitations and non-claims

Guest profiles are blocked. Optional dynamic coverage is unavailable. No human
approval, external DUT pass or full certification is claimed.

## Human inspector checklist

Start with validation state, inspect the source-to-run evidence, then review
the blocked profiles, contribution inventory and framework integrity.

## Reproduction

Use the executed command and its selected configuration in validation state,
with the frozen ACT4 HEAD and the exact recorded source and tool versions.
No additional reproduction command is claimed to have run in this example.
````
