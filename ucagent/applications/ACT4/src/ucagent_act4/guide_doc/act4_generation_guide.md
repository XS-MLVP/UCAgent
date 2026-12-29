
# ACT4 原生资产生成

## 1. 选择工作流

任务中的 `ACT4_SUITE_SCOPE` 给出本轮目标对应的 Test Suite 原名、说明和来源行。
以这些范围定位规范，再确认原生计划路径；CLI 标识不是文件名映射，也不是现成资产齐全的证明。
同名的多个来源行均需核对，组合条目需保留全部子范围；表中空白进度不能成为拒绝补全的理由。

| 工作流 | 权威计划 | 实现重点 |
| --- | --- | --- |
| privileged-suite-generation | `native_plans` 中的 `testplans/priv/*.yaml` | 特权状态、异常、CSR、VM 资源及 suite generator |
| unprivileged-suite-generation | `native_plans` 中的 `testplans/*.csv` | 指令 × XLEN × coverpoint/variant、覆盖模板、formatter、decoder |

两者都先固定资源、完成独立 ISA 计划并导入所选来源，再准备环境和原生输入。基线审查后实施生成或修复，复验后在独立副本只应用贡献集验证。
已有计划不是禁止补充的上限；以对应 ISA 为依据补漏，但不得默默删除已有请求或缩减 XLEN。
特权流程保留 `guide_doc/act4_privileged_suite_workflow_guide.md` 的 VM、参考模型与签名验收。
不发生 trap 的表驱动指令测试不需要虚构 VM 契约或 priv generator。路线按测试结构而非
ISA 类别选择，规则见 `guide_doc/act4_asset_authoring_guide.md section 1`；需要 trap 的
非特权指令也使用场景型路线。功能名字未必等于 ACT suite，先确认精确名称。

## 2. 准备输入

在 `prepare_generation_inputs` 先预览原生计划和规范候选，再用 `ACT4Resources` 的 `list`、`read` 逐一阅读；带候选 `manual_files` 再次 `discover`，补查这些原文和原生计划直接引用的章节及扩展。Sstc 操作顺序示例：

```text
Check(stage_args={"action":"discover"})
Check(stage_args={"action":"discover","manual_files":["src/priv/sstc.adoc"]})
Check(stage_args={"action":"prepare","manual_files":["src/priv/sstc.adoc"]})
Check()
Complete()
```

示例的文件列表必须按 discover 的实际反馈补全；仅当其余候选均不相关并明确解释后才能省略。
逐项核对原生计划和 `coverpoints/norm/<Suite>.yaml`（含所选计划成员）的 `name`、`names`。
`manual_candidates` 中每个文件的 `referenced_rules` 列出在该处定义的引用规则，最多展示 20 条，
总数见 `referenced_rule_count`。CSV 没写规则、章节未提套件名时，也要读共享编码表等定义来源。
对已发布且能在固定规范中定位的每条引用规则，`manual_files` 至少选一处定义，不能全部排除。
`unlocated_rules` 是未找到定义的引用示例，`unreadable_rule_inputs` 标记无法解析的原生文件；
核对版本、拼写和原文，再按实际情况修复映射或绑定待发布条款，不能直接照抄公开索引。
候选由名称、引用和扩展依赖定位，不是完整性或语义正确性的自动证明。必须人工式阅读判断，
特别关注跨章节 CSR、模式开关、异常、页表和依赖扩展；不因已有计划没有提及而缩减规范范围。
`inputs/` 包含 `plans/<原生路径>` 下的全部原生计划快照（若存在）、
规范逐文件快照、`norm-rules.json`、公开规则全集和 `receipt.json`。不要手写或编辑收据。
原生计划不存在可创建；规范依据不能编造。所需规则未进入发布索引时，绑定已捕获的原文，
以待上游接纳的规则记录继续生成，不将它宣称为已发布 ID。独立规范可用运行配置 upstream.manual_root
选择固定 Git 仓库，manual_files 支持仓库内的 .adoc、.md、.rst；不限 src/ 目录。
CTP 指定发布版本时使用该版规则索引，来源见 `receipt.json` 的 `rules_url`。规则 JSON 与 manual HEAD 分别记录，必须核对文本与原文语义，不能假定同版本。
官方编码图等规则的 text 可以为空；这不代表规则不存在。输入收据列出 non_text_rules 和
对应原文出现位置 rule_locations，须核对原图表及其依赖；不能把空文本当作已解释的语义，
也不能为公开 JSON 编造文本。未能读取的图表/依赖作为来源限制带入最终报告。
进度表用于了解尚待贡献的工作，不替代固定版本的原生 schema、规范或构建结果。

