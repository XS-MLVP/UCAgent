
# DVSpec 交付字段速查

先看文件名，再看字段。**四个核心文件说明设计和验证要求；可选的评审附件说明这些要求从何而来、核对到了哪一步。** 评审附件不是仿真结果。交付方若增加自有字段，须同时提供名称、作用域、类型、取值、缺省语义和可追溯的依据，不能改变下表中已有字段的含义。

| 文件或标记 | 去哪里查 |
| --- | --- |
| `<DUT>_model.yaml` | [Model 字段表](../Model/README.md)和 [schema.yaml](../Model/schema.yaml)。根字段 `version: 10`；未支持的版本应停止读取，不猜测缺失字段 |
| `<DUT>_design_document_zh.md`、`<DUT>_verification_plan_zh.md`、`<DUT>_trace.md` | [标签与文内定位](#labels)。正文讲设计，计划讲判错与计数，索引双向查引用，不用表格顺序作主键 |
| `revision.yaml`（修订版） | [Traceability 的请求、变更范围、附件及摘要](../Traceability/README.md#revision)。`affected_testpoints` 是重验范围，不是失败列表 |
| `evidence/manifest.json`、端口表、接口定义、层次资料 | [采证清单](#evidence)。`schema_version` 只解释所在文件，不能跨文件比较 |
| `semantic_review.json`、`<DUT>_document_quality_review.md` | [源码复核](#review)。查某个结论依据哪段赋值、还有什么疑问 |
| `validation.json`、`SHA256SUMS` | [验收记录和统计](#validation)。查输入、工具版本、实查范围及未执行项 |

本页定义 DVSpec 的可选评审扩展。JSON 使用 UTF-8；`[]` 在字段路径中表示数组元素，`{名称}` 表示动态键。行号从 1 开始，范围包含首尾；摘要是原始字节的 SHA-256 小写十六进制。路径采用 `/`，相对交付根目录，清单中明确以证据目录为根的文件名除外。未采集不等于数值为零，未声明不等于可以忽略。

<a id="labels"></a>

## 1. 标签和文内定位

| 所在位置 | 含义及关联 |
| --- | --- |
| `L1:FEAT-*`、`L2:FEAT-*` 等 | 功能树从第 1 层起。`L数字:` 仅供阅读，真实键为 `FEAT-*`，父级由 `parent` 决定 |
| `SRC-*`、`BEH-*`、`BEH-*.方法名` | 原文位置、预期行为、行为下的具体 CHK。例：`BEH-CLEAR.zero`；只定位 BEH 不足以确定比较对象 |
| `TP-*`、`SCN-*`、Binding | 目标、场景、验证关联。唯一键为 `(TP, SCN 或 null, BEH.CHK)`。先解析关联自身的 `checked_ports`、`prerequisites`，缺省分别取 CHK、TP。分档不是主键 |
| `CP-*`、`CROSS-*`、`CP.BIN`、`CROSS.BIN` | 采样点、联合采样定义、各自的局部分档。例：`CP-DATA.high`。要求分档不等于已经命中 |
| `subject`、`pair`、`plans` | 候选对象、通用行为与场景的配对、已采纳的验证关联。`pair` 中的点分隔两种知识库键，不表示 CHK。`role` 区分 `direct` 直接比较、`indirect` 间接推断、`condition` 仅作条件；后两者看 `via`。详见[候选评审](../Model/README.md#yaml-candidate-review) |
| `E-*`、`E-REL-*` | 设计附录“证据索引”中的局部编号。列依次是编号、材料类型、路径和行段、提交或配置、所支持的具体结论。`E-REL-*` 是登记过的关联源码，按 `related_sources[].evidence_id` 查。其他后缀只是助记名，不表示证据等级。`E` 不能代替模型 `SRC`，应按文件、基线和行段核对两者 |
| `STATE-*` | 设计附录的公开状态或编码。按名称、进入条件、退出条件、复位行为、证据定位；不假定一个状态只对应一个寄存器 |
| `FIG-*`、图序号 | 图 ID 在设计内唯一，图序号仅作阅读顺序。在“图示依据”查图号与图名、条件及省略范围、关联 BEH 和证据 E。图中节点名、端口名不是新增模型 ID |
| `OPEN-*` | 待解问题。模型列问题、影响和解决办法；设计表 `Open` 正待确认、`Deferred` 有意延期但仍未解决、`Closed` 已有关闭依据。`OPEN-GENERATION-PARTIAL` 专指生成不完整。不得用已关闭项为当前缺口作解释 |
| 适用性与文档控制 | 软件映射、软件配置为 `Present` 有或 `None` 无；关键时序列 BEH 或 `None`，都须说明理由。文档 `Draft` 草稿、`Review` 待评审、`Frozen` 基线冻结；设计图数不含草图。均不表示芯片通过验证 |

标签区分大小写。E、STATE、FIG 使用大写字母或数字组成的连字符分段，在各自索引定义，不进入模型的全局 ID 表。`I-实例路径` 是层次扩展中的实例，不是输入方向 `I`。寄存器 `R/W/RW` 表示读、写或双向地址译码，字段 `RO/WO/RW` 表示只读、只写或读写；行为以位段、默认值、访问副作用及生效条件为准，不能从方向猜测。

`#ID` 跳到同名显式锚点；标题链接用于章节，`#L起行-L止行` 指向源文件。`overview`、`clock-reset`、`sources`、`reviews`、`exclusions` 分别定位概览、时钟复位、来源、候选和排除项。`connections-`、`port-` 后接名称的 UTF-8 十六进制，`review-` 后接对象的同类编码、连字符和 `pair`；`reviews-SRC-*` 汇总同源候选。这些仅用于导航。文末 `sha256:` 绑定模型字节；`dvspec-generated:` 标记自动投影，`dvspec-authored:` 标记可编辑正文，摘要覆盖末条标记前的内容（含模型绑定，不含分隔换行）。

`features` 和 `targets` 分别是功能和目标目录。[知识库配对表](verification_bindings.json)中的 `behavior` 与 `scenario` 拼成 `pair`，`name` 是建议名称，可选 `requires` 是适用条件。`fault`、`stimulus`、`sample`、`coverage`、`check` 依次提示潜在错误、激励、采样、分档和判错方法，均非本模块的正式判据。

**文档元数据**：设计或质量报告中的 `rtl2spec:` 注释是生产方附加的 JSON。`module`、`config`、`generation_status`、`rtl_sha256` 与采证清单一致，`source_baseline`（提供的输入）和 `xiangshan_commit`（生成的输入）二选一；`template_version` 是模板版本，`date` 是更新日期（YYYY-MM-DD）。`rtl2spec-related-sources:start/end` 和 `rtl2spec-acceptance:start/end` 标记关联源码表和自动验收段的边界，不是设计标签。报告的 `Pass` 仅指对应的文档检查通过。

**图源**：结构图 `mermaid` 中箭头表示连接，不表示固定拍数。`rtl-events` 的 `events[]` 每项是时刻或事件、对象、动作组成的三元组；非等间隔事件不换算周期。`wavedrom` 的 `signal[]` 中 `name` 是信号，`wave` 每格为 `0`、`1`、`x` 未知、`z` 高阻、`.` 延续、`-` 不判定或 `=` 总线值；`data` 依次给出各个 `=` 的值。`xiangshan-arch` 的 `module` 为目标，`regions[]` 为底图中高亮的架构区域，不证明实例接线。`rtl-sketch` 和 `sketches/` 表示待确认草图，按关联 OPEN 查缺失资料和验收条件。

昆明湖架构图的 `regions` 依读图顺序列 1–3 个不同区域：`bpu` 分支预测、`ftq` 取指目标队列、`icache` 指令缓存、`ifu` 取指、`ibuffer` 指令缓冲、`decode` 译码、`rename-dispatch` 重命名与派发、`rob` 重排序缓冲、`integer/float/vector` 整数、浮点、向量执行区、`lsq` 访存队列、`sbuffer` 已提交存储缓冲、`dcache` 数据缓存、`l2/l3` 二级或三级缓存。

<a id="evidence"></a>

## 2. 采证清单与端口

按编号访问的 [CSR 视图](../Model/README.md#yaml-csr-view)使用 `csr-视图名` 定位设计和计划，`csr-视图名-字段名` 定位计划中的字段，`csr-exclusions` 列出被排除的比较。`dvspec-csr:start/end` 标记设计附录中与模型逐字同步的区段。`reserved` 表示有依据的保留位。

生成 RTL 的清单含 `csr_sha256` 时，表示 `evidence/<DUT>.csr.sv` 的 SHA-256；该文件合并本配置的顶层、译码和读回实现，引用它时按合并后的行号定位。此时清单以 `signature` 绑定采证内容，与是否交付完整实例树无关。

`evidence/manifest.json` 的 `schema_version` 为整数：`2` 生成的顶层 RTL，`3` 用户提供的 RTL，`4` 带层次的生成 RTL。以下公共字段除注明外都应提供。

| 字段 | 含义与类型 |
| --- | --- |
| `module`、`config`、`generated_at` | 模块和配置名、采集时间（带时区的 ISO 8601 字符串） |
| `generation_status`、`command`、`generator_flags`、`tool_versions` | `success` 生成成功、`partial` 生成不完整、`provided` 外部提供；来源命令或描述、生成参数字符串数组、工具或平台名到版本描述的映射。命令只供查证，不应自动执行 |
| `rtl_source`、`rtl_sha256`、`preprocessed_sha256` | 原始 RTL 路径及摘要、预处理视图摘要。`3` 使用输入路径，`2/4` 使用证据目录下的文件名。`4` 的预处理摘要在 `modules[]`。以实际生效视图核对条件编译 |
| `port_count`、`port_counts`、`ports_file` | 顶层端口总数，按 `input`、`output`、`inout` 分列的数量，证据目录下 CSV 文件名；计端口，不计位数 |
| `related_sources[]` | 关联源码数组。`evidence_id` 关联 E；`module` 为关联模块或输入文件名，`path` 为路径，`line` 为定位起行，`sha256` 为文件摘要。不代表整份文件支持所有结论 |
| `interface_definition`（可选） | 接口约定文件的 `path` 与 `sha256`。它是用户声明，不是实现已满足声明的证据 |
| `initial_specifications`（可选） | 初始资料的 `index_sha256` 绑定输入清单，`intent_sha256` 绑定独立来源盘点。均为对应文件字节的 SHA-256；不是对原文正确性的认定 |
| `source_state`（2、4） | `commit` 为工程提交，与 `xiangshan_commit` 对应；`submodules` 为子模块状态文本。`2` 的 `defines` 为预处理宏定义 |
| `source_state`（3） | `input_root` 输入根目录，`files[]` 列 `path`、字节数 `size` 和 `sha256`，`digest` 为输入集合摘要，与 `source_baseline` 一致 |
| `compilation`、`source_map_sha256`（3） | `files` 为顺序编译文件，`include_dirs` 为头文件目录，`defines` 为宏名值映射，`parameters` 为参数覆盖。`source_map.json` 是逐行数组，第 n 项的 `path`、`line` 定位预处理第 n 行的原文；其摘要为 `source_map_sha256` |

**初始资料附件（可选）**：`initial-spec/index.json` 的 `files[]` 按输入顺序记录每份资料。`input` 是原始相对路径，`input_sha256` 是原文件摘要；`kind` 为 `spec`（需求）、`standard`（标准）或 `reference`（背景）。`status` 为 `text`（可读文字）、`empty`（无非空白文字）或 `unreadable`（无法提取文字）。只有 `text` 有 `path` 和 `sha256`，分别指向 UTF-8 文字快照 `initial-spec/001.txt` 等及其摘要。编号从 1 开始，至少三位，跳过的输入仍占编号。定位引用时按快照行号，不按原件字节位置。

`spec-review/intent.yaml` 只含 `sources`，复用[模型 SRC 字段](../Model/README.md#yaml-source)。无可读文字时可为 `{}`。片段可降为 `reference`，不能把背景升为要求。对照实现后保留原 SRC，差异用模型 `issues` 表达。轻量包可只保留模型内的引用，不附原文。

**端口表**：`ports.csv` 和子模块对应表中，`index` 从 0 开始，`name` 为精确名，`direction` 为 `input/output/inout`（设计表 `I/O/IO`），`range` 为打包范围，`width` 为单个元素位宽。扩展列 `packed_dimensions`、`unpacked_dimensions` 表示打包、非打包维度，`unpacked_range` 为非打包范围，空范围表示无该维度；`type` 为类型，`canonical_type` 为解析后的类型，`signedness` 取 `signed`（有符号）或 `unsigned`（无符号）。`source_line` 至 `source_end_line` 定位声明，`header_line` 至 `header_end_line` 定位端口头。核对端口用途和时钟域时，应查设计附录的“端口明细”。

**接口约定**：`module` 下的 `interfaces[]` 以 `name` 标识接口，`purpose` 可说明用途，`kind=standard` 要求 `protocol` 和 `version`，`custom` 不带这两项。`peer` 是对端及职责，`clock`、`reset` 是采样和复位约定，`rules[]` 是交互规则。`ports[]` 的 `name/shape/role` 表示端口名、方向与位宽、职责。可选 `attributes` 中 `active_state=high/low/not_applicable` 表示有效电平；`synchronous_to` 为时钟与边沿、`asynchronous` 异步或 `none` 无；`registered=yes/no/not_applicable` 表示是否直接寄存；`exists_when` 为引出条件或 `always`；`power_domain` 为电源域。省略表示未声明。

设计附录若有接口规则表，前七列为逻辑接口、类型、协议与版本、对端、时钟、复位、单条规则；信号属性表前五列为逻辑接口、端口名、属性名、值、来源（`用户定义` 或 `RTL`）。两表末列是核对结论，格式为 `E-编号：具体观察` 或 `OPEN-编号：待确认的差异`，不能把用户约定写成已观察到的事实。

**层次扩展（4）**：`max_depth` 是相对顶层最大采集深度，`max_modules` 限不同模块定义数，`depth_truncated_modules` 列到达深度边界且未继续展开的模块。`scala_map` 为显式类名和文件映射，`signature` 是采集方的本地校验凭据，不是通用数字签名。

- `modules[]`：`rtl_name` 为模块定义名，`depth` 为最浅实例深度（顶层 0），`rtl_source`、`rtl_sha256`、`preprocessed_sha256`、`ports_file`、`ports_sha256`、`port_count` 是该定义的文件、摘要和端口数。`scala.status` 为 `explicit` 显式、`exact` 同名、`suffix_candidate` 去数字后缀的候选或 `unresolved` 未定位；`class/path/line/sha256` 标明源码类、路径、起行和文件摘要。未定位时为 `null`，可列 `candidates` 备查。
- `instances[]`：`id` 为 `I-` 加相对实例路径；`parent`、`parent_path` 是父模块名和父实例路径，`name`、`path` 是子实例名和完整路径，`rtl_name` 是子模块定义名，`depth` 是该实例深度，`start_line/end_line` 定位父模块中的实例。相同模块名不表示同一实例。
- `fmagent_handoff`、`fmagent_ports_summary` 指向层次与端口摘要文件，`fmagent_handoff_sha256`、`fmagent_ports_summary_sha256` 是各自的文件摘要，`fmagent_ports_summary_version` 为摘要格式版本。层次文件 `schema_version: 1` 的 `root_module` 即顶层；`config`、深度限制、截断列表和 `modules` 同上（省略 RTL 和端口文件摘要列）。`edges[]` 用 `parent_rtl/child_rtl`、`instance_name/instance_path`、`depth`、`start_line/end_line` 描述实例边。端口摘要的 `pattern` 是按编号折叠的同类端口，`count` 是实有个数，`sparse` 表示编号组合有空缺，不能按最大编号补齐。

<a id="review"></a>

## 3. 源码复核

`semantic_review.json` 的 `schema_version: 5`。质量报告是本记录的阅读摘要：输入基线、发现、局部事实统计、未决项和未执行范围。报告中 `Document references` 是引用该证据的文档与行号，不是测试结果。

| 路径 | 含义与取值 |
| --- | --- |
| `baseline` | `module` 和 `config` 标识对象；`document_sha256`、`verification_plan_sha256`、`manifest_sha256` 分别绑定设计、计划、采证清单；`model_files` 为模型和索引文件名到摘要的映射，`sources` 为已登记路径到摘要的映射；`behavior_fingerprints` 为 BEH 到复核上下文指纹的映射。可选 `signature` 供生产方校验来源 |
| `behaviors[]` | 每个 BEH 一项，`id` 是 BEH，`fingerprint` 对应基线指纹。`fact_status=asserted` 表示至少一条局部赋值可核对；`no_deterministic_fact` 要求 `facts: []` 和含一个未关闭 OPEN 的具体 `fact_reason`。`pending` 仅为草稿 |
| `facts[]` | `kind=assignment`；`lhs`、`rhs` 是原始左右表达式，`operator` 是 `=` 或 `<=`，`process` 为 `continuous/always/always_ff/always_comb/always_latch`。`event` 是完整事件表达式，无显式事件填 `null`；`guards[]` 由外向内记录 `condition` 表达式与 `branch=then/else`。不可省略复位沿或反向分支 |
| `facts[].supports` | 非空、不重复的用途数组：`trigger` 触发、`data` 数据或状态更新、`timing` 采样时序（须有显式事件）、`cancellation` 取消或屏蔽、`reset` 复位。用途是评审者对这条赋值的解释，不证明整条行为。例如写回指针锁存只支持 `data`，不能据此宣称撤销条件正确 |
| `checks` | 每个行为必须各有七项：`acceptance` 接受与完成、`storage_backpressure` 存储与背压、`bypass` 旁路、`configuration` 配置、`reset_recovery` 复位及恢复、`assumptions` 环境责任、`verification_plan` 计划与行为一致性。它们是审阅维度，不是模型中的 CHK |
| `checks.{维度}` | `status` 取 `reviewed` 已核对、`not_applicable` 不适用或 `open` 有缺口；`conclusion` 说明结论或理由。仅 `open` 须用 `open_id` 指向 `Open/Deferred`。`verification_plan.bindings[]` 列 `target` 与对应关联的 `scenario/check/bins/coverage_issues`，缺省同模型，并显式列出解析后的 `checked_ports` 和 `prerequisites`（未知为 `null`） |
| `evidence[]` | 每条赋值、每个审阅维度都要有来源。每项含 `path`、`start_line`、`end_line`，每段 1–100 行。赋值须完整落在所引 RTL 行段；同一行为的来源须能对照设计证据和模型依据 |
| `states[]`（可选） | 仅在核验公开状态时使用；`baseline.state_fingerprint` 绑定状态表及关联记录，`state_reset_port` 指定复位信号。每项 `id` 为 STATE；`register` 为寄存器名时 `reset` 取 `none` 无复位或 `{fact: 赋值事实}`（用途含 `reset`）；无法一一对应时 `register: null`、`reset: {open: OPEN编号}` |

<a id="validation"></a>

## 4. 验收记录和统计

`validation.json` 的 `schema_version: 2`。`module` 和 `config` 标识对象，`workflow` 记录生产流程名，`plugin_version`、`template_version`、`model_version` 分别为工具版本、模板版本和模型格式整数；`tool_sha256` 按组件名记录代码快照摘要，`completed_at` 为带时区的完成时间。`artifact_sha256` 是相对该记录所在目录的已验收文件到摘要的映射。专家包另有 `SHA256SUMS`，每行是摘要、两个空格及包内路径，不包含清单自身。

`checks.ok=true`、`phase=final` 仅说明文档通过指定检查；`warnings` 是最多十条提醒，不能代替明细。`semantic_proof` 语义证明、`simulation` 仿真、`formal` 形式验证、`coverage` 覆盖采集均为 `Unrun`（未运行）。不要将其读成通过、失败或覆盖率为零。

以下字段都在 `checks` 下。`count` 是对应项总数，`examples` 仅为有限样例，不能据其长度反推总数。

| 路径 | 含义与统计口径 |
| --- | --- |
| `extraction` | `view` 为预处理视图，`status` 取 `matched` 有候选、`no_match` 未匹配、`partial` 部分输出跳过、`failed` 提取失败。`assignment_count` 为支持的局部赋值条数，`candidate_count` 为候选数。失败时两者为 `null` 并给 `reason`；成功扫描时 `skipped_count` 及 `first_skipped` 为跳过数和前五个输出 |
| `extraction.instance_outputs` | 扫描成功时，`resolved` 和 `unresolved` 分别统计能定位到子模块局部输出赋值、以及追踪中断的连接路径。仅含一层显式命名直连或经一次简单连线的顶层输出，按路径计而非端口去重。未定位方向时不认定为驱动；未出现的路径不表示不存在 |
| `extraction.csr` | 识别到编号候选时提供。`candidates` 为选择信号与编号的组合数；`views` 是访问视图数；`excluded` 是排除的编号数；`fields` 是字段总数；`unchecked_fields` 是有理由不单独检查的字段数。计数不是实测覆盖率 |
| `specification_review`（可选） | `files` 按 `text/empty/unreadable` 计输入文件数；`sources` 按 `spec/standard/reference` 计初始 SRC 数；`issues` 按 `question/conflict/unspecified` 计未决问题数，包括引用初始资料的疑问、全部规格冲突和全部规格未说明项。计数均为非负整数，不代表符合性或覆盖率 |
| `planning.status` | `partial` 表示有未比较输出、行为级缺口、未确定前提、未决问题或无检查行为；`accounted` 表示这些盘点项已交代，不证明设计完整或覆盖达标 |
| `planning.ports`、`related_ports`、`excluded_ports`、`issue_only_ports` | 全部顶层端口数、关联行为的端口数、有理由排除的端口数、仅关联问题的端口统计。全部按精确端口名去重 |
| `planning.in_scope_outputs`、`checked_outputs`、`unchecked_outputs` | 范围内输出和双向端口总数、至少一次被关联的有效 `checked_ports` 直接比较的端口数、两者之差。不是实际执行次数 |
| `planning.unchecked_group_count`、`unchecked_by_group`、`unchecked_by_behavior` | 存在遗漏的接口组总数、按组列未比较端口、按行为列关联却未比较的输出（`behavior`、`count`、`examples`）。其他行为比较过同一输出不能填补本行为缺口 |
| `planning.checks_without_outputs`、`behaviors_without_checks`、`implementation_only`、`issues` | 不直接比较顶层输出的方法、没有方法的行为、无独立规格或标准依据的行为、未决问题。内部观测不自动算作比较顶层输出 |
| `planning.testpoints`、`unspecified_prerequisites`、`internal_observation`、`integration`、`environment_required` | 目标总数及至少一项关联分别有下列情况的目标统计：前提未知、须内部观测、须联调、需对端环境。先解析关联覆盖值，同一目标可进入多类 |
| `unchecked_families` | 有遗漏的重复输出族，按数字段替换为 `*` 的 `pattern` 和端口 `shape` 分组。`total` 范围内成员数、`unchecked` 未比较数、`examples` 端口样例。命名相似不等于协议相同 |
| `source_review` | `behaviors` 总行为数，`asserted` 有局部赋值的行为数，`no_deterministic_fact` 无可核对赋值的行为数。`local_assignments` 是事实记录条数；`supports` 按用途计条数，一条可计多类。`open_count` 是未关闭的复核维度数，`first_open[]` 列出前八项 `behavior/aspect/issue`，不是独立问题数 |

实例路径样例含 `subject` 顶层输出、`module` 子模块定义、`instance` 实例名、`port` 子模块端口、`line` 顶层连接行；经中间网线时还给 `wire` 和 `assign_line`。定位后 `path` 指向子模块视图，`count` 是局部赋值数，`assignments` 至多列两条，带 `start_line/end_line` 及与事实相同的表达式、过程、事件和分支字段，尚未赋予 `supports`。断点 `reason` 为 `missing_module` 缺子模块视图、`unsupported_module` 无法解析模块、`specialized_instance` 参数特化或实例数组、`no_local_assignment` 未找到可用赋值。断点不能替代 OPEN 或作为行为结论。
