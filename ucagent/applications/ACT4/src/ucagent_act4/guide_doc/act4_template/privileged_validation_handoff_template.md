<!-- SPDX-License-Identifier: Apache-2.0 -->

# ACT4 Privileged 验证与交付模板

适用阶段：构建、贡献准备和最终报告。按当前阶段任务填写实际命令、源码及证据，不将示例结论视为通过。

## 1. 首选模型与实际命令

在运行生成测试前冻结 preferred 的 model、executable、config_file、selection_basis。
依据是本轮 ACT4 README/test_config、UDB 与实际版本探测；不能从历史 suite 成败推导。
executable 保存 `ref_model_exe` 原始值，config_file 保存命令中 CONFIG_FILES 原值。

在 `riscv-arch-test/` 下，按以下命令形式执行；先确认配置路径、suite 和开关实际适用：

```sh
make WORKDIR=work_itgen_Sstc CONFIG_FILES=config/sail/sail-rv64-max/test_config.yaml EXTENSIONS=Sstc CLEAN_INTERMEDIATES=
make coverage WORKDIR=work_itgen_Sstc CONFIG_FILES=config/sail/sail-rv64-max/test_config.yaml COVERAGE_SIMULATOR=verilator EXTENSIONS=Sstc
```

按 Sail 配置分别记录实测 hit/total 和未命中项，区分未测量与零命中。商业后端不是先决条件。新鲜工作树可注明后跳过清理；
重跑时先确认本版本原生清理入口，只清理本 suite WORKDIR，再由原生 testgen 重新生成 .S。

## 2. 完整 validation state 示例

写入 `{OUT}/intermediate/{DUT}/reports/{DUT}_validation_state.yaml`。下例假定所选配置的签名构建已成功、正式目标已生成且覆盖工具不可用；使用本轮实际命令、文件与结果，不预填通过。

```yaml
source_generated: true
supported_xlens: [64]
self_checking:
  model: sail
  executable: sail_riscv_sim
  config_file: config/sail/sail-rv64-max/test_config.yaml
  passed: true
  command: &build make WORKDIR=work_itgen_Sstc CONFIG_FILES=config/sail/sail-rv64-max/test_config.yaml EXTENSIONS=Sstc CLEAN_INTERMEDIATES=
sail_coverage:
  passed: false
  command: ""
  blocked_reason: No compatible Verilator compiler and reader were available in the prepared environment.
generation_scope:
  status: complete
  generated_targets: [cp_timer_access]
  partial_targets: []
  blocked_targets: []
reference_model_evaluation:
  preferred:
    model: sail
    executable: sail_riscv_sim
    config_file: config/sail/sail-rv64-max/test_config.yaml
    selection_basis: [The selected native configuration and UDB support the requested timer access.]
  attempts:
    - model: sail
      executable: sail_riscv_sim
      config_file: config/sail/sail-rv64-max/test_config.yaml
      command: *build
      status: passed
      tested_targets: [cp_timer_access]
      passed_targets: [cp_timer_access]
      failed_targets: []
      failure_class: none
      evidence: [work_itgen_Sstc/sail-rv64-max/build/priv/Sstc/Sstc-00.sig.log]
      diagnoses: []
  fallback:
    used: false
    model: null
    reason: null
    scope_reduction: false
    affected_targets: []
    evidence: []
contribution_ready: true
```

`attempts` 为每次实测或无法运行单列一项，字段同上例。`passed` 使用 `failure_class: none` 且没有失败目标；`not_run` 使用 `tool_unavailable`、`version_mismatch` 或 `configuration_mismatch`。目标失败用 `test_asset_defect`、`framework_gap`、`model_capability_gap` 或 `unknown`。根因未知时先调查，不能触发 fallback。
同一 attempt 内同一 target 的 diagnosis outcome 不得冲突；不同 attempt 可随修复和重跑
更新诊断，按记录顺序使用该目标最近的 diagnosis outcome 对照最终范围，不删除历史证据。

diagnoses 的两种形式：
- 单目标：target、first_failure、alternatives_evaluated、outcome、evidence。
- 仅 model_capability_gap 可分组：capability、affected_targets、common_cause_evidence，
  再加 first_failure、alternatives_evaluated、outcome、evidence。至少两个失败目标确实
  消费同一缺失能力；不能用整个 guest/VM 类别名替代共同根因。

alternatives_evaluated 包含 suite_local_resources、positive_subset、native_entrypoint、
generation_vs_validation_scope。保留首选成功目标；fallback affected_targets 必须出现在
最终模型的通过 attempt 中，scope_reduction 始终为 false。