prepare 可用 `plan_paths` 列实际原生入口，例如 E 使用 `["testplans/I.csv"]`。
默认捕获固定 HEAD 中同名及 `目标_` 前缀的全部计划；显式选择也不能遗漏已发现的族成员。
例如 Zicfiss 需保留 common、U、S、Sm、H 五份计划；common 只有说明，不代表完整测试范围。
不需要另建聚合 `Zicfiss.yaml`，不能用组合目标名覆盖原生分组名。所有特权计划配套 CSV
一起捕获。仅整个所选计划集合都不存在时才标记 new_suite；缺资产仍然是补全任务。

每个未选候选必须在 `manual_exclusions` 中按路径解释不适用原因，不能静默略过：

```text
Check(stage_args={"action":"prepare","manual_files":["src/priv/sstc.adoc","src/priv/machine.adoc","src/priv/hypervisor.adoc"],"plan_paths":["testplans/priv/Sstc.yaml"],"manual_exclusions":{"src/profiles/example.adoc":"此处仅列出证书扩展清单，不定义本轮架构行为；已核对对应规范章节。"}})
```

路径和原因只是调用形状示例，必须使用实际 discover 结果。准备完成但尚未 Complete 时发现
遗漏，可用 `action="extend"` 和**完整** manual_files、plan_paths、manual_exclusions 重新提交。
extend 只能在同一 ACT/manual HEAD 上增补，不删原范围，不重新下载公开规则索引，保留已绑定条款；
校验失败不改变已准备输入。Complete 后不能重写输入，需新开运行。不要手改快照或收据。
没有公开规则或部分条款尚未标记时，读取原文后在输入阶段绑定：

```text
Check(stage_args={"action":"bind_rules","rule_bindings":[{"name":"pending_example_access","source":"src/example.adoc","start_line":1,"end_line":1,"text":"Exact text from line 1 of the captured source.","upstream":"Pending tag proposal for Example access"}]})
Complete()
```

用实际文件、行号和逐字原文替换示例。工具核验原文范围，拒绝改写语义、重复规则和伪造的
已发布名称；输出 JSON 的 pending_source_binding 状态及追踪信息必须带入最终限制。
索引下载失败可以先捕获规范，但 Complete 前必须建立真实规则来源。

## 3. 权威计划与派生视图

特权 YAML 遵循本轮捕获的 `testplan.schema.json`。冻结的空计划是待补全输入，不是失败理由。
同一覆盖点在不同场景重复出现时保留全部描述和规则；组合点名按明确标识展开。
需要重命名描述性占位点时，在 asset_contract.yaml 的 source_request_map 中使用
`原生路径#原请求名: [最终路径#最终请求名]`，例如
`"testplans/priv/Example_S.yaml#Register access": ["testplans/priv/Example_S.yaml#cp_access"]`。
相同点名在不同子计划中是独立请求；不得用 suite 名替代点名或删除源请求。
已有纯说明计划可以没有命名点，但最终整个计划集合必须有真实测试请求，CTP 必须引用全部计划表。
派生 CSV 按覆盖点汇总规则，source_requests 和 plan_requests 保留完整路径#请求名；
source_items 是源请求到目标请求关联的稳定标识。它仅供交叉检查阅读，不替代各原生计划的独立验收。
每个有效行需填写完整意图、预期和检查方式。先核对固定版本的 schema 和 CTP 入口。使用 `ctpgen docs` 时，
计划行不写 `rules`；在计划检查前同步填写 `coverpoints/norm/<Suite>.yaml` 中的 `组名/点名` 映射，
见 `guide_doc/act4_generation_guide.md section 5`。同名点要区分所属子计划。分脚本生成且 schema 声明行内
`rules` 时，在对应行列出已捕获的规则名，如 `rules: [example_access_rule]`。以下为 `ctpgen` 的计划示例：

```yaml
suite: Example
coverpoints:
  - name: cp_access
    goal: Access control
    description: Exercise permitted and denied accesses under the specified control settings
    expectation: Permitted accesses return the specified value; denied accesses raise the specified exception
    check: Compare the observed value and exception cause with the reference result
```

