
<a id="yaml-reference"></a>

# Model · 数据模型规范

[DVSpec 规范总览](../../../../README.md) · [完整 YAML 示例](example/GenericBlock_model.yaml) · [结构校验文件](schema.yaml) · [交付与接入检查表](../Traceability/README.md#yaml-acceptance)

本册规定[设计描述](../Design/README.md)和[验证计划](../Verification/README.md)共用的记录格式。每份 `<DUT>_model.yaml` 只描述一个模块在一种配置、一个源码基线下的设计和验证要求。下游程序直接读取它，不从 Markdown 的标题、图或行号恢复计划。**模型不记录测试用例、执行结果、实测命中次数或签核状态。**

修订请求和发布记录单独保存，不在模型中增加历史字段。变更路径使用本册定义的键；见[修订记录与交付摘要](../Traceability/README.md#revision)。

[文件与端口](#yaml-root) · [功能与来源](#yaml-feature) · [行为与检查](#yaml-behavior) · [事务](#yaml-transaction) · [场景与评审](#yaml-scenario) · [目标与关联](#yaml-testpoint) · [覆盖点与交叉](#yaml-coverpoint) · [分档](#yaml-bin) · [未决问题](#yaml-issue) · [知识库评审](#yaml-candidate-review) · [校验与自测](#validation) · [返回术语表](../../../../README.md#glossary)

## 1　文件、类型与引用约定

读取模型时依次检查 YAML 写法、字段结构、引用和语义。`schema.yaml` 是用 YAML 表示的 JSON Schema，可供不同语言的程序校验解析后的对象，不要求安装任何特定应用。它不检查原文中的重复键、跨对象引用或源码真伪。例如 `BEH-CLEAR.missing` 符合引用格式，但若清零行为下没有 `missing` 检查，仍必须拒绝。遇到不支持的版本、未知字段或错误引用，报告字段路径、实值和要求，不要猜测或忽略。

模型键值和设计正文不得含 Unicode 替换字符 `U+FFFD`。它通常表示转码丢失了原始内容；按报错位置核对原文后重新生成计划和索引，不要直接删掉字符。

- **格式**：UTF-8，单篇 YAML，根节点用块映射，子项可用行内映射和列表。只允许字符串键，区分大小写。拒绝重复键、锚点、别名、合并键、显式标签、未知字段和无法解析的引用。允许先引用、后定义。
- **标量**：只用文本、整数和 `null`。整数写十进制，不加引号。容易被解析为其他类型的键或文本值要加引号，如 `'on'`、`'off'`、`'01'`、`'2026-01-01'`。`value: '01'` 表示两位命令，`value: 1` 表示整数。不要让解析器把二者混为一谈。
- **类型**：`文本` 是非空单行字符串，不含换行、空字符或首尾空白。`整数` 不接受浮点数、布尔值或数字字符串。枚举除注明整数外均为字符串。`T[]` 表示元素类型为 `T` 的数组；`键 → 值` 表示 映射，不是键值对数组。
- **出现要求**：必填字段即使允许空集合也不能省略。可选字段省略时采用表中默认值；条件字段按所在记录的规则决定。表中“可空”或默认值为 `null` 的字段，在当前条件不要求有值时可以省略或写 `null`，建议省略。禁止出现的键必须整个省略，不能用 `null` 占位。`[]`、`{}` 与 `null` 不等价。
- **文字与程序**：`when`、`steps`、`sample`、`compare`、`expression`、`iff` 等描述条件和操作，不约定可执行表达式语法。下游须将它们落实为激励、监视器或判据，不能把任意文本当代码执行，也不能用字符串非空代替验证通过。

<a id="identifiers"></a>

### 标识与引用的大小写

标签区分大小写，定义和引用必须逐字一致。全局 ID 用大写，局部名用小写。读取时不得自动转换大小写；即使定义和引用一起改成了同一种错误写法，也必须拒绝。

| 名称 | 取值规则 | 例子 |
| --- | --- | --- |
| 全局 ID | 在本文件内唯一。前缀为 `FEAT`、`SRC`、`BEH`、`SCN`、`TP`、`CP`、`CROSS`、`OPEN` 之一，后接一个或多个 `-[A-Z0-9]+` 片段。定义表的键就是 ID，不再写 `id` | `FEAT-REG`、`CP-DMA-CH0-LATENCY` |
| 局部名 | 满足 `^[a-z][a-z0-9_]*$`，只在所属的 `checks` 或 `bins` 内唯一。`CHK`、`BIN` 是占位符，不是要拼进名字的固定前缀 | `zero`、`first_write` |
| 引用 | `FEAT` 等类型表示对应的 ID 字符串；`BEH.CHK`、`CP.BIN`、`CROSS.BIN` 是以一个点连接的完整引用。引用数组内不重复，必须能在同一份记录中解析 | `BEH-CLEAR.zero`、`CROSS-CMD.both` |
| 路径 | 表题的 `[BEH]` 表示用实际 ID 查对象，`[CHK]` 表示用局部名查对象，`[]` 表示数组中的一项。这些括号不是字段名 | `behaviors[BEH].checks[CHK]` 对应 `behaviors["BEH-CLEAR"].checks["zero"]` |

例如，`BEH-CLEAR.zero` 符合格式，`BEH-Clear.zero` 和 `BEH-CLEAR.ZERO` 都不符合。`L2:FEAT-RESET` 中的 `L2:` 仅在文档中显示层级，模型内始终引用 `FEAT-RESET`。中文说明写在 `title`、`goal` 或 `label` 等字段里，不作为 ID。

不要把标签规则套用到其他名字上。字段名及枚举值严格按字段表书写，如 `priority: P0`、`method: simulation`；模块、端口和参数名保留设计中的大小写，如 `GenericBlock`、`data_out`、`WIDTH`。[验证关联](#yaml-binding)使用组合键定位，不另设全局 ID。

**从一项关联查回定义。** 以 [`TP-RESET` 的第二项关联](example/GenericBlock_model.yaml#L300-L302)为例，下面用数组下标定位示例，实际追溯要用[关联的唯一键](#yaml-binding)。

```text
testpoints["TP-RESET"].bindings[1]
├── scenario = "SCN-BOTH"       → scenarios["SCN-BOTH"]
├── check    = "BEH-CLEAR.zero" → behaviors["BEH-CLEAR"].checks["zero"]
│                                 ├── 所属行为的 feature → features["FEAT-RESET"]
│                                 └── 所属行为的 sources → sources["SRC-RESET"]
└── bins[0]  = "CROSS-CMD.both" → crosses["CROSS-CMD"].bins["both"]
                                  └── combinations[0]
                                      ├── coverpoints["CP-RESET"].bins["asserted"]
                                      └── coverpoints["CP-ENABLE"].bins["enabled"]
```

<a id="yaml-root"></a>

## 2　根对象：模块身份、设计说明与计划入口

`features`、`sources`、`behaviors` 必须非空；其他集合能否为空还要看引用和证据要求。没有 CSR 访问视图的模块不需要填写 CSR 两项。

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `version` | 整数 | 必填 | 只接受 `10`，不接受 `"10"`。表示文件格式版本，不是 DUT 版本 |
| `module` | 文本 | 必填 | RTL 顶层模块名，满足 `^[A-Za-z_][A-Za-z0-9_]*$`，如 `GenericBlock` |
| `config` | 文本 | 必填 | 本次设计的配置名，如 `Generic`。建议与 `module` 使用相同的命名格式 |
| `parameters` | 参数名 → 整数 | 必填 | 当前编译参数，如 `{WIDTH: 32}`。未指定参数写 `{}`，不从 RTL 默认值猜测本次配置 |
| `generation_status` | 枚举 | 必填 | `provided` 直接提供 RTL；`success` 完整生成；`partial` 部分生成，结论仅限已有内容。三者都不表示测试通过 |
| `baseline` | 文本 | 必填 | 40 或 64 位小写十六进制。标识本次输入快照或源码提交，不是某条 `SRC` 的行段摘要 |
| `rtl_sha256` | 文本 | 必填 | 本次顶层 RTL 文件的 SHA-256，64 位小写十六进制 |
| `overview` | 文本 | 必填 | 模块所在位置、职责、上下游和使用边界 |
| `terms` | 术语 → 文本 | 可选，`{}` | 名称及释义，如 `{写使能（Write enable）: 允许寄存器接收新值的控制信号。}` |
| `features` | FEAT → 对象 | 必填 | 至少一个[功能](#yaml-feature)；父子关系由 `parent` 指定 |
| `connections` | 组名 → 文本 | 必填 | 各接口组的接线与配合方式。键集合必须恰好等于所有端口 `group` 的取值集合 |
| `clock_reset` | 文本 | 必填 | 时钟、复位极性和同步方式、首次合法操作条件。组合模块写输入输出稳定条件 |
| `ports` | 端口名 → 对象 | 必填 | 本配置的全部[顶层端口](#yaml-port)，键使用真实 RTL 名称 |
| `sources` | SRC → 对象 | 必填 | 至少一个[来源](#yaml-source)。其他对象里的同名字段是引用数组 |
| `scope_exclusions` | 对象数组 | 可选，`[]` | [本次范围外的资料、逻辑或端口](#yaml-scope-exclusion)及其依据 |
| `csr_views` | 局部名 → 对象 | 可选，`{}` | 当前配置下按 12 位编号访问的[控制与状态寄存器视图](#yaml-csr-view)，不是内存映射字节偏移 |
| `csr_exclusions` | 对象数组 | 可选，`[]` | [不能形成访问视图的编号比较](#yaml-csr-exclusion)，须逐项说明依据 |
| `behaviors` | BEH → 对象 | 必填 | 至少一条[预期行为](#yaml-behavior)，内含检查定义 |
| `scenarios` | SCN → 对象 | 必填 | [场景](#yaml-scenario)定义。没有场景时写 `{}` |
| `scenario_reviews` | 对象数组 | 必填 | [具体行为与场景的适用性](#yaml-scenario-review)。没有需评审的组合时写 `[]` |
| `coverpoints` | CP → 对象 | 必填 | [覆盖点](#yaml-coverpoint)及其普通分档，无则 `{}` |
| `crosses` | CROSS → 对象 | 必填 | [交叉覆盖](#yaml-cross)及其组合分档，无则 `{}` |
| `testpoints` | TP → 对象 | 必填 | [验证目标](#yaml-testpoint)及其关联。若为 `{}`，每条行为都要说明未决原因 |
| `issues` | OPEN → 对象 | 必填 | [未决问题](#yaml-issue)定义。没有问题写 `{}`，不能据此推断验证已完成 |
| `reviews` | 对象数组 | 可选，`[]` | [知识库候选评审](#yaml-candidate-review)。本次有自动候选时必须逐项评审 |

<a id="yaml-port"></a>

### 端口 `ports[端口名]`

| 字段 | 类型 | 要求 | 含义与取值 |
| --- | --- | --- | --- |
| `shape` | 文本 | 必填 | `方向/位宽`，方向为 `I` 输入、`O` 输出、`IO` 双向。位宽为打包后的元素位宽，后接实际非打包维度，如 `I/1`、`O/32`、`I/9[0:3]`。与实际端口声明一致 |
| `group` | 文本 | 必填 | 接口组名，必须是 `connections` 的键，如“数据通路” |
| `domain` | 文本 | 必填 | 时钟域或异步、组合属性，如 `clock`。不是固定枚举 |
| `description` | 文本 | 必填 | 信号含义、驱动方、有效时机等使用约束 |

每个端口至少要被行为、带来源的未决问题或范围排除项引用。行为与问题可以同时引用同一端口；已被它们引用的端口不能再排除。

<a id="yaml-csr-view"></a>

### CSR 访问视图 `csr_views[视图名]`

视图是软件在指定条件下能访问的内容，不等于物理存储。例如 `fflags` 和 `frm` 可与 `fcsr` 共享字段，仍按各自编号列出。视图和字段键沿用局部名格式，如 `mstatus.fields.mie`。同一选择信号、编号和条件只定义一次；同号不同模式分别写明互斥条件。

| 字段 | 类型 | 要求 | 含义与取值 |
| --- | --- | --- | --- |
| `selector` | 文本 | 必填 | 本次配置中选择编号的信号，含实例路径，如 `CSR.csrMod.io_in_bits_addr` |
| `number` | 整数 | 必填 | 0–4095，十进制，如 `768` 表示编号 `0x300`；不乘以字节数 |
| `decode` | SRC | 必填 | 编号译码依据；不能只引用背景资料 |
| `width` | 正整数 | 必填 | 整个访问视图的位宽，含保留位，不是选择信号的位宽 |
| `condition` | 文本 | 必填 | 存在条件、所需权限、模式映射、别名及共享关系 |
| `fields` | 局部名 → 对象 | 必填 | [字段](#yaml-csr-field)覆盖 `[width-1:0]`，不留空洞、不重叠；不能把未分析位当保留位 |

<a id="yaml-csr-field"></a>

### 字段 `csr_views[视图名].fields[字段名]`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `high` | 整数 | 必填 | 最高位，满足 `low ≤ high < width` |
| `low` | 整数 | 必填 | 最低位，从 0 开始，单个位的高低位相等 |
| `access` | 枚举 | 必填 | `RO` 只读、`WO` 只写、`RW` 可读写、`reserved` 保留；写限制在 `write` 说明 |
| `reset` | 整数或文本 | 必填 | 字段内无符号复位值，或 `no_storage` 无存储、`no_reset` 无复位；无法确定时引用已登记的 OPEN |
| `read` | 文本 | 必填 | 返回值、读副作用或禁止读取时的结果 |
| `write` | 文本 | 必填 | 生效条件、可写掩码、非法值处理与写副作用 |
| `update` | 文本 | 必填 | 硬件更新事件及与软件写的优先级；无更新也要说明 |
| `source` | SRC | 必填 | 字段的实现或规范依据，不能只引用背景资料 |
| `checks` | BEH.CHK[] | 可选，`[]` | 验证该字段的具体检查，必须由至少一个 TP 实际绑定；允许多个字段复用同一项检查 |
| `exclusion` | 文本 | 可选，`null` | 不单独检查该字段的具体理由。排除与非空 `checks` 二选一，排除不计作已检查 |

<a id="yaml-csr-exclusion"></a>

### 编号候选排除 `csr_exclusions[]`

| 字段 | 类型 | 要求 | 含义与取值 |
| --- | --- | --- | --- |
| `selector` | 文本 | 必填 | 同 `csr_views` 的选择信号 |
| `number` | 整数 | 必填 | 0–4095，与 `selector` 一起定位候选，不重复、不与视图冲突 |
| `decode` | SRC | 必填 | 比较位置及判定依据，不能只引用背景资料 |
| `reason` | 文本 | 必填 | 例如只作非法访问过滤且无实际读写路径。不能以尚未分析或未测试为由排除 |

<a id="yaml-feature"></a>

## 3　功能 `features[FEAT]` 与设计依据

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `title` | 文本 | 必填 | 对读者显示的功能名。改标题不改变 ID |
| `parent` | FEAT | 可选，`null` | 直接上级功能。根功能无上级；父功能必须存在，不能自指或成环。`L1:`、`L2:` 只用于显示 |
| `summary` | 文本 | 必填 | 功能职责和关键限制 |
| `highlights` | BEH[] | 必填 | 0～8 个直接归属本功能的重点行为，按阅读顺序排列。可以是 `[]`，不能用它代替完整行为清单 |
| `flow` | 文本 | 必填 | 一笔操作在组件内外如何流动、交接，何时等待或取消 |
| `issues` | OPEN[] | 可选，`[]` | 末级功能没有直接行为时，至少引用一个带非空 `sources` 的问题 |

找出一项功能的全部行为，要查 `behaviors` 中的 `feature`；若统计整棵子树，再沿 `parent` 找出子功能。不能从 ID 的连字符数量推断层级。

<a id="yaml-source"></a>

### 来源 `sources[SRC]`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `kind` | 枚举 | 必填 | `implementation` 实现源码；`spec` 独立规格；`standard` 明确适用的标准；`reference` 背景资料，不能单独确定设计预期 |
| `path` | 文本 | 必填 | 相对于交付双方约定的来源根目录的路径，不能越出该目录。实现指向源码；其余三种指向 UTF-8 的 `.md`、`.txt` 或 `.rst`，不能只给网页或 PDF 页码 |
| `sha256` | 文本 | 必填 | `path` 对应的整个文件的 SHA-256，64 位小写十六进制，不是选中行的摘要 |
| `ranges` | 整数对数组 | 必填 | 至少一段。每段为 `[起始行,结束行]`，从 1 起，含首尾，起点不晚于终点，不超出文件。升序排列，合并相邻或重叠段 |
| `locator` | 文本 | 可选，`null` | 仅文字资料可用，标题、表号或条款号须逐字出现在所选行内，不能替代 `ranges`。实现源码不填 |
| `basis` | 文本 | 必填 | 这些行实际说明了什么。若引用标准，注明版本及适用条件 |

`[[5,7],[12,12]]` 选中第 5～7 行和第 12 行。同一文件只能有一个摘要，`(path, ranges)` 不得重复，见[来源复用示例](../Traceability/README.md#source-identity)。同一来源文件的副本不能重复登记；顶层 RTL 或实现源码的副本不能作为 `spec` 或 `standard`。

<a id="yaml-scope-exclusion"></a>

### 验证范围排除 `scope_exclusions[]`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `sources` | SRC[] | 必填 | 至少一个来源，定位不在本次范围内的内容 |
| `ports` | 端口名数组 | 可选，`[]` | 被排除的端口，每个端口最多排除一次。只排除资料或逻辑时可省略 |
| `reason` | 文本 | 必填 | 本配置不适用的具体原因，如保留接口未接入。尚未测试不构成排除理由 |

每个 `spec`、`standard` 来源都须被行为、未决问题或范围排除项引用。只在覆盖点或候选评审中引用，不能算作已经盘点了这条设计要求。

<a id="yaml-behavior"></a>

## 4　预期行为 `behaviors[BEH]` 与正确性检查

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `feature` | FEAT | 必填 | 一个直接所属功能，不是功能路径或数组 |
| `when` | 文本 | 必填 | 行为生效的前态、触发条件及配置限制，如 `reset=1，enable 任意` |
| `expect` | 文本 | 必填 | 满足条件后应有的结果，如“输出清零，忽略写入” |
| `timing` | 文本 | 必填 | 结果何时生效、何时可见、持续多久 |
| `flow` | 文本 | 必填 | 这条规则中数据怎样传递、控制条件如何决定结果 |
| `ports` | 端口名数组 | 必填 | 至少一个已定义的相关顶层端口，使用 `ports` 的键 |
| `sources` | SRC[] | 必填 | 至少一项，且不能全是 `reference`。只有实现依据时明确预期由实现推导 |
| `checks` | CHK → 对象 | 必填 | 本行为下的[检查定义](#yaml-check)。没有可确认的判据时填 `{}`，同时用 `issues` 说明原因 |
| `transaction` | 对象 | 可选，`null` | 需要逐笔追踪请求与响应时填写[事务规则](#yaml-transaction) |
| `issues` | OPEN[] | 可选，`[]` | 影响本行为的未决问题。没有任何关联检查本行为时至少引用一个问题 |

<a id="yaml-check"></a>

### 正确性检查 `behaviors[BEH].checks[CHK]`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `sample` | 文本 | 必填 | 何时检查，包括触发条件和观察时刻。需同时用到沿前、沿后数据时分别说明 |
| `observe` | 文本 | 必填 | 要读取的信号、字段、历史值或在途记录 |
| `checked_ports` | 端口名数组 | 可选，`[]` | 此判据直接比较的顶层输出或双向端口。取自本行为 `ports`，精确名称、不可重复。空数组不表示已检查任何输出 |
| `compare` | 文本 | 必填 | 如何计算期望值、什么情况判错，必要时说明未知值处理 |
| `implementation_hint` | 文本 | 可选，`null` | 实现建议，不替代 `compare`，也不表示已有可执行检查 |

例如 `BEH-CLEAR.zero` 对应 `behaviors["BEH-CLEAR"].checks["zero"]`。`zero` 是作者按判据取的名字，不是枚举或内置函数。下游必须读取 `compare`，不能根据名字推断判据。每项检查都必须被至少一项[验证关联](#yaml-binding)引用，可在不同目标或场景下复用。

<a id="yaml-transaction"></a>

## 5　事务 `behaviors[BEH].transaction`

简单寄存器可以省略事务。对于有在途请求的接口，只在收到响应时比对数据会漏掉“请求已接受，但从未返回”的错误。此时要从接受事件开始，独立追踪每笔请求的完成或撤销。一个对象描述同一时钟域的一套规则。

例如接口允许乱序，在对端持续就绪时必须在第 1～4 拍响应。`BEH-REPLY.result` 在交付时按 ID 比对数据；`BEH-REPLY.deadline` 从接收起逐拍检查，包括没有响应的拍。第 4 拍先处理合法交付或撤销，再判超时。两种检查共用同一场景，分别建立关联。

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `clock` | 端口名 | 必填 | 单比特时钟，须列在所属行为的 `ports` 中 |
| `edge` | 枚举 | 必填 | `posedge` 上升沿；`negedge` 下降沿 |
| `accept` | 文本 | 必填 | 开始追踪请求的条件，如 `req_valid && req_ready`。提出请求不一定代表已接受 |
| `complete` | 文本 | 必填 | 该笔请求完成的条件，如 `rsp_valid && rsp_ready`。区分内部完成和对外交付 |
| `order` | 枚举 | 必填 | `in_order` 全局按序；`per_id` 同 ID 按序、不同 ID 可交错；`out_of_order` 允许乱序 |
| `match` | 枚举 | 必填 | `fifo` 按队首匹配，仅限 `in_order`；`id` 按端口键配对；`reference` 由参考模型还原对应关系 |
| `request_keys` | 端口名数组 | 条件，`[]` | `match=id` 时非空，如 `["req_id","req_epoch"]`；其他方式须为空或省略 |
| `response_keys` | 端口名数组 | 条件，`[]` | `match=id` 时非空，如 `["rsp_id","rsp_epoch"]`；其他方式须为空或省略 |
| `correlation` | 文本 | 必填 | 如何查找、移除在途记录，如何区分同号请求、ID 复用、重复或迟到响应 |
| `latency` | 对象 | 必填 | [完成时间窗口](#yaml-latency)，接受当拍为第 0 拍 |
| `cancel` | 对象 | 可选，`null` | 协议允许撤销时写[撤销规则](#yaml-cancellation) |
| `progress_check` | CHK | 必填 | 本行为 `checks` 中检查是否按要求完成的**局部名**，如 `deadline`，不写 `BEH-REPLY.deadline` |

按 `id` 匹配时，两侧键数组必须等长，按位置逐一配对。每侧端口不得重复，不得使用时钟，须在本行为 `ports` 中声明；每对必须是等宽向量，位宽为十进制整数，不带非打包维度。若需要转换编码再配对，使用 `reference`，在 `correlation` 说明算法。

<a id="yaml-latency"></a>

### 完成时间窗口 `behaviors[BEH].transaction.latency`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `min_cycles` | 整数 | 必填 | 最早允许完成的拍数，≥ 0 |
| `max_cycles` | 整数 | 可选，`null` | 最晚允许完成的拍数，≥ `min_cycles`。未给出时没有可据此判错的有限上限 |
| `assumptions` | 文本 | 必填 | 窗口成立的环境前提，例如对端持续就绪、等待期间是否计时 |

两端都包含。`{min_cycles: 1, max_cycles: 4, assumptions: 对端持续就绪}` 表示 T0 接受，T1～T4 完成都合法。先处理 T4 的合法完成或撤销，再判断是否超时。没有上限不等于请求可以丢失，也不能把仿真结束当作通过。不同域的时钟拍数不能直接相减。

<a id="yaml-cancellation"></a>

### 撤销 `behaviors[BEH].transaction.cancel`

| 字段 | 类型 | 要求 | 含义与取值 |
| --- | --- | --- | --- |
| `when` | 文本 | 必填 | 触发撤销的事件或条件，如 `flush=1` |
| `effect` | 文本 | 必填 | 撤销哪些请求、与同拍接受或完成谁优先、之后哪些响应仍然允许 |

<a id="yaml-scenario"></a>

## 6　场景 `scenarios[SCN]` 与适用性评审

| 字段 | 类型 | 要求 | 含义与取值 |
| --- | --- | --- | --- |
| `title` | 文本 | 必填 | 场景名称，如“同时请求复位和写入” |
| `given` | 文本 | 必填 | 合法前提和可区分结果的初始状态，如“寄存器已保存非零值 A” |
| `steps` | 文本数组 | 必填 | 至少一步，按时间顺序写输入、操作、等待事件和结束条件。不是 `match.steps` 的匹配对象数组 |

<a id="yaml-scenario-review"></a>

### 行为与场景评审 `scenario_reviews[]`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `behavior` | BEH | 必填 | 具体行为 ID，如 `BEH-CLEAR`，不带检查名 |
| `scenario` | SCN | 必填 | 具体场景 ID，如 `SCN-BOTH` |
| `decision` | 枚举 | 必填 | `required` 必查；`excluded` 本行为在此场景不适用；`unknown` 暂不能判断 |
| `basis` | 文本 | 必填 | 判断理由，如“冲突沿由复位接管，不能要求写入新值” |
| `issue` | OPEN | 条件，可空 | 仅 `unknown` 必须引用一个问题，其余不得关联问题。若该问题有调查场景，须与本项相同 |

每对 `(behavior, scenario)` 最多一项，不按目标或检查重复登记。对所有带场景的验证关联，从 `check` 提取所属行为，再取 `(行为, 场景)` 并去重，结果必须**恰好等于** `required` 的组合集合。`excluded` 和 `unknown` 不能安排检查。没有评审记录表示未评审，不表示已排除，也不要求枚举全部笛卡尔积。

<a id="yaml-testpoint"></a>

## 7　验证目标 `testpoints[TP]` 与关联

| 字段 | 类型 | 要求 | 含义与取值 |
| --- | --- | --- | --- |
| `goal` | 文本 | 必填 | 要确认的要求或要防止的错误 |
| `priority` | 枚举 | 必填 | `P0`、`P1`、`P2`，优先级从高到低。不能按分档数推算 |
| `method` | 枚举 | 必填 | `simulation` 仿真；`formal` 形式验证；`review` 审阅。每个目标选一种，不是检查名 |
| `prerequisites` | 对象 | 可选，`null` | 本目标的默认[实施前提](#yaml-prerequisites)。目标和关联都未填表示尚未评审，不代表只需顶层接口 |
| `bindings` | 对象数组 | 必填 | 至少一项[验证关联](#yaml-binding)，每项引用一个检查 |

<a id="yaml-prerequisites"></a>

### 实施前提 `testpoints[TP].prerequisites`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `scope` | 枚举 | 必填 | `module` 单模块，可接环境模型；`integration` 需要真实对端或系统联调 |
| `observation` | 枚举 | 必填 | `ports` 只看模块边界；`internal` 还须访问内部事件或状态。参考模型自己的状态不算 DUT 内部观测 |
| `internal_signals` | 文本数组 | 条件，`[]` | 仅 `internal` 必须非空，逐项说明需要的内部信号或状态和采样条件；`ports` 时须为空 |
| `environment` | 文本数组 | 条件，`[]` | 所需对端及职责，例如提供 CSR 异常目标。`integration` 必须非空 |
| `assumptions` | 文本数组 | 可选，`[]` | 成立条件，如相邻两拍无冲刷。前提不成立不能据此判 DUT 错误 |

各数组内不可重复。`scope` 和 `observation` 是两个独立条件：单模块也可能需要内部观测，联调也可以只看接口。不同场景可以单独指定前提；判错规则变化时应另设检查。前提尚不明确时，把问题挂到受影响行为的 `issues`，不要编造内部路径。

<a id="yaml-binding"></a>

### 验证关联 `testpoints[TP].bindings[]`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `scenario` | SCN | 条件，可空 | `simulation` 必须给出具体场景。`formal`、`review` 无需具体场景时可省略，默认为 `null` |
| `check` | BEH.CHK | 必填 | 一个完整检查引用。左侧就是行为 ID，不能另填 `behavior`；目标 ID 来自外层键，不能另填 `target` |
| `bins` | 分档引用数组 | 可选，`[]` | 零个或多个 `CP.BIN` 或 `CROSS.BIN`，可混用，只能指向 `policy=cover` 的分档 |
| `coverage_issues` | OPEN[] | 可选，`[]` | 尚未确定的统计条件。可以和 `bins` 同时填写；判据本身未定时应在行为或调查问题中说明 |
| `checked_ports` | 端口名数组 | 可选，`null` | 省略或 `null` 继承 `check` 所指 CHK 的比较清单；显式指定时须为其非空、不重复的子集，仅比较这一组输出。不能用 `[]` 取消判据 |
| `prerequisites` | 对象 | 可选，`null` | 省略或 `null` 继承所属 TP 的实施前提。指定时按[同一格式](#yaml-prerequisites)整体替换，不逐字段合并。未列出的数组取空数组 |

**唯一键为 `(TP, scenario, check)`。** 省略场景时用 `null` 参与比较。同一目标、场景和行为可以安排不同的检查；同一检查增加分档时必须更新原关联。数组下标、`bins` 和 `coverage_issues` 都不是身份的一部分。

| 读取到的内容 | 下游如何处理 |
| --- | --- |
| 只有 `check`，没有分档或覆盖问题 | 保留正确性检查，不能因为展开空数组而丢掉关联。仿真仍须有 `scenario` |
| 同一项内有多个 `bins` | 各档分别追溯，不要求同一拍命中。需要同时命中时用交叉档 |
| 有 3 个分档和 2 个覆盖问题 | 保留 1 项检查安排，分别追溯 3 个档和 2 个问题。不能拼成 6 对，也不能把问题计入覆盖率 |
| 不同 `TP` 引用相同的场景、检查或分档 | 保留各目标的关联，复用共同定义。不能按 `check` 或按 `scenario` 单独去重 |

<a id="yaml-coverpoint"></a>

## 8　覆盖点 `coverpoints[CP]` 与交叉覆盖

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `sources` | SRC[] | 条件，`[]` | 直接依据，如信号编码表。与 `behaviors` 至少一项非空。没有行为引用时，来源不能全是背景资料 |
| `behaviors` | BEH[] | 条件，`[]` | 决定采样或分档的行为，不带检查名。可沿行为回查原文 |
| `rationale` | 文本 | 必填 | 具体漏测风险，以及为什么选择这种采样和分档方式 |
| `sample` | 文本 | 必填 | 采样事件，如“每个 clock 上升沿”或“每次请求被接受时” |
| `expression` | 文本 | 必填 | 采样对象及解释方式，需要时注明位宽、拼接顺序、符号和单位 |
| `iff` | 文本 | 可选，`null` | 本次样本的有效条件。未指定表示不附加条件。事件发生但条件为假时不计数，并中断本点的时序匹配 |
| `bins` | BIN → 对象 | 必填 | 至少一个[普通分档](#yaml-bin)，共用本点的采样事件、对象和有效条件 |

例如“相邻两次接受请求”应在每次接受时采样，中间允许空拍。若改成每拍采样、用 `iff` 要求接受，则空拍会中断序列，统计的是“相邻两拍都接受了请求”。

<a id="yaml-cross"></a>

### 交叉覆盖 `crosses[CROSS]`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `sources` | SRC[] | 条件，`[]` | 交叉本身的直接依据。与 `behaviors` 至少一项非空。没有行为引用时，来源不能全是背景资料 |
| `behaviors` | BEH[] | 条件，`[]` | 需要联合观察的行为。`points` 不能替代依据 |
| `rationale` | 文本 | 必填 | 为什么分别统计各点仍可能漏测，必须检查哪些组合 |
| `points` | CP[] | 必填 | 至少两个不同的覆盖点，按数组顺序确定各维度。各点 `sample` 文字必须完全一致 |
| `mode` | 枚举 | 必填 | `full` 列全组合；`selective` 只列选中的组合 |
| `scope` | 文本 | 条件，可空 | `selective` 时必填，写明选择范围和理由。`full` 时可省略，默认为 `null` |
| `iff` | 文本 | 可选，`null` | 交叉额外的有效条件。各点及交叉自身的条件须同时满足，不影响各点的独立计数 |
| `bins` | BIN → 对象 | 必填 | 至少一个[交叉分档](#yaml-bin)，用 `combinations` 引用各维度的普通分档 |

交叉没有自己的 `sample`。各点必须取自**同一次真实采样**，不能把两次事件的命中拼起来。时序档在最后一步匹配成功的事件上参与交叉。`points` 可以引用 `CP`，不能嵌套另一个 `CROSS`。

<a id="yaml-bin"></a>

## 9　普通分档 `coverpoints[CP].bins[BIN]` 与交叉分档 `crosses[CROSS].bins[BIN]`

这里的 `bins` 是**定义表**，例如 `bins["both"]` 是一个对象。验证关联的 `bins` 是**引用数组**，例如 `["CROSS-CMD.both"]`。两种分档共用前五个字段，最后两个字段按所属对象二选一。

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `label` | 文本 | 必填 | 面向读者的短名称，如“复位与写入同时请求”。定义时用局部名 `both`，引用时写 `CROSS-CMD.both`，不用显示名称 |
| `policy` | 枚举 | 可选，`cover` | `cover` 要求命中；`ignore` 不要求命中；`illegal` 命中就报告。后两类不进达标率分母 |
| `at_least` | 整数 | 条件 | 仅 `cover` 必填，最少命中次数 ≥ 1，没有默认次数。`ignore`、`illegal` 禁止出现此键 |
| `reason` | 文本 | 条件 | `ignore`、`illegal` 必填，说明排除或禁止的理由。`cover` 禁止出现此键 |
| `sources` | SRC[] | 条件，`[]` | `ignore`、`illegal` 必须非空；`cover` 可补充本档特有依据。只要非空，就不能全是 `reference` |
| `match` | 对象 | 必填（普通档） | 按 [`kind` 选择匹配方式](#yaml-match)。交叉档禁止出现此键 |
| `combinations` | CP.BIN[][] | 必填（交叉档） | 非空二维数组，每个内层数组是一个可命中本档的组合。普通档禁止出现此键 |

`reason` 和 `at_least` 的禁用条件检查的是**键是否存在**。例如计数档即使写 `reason: null` 也不合法。序列化时不要给每个可选字段统一补 `null`。

**交叉组合的顺序和范围**

若 `points` 为 `["CP-RESET","CP-ENABLE"]`，冲突档的 `combinations` 应为 `[["CP-RESET.asserted","CP-ENABLE.enabled"]]`。内层数组长度等于维度数，必须按顺序从每个点各取一个 `cover` 普通档。调换两个引用、少一层数组、使用交叉档或重复列出同一组合都不合法。组合在整个交叉内唯一。

- `full`：列出各维度 `cover` 普通档的笛卡尔积。两个点各两档就要交代全部四种组合。每个 `cover` 交叉档只能含一个组合；不要求命中或禁止出现的组合也须列出，给出对应策略和依据。
- `selective`：只列 `scope` 选择的组合。没选的组合不等于非法或已达标。同一档的多种组合共享一个门槛，命中任一种都能累计。若每种都必须发生，应拆成不同档。

每个 `cover` 交叉档都须由验证关联引用。`cover` 普通档可由验证关联直接引用，也可通过被引用的 `cover` 交叉档间接使用。仅出现在排除组合中不算。`ignore` 和 `illegal` 档既不能作为目标，也不能用作交叉组合的成员。

<a id="yaml-match"></a>

### 普通档匹配 `coverpoints[CP].bins[BIN].match`

`kind` 是必填字符串，取值仅限下表六种。每种只接受本行所列的字段。表中示例是完整的 `match` 对象，不包含外层的 `label`、`policy` 或 `at_least`。

| `kind` | 其余字段、类型和约束 | `match` 示例 |
| --- | --- | --- |
| `value` | `value` 必填，整数或文本。精确匹配，整数 `1` 与位串 `"01"` 不等价 | `{kind: value, value: 1}` |
| `range` | `low`、`high` 必填，均为整数，`low ≤ high`，含两个端点 | `{kind: range, low: 1, high: 4}` |
| `set` | `values` 必填，至少两个不重复的整数或文本，命中任一成员都计入同一档。示例不含 2、3 | `{kind: set, values: [1, 4]}` |
| `wildcard` | `pattern` 必填，文本，满足 `^[01?]+$`，从高位到低位，`?` 只匹配 0 或 1 | `{kind: wildcard, pattern: '1?0'}` |
| `default` | 无其他字段。接收其余单次档未匹配的值，只能配 `ignore` 或 `illegal` | `{kind: default}` |
| `transition` | `steps` 必填，至少两个匹配对象，依序取 `value`、`range`、`set`、`wildcard` 中的任一种。`guard` 为可选文本，默认 `null`，在末步判断跨步条件 | `{kind: transition, steps: [{kind: value, value: 0}, {kind: value, value: 1}]}` |

同一 `CP` 内还须满足以下约束：

1. 单次取值不能重复或重叠，整数集合成员也不能落在另一档的闭区间内。单次通配档不能与单次 `value`、`range`、`set` 混用，固定值也用等宽的通配模式表示。所有通配模式必须等宽，包括时序步骤中的模式。
2. `default` 最多一档，且必须有其他单次取值档。只有时序档时不能加 `default`。
3. 时序档按同一场景内的连续采样匹配，不能跨场景拼接。步骤中不能再嵌入 `transition` 或 `default`。相同步骤与相同 `guard` 不得重复定义，集合成员换序不构成新步骤。

<a id="yaml-issue"></a>

## 10　未决问题 `issues[OPEN]`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `question` | 文本 | 必填 | 需要确认的具体问题 |
| `impact` | 文本 | 必填 | 哪些设计结论、检查或统计受影响 |
| `resolve` | 文本 | 必填 | 补什么证据、由谁确认、如何判断已解决 |
| `kind` | 枚举 | 可选，`question` | `question` 普通疑问；`conflict` 规格与实现矛盾；`unspecified` 已有实现路径但规格未说明 |
| `sources` | SRC[] | 条件，`[]` | `conflict` 须同时引用 `implementation` 和 `spec` 或 `standard`；`unspecified` 至少引用 `implementation`。列出端口或调查场景时也必须非空 |
| `ports` | 端口名数组 | 可选，`[]` | 用途未确认的顶层端口，必须能在根对象 `ports` 查到 |
| `scenario` | SCN | 条件，可空 | 专供调查的场景，与 `observe` 同时给出或同时无值。不可被任何验证关联用作目标场景 |
| `observe` | 文本 | 条件，可空 | 调查时何时观察什么，不预设结果对错。与 `scenario` 的默认值均为 `null` |

例如，不知道复位解除后能否立即写入时，可以先定义调查场景，记录沿后数据。确认之前不能给同一场景安排“必须写入”的检查。若已知写入应当成功，只是不确定如何分档，则保留检查，把统计疑问放入验证关联的 `coverage_issues`。

<a id="yaml-candidate-review"></a>

## 11　知识库候选评审 `reviews[]`

`scenario_reviews` 判断本模块具体的 `BEH × SCN` 是否必查；`reviews` 判断一条通用建议是否适合某个对象。两者不能互相替代。后者以 `(subject, pair)` 为唯一键。

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `subject` | 文本 | 必填 | 被评审的具体对象，自动候选使用被赋值的输出端口名，如 `data_out` |
| `pair` | 文本 | 必填 | 取值来自[本次采用的知识库配对表](../Extensions/README.md#catalog)。对表中每个条目用 `behavior`、点号、`scenario` 拼接，如 `reset_value.simultaneous`。不允许任意组合，也不是 `BEH.CHK` |
| `sources` | SRC[] | 必填 | 至少一项。`applicable`、`excluded` 不能只有背景资料。自动候选须有覆盖相应赋值位置的实现依据 |
| `basis` | 文本 | 必填 | 在当前配置作此判断的依据。未触发过不能作为排除理由 |
| `decision` | 枚举 | 必填 | `applicable` 适用；`excluded` 不适用；`unknown` 待确认。注意这里没有 `required` |
| `plans` | 对象数组 | 条件，`[]` | `applicable` 须引用一项或多项[已有验证关联](#yaml-plan-link)，其余结论须为空。每个三元键只出现一次 |
| `issue` | OPEN | 条件，可空 | 仅 `unknown` 必须关联一个未决问题，其余结论不关联问题 |

<a id="yaml-plan-link"></a>

### 采纳后引用计划 `reviews[].plans[]`

| 字段 | 类型 | 要求 / 默认值 | 含义与取值 |
| --- | --- | --- | --- |
| `target` | TP | 必填 | 被引用的目标。与目标内部的验证关联不同，这里没有外层目标键，须明确写出 |
| `scenario` | SCN | 条件，可空 | 与该关联的场景相同。只有关联本身无场景时才可省略，默认 `null` |
| `check` | BEH.CHK | 必填 | 同一关联的完整检查引用。自动候选的 `subject` 须出现在该行为的 `ports` 中 |
| `bins` | 分档引用数组 | 条件，`[]` | 取自该关联 `bins` 的子集，只选与候选有关的普通或交叉档 |
| `coverage_issues` | OPEN[] | 条件，`[]` | 取自该关联 `coverage_issues` 的子集，不能从另一关联借用 |
| `role` | 枚举 | 必填 | `direct` 直接判定 `subject` 对错；`indirect` 由其他观测结果推断；`condition` 只作为触发或采样条件，不检查对象本身 |
| `via` | 文本 | 条件，`null` | `direct` 省略或为 `null`；`indirect` 写出观测对象、采样点及推导理由；`condition` 写明如何影响触发或采样 |

用 `(target, scenario, check)` 逐项找到唯一关联。若该关联有分档或待定覆盖问题，引用至少选其中一项；两者都没有时不带覆盖要求。引用不会创建关联。一个选择器控制多个字段时，按字段分别评审；同一字段两支由不同场景检查时，分别列入 `plans`，在 `basis` 写明各自负责哪一支。

若 `subject` 是端口，必须列在关联行为的 `ports` 中。解析继承后，只有 `direct` 必须且允许将它列入该关联的 `checked_ports`。`indirect` 还须有其他实际比较的输出或 `internal_signals`。例如依据退休记录反推派发结果，应说明如何匹配同一指令、何时排除冲刷。仅把 `valid` 用作采样门控属于 `condition`。文字中的推导、分支是否完备仍需人工复核。

例如[连续写入的关联](example/GenericBlock_model.yaml#L285-L287)有四个档，[对应的候选评审](example/GenericBlock_model.yaml#L308-L317)只引用 `CP-SEQUENCE.pair`。这说明候选关心连续写入，不表示原关联的其他三个档被删除。

<a id="validation"></a>

## 12　模型校验与接入自测

读入时先检查 YAML 写法、版本和字段结构，再按对象键解析所有引用。核对末级功能、端口、行为、必查组合和关联唯一性。来源、场景、检查、计数档和未决问题都要有用途；含专用调查场景的问题可以独立跟进。

用[完整示例](example/GenericBlock_model.yaml)核对读取结果：

- 3 个功能、3 条行为、3 项检查、4 个场景、2 个目标、5 项验证关联。
- 带场景的关联按 `(BEH, SCN)` 去重后有 4 对，与 4 项 `required` 完全一致。另一项 `excluded` 不产生关联。
- 4 个覆盖点共定义 8 个普通档，1 个交叉定义 4 个交叉档。这些是计划中的定义数量，不是运行次数或覆盖率。

模型通过校验，仍需[核对文档与原始依据](../Traceability/README.md#yaml-acceptance)，并[评审验证计划](../Verification/README.md#plan-review)。例如，模型可以确认引用的分档存在，却不能仅凭场景的文字判断输入能否命中该档。