generated_targets 是至少一个正式 profile 已生成的目标；partial_targets 是其中同时存在
blocked 子场景的子集；blocked_targets 是没有 allowed profile 的正式目标，不能与 generated
混淆。若 partial 或 blocked 非空则 status 为 partial。experimental 不进入这些集合。
因此 complete 只描述正式生成范围；子场景缺失和实验限制继续记录在现有 VM contract、
experimental manifest 和 AI review，self_checking 与 sail_coverage 分别报告验证状态。

## 3. 每个测试的证据表

| Target/profile | Source stem / .S | .sig.log | .sig / .results | 最终 .elf | 已确认事实与限制 |
| --- | --- | --- | --- | --- | --- |
| 待填 | 实际路径 | 对应 SIGRUN、唯一 SUCCESS、区间/粒度 | 区间 record 数配对 | elfs 下实际文件 | 待填 |

区分链路 `test.S -> build/*.sig.elf -> *.sig -> *.results -> elfs/*.elf`：
参考模型运行 signature ELF 并生成预期数据；最终 self-checking ELF 生成完成不证明其已
在 DUT/testbench 上执行。日志格式/record 数检查也不证明每个 target 的语义正确或 bin 命中。
对基线每个必验 build 使用相同的原生选择参数、suite 工作目录和各自 config_file。
主签名构建写入 self_checking，其他必验构建逐配置写入 attempts；只在该配置目录配对证据。
04 预检清单中的代表用例先跑签名链和最终模型摘要，然后扩展到全配置；启动失败不等于 suite 功能失败。
signature/results 检查十六进制/整数数据格式和区间记录数，允许标签、空白、注释、逗号
操作数及 `.word/.quad` 混用，不比较数值；SUCCESS 后可以有普通统计输出。
`reference_runs_checked` 是进入日志检查的数量；`complete_reference_runs` 仅计入日志、
signature/results 格式和区间检查均无 error 的链路，不表示最终 ELF 已在 DUT 上执行。

## 4. AI review、manifest 与检查器顺序

构建、贡献准备和最终报告继续遵循 `guide_doc/act4_privileged_suite_workflow_guide.md section 4.2`：
读完当前阶段依赖后，在 stage journal 中明确工作项、依赖、操作/路径、产物、现有验收
依据与进度，再按项执行。完成工作项、调整方案或发生失败时更新实际证据与下一步；
复用已有报告中的完整命令和日志，不另建计划文件或增加检查。

累计 AI review 中每阶段含 review_status、summary、checks、limitations、blocking_issues、
artifacts、commands；checker 的 status/confidence 与真实证据一致。
未运行 coverage 通常用 not_run/unverified、workflow_blocking=false，并写 limitation。
`approved` 只用于所有项 passed/confirmed 且没有限制的情况。

| 阶段 | required_check_names |
| --- | --- |
| 05_build | generated_assets, self_checking_evidence, reference_model_coverage, vm_runtime_readiness, switch_capability_consistency, file_manifest_update, framework_integrity |
| 06_contribution | artifact_inventory, prior_reviews, contribution_state, local_ci_reproduction, limitations_summary, switch_capability_consistency, file_manifest_completeness, framework_integrity |
| 07_final_report | report_index, state_consistency, evidence_chronology, limitations_and_nonclaims, human_review_entrypoint, file_manifest_update, framework_integrity |

manifest v2 逐个记录实际 .S、最终 .elf、.sig、.results、.sig.log、内部 contract、辅助配置、
报告和 checker 输出；贡献集合只包含实际 ACT4 源文件。基线、每次事件和最终 file hash
分别记录，不能用最终快照声称拥有完整历史。

manifest 自身 sha256_after=null，hash_note 写 self-referential；最终报告必须有稳定 hash。
受保护对象比较只证明当前与基线一致；已发生后恢复的关键写入仍要记录 policy_violation。
先运行会落盘的 checker、登记其真实输出，再执行最终 completeness，避免遗漏新报告。

将 `Check` 反馈和修复关联到现有工作项。贡献集进入 `validate_native_contribution` 后，按 `guide_doc/act4_checker_guide/act4_native_validation_checker.md` 取得原生收据；最终核对时用同一份证据。`Complete` 前保存当前 journal，汇总实际结果、计划偏差和交接限制，不预写阶段通过。

## 5. 最终报告

按 `guide_doc/act4_checker_guide/act4_final_report_checker.md` 的完整特权报告示例保存 `{OUT}/final.md`，引用本轮实际状态、原生收据及审查结果。`Workflow summary` 和 `Evidence chronology` 汇总 stage journal：列出主要结果、计划偏差及仍有效的限制。`Reproduction` 给出已执行命令、工作目录、版本和预期产物；另行列出建议复验。

普通 `Check` 填好报告各段后，确认内容稳定，再登记 `final.md` 的 SHA-256、更新当前 journal 并调用 `Complete`。全部阶段完成后交付审核包。
