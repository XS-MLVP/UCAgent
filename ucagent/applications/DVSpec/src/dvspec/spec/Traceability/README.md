
# Traceability · 追溯关系规范

[DVSpec 规范总览](../../../../README.md) · [模型标识与引用](../Model/README.md#yaml-reference) · [完整双向索引](../Model/example/GenericBlock_trace.md)

追溯有两个方向。审阅一项检查时，要能查回设计规则及其原文。原文改变时，要能反查受影响的设计说明、检查和目标。[数据模型](../Model/README.md)规定引用怎样写，本册规定它必须带读者找到什么、如何核对。

## 识别同一份设计

索引、设计文档和验证计划必须能定位到同一份模型。交换时同时核对 `module`、`config`、`parameters`、`baseline` 和 `rtl_sha256`。同名模块、同名标签甚至相同的 RTL 文件，都不能单独确定一次交付。模型的 `version` 只表示字段格式。

同一模型内，按全局 ID 或带父对象的局部名查定义。验证关联用 `(TP, SCN, BEH.CHK)` 定位；无场景时以 `null` 参与比较。行号、列表位置和中文标题都不是对象身份。

<a id="source-identity"></a>

## 定位原始依据 SRC

`SRC` 标识的是一处原文，不是读者从中得出的结论。按[来源字段](../Model/README.md#yaml-source)登记文件、摘要和行段。同一文件的同一组行段只登记一次，核对不同结论时复用它。若选取的行段只部分重叠，分别登记。例如：

- `SRC-RESET` 对应[控制信号声明](../Model/example/inputs/GenericBlock/GenericBlock.sv#L5-L7)和[复位分支](../Model/example/inputs/GenericBlock/GenericBlock.sv#L11-L14)，用于核实生效沿和优先级。
- `SRC-WRITE` 对应[数据端口声明](../Model/example/inputs/GenericBlock/GenericBlock.sv#L8-L9)和[完整更新逻辑](../Model/example/inputs/GenericBlock/GenericBlock.sv#L11-L16)，同时支持写入和保持两条行为。

原文可以是独立规格、适用标准或实现代码。只有实现依据时，明确标注预期来自实现推导；背景资料不能单独作为判据。若独立规格与实现冲突，保留两份来源，用 [OPEN](../Model/README.md#yaml-issue) 记录分歧、影响和解决办法。

## 建立双向索引

设计文档和计划应能跳到相应的定义；索引必须能从定义反查引用它的段落或目标。可以用文内锚点、文件链接或可解析的对象路径。允许通过索引中转，不要求每个段落重复整条链。若链接使用行号，模型排版改变后也要重新定位。

| 从哪里查 | 必须能查到 | 示例 |
| --- | --- | --- |
| 设计中的功能或行为 | 依据、检查方法、适用场景和目标 | [同步复位](../Model/example/GenericBlock_design_document_zh.md#BEH-CLEAR) → [行为索引](../Model/example/GenericBlock_trace.md#BEH-CLEAR) → [复位目标](../Model/example/GenericBlock_verification_plan_zh.md#TP-RESET) |
| 计划中的一项关联 | 场景、检查所属行为、功能、依据及要求的分档 | [冲突场景](../Model/example/GenericBlock_verification_plan_zh.md#SCN-BOTH) → [关联](../Model/example/GenericBlock_model.yaml#L295-L297) → [清零判据](../Model/example/GenericBlock_verification_plan_zh.md#BEH-CLEAR.zero) |
| 一处来源 | 直接引用它的行为、覆盖定义、评审、排除项和问题，再反查受影响的目标 | [复位来源](../Model/example/GenericBlock_trace.md#SRC-RESET) → [复位分支](../Model/example/inputs/GenericBlock/GenericBlock.sv#L11-L14) |

<a id="review"></a>

## 追踪变更影响

例如，修改了寄存器的[第 14 行写入条件](../Model/example/inputs/GenericBlock/GenericBlock.sv#L14)。只搜名字里带 `WRITE` 的标签，会漏掉复位优先级。应按以下顺序排查：

1. 找出与改动区间相交的所有 `SRC`。第 14 行同时属于 `SRC-RESET` 和 `SRC-WRITE`。
2. 沿 `SRC → BEH → BEH.CHK → 验证关联 → TP` 反查，复核 `TP-RESET` 和 `TP-UPDATE`。另查直接引用来源的覆盖定义、评审、排除项和未决问题。
3. 对照新原文核实规则是否改变。若新增职责或规则，还要补充[功能或行为](../Design/README.md#feature-tree)，不能只查旧索引。更新基线和来源，重新[评审计划](../Verification/README.md#plan-review)，同步文档及索引。不要凭同名标签沿用旧结果。

<a id="yaml-acceptance"></a>

## 交付与接入检查表

| 核对对象 | 通过条件 |
| --- | --- |
| 模型与文档 | [模型校验](../Model/README.md#validation)通过；设计文档、验证计划和索引指向同一份模型。按索引往返能到达同一对象，且文字与模型一致 |
| 模型与原文 | 发布方核实模块、配置、参数、生成状态、基线、RTL 摘要、端口和所有来源。只有 YAML 时，接收方不能声称已复核原文 |
| 设计与计划 | 范围内的设计要求和实现逻辑有行为、未决问题或明确的排除理由。逐项核对必查组合；采用[候选清单](../Extensions/README.md#catalog)时不能漏评 |

追溯链完整只说明能查到依据和安排，不证明测试已经执行。执行记录应能定位到相应基线和验证关联；如何区分场景触发、检查结果和覆盖命中，见[验证计划规范](../Verification/README.md#execution)。
