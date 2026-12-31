
# 建立 DVSpec 模型并生成计划与索引

本阶段只编辑 `{OUT}/{DUT}_model.yaml`（`version` 为整数 `10`）。它记录设计依据、使用方式和验证计划，不写测试代码、运行结果或签核结论。

若检查提示 `U+FFFD`，按字段位置从原文恢复丢失的文字，不能只删除乱码或把它带入评审结论。

字段定义以 DVSpec 为准。若可用，调用 `ReadDVSpec(document='Model')` 查询字段，`ReadDVSpec(document='Traceability')` 查询引用关系，按 `next_start` 续读。也可直接对照本指南的完整示例，用本阶段的模型生成操作检查填写结果。示例和知识库都不能替代本次 DUT 的证据。

文件用 UTF-8，根节点采用块映射，顶层字段分行写。只写一份 YAML 文档，不用重复键、锚点、别名、合并键或显式标签。键和文本值若像数字、日期、`null`、`on`、`off` 等，须加引号；整数用十进制，不加引号。比如 `value: '01'` 是位串，`value: 1` 是整数。

## 采证和起草

有 `spec-review/intent.yaml` 时先按 `guide_doc/initial_specifications.md` 对照初始规格与实现，保留已登记的 SRC。没有独立规格时仍按实际实现建模。

1. 通用 RTL 放在 `inputs/{DUT}/`，参数以 `rtl2spec.json` 为准，见 `guide_doc/generic_generation_guide.md`；香山源码在 `third_party/XiangShan/`。读取用户提供的接口分组、规格、实际 RTL 和本次配置，不默认某条通用规则适用。
2. 每次 `RTL2SpecCommand` 都传本阶段的模块和配置。通用 RTL 用 `generic_evidence`、`generic_related_sources`（按需）、`generic_ports`、`generic_model_init`、`generic_model_render`；香山用 `evidence`、`related_sources`（按需）、`ports`、`model_init`、`model_render`。通用附加来源在 `related_files` 填相对输入目录路径，香山在 `related_modules` 填 Scala 名称。先登记再引用。
3. 初始化只补缺失的 YAML。保留本次模块、配置、源版本、RTL 摘要和全部端口名称与 `shape`。不能只填骨架或复制示例证据。
4. 从上游到下游讲清用途。按功能归类，写清触发、预期、何时生效、接口和数据流。先核实每条预期的来源，有分歧时列出两方依据，关联 `OPEN-*`。
5. 列出每条规则可能独立出错的情况。可用 `knowledge` 查询主题和场景，或用 `generic_instantiate` / `instantiate` 对照角色映射起草。逐项核实场景合法性，不能由候选推导执行结果。不能映射时直接据实填写。

先看 `extraction.status`。`matched` 有候选；`no_match` 只是没匹配到已知模式；`partial` 核查跳过的输出；`failed` 表示分析失败，数量未知，按 `reason` 处理并记录限制。`assignment_count` 是可解析的赋值条数，不是已证明的行为数。通用 RTL 用实际编译配置，香山用 `SYNTHESIS` 视图，均查 `{OUT}/evidence/{DUT}.preprocessed.sv`。香山视图保留原始行号，不用于推断仿真初始化行为。与原始 RTL 摘要不同时单独登记活动逻辑的 `SRC`。

## 盘点按编号访问的 CSR

先区分指令中的 12 位 CSR 编号和 MMIO 字节偏移。前者看 `extraction.csr`，对照 `path` 中的实际译码。香山使用本次生成的 `{OUT}/evidence/{DUT}.csr.sv`，通用输入使用 `{DUT}.preprocessed.sv`。`candidates` 是去重后的选择信号与编号组合数，**不是寄存器数**。清单只识别部分命名下的整信号常量比较和普通 case。比较可能仅用于权限过滤；掩码、位切片、间接窗口、别名、动态索引仍应人工核对。确认存在却未识别时停止交付，报告遗漏路径和行号，不要改成 MMIO 或以 OPEN 代替整张表。

1. 新骨架按候选预填 `csr_views`、译码位置和部分命名读回位段。逐项替换临时键，合并相同 SRC，补 `basis`。沿解码、写使能、返回多路器和特权检查核实真实名称、宽度与权限；同号不同模式分视图。被证实不形成寄存器的比较才可移入 `csr_exclusions`，保留 `selector`、`number`、`decode`，另填 `reason`。不能直接删候选。
2. 字段覆盖整个位宽。`high`、`low` 含两端；保留位也要有依据，未知位不能当保留位。已提取的读回位段不得跨段合并，`source` 覆盖其读回行；继续查复位、写掩码和硬件优先级。`reset` 为无符号整数、`no_storage`、`no_reset` 或已登记的 `OPEN-*`。不要把读零等同于复位清零。
3. 从字段反查 TP：`checks` 引用已绑定的 `BEH.CHK`，可复用整字检查；确实不单独验证的字段改填 `exclusion` 并给理由。按需覆盖权限、读写副作用、自动更新与同时写冲突。完成后重新生成计划，核对 `extraction.csr` 的排除数。