特权 Check 从 YAML 派生 `{DUT}.csv` 和 `{DUT}_testplan.md`。机器 CSV 使用
`source_items,coverpoint,normative_rules,disposition`，数组字段为 JSON 数组；不要手工维护
第二份权威计划。人类视图按原生行列出字段，可回溯原生路径；设计细节写在原生行内。

若冻结的原生请求已明确分给外部测试计划，保留请求、规则和预期，在当前原生行写明
`status: Deferred to <外部计划>. <原因>`。冻结行须已声明该延期，或在 `notes` 中明确要求
将该请求加入另一测试计划（如 `Should be added in Debug testplan`）。缺少工具、泛称未测试或
作者新写的说明都不能把活动请求改为延期。每条关联规则的 `coverpoint` 列表须分别包含
`OUT-OF-SCOPE: <精确点名> <具体原因>`。延期行仍计入规范追踪，不计为已覆盖；其他子计划中的
同名活动行仍须解析到实际覆盖符号。修改原生输入后重新 Check，不要编辑派生视图。

非特权完整最小矩阵示例：

```csv
Instruction,Type,RV32,RV64,cp_rd,cp_rs1,cp_rs2
add,R,x,x,x,x,x
```

可选 `ExtraExtensions` 位于 RV64 后。同一指令的不同 Type/ExtraExtensions 是独立合法变体；
EFFEW 列是向量宽度元数据，不是覆盖点。SEW 模板选择由原生生成器执行并在隔离验证中复验，
不要复制一套不完整的模板选择逻辑。coverpoint 单元格 `x` 表示基础模板，其他非空值表示
变体后缀。新覆盖点需要 SV template 和 Python generator；新 Type 需要 sample template 和
formatter；新指令需核对原生 decoder。优先复用，不修改生成的解码包、SV 或汇编来绕过源码。

## 4. 资产契约

按 `guide_doc/act4_checker_guide/act4_asset_checklist_checker.md` 同时维护九类资产清单。
首次规划检查前登记需要修改的独立干净仓库；已有资产复用，必要缺项生成或修复，范围外问题
或真实外部阻塞报告。新增/修复必须完成类别检查、独立预期、反例和回归，不能以通用观察或
参考模型检查代替实际 RVVI/Sail 能力。最终独立依赖补丁位于 `<OUT>/dependency-patches/`。

写入 `{OUT}/intermediate/{DUT}/asset_contract.yaml`。下面是完整非特权示例：

```yaml
schema_version: 1
suite: Example
kind: unprivileged
parameters:
  status: required
  names: [MXLEN]
  rationale: The selected XLEN determines which instruction rows and register widths apply
ctp_sources:
  - docs/ctp/src/example.adoc
validation_configs:
  - config/spike/spike-rv64-max/test_config.yaml
extension_sources: []
native_suites: [Example]
```

特权使用 `kind: privileged`；extension_sources 列实际生成器路径，包括已有、共享和子目录
实现及辅助脚本，而不是强制同名顶层文件。native_suites 列原生生成与构建入口，例如向量
按实际选定的 SEW 展开；不得把用户请求范围缩小成当前可运行子集。无参数时完整参数字段为：

```yaml
parameters:
  status: not_applicable
  names: []
  rationale: The selected rules have no implementation-dependent parameter affecting these tests
```

必须根据实际 ISA/UDB 核对该理由；不能仅为了不生成文件而写不适用。VM contract 或 Python
函数参数不能代替 ACT 的参数映射。`validation_configs` 使用原生结构和 `run_cmd.txt`，覆盖适用
XLEN。既有配置保持不变；缺失时可在独立新目录生成配置及其依赖，全部列入 extension_sources
和贡献集，并执行编译与运行。某模型不支持时先实现可行替代，不得删掉生成请求。

`extension_sources` 列实际新增/修改的以下原生扩展点：

- `generators/coverage/src/covergroupgen/templates/*.sv`
- `generators/testgen/src/testgen/coverpoints/*.py`
- `generators/testgen/src/testgen/formatters/types/*.py`
- `framework/src/act/fcov/disassemble.svh`
- `testplans/coverage/instruction_formats.csv`
- `generators/testgen/src/testgen/priv/extensions/**/*.py`（含顶层文件）
- `generators/testgen/scripts/*.py`
- `config/` 下本轮新建的独立配置及依赖；不修改已存在的目标配置

