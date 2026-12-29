
# DVSpec · 芯片设计与验证文档规范

**DVSpec（Design and Verification Specification）** 是一套面向芯片模块的设计描述与验证计划规范。它让设计人员、验证人员和工具共用同一套设计规则，并能从一条规则找到验证安排，从一项检查查回设计依据。

[总体介绍](#overview) · [五个分册](#architecture) · [标签与术语](#glossary) · [为什么区分 FEAT 和 TP](#feat-tp)

**开发者入口**：[接入指南](docs/integration.md) · [接口总览](docs/api.md) · [用 `load_package()` 读 DUT 文档](docs/api.md#package) · [用 `ReadDVSpec` 查规范](docs/api.md#reader) · [配置阶段 Checker](docs/api.md#checkers)

<a id="overview"></a>

## DVSpec 解决什么问题

设计文档写着“复位优先于写入”，验证计划写着“测试复位”。只看这两句话，评审者无法判断：计划里有没有让复位和写入**同拍发生**？如果优先级改变，要重新检查哪些地方？

DVSpec 把设计规则和验证安排分开记录，再用标识把它们连起来。清零规则只定义一次。验证人员可以在“单独复位”和“复位与写入同拍”两个场景里引用同一条规则。这样，评审时既能看到两种情况的判据相同，也能看出只安排第一种会漏掉优先级检查。

对同一个模块、同一种配置和同一个源码基线，读者和工具从不同入口查看这套记录：

| 入口 | 用途 |
| --- | --- |
| [设计文档](src/dvspec/spec/Model/example/GenericBlock_design_document_zh.md) | 设计和集成人员按功能了解模块如何工作、如何接入系统。正文讲关键行为，明细通过链接查阅。 |
| [验证计划](src/dvspec/spec/Model/example/GenericBlock_verification_plan_zh.md) | 验证人员按风险安排场景、检查和覆盖要求，再按功能核对有没有遗漏。 |
| [共享模型](src/dvspec/spec/Model/example/GenericBlock_model.yaml) | 工具从一份 YAML 读取设计事实、验证安排及其引用关系，不必从两篇文章中猜测对应关系。 |
| [双向索引](src/dvspec/spec/Model/example/GenericBlock_trace.md) | 评审者从文档跳到模型和原始依据，也能从一处改动反查受影响的目标。 |

两份文档中的共同事实以模型为准。模型与原始依据不符时，先核对原文，修订模型或登记未决问题，再同步文档和索引。**计划写明要验证什么，不表示测试已经执行。** DVSpec 不限定编写工具、编程语言或验证框架。

查交付物时，YAML 字段看 [Model 字段表](src/dvspec/spec/Model/README.md)；设计附录的 `E-*`、`FIG-*`、`STATE-*`、证据清单和验收统计看[交付字段速查](src/dvspec/spec/Extensions/delivery.md)。

<a id="architecture"></a>

## 五个分册的分工与关系

**两份文档各写什么？怎样共用并核对同一套记录？项目有特殊需求时怎样补充？** DVSpec 按这三类问题划分五个分册。分册是规则的分类，不是五份交付文档，也不是五个执行步骤。

| 类别 | 分册 | 什么时候查这一册 |
| --- | --- | --- |
| 内容规范 | [Design · 设计描述规范](src/dvspec/spec/Design/README.md) | 按功能编写设计文档，说明模块在什么条件下应产生什么结果、上下游怎样接入。 |
| 内容规范 | [Verification · 验证计划规范](src/dvspec/spec/Verification/README.md) | 针对设计风险制定验证计划，明确验证目标、触发场景、判错条件和覆盖要求。 |
| 共用规范 | [Model · 数据模型规范](src/dvspec/spec/Model/README.md) | 读写两份文档共用的 YAML 模型，查字段名、类型、允许值、必填条件和引用约束。 |
| 共用规范 | [Traceability · 追溯关系规范](src/dvspec/spec/Traceability/README.md) | 核对配置和版本，从验证目标查回原文，或从一处改动找出受影响的设计说明和验证目标。 |
| 可选扩展 | [Extensions · 扩展规范](src/dvspec/spec/Extensions/README.md) | 引入知识库或项目专用资料，说明适用条件并关联已有记录，不改变原有判据和统计口径。 |

```text
Design  ─────── 定义预期行为，供验证计划引用 ────────▶  Verification
  │                                                           │
  └── 功能、接口、行为 ──▶ Model ◀── 目标、场景、检查、覆盖 ──┘

Traceability   原始依据 ↔ 模型中的定义 ↔ 设计段落、验证目标
Extensions     知识库评审、项目附表等 ──按需引用──▶ 模型中的定义
```

**引用有效，不等于依据正确。** 模型校验能确认计划引用的行为确实存在。要判断这条行为是否符合本次使用的规格或源码，还要沿追溯关系核对原文。

阅读或验证时发现文档有误，保留原版和依据，按[修订规则](src/dvspec/spec/Traceability/README.md#revision)提出改动。新版须同步设计、计划、模型和索引，并列出受影响的目标。

开发者可以从[读取示例并反查验证目标](docs/integration.md#read-package)开始，再按需[预演修订](docs/integration.md#propose)、[检查交付物](docs/integration.md#checks)或[在任务中查阅规范](docs/integration.md#reader)。

### 同一条复位规则，五个分册各管哪一部分

以 32 位寄存器 `GenericBlock` 为例。它的[实现代码](src/dvspec/spec/Model/example/inputs/GenericBlock/GenericBlock.sv#L11-L16)先判断复位，再判断写使能。下表中的预期由这段代码推导，尚未得到独立规格确认。

| 分册 | 这条规则在示例中怎样体现 |
| --- | --- |
| Design | [设计文档](src/dvspec/spec/Model/example/GenericBlock_design_document_zh.md#BEH-CLEAR)说明：上升沿采到复位有效，寄存器就清零，即使同拍也请求写入。这条行为叫 `BEH-CLEAR`。 |
| Verification | [验证计划](src/dvspec/spec/Model/example/GenericBlock_verification_plan_zh.md#TP-RESET)安排一次冲突：先存入非零值，再同时请求复位和写入。沿上记录冲突是否出现，更新后检查输出是否全零。 |
| Model | [YAML 中的行为](src/dvspec/spec/Model/example/GenericBlock_model.yaml#L109-L122)把清零检查命名为 `zero`。[验证目标中的关联](src/dvspec/spec/Model/example/GenericBlock_model.yaml#L300-L302)用 `check: BEH-CLEAR.zero` 引用它，不再抄写判据。 |
| Traceability | 从[双向索引中的 `BEH-CLEAR`](src/dvspec/spec/Model/example/GenericBlock_trace.md#BEH-CLEAR)能找到设计段落、来源 `SRC-RESET` 和目标 `TP-RESET`。修改复位优先级时，可据此找出要复核的内容。 |
| Extensions | 知识库提醒验证人员考虑“同时请求”。[候选评审](src/dvspec/spec/Model/example/GenericBlock_model.yaml#L328-L337)说明为什么适用，并指向已有的冲突检查。即使不用知识库，复位优先级仍然需要验证。 |

<a id="glossary"></a>

## 标签与术语

被测设计（DUT）是要验证的模块。规格说明（Spec）写明设计要求，寄存器传输级代码（RTL）描述具体实现。

### 标签的大小写与作用范围

**全局标签用大写，局部名用小写。** `BEH-CLEAR.zero` 是一条完整引用，由两部分组成：`BEH-CLEAR` 是模型中独立定义的行为，`zero` 是该行为下的一项检查。另一个行为也可以有名为 `zero` 的检查，两者的完整引用不同。

| 规范中的写法 | 实际写入模型的例子 | 规则 |
| --- | --- | --- |
| `FEAT-*`、`TP-*` 等 | `FEAT-DEQUEUE`、`TP-FULL-EXCHANGE` | `*` 代表自取的名字。全局标签在一份模型内唯一，用大写字母和数字，分段用连字符。 |
| `CHK`、`BIN` | `zero`、`first_write` | 这两个大写缩写表示局部名的种类，不是前缀。实际名字以小写字母开头，可含数字和下划线，在所属定义表内唯一。 |
| `BEH.CHK`、`CP.BIN`、`CROSS.BIN` | `BEH-CLEAR.zero`、`CP-RESET.asserted`、`CROSS-CMD.both` | 跨对象引用时，点号左边写所属对象的全局标签，右边写局部名。 |

`Binding` 是“验证关联”的英文名，不是标签。它在 YAML 中写入 `bindings`，用目标、场景和检查共同定位。字段名、枚举值和 RTL 端口名各有固定写法，不随标签转换大小写。详见[标识与引用规则](src/dvspec/spec/Model/README.md#identifiers)。

### 术语与字段对照

| 术语 | 它回答的问题 | 标签或定位方式 | YAML 字段定义 |
| --- | --- | --- | --- |
| 模块与配置 | 验证的是哪个设计的哪个版本、哪种配置？ | 一份文件对应一种配置 | [根对象](src/dvspec/spec/Model/README.md#yaml-root) |
| 端口（Port） | 接口怎样接线，在哪个时钟域工作？ | 精确的 RTL 端口名 | [`ports`](src/dvspec/spec/Model/README.md#yaml-port) |
| [功能 / 特性（Feature）](src/dvspec/spec/Design/README.md#feature-tree) | 模块提供什么能力？能分成哪些子功能？ | `FEAT-*`，层级由父子关系决定 | [`features`](src/dvspec/spec/Model/README.md#yaml-feature) |
| [来源（Source）](src/dvspec/spec/Traceability/README.md#source-identity) | 结论依据哪份文件的哪些原文？ | `SRC-*` | [`sources`](src/dvspec/spec/Model/README.md#yaml-source) |
| 范围排除（Scope exclusion） | 哪些内容不在本次验证范围内？ | 按来源和端口定位 | [`scope_exclusions`](src/dvspec/spec/Model/README.md#yaml-scope-exclusion) |
| [预期行为（Expected Behavior）](src/dvspec/spec/Design/README.md#behavior) | 什么条件下，模块应在何时产生什么结果？ | `BEH-*` | [`behaviors`](src/dvspec/spec/Model/README.md#yaml-behavior) |
| [正确性检查（Check）](src/dvspec/spec/Verification/README.md#behavior-checks) | 何时观察什么，怎样判错？ | [`BEH.CHK`](src/dvspec/spec/Verification/README.md#check-names)，如 `BEH-CLEAR.zero` | [`checks`](src/dvspec/spec/Model/README.md#yaml-check) |
| 事务（Transaction） | 请求被接受后，如何追踪完成、延迟和撤销？ | 归属一个 `BEH` | [`transaction`](src/dvspec/spec/Model/README.md#yaml-transaction) |
| [场景（Scenario）](src/dvspec/spec/Verification/README.md#scenarios) | 从什么状态出发，依次施加哪些输入？ | `SCN-*` | [`scenarios`](src/dvspec/spec/Model/README.md#yaml-scenario) |
| [行为与场景评审](src/dvspec/spec/Verification/README.md#scenario-matrix) | 在这个场景里是否必须检查这条行为？ | `(BEH, SCN)` | [`scenario_reviews`](src/dvspec/spec/Model/README.md#yaml-scenario-review) |
| [验证目标（Testpoint）](src/dvspec/spec/Verification/README.md#testpoints) | 哪个要求或风险值得专门验证？ | `TP-*` | [`testpoints`](src/dvspec/spec/Model/README.md#yaml-testpoint) |
| [验证关联（Binding）](src/dvspec/spec/Verification/README.md#binding) | 在哪个场景用哪项检查？还要覆盖哪些情况？ | `(TP, SCN, BEH.CHK)` | [`bindings`](src/dvspec/spec/Model/README.md#yaml-binding) |
| [功能覆盖点（Coverpoint）](src/dvspec/spec/Verification/README.md#point-vs-bin) | 何时、在什么条件下测量什么量？ | `CP-*` | [`coverpoints`](src/dvspec/spec/Model/README.md#yaml-coverpoint) |
| [普通分档（Bin）](src/dvspec/spec/Verification/README.md#point-vs-bin) | 哪些取值或变化序列算作同一种情况？ | `CP.BIN`，如 `CP-RESET.asserted` | [`bins`](src/dvspec/spec/Model/README.md#yaml-bin) / [`match`](src/dvspec/spec/Model/README.md#yaml-match) |
| [交叉覆盖（Cross）](src/dvspec/spec/Verification/README.md#cross-sampling) | 需要在同一次采样中组合哪些覆盖点？ | `CROSS-*` | [`crosses`](src/dvspec/spec/Model/README.md#yaml-cross) |
| [交叉分档（Cross Bin）](src/dvspec/spec/Verification/README.md#cross-sampling) | 各点同次命中哪些档才算命中该组合？ | `CROSS.BIN`，如 `CROSS-CMD.both` | [`bins` / `combinations`](src/dvspec/spec/Model/README.md#yaml-bin) |
| 未决问题（Open issue） | 哪项结论还不确定，影响什么，怎样解决？ | `OPEN-*` | [`issues`](src/dvspec/spec/Model/README.md#yaml-issue) |
| [知识库候选评审](src/dvspec/spec/Extensions/README.md#catalog) | 通用建议是否适用，采纳后如何追溯？ | `(subject, pair)` | [`reviews`](src/dvspec/spec/Model/README.md#yaml-candidate-review) / [`plans`](src/dvspec/spec/Model/README.md#yaml-plan-link) |
| 测试用例（Test case） | 如何把验证计划落实为可执行测试？ | 执行时引用关联 | [不写入模型](src/dvspec/spec/Verification/README.md#execution) |

在复位例子中，即使输出错误地变成了写入值，两个请求也确实同拍出现了。因此可以同时得到“冲突分档命中”和“清零检查失败”。[正确性检查](src/dvspec/spec/Verification/README.md#behavior-checks)回答“做得对吗”，[功能覆盖](src/dvspec/spec/Verification/README.md#coverage)回答“这种情况出现过吗”。

<a id="feat-tp"></a>

## 为什么同时需要 FEAT 和 TP

**`FEAT` 按设计职责划分，`TP` 按要验证的要求或风险划分。** 两者都可能叫“复位”，但一个属于设计，另一个属于验证计划。

- **只列 `TP`，容易漏掉整项功能。** 假如队列的计划只写了入队和出队，逐个审查这些目标，很难发现规格还要求支持清空。先根据规格和实现独立列出 `FEAT`，再对照计划，就能发现 `FEAT-FLUSH` 没有对应的验证安排。
- **只列 `FEAT`，容易漏掉功能之间的相互影响。** 即使入队和出队分别测过，也不能说明两者同时发生时不会丢数据。用一个 `TP` 把相关检查放在一起，可以单独跟踪这项风险，明确它的优先级和验证方法。

以下是三个假设的模块，具体要求以各自规格为准。

| 模块及设计约定 | 功能 `FEAT` | 验证目标 `TP` | 划分理由 |
| --- | --- | --- | --- |
| 8 位无符号计数器：使能时加一，超过 255 后回到 0 | `FEAT-COUNT` 计数 | `TP-COUNT-STEP` 检查普通递增；`TP-COUNT-WRAP` 专查 255 到 0 | 一项功能对应两个目标。若边界错误需要单独跟踪，就不能只报告普通递增的结果。 |
| 先进先出队列（FIFO）：满队列允许同拍出队和入队 | `FEAT-DEQUEUE` 出队、`FEAT-ENQUEUE` 入队 | `TP-FULL-EXCHANGE` 检查旧队头正确送出，新数据进入队尾且只出现一次 | 一个目标跨两项功能。只检查队列仍满，可能漏掉新数据覆盖旧队头的错误。 |
| 处理器后端：分支预测错误时通知前端重新取指，并撤销错误路径上的指令 | `FEAT-RECOVERY` 恢复执行、`FEAT-COMMIT` 提交指令 | `TP-MISPREDICT` 检查重定向地址正确，且错误路径指令不能提交 | 即使地址正确，错误路径指令仍可能修改程序可见状态。两项检查共同验证恢复是否正确。 |

以容量为 2 的 FIFO 为例，队列已满，队头是 A，队尾是 B。此时同时请求出队和写入 C。`TP-FULL-EXCHANGE` 要求本拍送出 A，随后只出队、不入队时依次送出 B、C，再变空。若实际读到的是 A、B、B，只查冲突当拍的输出就会漏掉 C 丢失的错误。

**两者不是父子关系，也不要求一一对应。** 每条行为归属一个直接功能。目标通过验证关联引用行为下的检查，由此找到相应功能。例如，寄存器的 [TP-RESET](src/dvspec/spec/Model/example/GenericBlock_verification_plan_zh.md#TP-RESET) 既检查复位时清零，也检查解除复位后立即写入，后者属于写入功能。

划分时，先看设计职责是否变化，再看风险是否需要单独跟踪。例如，若计数器的递增检查已经能判定 255 之后应为 0，且项目不要求单独报告回绕风险，就可以沿用原目标，补上边界场景和分档，不必另建 `TP-COUNT-WRAP`。具体查找路径见[从验证目标和功能树读计划](src/dvspec/spec/Verification/README.md#plan-views)。