示例见本文的[编号型 CSR 视图](#编号型-csr-视图)。

## 先查已有定义，再给标签命名

- `FEAT`、`SRC`、`BEH`、`TP`、`SCN`、`CP`、`CROSS`、`OPEN` 的 ID 在本模型内唯一。按 `TYPE-DOMAIN-OBJECT-MEANING` 取名，片段只用大写字母和数字，用单个短横线连接。小模块可省略不必要的层次，如 `CP-RESET`。同名操作分属不同通道时写明实际对象，如 `CP-DMA-CH0-LATENCY`、`CP-DMA-CH1-LATENCY`。不要用行号、临时序号或整条 RTL 路径区分。
- `CHK` 和 `BIN` 分别代表检查与分档的局部名，只在所属对象内唯一。`BEH.CHK`、`CP.BIN`、`CROSS.BIN` 的实际引用如 `BEH-CLEAR.zero`、`CP-RESET.asserted`、`CROSS-CMD.both`。共用的定义只写一次，改名后核对所有关联、交叉、评审和问题引用。

## 登记和复用来源

每个 `SRC-*` 只定位一个文件中的一组原文。先查 `sources`，同一文件、同一版本、完全相同的行段只登记一次。按原文职责取名，例如 `SRC-WRITE`。`basis` 概括原文事实，不为不同结论复制来源。行为、覆盖点、交叉、分档、评审和问题可在各自的 `sources` 数组中引用它。依据跨文件时引用多个 ID。

- 从 `{OUT}/evidence/manifest.json` 核对登记路径 `path` 和文件摘要 `sha256`。优先用原文件，不要再为相同的采证副本取名。预处理改变了内容时，使用所引用版本的路径、摘要和行号。
- `ranges` 按行号递增，每段为 `[起始行, 结束行]`，从 1 开始，含首尾。单行写 `[[15, 15]]`，多段可写 `[[8, 9], [11, 16]]`。合并相邻或重叠区间，不要把中间未引用的行算进去。不同来源可部分重叠，不能只为换名而增删无关行。
- `kind` 用 `implementation` 表示实现源码，`spec` 表示独立规格，`standard` 表示本配置明确采用的标准条款（在 `basis` 说明版本和适用条件），`reference` 表示背景资料。仅有背景资料时，不得据此确定预期、排除分档或判定候选适用性；用 `OPEN-*` 记录待核实的问题。
- 只有 RTL 时，把能确认的实现行为关联到 `implementation`，不能把按 RTL 整理的说明作为独立规格。无法确认的要求登记 `OPEN-*`，例如没有响应期限依据时，不编造超时判据或末拍档。
- 文字资料只引用已登记的 UTF-8 文件（`.md`、`.txt`、`.rst`）。可用 `locator` 补充章节名、表号或条款号，须逐字出现在引用行内。例如标题在第 3 行、规则在第 9–10 行，可写 `{ranges: [[3, 3], [9, 10]], locator: 4.2 复位优先级}`。网页地址或 PDF 页码不能替代已登记的原文。香山的 `related_sources` 只登记 Scala 来源。

## 先盘点功能，再定验证目标

1. `features` 用稳定的 `FEAT-*` 作键，`title` 写中文功能名。子功能用 `parent` 引用直接上级，不能成环。验证计划按 `parent` 显示层级，如 `L2:FEAT-RESET`；YAML 的键和引用只写 `FEAT-RESET`。每条行为用 `feature` 指向一个直接所属功能。末级功能没有可确认行为时，在功能的 `issues` 引用至少一个带 `sources` 的 `OPEN-*`，不要杜撰行为。
2. 对照 `scope` 中的文件和位置预览查完整输入，预览各限十项。把登记文字的每个非空行、顶层赋值、初始化和实例连接所在行，经 `SRC` 落到行为或未决问题的 `sources`。通用 RTL 可用预处理位置或对应的原始位置；香山查本次顶层 RTL。逐项复核分支、条件、子模块内部和 Scala 意图，不能把位置有引用当成功能已列全。不要用整文件宽泛引用掩盖缺口。
3. 每个顶层端口须在相关行为的 `ports` 中出现。用途不明时在相关 `OPEN` 中填写 `ports` 和非空 `sources`。范围外的资料、逻辑或未用端口写在顶层 `scope_exclusions` 数组，每项给非空 `sources`、`reason` 和可选 `ports`，如 `{sources: [SRC-RESERVED], ports: [reserved], reason: 本配置未接入调试通道，保留输入不参与任何运算。}`。不能重复排除或排除行为、问题已引用的端口。每个规格或标准来源都须有去向；仅被覆盖项或候选引用不算完成功能盘点。

## 先核实适用性，再写预期

先看 `extraction.instance_outputs` 的 `resolved` 和 `unresolved` 样例。沿顶层连接行、可选网线和子模块赋值查证；`missing_module` 表示未采集子模块，不能把实例端口当作驱动证明。若缺口影响判断，登记 `OPEN-*`。

初始化给出 `candidate_count` 和前十项的赋值位置、待核对条件、典型错误和覆盖建议，新骨架的 `reviews` 列全自动候选。识别范围包括部分顶层上升沿赋值（使能直写、优先分支、两路相与后采入、加减一、按当前值转移）和简单的连续赋值 `sel ? a : b`。常数清零不一定是复位，两路相与不一定是握手。`candidate_groups` 还按接收端名称、选择信号、时钟和条件汇总全部组合选择候选，`fields[].branches` 按真、假列出两个来源。按每个字段核对两支的选择条件、输出有效性与实际采样时刻；内部信号不一定能直接驱动或观测。

复核时不能删除匹配项。按 `subject`（被写输出）和 `pair`（知识库中真实的 `behavior.scenario`）分别处理；可为其他功能手动补充配对。同一对象同一配对只记一次。每项都填 `basis` 和非空 `sources`，自动项至少引用覆盖该赋值行的实现来源，使用采证视图或对应原文件行。

- `applicable`：填非空 `plans` 数组，每项写 `target`、`check` 及对应 `scenario`。同一三元键只列一次，不同场景分别引用，在 `basis` 说明覆盖哪一支。`role: direct` 要求该项实际比较 `subject`，不填 `via`。`indirect` 必须用 `via` 说明经哪个输出或内部观测、何时、怎样推断；`condition` 用 `via` 说明如何触发或限定采样。后两者不直接比较该字段。若该关联有覆盖要求，从中至少选一项与候选相关的分档或待定问题，分别列入 该项的 `bins`、`coverage_issues`，不得跨关联拼接。例如连续写入只需引用 `CP-SEQUENCE.pair`，不必重复数据范围档。检查所属行为必须涉及自动候选所指输出。匹配只表示计划已关联。
- `excluded`：说明该配置或协议为何不适用，不填 `plans`、`issue`。没有测到、没有相应信号名或未匹配模板不是依据。
- `unknown`：填 `issue` 指向 `OPEN-*`，不填 `plans`。列出缺失信息及解决办法，不能用排除替代未知。

用 `knowledge` 的 `knowledge_id` 查 `transaction`（乱序、期限、撤销后复用）、`counter`、`priority`、`fifo`、`fsm`、`configuration`、`power` 等适用主题。先核实 `applies_when`、`confirm` 与 `requires`，再用 `fault` 追问会漏掉什么错误，按 `stimulus`、`sample`、`coverage` 和 `check` 细化场景、采样事件、分档与判据。这些是知识库提示，不是待复制的模型字段。核查没有自动匹配的内部状态、变长流水线和专项要求。

`OPEN-*` 默认是普通疑问。相同配置、前态和触发条件下有明确相反结论时，填 `kind: conflict` 并用 `sources` 分别引用独立规格（含适用标准）与实现。只看到实现路径、缺乏规格说明时用 `kind: unspecified`，至少引用实现，说明查阅范围。若尚不能判对错，可在问题中同时填 `sources`、`scenario`、`observe`：引用专门的 `SCN-*` 记录合法前提和操作，说明观察时刻与对象。此场景不进入目标，也不要求虚构行为或检查。已知规则受影响时在行为的 `issues` 中反向引用问题。

## 独立评审行为与场景

确定前提 `given` 和按时间排列的 `steps`，再对照规格、分支条件、知识库提示及人工补充的风险，**先写 `scenario_reviews`，后写 `bindings`**。知识库的 `pair` 是通用提示，不是模块自己的行为和场景 ID。

- 顶层 `scenario_reviews` 是必填数组。每对 `behavior`（`BEH-*`）和 `scenario`（`SCN-*`）只评审一次，用 `basis` 解释原因。`decision` 选 `required`（必查）、`excluded`（不适用）或 `unknown`（待确认）。仅 `unknown` 必填 `issue` 指向 `OPEN-*`；若该问题有调查场景，须与本项一致。
- 每个 `required` 至少有一项关联在相同场景引用该行为的检查。反过来，每项带场景的关联也须有对应的 `required`。不适用或待确认的组合不能安排检查。形式化和审阅可以不指定场景，这种安排不抵扣必查组合。没有要评审的组合时填 `[]`。
- 不要求穷举所有组合，也不从现有目标倒推必查项。先按功能查哪些情形未评审，再按目标核对检查和各档能否触发。一个目标可跨功能，只在 `testpoints` 下填写 `bindings`，不在关联中重复写功能或行为。

## 从接口反查计划

1. 对照 `scope.output_families` 和完整端口表，独立检查各功能、模式、通道、并发、异常、取消和恢复。数字下标归组仅是线索，不说明通道等价。大段源码可用于盘点，关键判据另给可直接核对的分支或赋值位置。
2. `BEH.ports` 包含关联信号；`checks` 的 `checked_ports` 仅填真正比较的输出或双向端口，不把触发条件当结果。`TP.prerequisites` 指明 `scope`（`module` 或 `integration`）及 `observation`（`ports` 或 `internal`）。每项 `bindings[]` 默认继承检查的 `checked_ports` 和目标的 `prerequisites`。场景只比较部分端口时，在该关联填不重复、非空的子集；前提不同时填写完整前提对象，不与目标合并。内部观测列 `internal_signals`，联调列 `environment`；约束写 `assumptions`。无法确认时关联 `BEH.issues`，不猜测内部路径或超时。
3. 渲染后看 `planning.unchecked_by_group`、`unchecked_families` 和 `planning.unspecified_prerequisites`。还要看 `planning.unchecked_by_behavior`：写入时比较了数据输出，不代表复位时也检查了它。对照输入复查，按功能补判据或登记具体 `OPEN`。若输出只用作采样条件，不要为消除提示把它填进 `checked_ports`。摘要只列部分例子，不能把计划当覆盖结果。

## 设计文档：写给第一次接入模块的人

先填完整的行为、端口和依据，再决定哪些需要展开。正文按“概览 → 功能说明 → 接口描述、时钟与复位”组织。不要把分析清单、证据 ID、路径、行号、摘要或验证进度写进叙述，也不要手填 Markdown 链接。

- `overview` 从一个具体问题讲起，交代上下游、模块解决什么、适用配置和边界。香山模块说明所在子系统和分工，不能从名字猜测系统位置。`terms` 按需用“中文名（英文或缩写）”映射到通俗解释，简单模块可留 `{}`。
- `features` 按一笔操作经过的顺序组织同级组件。`summary` 先讲职责和关键限制；`highlights` 按阅读顺序引用本功能直接拥有的重点行为，至多八条，无需展开时写 `[]`。优先保留正常操作、冲突优先级和时序边界。验证计划始终包含全部行为。
- 组件的 `flow` 用一笔实际输入讲清交接、等待或取消，以及结果何时可用；与行为内精确的局部 `flow` 分工，不再逐项重复表格。`clock_reset` 交代时钟、复位和首次有效操作，组合模块说明稳定条件。
- `connections` 的键与 `ports` 中的 `group` 逐组对应，每组一句话说明谁驱动、谁接收、如何配合。概览、组件说明、数据流和接线文字中直接使用准确 RTL 端口名，保证读者能按端口名查到 YAML 定义。精确位宽、时钟域、来源等即使正文不展开也必须写全。

## 有在途请求时怎样写 transaction

若需跟踪接受后的完成、顺序或撤销，在相应 `behaviors` 条目中填 `transaction`。单拍寄存器不必填。先核实以下约定，再为乱序、等待、复位和撤销分别选择合法场景。时序或判据缺证时登记 `OPEN-*`，不要猜期限。

- `clock` 为单比特时钟，`edge` 选 `posedge` 或 `negedge`；`accept`、`complete` 分别写接受和交付条件，不用请求或内部执行完成替代握手。`ports` 列出相关端口，包括时钟和标识。跨时钟分开写各域规则，另说明同步和配对，不直接相减两域拍数。
- `order` 选 `in_order`、`per_id`（同号按序）或 `out_of_order`。`match` 用 `fifo`（仅全局按序）、`id` 或 `reference`（参考模型）。仅 `id` 写 `request_keys` 和 `response_keys`，按顺序列出非空、逐对等宽、各侧不重复的端口名。`correlation` 说明同号在途、复用与迟到响应的判法。
- `latency.min_cycles` 是最早完成拍，接受当拍算 0；可选 `max_cycles` 是含端点的最晚完成拍。`assumptions` 说明环境前提及哪些等待计时。无明确上限则省略上限，仿真停止时仍在途不能当作通过或擅判超时。
- 有撤销时写 `cancel.when` 和 `cancel.effect`，交代对哪些请求生效、同拍优先级及残留响应处理。`progress_check` 写本行为 `checks` 中的局部方法名，必须从接受事件跟踪未完成项，不能只在有响应时检查。逐项用 Binding 关联实际检查。

例如按序返回的接口可在行为中写 `transaction: {clock: clk, edge: posedge, accept: req_valid && req_ready, complete: rsp_valid && rsp_ready, order: in_order, match: fifo, correlation: 逐笔取最早未交付项，一笔只取一次, latency: {min_cycles: 1, max_cycles: 4, assumptions: 对端持续就绪，期间不复位}, progress_check: deadline}`。另在本行为的 `checks.deadline` 写明每个上升沿核对在途项，处理第 4 拍的合法交付后仍欠响应才判超时。

## 根据风险选择功能覆盖

先找候选，再核实采样规则，最后选档并关联目标：

- 初始化时，`coverage_candidates` 按时钟汇总全部候选的顶层操作数及内部选择信号；组合稳定只是建议。内部选择信号的 `shape` 为 `null`，先核实位宽、合法触发与可观测性。沿 `questions` 的 `subject` 和 `pair` 查 `candidates` 中的原文位置、`sample`（采样建议）、`fault` 和 `coverage`。`shape` 只说明端口方向和位宽。候选不是必建的覆盖点，不把整条候选写进模型。另查内部状态、参数、协议边界、交叉和跨拍情况。
- 每个 `CP-*` 和 `CROSS-*` 都必须填 `rationale`，解释漏测风险和分档理由。用 `sources` 引用 `SRC-*`，或用 `behaviors` 引用 `BEH-*`，也可以两者都填。两个数组至少一个非空，每个数组内不得重复。沿行为回查原文，不能只靠背景资料、知识库或目标名称。`points` 说明组合维度，不代替交叉的依据。
- 按真实采样事件、有效条件和测量对象合并同义候选。不要照抄时钟沿：例如要测相邻两次接收，就把接收事件作为 `sample`。计数档沿用所属覆盖点或交叉的依据，特有的边界或条件可在档内用 `sources` 补充原文，不填 `reason`。档内来源不能只有背景资料。没有上限依据时不编造末拍，统计条件未定时在 `coverage_issues` 中引用相应问题。

只为需要区分的情况建档。单次取值或连续变化放在 `coverpoints`，同一事件上多个点的组合放在 `crosses`。两处的 `bins` 都是按分档名组织的定义表，验证关联里的 `bins` 则是引用这些定义的数组。验证计划根据 `match.kind` 显示分档类型，根据 `steps` 显示时序档的步骤类型，根据 `combinations` 展示交叉档。`label` 用短语概括这档代表的取值、变化或组合，不重复类型名或添加类型标签。不用的集合保留 `{}`。按以下顺序填写：

1. 每个 `CP-*` 定义一档或多档，所有档共用采样事件 `sample`、统计对象 `expression` 和可选的样本有效条件 `iff`。同一测量只需细分取值时拆档；要分别统计提出和接受请求时的数据，则另建点。不要把检查是否通过当作采样条件。每个 `bins` 键以小写字母开头，后接小写字母、数字或下划线。`label` 给读者看，`match` 定义命中条件。
2. 按下表选 `match.kind`。同点单次取值不可重叠，整数和字符串不混作同一个值。时序档不得重复；同一场景内连续采样，点的 `iff` 不成立就中断，最后一步判断可选的 `guard`。明确是连续时钟沿还是连续事务。
3. 每个 `CROSS-*` 下至少定义一个交叉档。`points` 按顺序列至少两个不同的 `CP-*`，各点 `sample` 文本须一致。例如两个点都在每个 `clock` 上升沿采样，只能组合取自同一个上升沿的值。核实实际采样事件，不要为了交叉而把不同时刻写成相同文字。各点和交叉自身的 `iff` 同时满足才统计，时序档以末步参与。每个交叉档写 `label` 和 `combinations`，每个内层数组按维度顺序各引用一个可计数的 `CP.BIN`，同一交叉内组合不可重复。
4. `mode: full` 列齐各轴可计数档的全部组合，每个计数档只放一个组合；逐项核实不可达或被禁止的组合。`mode: selective` 必填 `scope` 说明选择范围和理由，未选不等于非法或已覆盖。只要求任一组合时才把多个组合放在同一档，共用次数门槛；要求各自出现就拆档。
5. 普通档和交叉档默认 `policy: cover`，填正整数 `at_least`。不纳入目标用 `ignore`，禁止出现、遇到应报告用 `illegal`。这两类必须填 `reason` 和非空 `sources` 引用真实 `SRC-*`，不得写 `at_least`、用作交叉维度的成员或目标。未知可达性不能作为排除依据，关联 `OPEN-*`；非法输入的响应要求另写行为和检查。

| `kind` | 其余字段及含义 |
| --- | --- |
| `value` | `value` 为整数或字符串，精确匹配 |
| `range` | `low`、`high` 为整数，闭区间，含两个端点 |
| `set` | `values` 至少两个不同的整数或字符串，任一命中即计入同一档 |
| `wildcard` | `pattern` 从高位到低位用 `0`、`1`、`?`，问号只匹配 0 或 1。单独建点，固定值也用等宽模式 |
| `default` | 不匹配本点任何其他单次采样档的值。仅一档，只能 `ignore` 或 `illegal`，不用于补足覆盖 |
| `transition` | `steps` 依次列至少两个 `value`、`range`、`set` 或 `wildcard` 匹配对象；可选 `guard` 写跨步约束 |

## 关联与验收

- 文字用单行纯文本。`SRC` 是依据；`BEH` 是可判断的规则，关联真实端口和来源；`SCN` 给前提与有序步骤。
- 在每条行为的 `checks` 下定义检查方法。先用 `sample` 指定观察时机，`observe` 指定对象，`compare` 说明期望值从哪里来、怎样判错。必要时用 `implementation_hint` 给出后续实现建议，不以断言名代替判据。
- 用比较基准或判定方式给方法取名，例如与零比较用 `zero`，与本拍输入比较用 `input`，与上次保存值比较用 `previous`。这些名字不是预定义指令。方法名在所属行为内唯一，以小写英文字母开头，只含小写英文字母、数字和下划线。在 `BEH-CLEAR` 的 `checks` 中用 `zero` 作键，在关联的 `check` 中引用 `BEH-CLEAR.zero`。
- `BEH` 写明适用条件，`BEH.CHK` 依据这些条件确定观察时机，不用某个 `SCN` 的名字代替条件。单独复位和复位冲突都可复用 `BEH-CLEAR.zero`。同一场景要查多条行为或多个判据时，逐项建立关联。不要把分档命中当作执行检查的前提，例如连续写入两拍，每拍都要比较输出，第二拍才能判定连续写入档是否命中。
- `TP` 是要回答的问题。`P0/P1/P2` 按风险从高到低。`bindings` 至少包含一项关联，每项引用一种检查方法。`simulation` 必须指定一个场景；`formal`、`review` 没有激励时可省 `scenario`。
- 同一目标、场景和检查下的计数档放在同一项关联的 `bins` 数组中。`CP.BIN` 和 `CROSS.BIN` 可以混列，不能重复。只有一档也用数组。各档分别达到各自的 `at_least`，不要求同一次命中。需要同次命中用交叉档，需要先后顺序用时序档。命中不代替检查通过。
- 同一份模型中，`TP`、`scenario` 和完整 `check` 的组合至多出现一次。省略场景时，同一目标下同一检查也只能写一次。即使行为相同，检查方法不同也要分别建立关联。
- 只检查正确性时省略 `bins` 和 `coverage_issues`。判据已知、部分统计条件未定时，保留 `bins`，在同一项的 `coverage_issues` 数组列出不重复的 `OPEN-*` 引用。例：`{scenario: SCN-PAIR, check: BEH-LOAD.input, bins: [CP-SEQUENCE.pair], coverage_issues: [OPEN-TOGGLE]}`。问题在 `issues` 中定义。确认后更新原关联和相关评审，不另建关联；清理不再被引用的问题。
- 所有来源、场景、检查、问题及计数档都必须用到；普通计数档可经目标引用的交叉档间接关联。核实每个分档能在指定场景中触发。例如忙时应忽略写请求，就统计忙时尝试写，而非接受成功或无关的错误码。
- 暂无目标的行为填 `checks: {}`，并用 `issues` 说明原因，例如行为内 `issues: [OPEN-TIME]`，顶层 `issues: {OPEN-TIME: {question: 响应是否限时？, impact: 无法决定超时判据, resolve: 接口负责人确认最大等待拍数}}`。未决不能当作完成验证。未用的对象集合保留 `{}`，没有候选时 `reviews` 用 `[]`。
- 调用 `model_render`（通用任务用 `generic_model_render`）校验模型并生成 `{DUT}_verification_plan_zh.md` 与 `{DUT}_trace.md`。从目标反查行为和来源，确认场景与分档可达。修订 YAML 后重新生成，不直接编辑这两个文件。若视图已被手改，先保留修改并移回相应记录，请用户确认后移走手改文件。
- 下一阶段由 `scaffold` 或 `generic_scaffold` 创建图文设计和质量报告骨架。按 guide_doc/design_document_guide.md 编写设计正文，保持行为、端口分组和时钟域一致。模型或正文变化后，先核对设计含义，再运行 `metadata` 或 `generic_metadata` 刷新导航和文档标记，检查索引能否跳到对应段落。不要手改文末摘要。

## 完整示例：GenericBlock，WIDTH=32

```yaml
version: 10
module: GenericBlock
config: Generic
parameters:
  WIDTH: 32
generation_status: provided
baseline: db45e03143356d4b0d94e25a5da6dadb05f0642647b20dbd94245b3b74eb2637
rtl_sha256: b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6
overview: 假设流水线的下一级暂停了两拍，上一级却已经送来了新数据。怎样才能让下一级继续读到原来的值？GenericBlock 是一个可以暂停更新的寄存器。本配置下，它能保存一个 32 位的数据字。只要不复位，关闭写使能就能保留原值，不受输入变化的影响。
terms:
  上升沿（Rising edge）: 时钟从 0 变为 1 的瞬间。相邻两个上升沿之间称为一拍。
  写使能（Write enable）: 决定寄存器是否接收新数据的控制信号。
features:
  FEAT-REG:
    title: 数据寄存器
    summary: 每个上升沿，寄存器先判断是否复位，再看是否允许写入。即使两个请求同时到达，也只执行清零。
    highlights: []
    flow: 复位解除后，假设上游把 A 放到 data_in 并拉高 enable。上升沿后，下游从 data_out 读到 A。下一拍，上游把输入换成 B，同时拉低使能，下游读到的仍是 A。寄存器不会暂存 B；要在恢复时写入 B，上游必须在再次允许写入的上升沿提供 B。
  FEAT-RESET:
    title: 同步复位
    parent: FEAT-REG
    summary: 复位能清除已有数据，也能阻止同拍的写入。
    highlights: [BEH-CLEAR]
    flow: 上游让 reset 在上升沿有效。此时 data_in 不参与更新，下游在沿后读到零。
  FEAT-UPDATE:
    title: 写入与保持
    parent: FEAT-REG
    summary: 复位无效时，写使能决定是接收新数据还是保留原值。
    highlights: [BEH-LOAD, BEH-HOLD]
    flow: 上游在上升沿前稳定 enable 和 data_in，下游在寄存器更新稳定后读取 data_out。
connections:
  时序控制: 把 clock 接到数据通路的时钟，reset 接同步高有效复位。
  数据通路: 上游驱动 32 位 data_in 和写使能 enable，下游读取 32 位 data_out。模块无法自行感知下游暂停，需由外部控制逻辑关闭写使能。
clock_reset: 上电后不要依赖输出初值。要从零开始，请让 reset 保持高电平，至少经过一个 clock 上升沿。解除复位后的第一个上升沿即可写入，不必额外等待一拍。
ports:
  clock:
    shape: I/1
    group: 时序控制
    domain: clock
    description: 上升沿更新寄存器
  reset:
    shape: I/1
    group: 时序控制
    domain: clock
    description: 同步清零，优先于写入
  enable:
    shape: I/1
    group: 数据通路
    domain: clock
    description: 非复位时，高电平允许写入
  data_in:
    shape: I/32
    group: 数据通路
    domain: clock
    description: 待写入的完整数据字
  data_out:
    shape: O/32
    group: 数据通路
    domain: clock
    description: 当前保存的数据字
sources:
  SRC-RESET:
    kind: implementation
    path: inputs/GenericBlock/GenericBlock.sv
    sha256: b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6
    ranges:
      - [5, 7]
      - [11, 14]
    basis: 上升沿先判断 reset 并清零，只有 else 分支才检查 enable。
  SRC-WRITE:
    kind: implementation
    path: inputs/GenericBlock/GenericBlock.sv
    sha256: b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6
    ranges:
      - [8, 9]
      - [11, 16]
    basis: 输入输出等宽。写入分支对整字赋值，两个条件都不成立时没有其他赋值。
scope_exclusions: []
behaviors:
  BEH-LOAD:
    feature: FEAT-UPDATE
    when: reset=0，enable=1
    expect: 保存本拍输入的新值
    timing: 本次上升沿后更新，可连续写入
    flow: 上游稳定数据并拉高使能；寄存器采样整字，更新后下游才能读到新值
    ports: [enable, data_in, data_out]
    sources: [SRC-WRITE]
    checks:
      input:
        sample: 每个 reset=0 且 enable=1 的上升沿完成寄存器更新后
        observe: data_out
        checked_ports: [data_out]
        compare: 逐位比较本沿采到的 data_in；连续写入必须逐拍检查，遇未知位也报错
        implementation_hint: 在沿前保存期望字，沿后等寄存器更新稳定再比较
  BEH-HOLD:
    feature: FEAT-UPDATE
    when: reset=0，enable=0
    expect: 保持原值
    timing: 直到下一次写入或复位
    flow: 使能为低时，即使上游改变输入，下游仍读到原来的字
    ports: [enable, data_in, data_out]
    sources: [SRC-WRITE]
    checks:
      previous:
        sample: reset=0 且 enable=0 的上升沿更新后
        observe: data_out
        checked_ports: [data_out]
        compare: 与已知的沿前保存值逐位比较，不与当前输入比较
  BEH-CLEAR:
    feature: FEAT-RESET
    when: reset=1，enable 任意
    expect: 输出清零，忽略写入
    timing: 本次上升沿后清零
    flow: 复位选择零值而不是输入数据；即便使能为高，写入也不会生效
    ports: [clock, reset, enable, data_out]
    sources: [SRC-RESET]
    checks:
      zero:
        sample: 每个 reset=1 的上升沿完成寄存器更新后
        observe: data_out
        checked_ports: [data_out]
        compare: 32 位必须全部为已知零，不因 enable 为高而跳过
scenarios:
  SCN-PAIR:
    title: 复位后连续写入两次
    given: 每一步均在上升沿前稳定输入并保持到采样结束。
    steps:
      - 先置 reset=1、enable=0，经过一个上升沿。
      - 紧接着解除复位，置 enable=1，写入 0x12345678。
      - 下一拍保持使能为高，不插入空拍，改写 0xA5A5A5A5。
  SCN-HOLD:
    title: 禁止写入时改变输入
    given: 已在非复位状态写入 0x12345678。
    steps: [下一上升沿前置 reset=0、enable=0，改送 0xA5A5A5A5，保持一拍。]
  SCN-RESET:
    title: 单独复位
    given: 已写入非零值 0x12345678。
    steps: [在上升沿前置 reset=1、enable=0，保持一拍。]
  SCN-BOTH:
    title: 同时请求复位和写入
    given: 已写入 0x12345678，确保保持旧值与清零可以区分。
    steps: [在同一上升沿前置 reset=1、enable=1，输入不同的非零值 0xA5A5A5A5，保持一拍。]
scenario_reviews:
  - behavior: BEH-CLEAR
    scenario: SCN-RESET
    decision: required
    basis: 先验证单独复位能清掉非零旧值。
  - behavior: BEH-CLEAR
    scenario: SCN-BOTH
    decision: required
    basis: 只测单独复位不能证明复位优先于写入。
  - behavior: BEH-LOAD
    scenario: SCN-PAIR
    decision: required
    basis: 既要看解除复位的第一拍，也要看紧接着的第二拍。
  - behavior: BEH-HOLD
    scenario: SCN-HOLD
    decision: required
    basis: 禁止写入时故意改变输入，才能发现误写。
  - behavior: BEH-LOAD
    scenario: SCN-BOTH
    decision: excluded
    basis: 冲突沿由复位接管，应检查清零，不能要求装入新值。
coverpoints:
  CP-RESET:
    sources: [SRC-RESET]
    rationale: 分别记录复位有效和无效的采样沿，区分复位期间和正常工作的请求。
    sample: 每个 clock 上升沿
    expression: reset
    bins:
      released:
        label: 未复位
        match:
          kind: value
          value: 0
        at_least: 1
      asserted:
        label: 复位
        match:
          kind: value
          value: 1
        at_least: 1
  CP-ENABLE:
    sources: [SRC-WRITE]
    rationale: 区分有无写请求。复位时也要采样，否则会漏掉被复位压过的写请求。
    sample: 每个 clock 上升沿
    expression: enable
    bins:
      disabled:
        label: 禁止写入
        match:
          kind: value
          value: 0
        at_least: 1
      enabled:
        label: 请求写入
        match:
          kind: value
          value: 1
        at_least: 1
  CP-DATA:
    sources: [SRC-WRITE]
    behaviors: [BEH-LOAD]
    rationale: 只统计有效写入。按最高位分两档，防止只写小数值而漏测最高位为 1 的情况。
    sample: 每个 clock 上升沿
    iff: reset=0 且 enable=1
    expression: 无符号的 data_in
    bins:
      low:
        label: 写入低半区数据
        match:
          kind: range
          low: 0
          high: 2147483647
        at_least: 1
      high:
        label: 写入高半区数据
        match:
          kind: range
          low: 2147483648
          high: 4294967295
        at_least: 1
  CP-SEQUENCE:
    behaviors: [BEH-LOAD]
    rationale: 单拍写入不能说明相邻两拍都写过，需分别确认连续写入和复位解除后立即写入。
    sample: 每个 clock 上升沿
    expression: 按 reset、enable 顺序拼接的两位命令
    bins:
      pair:
        label: 连续两拍写入不同数据
        match:
          kind: transition
          steps:
            - kind: value
              value: '01'
            - kind: value
              value: '01'
          guard: 两次 data_in 不同
        at_least: 1
      first:
        label: 解除复位后立即写入
        sources: [SRC-RESET]
        match:
          kind: transition
          steps:
            - kind: set
              values: ['10', '11']
            - kind: value
              value: '01'
        at_least: 1
crosses:
  CROSS-CMD:
    behaviors: [BEH-CLEAR, BEH-LOAD, BEH-HOLD]
    rationale: 分别测过复位和写请求，仍可能从未发生冲突。按同一拍的两个输入区分四种组合。
    points: [CP-RESET, CP-ENABLE]
    mode: full
    bins:
      idle:
        label: 保持
        combinations:
          - [CP-RESET.released, CP-ENABLE.disabled]
        at_least: 1
      write:
        label: 正常写入
        combinations:
          - [CP-RESET.released, CP-ENABLE.enabled]
        at_least: 1
      reset:
        label: 单独复位
        combinations:
          - [CP-RESET.asserted, CP-ENABLE.disabled]
        at_least: 1
      both:
        label: 复位与写入同时请求
        combinations:
          - [CP-RESET.asserted, CP-ENABLE.enabled]
        at_least: 1
testpoints:
  TP-UPDATE:
    goal: 连续写入时每拍都更新，禁止写入后不再变化
    priority: P1
    method: simulation
    prerequisites: {scope: module, observation: ports}
    bindings:
      - scenario: SCN-PAIR
        check: BEH-LOAD.input
        bins: [CROSS-CMD.write, CP-DATA.low, CP-DATA.high, CP-SEQUENCE.pair]
      - scenario: SCN-HOLD
        check: BEH-HOLD.previous
        bins: [CROSS-CMD.idle]
  TP-RESET:
    goal: 复位压过写入，解除后第一拍即可写入
    priority: P0
    method: simulation
    prerequisites: {scope: module, observation: ports}
    bindings:
      - scenario: SCN-RESET
        check: BEH-CLEAR.zero
        bins: [CROSS-CMD.reset]
      - scenario: SCN-BOTH
        check: BEH-CLEAR.zero
        bins: [CROSS-CMD.both]
      - scenario: SCN-PAIR
        check: BEH-LOAD.input
        bins: [CP-SEQUENCE.first]
issues: {}
reviews:
  - subject: data_out
    pair: register_load.back_to_back
    decision: applicable
    sources: [SRC-WRITE]
    basis: 写入条件不依赖上一拍，需检查相邻两拍是否都更新。
    plans:
      - role: direct
        target: TP-UPDATE
        scenario: SCN-PAIR
        check: BEH-LOAD.input
        bins: [CP-SEQUENCE.pair]
  - subject: data_out
    pair: register_hold.unselected_change
    decision: applicable
    sources: [SRC-WRITE]
    basis: 不复位且禁止写入时没有其他赋值，改变输入可以检验保持。
    plans:
      - role: direct
        target: TP-UPDATE
        scenario: SCN-HOLD
        check: BEH-HOLD.previous
        bins: [CROSS-CMD.idle]
  - subject: data_out
    pair: reset_value.simultaneous
    decision: applicable
    sources: [SRC-RESET]
    basis: 实现先判断 reset。两个请求同拍时，应区分清零、保持和误写。
    plans:
      - role: direct
        target: TP-RESET
        scenario: SCN-BOTH
        check: BEH-CLEAR.zero
        bins: [CROSS-CMD.both]
  - subject: data_out
    pair: register_load.after_reset
    decision: applicable
    sources: [SRC-RESET, SRC-WRITE]
    basis: 实现没有额外等待条件，解除复位后的首个上升沿就能写入。
    plans:
      - role: direct
        target: TP-RESET
        scenario: SCN-PAIR
        check: BEH-LOAD.input
        bins: [CP-SEQUENCE.first]
```

<a id="bin-examples"></a>

## 分档示例：请求接口的取值、时序与交叉

以下只展示 `coverpoints` 和 `crosses`。假设每次接收请求时采样三位区域号 `region` 和三位操作码 `opcode`。`SRC-REGION` 规定区域划分，`SRC-OPCODE` 规定读写编码并禁止其他编码。实际使用时必须核实规格、登记来源，并在目标中关联计数档。

`CP-REGION.enter` 按相邻两笔已接收的请求匹配，允许中间有空拍。`CROSS-ACCESS.restricted` 只要求受限区读写合计两次；如果读写必须各出现一次，应分别建档。

```yaml
coverpoints:
  CP-REGION:
    sources: [SRC-REGION]
    rationale: 按访问权限区分普通区、维护区和受限区，另查连续请求切换权限的情况。
    sample: 每次请求被接收时
    expression: 无符号的 region
    bins:
      maintenance:
        label: 维护区
        match:
          kind: value
          value: 7
        at_least: 1
      normal:
        label: 普通区
        match:
          kind: range
          low: 1
          high: 5
        at_least: 1
      restricted:
        label: 受限区
        match:
          kind: set
          values: [0, 6]
        at_least: 1
      enter:
        label: 从普通区转到受限区
        match:
          kind: transition
          steps:
            - kind: range
              low: 1
              high: 5
            - kind: set
              values: [0, 6]
        at_least: 1
  CP-OP:
    sources: [SRC-OPCODE]
    rationale: 读写走不同路径，分别统计并识别保留编码。
    sample: 每次请求被接收时
    expression: 三位操作码 opcode
    bins:
      read:
        label: 读
        match:
          kind: wildcard
          pattern: 00?
        at_least: 1
      write:
        label: 写
        match:
          kind: wildcard
          pattern: 01?
        at_least: 1
      reserved:
        label: 保留编码
        match:
          kind: default
        policy: illegal
        reason: 接口只允许读和写两类操作码
        sources: [SRC-OPCODE]
crosses:
  CROSS-ACCESS:
    sources: [SRC-REGION, SRC-OPCODE]
    rationale: 只统计区域或操作类型无法确认在受限区发生过读写请求。
    points: [CP-OP, CP-REGION]
    mode: selective
    scope: 只统计受限区的读写请求，其他区域和区域切换另测。
    bins:
      restricted:
        label: 访问受限区
        combinations:
          - [CP-OP.read, CP-REGION.restricted]
          - [CP-OP.write, CP-REGION.restricted]
        at_least: 2
```

## 编号型 CSR 视图

以下是教学用 8 位视图的完整条目。`selector` 用实际展开路径，`number` 用十进制。引用的来源与检查须在同一模型中定义。

```yaml
csr_views:
  event:
    selector: CSR.bank.addr
    number: 1984
    decode: SRC-EVENT-DECODE
    width: 8
    condition: 机器模式可访问，无别名
    fields:
      pending:
        high: 0
        low: 0
        access: RW
        reset: 0
        read: 返回挂起状态，不清除
        write: 写一清零，写零不变
        update: 新事件置位，优先于同拍清除
        source: SRC-EVENT-PENDING
        checks: [BEH-EVENT.clear, BEH-EVENT.priority]
      upper:
        high: 7
        low: 1
        access: reserved
        reset: no_storage
        read: 固定返回零
        write: 忽略
        update: 无
        source: SRC-EVENT-READ
        exclusion: 对这些常量位不单独生成写激励，随整字回读核实
```
