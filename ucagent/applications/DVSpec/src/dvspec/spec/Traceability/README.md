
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

请区分模型中的 `SRC` 与文档中的 `E-*`：前者唯一标识原文，后者说明一处证据支持哪项结论。同一原文可支持多个结论，不必为每条结论复制 SRC。按[交付字段速查](../Extensions/delivery.md#labels)核对显式锚点、文件摘要与附录引用。关联的端口和前提须按所在场景解析，不能只跟到 BEH 或 TP 就停止。

设计文档和计划应能跳到相应的定义；索引必须能从定义反查引用它的段落或目标。可以用文内锚点、文件链接或可解析的对象路径。允许通过索引中转，不要求每个段落重复整条链。若链接使用行号，模型排版改变后也要重新定位。

| 从哪里查 | 必须能查到 | 示例 |
| --- | --- | --- |
| 设计中的功能或行为 | 依据、检查方法、适用场景和目标 | [同步复位](../Model/example/GenericBlock_design_document_zh.md#BEH-CLEAR) → [行为索引](../Model/example/GenericBlock_trace.md#BEH-CLEAR) → [复位目标](../Model/example/GenericBlock_verification_plan_zh.md#TP-RESET) |
| 计划中的一项关联 | 场景、检查所属行为、功能、依据及要求的分档 | [冲突场景](../Model/example/GenericBlock_verification_plan_zh.md#SCN-BOTH) → [关联](../Model/example/GenericBlock_model.yaml#L300-L302) → [清零判据](../Model/example/GenericBlock_verification_plan_zh.md#BEH-CLEAR.zero) |
| 一处来源 | 直接引用它的行为、覆盖定义、评审、排除项和问题，再反查受影响的目标 | [复位来源](../Model/example/GenericBlock_trace.md#SRC-RESET) → [复位分支](../Model/example/inputs/GenericBlock/GenericBlock.sv#L11-L14) |

<a id="review"></a>

## 追踪变更影响

例如，修改了寄存器的[第 14 行写入条件](../Model/example/inputs/GenericBlock/GenericBlock.sv#L14)。只搜名字里带 `WRITE` 的标签，会漏掉复位优先级。应按以下顺序排查：

1. 找出与改动区间相交的所有 `SRC`。第 14 行同时属于 `SRC-RESET` 和 `SRC-WRITE`。
2. 沿 `SRC → BEH → BEH.CHK → 验证关联 → TP` 反查，复核 `TP-RESET` 和 `TP-UPDATE`。另查直接引用来源的覆盖定义、评审、排除项和未决问题。
3. 对照新原文核实规则是否改变。若新增职责或规则，还要补充[功能或行为](../Design/README.md#feature-tree)，不能只查旧索引。更新基线和来源，重新[评审计划](../Verification/README.md#plan-review)，同步文档及索引。不要凭同名标签沿用旧结果。

<a id="revision"></a>

## 在同一设计基线上修订文档

验证人员发现差异，先区分三件事：**规格要求什么、当前实现做什么、这次实际观察到了什么**。例如，一条反例显示复位时发生写入。先确认配置、复位极性、采样时刻和环境假设。若规格明确要求清零，而实现确实写入，保留原判据并报告实现缺陷。若实现和规格都要求清零，原文却说写入优先，才修正文档。证据不足或两份依据冲突时，保留来源并登记 `OPEN`，不能为了消除失败而放宽预期。

```text
已发布版本 ──→ 核对旧版摘要 ──→ 在副本上应用整批修改 ──→ 校验引用
                                                        │
                   设计正文 ←── 复核设计含义 ←── 修订后的 YAML
                       │                                │
                       │                  重新生成计划和双向索引
                       └──────────→ 核对原文、验收 ←──────┘
                                         │
                              发布新版本和受影响的 TP 清单
```

### 修订请求

请求独立于模型。以下字段均必填，文本、键和标量沿用 [Model 的 YAML 规则](../Model/README.md#yaml-reference)。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `base_sha256` | 摘要 | 提交方实际读取的文档包摘要，不是 RTL 摘要。版本不符时停止，基于新版重新评估 |
| `producer` | 文本 | 提交反馈的人员或系统 |
| `observation` / `reason` | 各一段单行文本 | 前者记录看到的现象，后者说明依据及为何需要改文档 |
| `evidence` | 非空数组 | 每项有 `path` 和 `sha256`。路径相对于约定的证据根目录，用 `/` 分隔，不含 `..`，不可重复。引用的文件须非空、可复查，不能把观测当作设计 `SRC` |
| `changes` | 操作数组 | 一起生效或全部拒绝。只修改设计措辞时用空数组，同时提交修订后的正文 |

每项操作用 `op` 和非空字符串数组 `path` 指定动作与对象，例如 `path: [behaviors, BEH-CLEAR, checks, zero, sample]`。`add` 只新增不存在的键，`replace` 只改已有值，两者都必须给 `value`；`remove` 只删除已有键且禁止给 `value`。不允许重复路径、同时改父项和子项、按数组下标定位。改某项关联时，按 `(TP, SCN, BEH.CHK)` 找到它，再替换该 TP 的完整 `bindings`。删除对象必须在同一批中处理其引用。不得借修订改动 `version`、`module`、`config`、`parameters`、`generation_status`、`baseline` 或 `rtl_sha256`。

### 发布与重验

先校验整份新模型，再据此重建计划和索引。设计正文可以有自己的叙述和图表，设计规则变化时须改写相关段落；仅改验证安排时应复核原文是否仍适用。对照新旧两份引用关系，取受影响 TP 的并集。例：只改 `TP-RESET.goal`，复核该目标；改动多项共用的采样条件，则检查所有使用它的目标。无法划清影响范围时，列出两版的全部 TP。移除的目标也要列出，以便撤销旧关联。**清单不是执行结果，不按同名标签继承通过状态或覆盖率。**

发布到新目录，保留原版。首次交付只有四个核心文件；修订版另带 `revision.yaml`，不改变验证计划本身。发布记录包含：

| 字段 | 含义 |
| --- | --- |
| `request` | 完整的修订请求，包括旧版摘要和证据引用 |
| `package_sha256` / `validation_sha256` | 新版文档包摘要、发布方本次验收记录的文件摘要。后者不能代替验收记录或证明验证通过 |
| `affected_testpoints` | 由 `impact` 得出的完整复核范围，按 TP ID 升序排列、去重，包含受影响的已删除目标 |
| `impact` | 由两版文档实际差异计算的[影响报告](#revision-impact)，不能照抄请求中的操作清单 |
| `assets` | 随包附件相对路径到文件摘要的映射，无附件时为 `{}` |
| `review_sha256` | 对上述六个字段的复核摘要。若任一项改变，须重新复核 |
| `reviewer` / `conclusion` | 复核者和有依据的复核结论，各为非空单行文本 |

<a id="revision-impact"></a>

### 读懂影响报告

先看 `affected_testpoints` 确定复核范围，再用 `impact` 查原因。**对象定义发生变化、验证关联发生变化、目标需要复核，是三件不同的事。** 例如，改了 `BEH-LOAD.input` 的采样时刻，引用它的 `TP-UPDATE` 和 `TP-RESET` 都受影响，但如果仍用原来的场景、检查和分档，`bindings` 就是空数组。

| `impact` 字段 | 含义 |
| --- | --- |
| `scope` | `targeted`：取下列 `objects[].testpoints` 的并集。`all`：无法限定范围，取两版全部 TP 的并集。即使两者恰好列出相同的 TP，也要区分原因 |
| `fallback_reasons` | 按顺序列出所有适用原因：`design_body`（手写设计正文改变，不计模型绑定尾标）、`global_fields`（全局字段改变）、`unmapped_objects`（有顶层对象无法关联到 TP）。空数组表示 `targeted`，否则为 `all` |
| `changed_files` | 四个核心文件中，字节发生变化的文件名，按升序排列。仅更新尾标也算文件变化，但不算修改正文。附件摘要另见 `assets` |
| `global_fields` | 变化的顶层标量或数组字段名，按升序排列，例如 `clock_reset`、`scenario_reviews`。不按数组下标推断影响 |
| `objects` | 按 `(kind, id)` 排序的对象差异。每项包含 `kind`、`id`、`change`、`testpoints`，分别表示对象类别、标识、变化类型和从两版反查到的 TP（升序去重） |
| `bindings` | 每项包含 `target`、`before`、`after`。后两项是旧版、新版的完整关联；新增时 `before: null`，删除时 `after: null`。按 `(TP, SCN, BEH.CHK)` 对齐并升序排列，无场景排在有场景之前。仅调整关联顺序不算增删 |

`kind` 取模型中的映射字段名，`id` 取键名。`change` 取 `added`、`modified` 或 `removed`。更名按删除旧对象和新增新对象计。即使整表替换，也只列实际变化的对象。检查和分档变化时同时列出父对象和子项；子项用 `checks` 或 `bins`，带完整标识，如 `BEH-CLEAR.zero`、`CP-RESET.asserted`、`CROSS-CMD.both`。

父对象按两版依赖关系反查，包含上级功能、行为来源与端口、关联的场景和未决问题、覆盖定义及交叉成员。子项只列直接引用它的 TP，普通分档还计入通过交叉组合引用它的 TP。比如只改一档，其他使用同一覆盖点的 TP 仍在父对象的复核范围内。**不要把子项的引用清单当作完整影响范围。**

### 参考交换格式的摘要规则

所有摘要均为 SHA-256 的 64 位小写十六进制字符串。文件按原始字节计算，换行或排版改变也会改变摘要。包摘要只涵盖同一 DUT 的模型、设计、计划和索引：按文件名升序拼接 `文件名:文件摘要\n`（最后也有 LF），对 UTF-8 字节取摘要。附件另查 `assets`。复核摘要将 `request`、`package_sha256`、`validation_sha256`、`affected_testpoints`、`impact`、`assets` 作为映射，按键递归排序，以 UTF-8 紧凑 JSON 编码，不转义非 ASCII 字符，不加末尾换行；这只是摘要输入，交换文件仍用 YAML。

参考实现对三份 Markdown 使用同一种文件尾。先在正文原始字节后追加两个 LF 和 `<!-- {模型文件名} sha256:{模型摘要} -->`，对截至 `-->` 的全部字节取摘要。再追加一个 LF、`<!-- dvspec-{类别}:{正文摘要} -->` 和一个 LF。类别 `authored` 表示手写设计，`generated` 表示由模型生成的视图。只有后者可以直接重建。

模型更新后，原标记失效。接收方应使用交付方另行提供的可信摘要确认版本。自行重算标记只能检测文件间的差异，不能证明撰写者身份或判断自然语言是否正确。

<a id="yaml-acceptance"></a>

## 交付与接入检查表

| 核对对象 | 通过条件 |
| --- | --- |
| 模型与文档 | [模型校验](../Model/README.md#validation)通过；设计文档、验证计划和索引指向同一份模型。按索引往返能到达同一对象，且文字与模型一致 |
| 模型与原文 | 发布方核实模块、配置、参数、生成状态、基线、RTL 摘要、端口和所有来源。只有 YAML 时，接收方不能声称已复核原文 |
| 设计与计划 | 范围内的设计要求和实现逻辑有行为、未决问题或明确的排除理由。逐项核对必查组合；采用[候选清单](../Extensions/README.md#catalog)时不能漏评 |

追溯链完整只说明能查到依据和安排，不证明测试已经执行。执行记录应能定位到相应基线和验证关联；如何区分场景触发、检查结果和覆盖命中，见[验证计划规范](../Verification/README.md#execution)。