其余框架、构建、环境宏和签名实现保持不变。共享扩展点影响其他 suite 时还需相应回归，
本工作流的 suite 级验证不能宣称替代全仓 CI。
缺项实施与单独的框架增强交付遵循 `guide_doc/act4_checker_guide/act4_generation_completion_checker.md`。

## 5. 原生规则、参数和 CTP

`coverpoints/norm/Example.yaml` 完整结构示例：

```yaml
normative_rule_definitions:
  - name: example_access_rule
    coverpoint: [Example_cg/cp_access]
```

规则必须来自经核验 JSON 的 `name`；使用 pending_source_binding 规则时，同一原生映射文件
必须增加 `untagged_upstream`，明确待补标签的提案或真实上游跟踪位置，不得伪称已经合入。
目标应是实际 coverage 路径；原生解释性 waiver 需要
明确理由，不是测试通过的证据。保留当前 ACT 要求的字段名 `normative_rule_definitions`。

`coverpoints/param/Example.yaml` 完整示例：

```yaml
parameter_definitions:
  - name: MXLEN
    coverpoint: [all tests]
    effect: [Select the supported XLEN rows and their expected register width]
```

参数名必须由真实 UDB 查询确认；effect 解释对测试的影响，而不是复述名字。
在实际 CTP 章节接入生成表，例如特权章节使用：

```asciidoc
include::{testplansdir}/priv/Example.adoc[]
include::norm/Example_norm_rules.adoc[]
```

非特权按本轮 CTP 的生成目录接入 `Example.adoc`。参数表为 `Example_parameters.adoc`，
由原生 norm 表生成器自动包含或由章节显式包含。仅生成 YAML 不代表文档已接入或成功渲染。

## 6. 提交边界与验证

File manifest 完整格式见 `guide_doc/act4_checker_guide/act4_file_manifest_checker.md`。
贡献集是将交付的源文件集合，包含变更的计划、映射、章节和必要生成源码，以及上游要求
保留的生成 SV/.S。是否提交 `.S` 以固定仓库的 tracked/ignore 状态为准：ignored 的中间
汇编不提交；已跟踪或未被忽略的测试汇编与 generator 同步提交。修复仍须修改 generator
并重新生成，不能手改汇编。ELF、签名、日志、工具缓存和本地契约不进入贡献 patch。

原生验证阶段调用 `Check(stage_args={"action":"validate","timeout":3600})`，再普通 Check
和 Complete。真实执行包括生成一致性、源码 hooks、需要时 UDB 参数查询、CTP 表格渲染、
所选原生配置的编译与执行。验证在本轮导入基线的隔离副本上应用 `contribution_set`；未变更的原生
依赖可以直接复用，不需重复交付。日志和收据留在 `native-validation/`。

必需步骤失败或零 ELF 阻止验收；缺免费工具时补齐后重试。兼容覆盖工具缺失和范围内 CTP 表格的验收条件见 `guide_doc/act4_checker_guide/act4_native_validation_checker.md`。
商业覆盖工具可选，其未执行结果明确记为 limitation，不能记为通过。普通 `Check` 只核验
当前源码、输入、环境及证据，不重复运行命令。修改这些内容后必须重新验证。不得将
AI 自审、签名生成或模型运行通过解释为真实 DUT 已认证、覆盖率 100% 或上游 CI 全通过。

## 7. 最终报告

保存 `{OUT}/final.md`。在标题后为 `pr_series`、在摘要后为 `checklist`、`policies`、`scope_completion` 和 `generation_result` 分别保留一对独占行的标记。普通 `Check` 从当前验收证据填入各段；先核对内容，再登记最终报告的 SHA-256。

摘要纳入 `review/final-accepted.json` 的实际审查结论并链接逐项报告。`policies` 段会带入 `Finding scope` 汇总；正文说明已修复、仍待处理及需要的外部协助，逐配置列出实际运行 ELF 数和实测覆盖。按 `guide_doc/act4_checker_guide/act4_review_package_checker.md` 准备按问题拆分的 PR；`changes.patch` 是等价的总差异。独立依赖补丁单独链接，仅报告或未集成的内容不得写为已验证。

以下为表驱动报告的完整待验收稿。示例假定所选配置的生成与运行通过；使用本轮实际 suite、审查摘要、文件、结果和限制：

