
# 特权生成的开关与能力审计

使用开关、选择配置或更换模型前，在 `{OUT}/intermediate/{DUT}/reports/{DUT}_switch_capability_audit.yaml` 记录原生入口、证据和影响范围。`act4_git_head` 采用基线清单中本轮 ACT 提交。

## 填写与验收

- `audited_sources` 使用 `file`、`command` 或 `tool_result`，至少给出一个真实存在的 `riscv-arch-test/` 下的文件路径，不用 glob。命令和版本输出必须来自实际探测。
- `controls` 按 `class` 选择 `defined_by`：`runtime_selection` → `command_line`；`suite_opt_in` / `suite_metadata` → `new_suite_generator`；`build_owned` → `act4_build`；`dut_capability` → `udb`、`dut_config` 或 `framework`；`framework_guard` → `framework`；`dut_adapter` → `dut_config`；`reference_model` → `validation_config`。`*_SUPPORTED` 是 DUT 能力，`RVTEST_SELFCHECK` 由构建控制。
- `allowed` 需要可用入口和允许动作，不得要求修改基线；`allowed_with_limitations` 仍需原生入口，并写清使用限制。`framework_blocked` 写明 `blocked_reason`、受影响的 `affected_profiles` 和 `permitted_action: none`。不适用写 `not_applicable`。
- `decision_summary` 的三个列表与实际决定一致。VM、generator 和构建阶段都要在 `required_capabilities` 中保留 `reference_model_executable`、`signature_self_checking_execution`、`sail_rvvi_coverage_backend`。每项填写 `name`、非空 `required_by` 和 `evidence`，分别列受影响的 profile 或命令及其依据。

`Check` 通过表示审计自洽。执行前仍须查真实宏顺序、目标配置及命令结果。局部能力缺口按 `guide_doc/act4_template/privileged_vm_resource_template.md section 3` 记录消费者和替代路径。

## 完整示例：初次审计

下例只演示 `01_coverpoints` 的范围；用真实 Git 提交、原生入口及使用依据替换示例值。

```yaml
schema_version: 1
suite: Sstc
act4_git_head: '0123456789abcdef0123456789abcdef01234567'
audited_sources:
  - kind: file
    value: riscv-arch-test/Makefile
required_capabilities: []
controls:
  - name: EXTENSIONS
    class: runtime_selection
    defined_by: command_line
    effective_state: Select the Sstc suite for the current generation command.
    supported_entrypoint: make tests EXTENSIONS=Sstc
    permitted_action: Pass EXTENSIONS=Sstc on the command line.
    baseline_edit_required: false
    decision: allowed
    evidence: [riscv-arch-test/Makefile]
    affected_profiles: [timer_access]
    limitations: []
    blocked_reason: null
decision_summary:
  allowed_controls: [EXTENSIONS]
  limited_controls: []
  blocked_capabilities: []
```
