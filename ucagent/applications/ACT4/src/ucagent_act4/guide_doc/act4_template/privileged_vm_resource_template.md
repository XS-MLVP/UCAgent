<!-- SPDX-License-Identifier: Apache-2.0 -->

# ACT4 Privileged VM / Resource Contract 模板

适用阶段：03_vm_resources，供 generator 和 build 复核。
输出 `{OUT}/intermediate/{DUT}/{DUT}_vm_resource_contract.yaml`，并维护 switch audit 和
`experimental/{DUT}_experimental_assets.yaml`。本模板按 consumer 填写资源，不能按
扩展名自动开启页表。使用约定见 [README](README.md)。

## 1. 目标与 profile 示例

下面是已选定 RV64 配置、允许生成一个 host Bare profile 的完整结构示例。`allowed` 表示原生入口和资源足以生成该场景；不证明它已运行。替换路径、能力和目标前，先核对本轮原生配置、规范和审计。

```yaml
schema_version: 1
suite: Sstc
supported_xlens: [64]
selected_target:
  name: sail-rv64-max
  test_config: riscv-arch-test/config/sail/sail-rv64-max/test_config.yaml
  XLEN: 64
decision: scoped_profiles
profiles:
  - profile_id: host_timer_access
    coverage_targets: [cp_timer_access]
    decision: allowed
    resource_mode: bare_or_csr_only
    execution_context: host_execution
    requires_page_tables: false
    XLEN: 64
    required_extensions:
      names: [S, Sstc, Zicsr]
      evidence: [Pinned ISA timer CSR and access rules, Selected target UDB lists the required extensions]
    capability_dependencies:
      - capability: reference_model_executable
        consumer: host_timer_access
        required_for: Generate the reference signature for the selected target.
        evidence: [Selected configuration and recorded Sail version probe]
    address_symbols: []
    address_domains: {satp: Bare, vsatp: Bare, hgatp: Bare}
    privilege_entry: Use the native harness to enter S-mode with STCE enabled and restore the initial state on exit.
    expected_result: The permitted stimecmp write is visible on readback without translation.
    unresolved_resources: []
    blocked_reason: null
coverage_disposition:
  - target: cp_timer_access
    planned_status: required
    generated_profiles: [host_timer_access]
    blocked_profiles: []
    blocked_subcases: []
```

`execution_context` 取 `host_execution`、`explicit_guest_memory_access` 或
`guest_execution`，与 `resource_mode` 是不同维度。只需最小无页表契约时，保留 `schema_version`、`suite`、`supported_xlens` 和 `selected_target`，填写 `decision: no_vm`，在 `03_vm_resources` 审查记录引用证明。不创建虚假的地址翻译 profile。

## 2. 按资源模式增加字段

| resource_mode | requires_page_tables | translation 必需分支 | 主要控制 |
| --- | --- | --- | --- |
| bare_or_csr_only | false | 不创建虚假页表分支 | Bare / 未使用 |
| single_stage | true | s_stage | satp、sfence.vma |
| g_stage_only | true | g_stage | hgatp、G-stage fence |
| two_stage | true | vs_stage、g_stage | vsatp/hgatp、各自 fence |

所有使用页表的 profile 都需非空 `fences`，以及 `translation.activation_order`、`translation.bare_restore_order`。在实际使用的每级翻译资源中说明布局、权限和相关步骤：

| 字段/描述 | 必须回答的问题 |
| --- | --- |
| mode、levels | CTP/manual 是否需要且目标是否支持该模式和层数？ |
| root_alignment、address_symbols | root/child 页来自哪些链接符号，如何保证模式要求的对齐？ |
| address_domains | GVA/GPA/PA 分别是什么？identity 时是否显式 GPA=PA？ |
| canonical_va、vpn_indices | 地址是否合法，各级 index 如何计算？ |
| page_selection、pte_policy | 页大小、PPN、R/W/X/U/A/D、保留位符合哪条规范？ |
| activation_order | 何种模式下构表，何时写 CSR、fence、进入被测上下文？ |
| bare_restore_order | 正常/异常两条路径如何恢复翻译、CSR、特权级和 signature 指针？ |

G-stage 映射 VS page-walk 页与 payload。只有实际执行 guest code 时才增加其 code、
trap vector/stack 等直接资源；host signature 不应被无理由要求映射进 guest。
PPN 从链接符号计算，不把本次 ELF 地址抄成平台常数。

## 3. capability 与局部 blocker

每项依赖记录 capability、consumer、required_for、源码/配置证据和影响范围。
switch audit 的 `required_capabilities` 关联 required_by，controls 的 affected_profiles
列出消费者；contract 描述这些消费者具体需要什么资源。

仅在直接执行依赖无法实现时，给对应 profile 填 `decision: blocked`，并追加：

```yaml
blocked_reason: "待填写此子场景无法实现的直接原因"
blocking_dependencies:
  - capability: "待填写缺失服务"
    required_for: ["待填写具体操作或异常子场景"]
    evidence: ["待填写精确源码或失败证据"]
    reason: "待填写为何是直接依赖"
    upstream_action: "待填写独立上游所需动作"
alternative_analysis:
  evaluated:
    - suite_local_resources
    - positive_subset
    - native_entrypoint
    - generation_vs_validation_scope
  conclusion: "逐项解释为何不可行，以及为什么只影响本 profile"
```

上例的 `alternative_analysis` 同样用于 `experimental`；实验项另填 `validation_status`、非空的 `limitations` 和 `promotion_requirements`，并登记相应资产。覆盖后端或参考模型缺失通常只降低验证置信度；能静态生成的候选可以保留到实验目录。正式流程已能运行的正向子集继续保留。

## 4. coverage disposition

顶层 `coverage_disposition` 对每个至少有一个允许或阻塞 profile 的 target 记录一项：

```yaml
coverage_disposition:
  - target: cp_operation_context
    planned_status: partial
    generated_profiles: [host_operation_positive]
    blocked_profiles: [host_operation_fault]
    blocked_subcases: ["待填写直接依赖不可用服务的 fault 子场景"]
```

示例中的两个 ID 均须对应本文件中覆盖该 target 的实际 profile。只有允许的 profile 时用 `required`，只有阻塞的正式 profile 时用 `blocked`，两者都有时用 `partial`。纯实验目标不列入 `coverage_disposition`；仍须保留在实验清单中。

## 5. 实验清单与交接

没有实验项时也写入 `{OUT}/intermediate/{DUT}/experimental/{DUT}_experimental_assets.yaml`：

```yaml
schema_version: 1
suite: "{DUT}"
assets: []
```

存在实验项时，每项含 `id/path/kind/validation_status/limitations/promotion_requirements/
affected_targets`。path 相对实验清单目录且不能越界，必须指向已存在文件；kind 可为
generator_fragment、assembly_candidate、auxiliary_config、coverage_candidate 或 analysis。
运行未确认可用 runtime_blocked，覆盖未确认用 coverage_blocked；不要伪造 ELF/signature。

VM 资源阶段同时更新开关审计和 AI review；在 generator、build 与贡献阶段复核 VM 契约的范围。核对生成 `.S`、相关 ELF 和参考模型日志，确认使用的翻译资源、进入与恢复顺序与契约一致。