```markdown

# Example generation report

<!-- ACT4 pr_series -->
<!-- /ACT4 pr_series -->

## Executive conclusion

Generated the add instruction plan, rule mapping, coverage, tests and CTP integration.
Post-generation review confirmed that the selected native RV32 and RV64 configurations exercise the planned add cases. No hardware execution is claimed.

<!-- ACT4 checklist -->
<!-- /ACT4 checklist -->

<!-- ACT4 policies -->
<!-- /ACT4 policies -->

<!-- ACT4 scope_completion -->
<!-- /ACT4 scope_completion -->

<!-- ACT4 generation_result -->
<!-- /ACT4 generation_result -->

Primary contribution tool: [UCAgent ACT4](https://github.com/XS-MLVP/UCAgent/tree/main/ucagent/applications/ACT4). Reused inputs retain their original attribution.

## Coverage scope

The selected RV32 and RV64 configurations produced and ran the expected self-checking ELFs.
No Sail configuration was selected, so this run reports no measured Sail bins.

## Report index

- [Prepared inputs](intermediate/Example/inputs/receipt.json)
- [Environment](intermediate/Example/environment/summary.md)
- [Post-generation review](intermediate/Example/review-results/final.md)
- [Native validation](intermediate/Example/native-validation/receipt.json)
- [Design review](intermediate/Example/reports/design_review.md)
- [Manifest](intermediate/Example/reports/Example_file_manifest.yaml)

## Limitations and non-claims

Selected configurations are not the whole upstream CI. No DUT certification or hardware coverage claim.
The contributor must arrange licensing review, DCO sign-off, commit signing and maintainer review.

## Reproduction

Reconstruct the imported baseline from the recorded upstream commit and selected local inputs before applying
`changes.patch`. Prepare the pinned dependencies and use the commands and configurations in the native receipt.
```

`generation_result` 段在验收后包含一个 YAML fence；该段由实际原生收据生成，不额外手抄一份。成功运行的示例：

```yaml
generation_result:
  asset_completeness: complete
  validation_complete: true
  coverage_closure: {status: closed, historical_misses: 0, unverified: 0, gap_groups: 0, examples: []}
  limitations: []
  source_limitations:
    - Published rule text and pinned manual are separate snapshots; compare semantics before implementation.
  submission_requirements:
    - Real maintainer review
    - SPDX/licensing review
    - Contributor DCO sign-off and cryptographic commit signature
    - For test changes, confirm intended bin hits and passing tests on Sail and another model
```

`validation_complete` 仅表示本次贡献范围已通过验证，不代表未选配置或可选 coverage 已验证。
`coverage_closure` 单独报告本轮改动：`closed` 为可比范围内未发现本轮缺口，`limited` 有缺口或复验差异，`unverified` 缺可比证据。后两者可带限制交付，不要求固定比例。优先说明本次目标是否命中及已有命中是否回退。引用 `review/final-accepted.json` 的缺口和原生收据的 `bin_checks`，不能只看摘要中的示例。
逐个选定 Sail 配置引用 `native-validation/receipt.json` 的 `coverage_<序号>`，并链接其读回日志。在 Coverage scope 中写出本次新增或修复覆盖点的命中数/总数、配置差异和剩余缺口；`passed` 表示数据库可读，不代表 100% 命中。工具对不可用时将对应 `coverage_<序号>` 列入 `limitations`，保留 `coverage_unavailable` 原因，不能宣称已测量。
CTP 验证只生成并渲染本目标的 native plan、norm rule 和适用的参数表，并确认声明章节包含这些表格。它不构建整本 CTP 文档，也不以其他 suite 的映射状态判断本目标；报告不得据此声称整本 CTP 文档通过。
source_limitations 保留输入收据的来源边界，包括发布版本与原文独立、非文本规则需核对图表等。
必需步骤失败时，原生收据的 `validation_complete` 为 `false`。按真实日志说明原因和恢复办法，修复后重新验证才可完成最终阶段。特权报告还保留其 validation state 与专用章节。

`checklist`、`policies` 和 `scope_completion` 分别使用 `asset-validation/checklist.md`、`asset-inputs/policies.md`、`completion-validation/receipt.json` 中的实际结果。报告小节不能重复填充；必需工作若仅报告为未完成，`scope_completion` 不得声称范围完整。
