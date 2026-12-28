
# 设计合同与验证场景

## 写在哪里、怎么确认

沿用输入盘点返回的 `design_spec` 和 `verification_spec` 路径。在 Markdown 正文中
分别维护一个 `kind: design`、`kind: verification` 的 YAML 块，`dut` 必须等于本次
DUT 名称。共享文档可有其他 DUT 的块，但本 DUT 的同类块只能有一份。

设计规格（Design Spec）与验证规格（TestPlan）职责分离，保持 **TestPlan 单向引用 Design Spec**：

- **设计规格（`docs/spec/design/<DUT>.md`）**：按 7 个标准板块组织（**1. 边界与上下文 / 2. 接口契约 / 3. 对象与状态 / 4. 业务操作 / 5. 并发与例外矩阵 / 6. 可观测事件与映射 / 7. 语义状态与核验台账**），可参考“理想功能层 → 时间与并发行为层 → 边界与接口契约层 → 实现映射与核验层”四层渐进整理。`profile` 可选声明布尔特征（`stateful`、`multi_cycle`、`backpressure`、`flush_redirect`、`same_cycle_concurrency`、`nondeterminism`）；纯组合或固定延迟模块可将 `objects_state`、`hazards` 显式标为 `"N/A"`。`channels`、`objects_state`、`operations`、`hazards`、`events` 为可选锚点列表（每项带全局唯一的 `id`，可用 `requirement`/`requirements` 关联 `FC-*`）。
- **验证规格 / TestPlan（`docs/spec/verification/<DUT>.md`）**：承载验证风险、覆盖目标与退出条件，维护 `checkpoints`（`CK-*`）、`scenarios`（`S-*`）与 `behavior_matrix`（`M-*`）。不得在两份规格同时非空定义 `checkpoints`。

设计要求从适用规格、协议和上下游合同推导，再反查 RTL/端口遗漏；不能从已有测试
名反推需求全集。每条要求写前提、行为、观察和时间关系；正文补充参数、单位、身份、
复位、背压、取消边界、禁止副作用和责任移交。纯环境假设和明确由上层承担的条件写在前提或责任边界。适用但判据未定的边界单列待确认，不能按出域处理。

每个输入事务/行为族写本层、出域（谁承接）或未证明的来源映射。行为族、需求 ID、场景、
参数实例与运行判定分开；旧 ID 都有归属不证明应有行为已全。观察点同时对照独立语义、
源码读写者和实际导出端口；消费者需要但端口装不下的字段保持未证明，关闭须有独立依据。

**FC 是设计功能需求，Lemma 是可复用的验证需求模板，CK 是针对本 DUT 的一条原子验证需求（VR）。** 每个 FC 只归一个 `behavior_groups` 功能组（FG）。每条实测 CK 写 `id`、`stimulus`、`observation` 和 `comparison`，来源有三种：

- 功能检查：`requirement: FC-*`，每个 FC 都须有 CK。
- 引理检查：`lemma: L-*` 和 `target`。无需创建对应 FC，也不能借此确认设计需求。
- 同一检查同时落实两者：在一个 CK 同时填以上三项，比较和覆盖只计一次。

测试用例（TC）实现这些检查，只有本次真实 DUT 执行记录才是实测证据。按显式引用确定归属，逐行映射见 `guide_doc/ut_stages.md`。

`basis` 只允许：

- `confirmed`：独立依据已核对。source 指向启动时已提供且内容未变化的工作区输入文件
  （可加 `#条款`），先调用 `UTProject(action="inspect")`。HTTP(S) URL 或本轮自写文档
  不构成已确认来源；需要用户提供其本地资料并重启后再确认。仅有 RTL、端口形状或
  本份合同自身，不能作为 confirmed 的来源。
  RTL 头文件也不构成独立依据，改用文档名的符号链接不能改变实际来源身份。
- `inferred`：从实现推断的候选行为。保留实际来源及 `next_action`，不冒充 oracle。
- `open`：关键规则尚未确定。写明缺什么和下一确认动作；不为通过验收伪造依据。

可选 `epistemic` 字段用于与四类语义标签精确对应（不改变现有 `basis` 机制）：

- `requirement`（`[设计要求]`）：`basis` 必须为 `confirmed`。若独立启动规范已有明确硬约束、而当前 RTL 与之不符（疑似 RTL 缺陷），且规范本身未将该条款挂起为待决，仍保持 `basis: confirmed` + `epistemic: requirement`（可选附 `sides: {spec, rtl}` 或在 `spec_ledger` 记 `conflict-open`），按规范断言并将差异报为 `FAIL`/Bug，不要把明确规范降格为未确认要求。
- `impl-fact-pending`（`[实现事实-待确认]`）：`basis` 不能为 `confirmed`（通常为 `inferred`）。资料未明写但影响时序、相位、保留编码或输出掩码等行为的隐含实现细节，应主动归入本类并优先通过探索用例实测、记入 `spec_ledger`，不要仅因资料未明写就直接标为 `deferred` 跳过。
- `allowed-freedom`（`[明确允许的自由]`）：可配合 `allowed_set` / `latency_window` 描述允许集合或延迟窗口。若具备独立启动来源且 `basis: confirmed`，交付时按允许集合/窗口校验且**不阻塞为 `INCOMPLETE`**；否则保持 `inferred`/`open` 并继续阻塞。
- `conflict` / `unknown`（`[冲突/未知]`）：`basis` 必须为 `open`；仅用于多份独立规范互相矛盾、启动输入本身明确写明“待负责人裁决以哪份为准”，或行为根本缺乏独立依据的场景。`conflict` 必须附包含非空 `spec` 与 `rtl` 的 `sides: {spec, rtl}` 保留双侧证据。

运行期间若通过探索性用例或负责人回复获得了新的确认记录、冲突结论或观察证据，请写入 `docs/reviews/<DUT>-spec-ledger.md`（`kind: spec_ledger`，支持 `UTBatchWrite`）。该动态台账位于 `docs/spec/` 之外，更新不会使已有 `full_run` 回执失效，且不会自动把 `inferred`/`open` 升格为 `confirmed`。

启动输入文档中标有 `[实现事实-待确认]`、`[冲突/未知]`、`[冲突]` 或 `[未知]` 的物理行（标签图例除外）不能作为 `basis: confirmed` 的依据。规格复核、直接生成摘要和单独交付都要核对原文与当前行映射。遇到 `specification_issues`，按列出的来源、行号和目标核对 FC、CK 或设计锚点；依据仍未确定时保留 `inferred` 或 `open` 并填写 `next_action`。

资料与 RTL 冲突时保留两侧证据，不自动按 RTL 改平。关键 expected 无法独立确定
时请用户确认；其他有依据的部分可以继续实现。

## 完整设计规格示例

示例使用平铺工作区，唯一的独立资料已登记为 `runtime_options.ut_documents: [inputs/queue-interface.md]`。若该文件随 Queue 源目录复制，登记和下文 `source` 等引用都要改用 `Queue/inputs/queue-interface.md`。按 `guide_doc/ut_project.md` 登记全部所需资料；后补资料须重启任务，再用 `UTProject(action="inspect")` 核对。标题和章节可按业务调整，结构化字段和 ID 关联必须保持准确。

````markdown

# Queue 设计规格

## 范围与来源

本 DUT 负责顺序队列的入队和出队，不负责上层仲裁。输入和输出单位均为一个条目。
接口要求来自 inputs/queue-interface.md 的本次交付版本。

| 行为族 | 来源与本层责任 | 关联要求 | 尚未证明或上层承接 |
|---|---|---|---|
| 顺序入队/出队 | 独立 FIFO 合同；本层比较条目与顺序 | Q-ORDER | 上层仲裁不由本 DUT 证明 |
| 在途复位 | 本层可观察复位，但取消语义待负责人确认 | Q-RESET | 终态与生效沿未确认 |

```yaml
kind: design
dut: Queue
behavior_groups:
  - id: FG-ORDER
    behavior: 已接受条目按 FIFO 顺序且只返回一次
    source: inputs/queue-interface.md#fifo
    responsibility: 本层 Queue；上层仲裁不属于本 DUT 的功能证据
    requirements: [Q-ORDER]
  - id: FG-RESET
    behavior: 在途条目的复位取消边界
    source: pending-owner-confirmation
    responsibility: 本层 Queue 的复位响应；时序待接口负责人确认
    requirements: [Q-RESET]
requirements:
  - id: Q-ORDER
    statement: 已接受条目按 FIFO 顺序且每项恰好返回一次
    precondition: 不发生复位，输入满足有效和许可合同
    observation: 出队握手沿的 payload 与条目顺序
    timing: 仅在出队握手时消费；允许背压
    source: inputs/queue-interface.md#fifo
    basis: confirmed
  - id: Q-RESET
    statement: 复位取消哪些已接受条目尚未确认
    precondition: 有在途条目时发生复位
    observation: 复位前后出队与后续新条目
    timing: 复位生效沿待确认
    source: pending-owner-confirmation
    basis: open
    next_action: 向接口负责人确认复位生效沿和已接受条目的终态
lemma_dispositions:
  - id: L-HS-EXACT-01
    status: APPLIES
    targets: [Queue]
    evidence: Q-ORDER 要求握手接受的条目恰好交付一次；仅检查无复位、冲刷、丢弃的窗口
```

## 可观察性与剩余范围

payload 可从实际输出端口完整观察。Q-RESET 未确认，不计入通过范围；确认后补齐
复位期间与复位后新身份事务的检查，不能把队列清空现象当作正确性依据。
````

## 场景与完成义务

先按 **L0（最小功能单元）→ L1（边界与状态空间）→ L2（流控与例外）→ L3（并发与交互矩阵）** 划分场景与结果矩阵，再实现定向边界和有区分性的组合。
每个场景有唯一 id，引用已声明的 `requirement` 或以 `checkpoint` 指向一条纯引理 CK，二选一。写清合法 stimulus、独立 expected、
oracle 来源和 completion；可用可选 `tier`（`L0`–`L3`）标注层次，用 `purpose`（`contract` / `exploration` / `assume_check` / `invariant`）区分契约回归与探索性证伪用例；正文补充观察点、禁止副作用、checker/模型位置及覆盖 bin。
跨操作交互可通过 `checkpoints`、`scenarios` 或 `behavior_matrix` 行上的可选 `operations`、`hazards`、`events` 或 `related_requirements` 关联（引用的设计锚点须已在 `design` 中声明且未标为 `"N/A"`）。当 `design.operations` 已声明时，建议在对应的 `behavior_matrix` 行回引 `operations: [OP-*]`，以便交付摘要的 `operation_summary` 统计各操作覆盖（未关联时 `refine` 会给出非阻塞 `unlinked_operations` 提示）。当满足以下任一条件时，`behavior_matrix` 允许跨 `FC` 关联场景与检查点：二者同属一个 `FC`、`related_requirements` 相互引用，或二者共享同一个 `hazard` 且矩阵行显式引用该 `hazard`。`design.hazards` 中每个非 `na`/`out-of-domain` 条目须至少被一个 `planned`/`gap` 矩阵行（或其 `active` 场景/对应检查点）承接。若在 `objects_state` 声明了可选抽象 `states`（建议 3–5 类关键状态或更新相位，如 `empty/partial/full/wrap` 或 `idle/enter/mid/exit`）且在 `operations` 声明了 `touches: [ST-*]`，检查器会自动按共享 `touches` 派生 `op_a x op_b` 与 `op @ st.phase` 候选交互清单（键的字面格式如 `"OP-DEQ x OP-ENQ"`（按字典序）与 `"OP-ENQ @ ST-FIFO.full"`，由 `points` 阶段 `interaction_candidates` 返回）；`refine` 阶段要求每个候选键均在 `design.hazards[].interactions` 中显式处置（仅同一冲突机制与处置结论的少数键可合并，避免把整个子模块或数十个键塞进 1–2 个兜底 `hazard`；不适用标 `na`/`out-of-domain` 并写 `reason`），避免漏掉并发或更新沿边界同时防止组合爆炸。对跨拍状态、流控、暂停、冲刷或配置切换，除内部稳态外应覆盖进入首拍（entry edge）、状态内部（mid）与退出/转移沿（exit edge）三类时间角点；触发进入沿/退出沿时，优先按可观察事件或状态条件触发，或参数化扫描估算边界的 `[边界-1, 边界, 边界+1]` 邻域，避免仅凭手算单一绝对拍号差一拍漏测。对于**所有断言**（`ut_check`、`ut_contract_check`、`assert`），都必须满足**独立、有基准、可证伪、非空洞**四项原则：比较对象须是独立预期或事件前一拍基准值 `pre`，禁止只做窗口内自洽（如 `len(set(window)) == 1`，单拍窗口会退化为永真式且跨沿跳变会被掩盖）；使用 `all(...)` / 过滤切片 / 累计比较时必须同时核验样本集非空或达到预期长度，防止空集合假通过；验证约束/门控/保持/优先级时激励应使错误实现与正确实现产生可观察差异（避免事件前后期望值恰好相同或被恒定编码掩蔽）；禁止 `assert (cond, "msg")` 元组断言、`assert (x for x in xs)` 生成器断言、恒真常量/自比（`assert True`、`assert x == x`、`assert len(x) >= 0`）、非布尔 `ut_contract_check(condition=...)`、共享同一可变对象的 `ut_check(expected=x, actual=x)`、`try ... except: pass` 静默吞错及 `first_error` 循环吞错。其中对保持/冻结/停顿/冲刷等跨沿检查，应一并观测并记录“事件前一拍 → 事件首拍”的跨沿变化；仅当独立规范明确了逐拍立即冻结或同拍生效时才断言跨沿相等，若规范未给出逐拍契约或可能为合法寄存输出（NBA），则将跨沿变化按 `impl-fact-pending` 记入 `spec_ledger`，不贸然判为 `rtl` 缺陷。需要多个主需求时拆成明确关联的场景，不使用含义不明的“其他”兜底。

从 CK 到 `outcome` 再到比较代码，保留“每笔”“仅一次”“何时有效”等约束。重复事务按接受顺序、身份或输入窗口逐笔核对，先后顺序、宽度、响应时刻有独立要求时分项比较。固定时序核对指定拍，可变时延按允许窗口检查；不要把超时上界当成允许迟到的依据。

矩阵逐格说明计划、缺口或不适用；gap 写缺什么与怎么补，na/出域写依据与承接，尚未分类的
输入、字段和历史单列。结果域只取本合同适用项。实际 PASS/FAIL 留在 `docs/reviews/` 或交付报告，引用同轮 run/nodeid；写入 `docs/spec/` 会改变该运行的输入。
先问哪两种实现可能在现有样本上表现相同，再选能区分它们的合法输入。可交换运算在边界两侧交换不相等的操作数，逐次核对独立答案；非交换运算分别求值。状态机对照持续有效与撤销后再次有效，配置型接口只改变一项设置，检查相应的数据、标志或持续时间。只选合同适用项。
`behavior_matrix` 每行写唯一稳定的 `id`、`scenario`、`checkpoint`、`outcome` 和 `status`。纯引理场景只对应所引 CK；FC 场景可增加纯引理 CK，但不能用它替代功能检查。跨 FC 关联须符合上文的显式引用条件。每个场景和本层 CK 都要有处置。同一场景、同一 CK 下不同必验结果分行，不重复 `outcome`。`planned` 仅用于 `active` 场景；`gap/na/out-of-domain` 要有 `reason`。比较器注错属于 `selftest`，不列为 DUT 结果。
`ut_check` 的第一个参数取预先列出的矩阵 `id`。同一结果可逐笔多次比较；拍号、运行时事务号放在观测或诊断里，不拼进 `id`。
新增类别/结果域时，同步现有 coverage 实现和 tests 内的一致性自检；机械检查由代码完成，
通过只证明资料关联一致，不证明 oracle、实际比较或行为全集正确。

`status` 为 `active`、`deferred` 或 `out-of-domain`；后两种必须有非空 reason，说明
缺口、关闭条件和承接方。每条需求至少有一个场景或显式处置，至少有一个 active 场景。
排除不等于通过，inferred/open、未完成覆盖和排除范围会保持 INCOMPLETE。

## 完整验证规格示例

````markdown

# Queue 验证规格

## 行为划分

顺序行为分空队列、单条、连续条目与背压后恢复；本次先实现单条和背压顺序。以下是规划的端口事务：生产者在 `in_valid=1` 时送 `in_data`，仅在上升沿 `in_valid && in_ready` 时记为接受。消费者可先保持 `out_ready=0`；恢复后，在每个 `out_valid && out_ready` 的上升沿比较 `out_data` 与最早未交付的条目。这些是待执行的条件，不是波形观察。
expected 来自输入历史和接口 FIFO 合同，不读取 DUT 内部队列作为答案。

| 行为族 × 结果域 | 单条正常完成 | 背压后的有序完成 | 在途复位取消 |
|---|---|---|---|
| 顺序入队/出队 | `planned`：Q-ONE | `planned`：Q-BACKPRESSURE | — |
| 在途复位 | — | — | `gap`：Q-RESET-OUTSTANDING 待确认终态与生效沿 |

当前示例不包含其他上游事务族，不能据此声明完整范围；新增项必须重新分类，而非放入
“其他”。一致性自检对账行为族、结果域、场景 ID 及实际 collection，不以自检 PASS 代替仿真。

```yaml
kind: verification
dut: Queue
checkpoints:
  - id: CK-ORDER
    requirement: Q-ORDER
    lemma: L-HS-EXACT-01
    target: Queue
    stimulus: 合法握手接受相互可区分的不同条目
    observation: 在真实出队握手沿取得 payload、顺序与额外响应快照
    comparison: 与独立输入 FIFO 逐身份比较，再核对所有在途条目已结清
  - id: CK-RESET
    requirement: Q-RESET
    stimulus: 合同确认后在有在途条目的状态施加复位
    observation: 待确认复位沿前后输出和新事务身份
    comparison: 待接口负责人确认终态，当前不得算作已完成检查
behavior_matrix:
  - id: M-ONE
    scenario: Q-ONE
    checkpoint: CK-ORDER
    outcome: 单条正常完成
    status: planned
  - id: M-RESUME
    scenario: Q-BACKPRESSURE
    checkpoint: CK-ORDER
    outcome: 背压后的有序完成
    status: planned
  - id: M-CANCEL
    scenario: Q-RESET-OUTSTANDING
    checkpoint: CK-RESET
    outcome: 在途复位取消
    status: gap
    reason: 复位生效沿和已接受条目的终态未确认；取得接口合同后补定向比较
scenarios:
  - id: Q-ONE
    requirement: Q-ORDER
    stimulus: 合法复位后接受一个非零条目，在允许出队时读取
    expected: 恰好返回该条目，字段逐项相同，无额外响应
    oracle: 输入条目历史与 inputs/queue-interface.md#fifo
    completion: 观察一次真实出队并比较，随后检查无未偿还条目
    status: active
  - id: Q-BACKPRESSURE
    requirement: Q-ORDER
    stimulus: 接受多条不同 payload，出队背压后恢复
    expected: 按原顺序返回全部条目，无重复或丢失
    oracle: 独立软件 FIFO 与已确认的有效条件
    completion: 已接受与已比较条目逐身份对账，有限观察窗口内无额外响应
    status: active
  - id: Q-RESET-OUTSTANDING
    requirement: Q-RESET
    stimulus: 在途条目存在时施加复位
    expected: 等待复位取消合同确认后定义
    oracle: 尚无独立依据
    completion: 确认合同并补充成对实验后才能关闭
    status: deferred
    reason: 接口负责人需确认生效沿和条目终态；本轮不声称已验证该行为
```

## 实现与检查

tests/test_response.py 调用环境事务 API。checker 使用独立输入历史逐项比较；覆盖
组统计实际观察且已比较的 single/backpressure，场景标签不代替采样。

## 退出与残余

全部 active 场景应真实执行，保留原生 DUT 和覆盖产物。Q-RESET-OUTSTANDING 在确认前保持未证明。空队列行为以及复位后新条目的顺序仍需展开，结果不能写为整个 Queue 已通过。
````

用 `@pytest.mark.scenario("Q-ONE")` 关联场景，测试或 env 接收 pytest fixture `ut_check`，在真实比较位置调用 `ut_check("M-ONE", expected=独立答案, actual=实测值)`。它用 Toffee Scoreboard 比较并保留失败。每个 `planned` 单元都要在本 DUT 的功能用例中实际比较；同一节点可以比较多个单元，失败后没走到的单元仍缺证据。不得传两份预期或用常量代替 DUT 快照。若设计规格在 `objects_state[].invariant` 或 `channels[].assume/guarantee` 中声明了常驻契约，可通过 fixture `ut_contract_check("ST-*", condition=...)` 或 `ut_contract_check("CH-*:guarantee" / "CH-*:assume", condition=...)` 记录检查结果；必须在**非 `selftest` 的真实 DUT 功能用例**中调用（写在自检中不计入交付核对）。未绑定要求或关联到 `confirmed` 且有 `planned` 单元的 `invariant` 与 `guarantee` 必验且缺失/不确定会阻塞验收；`FAIL` 在完成 `CASE` 归因后允许如实交付 `FAIL` 报告；`assume` 缺失为提示项。`api_tests` 与 `case_batch` 会提前给出非阻塞的 `missing_contract_checks` 提示。完整用例见 `guide_doc/ut_environment.md`。

## 结构化扩展与动态台账速查（面向微架构模块）

以下片段展示了 7 板块 Design Spec 结构化字段、跨 FC 并发矩阵与 `spec_ledger` 动态台账的最小合法形状（不含运行结果）：

```yaml
kind: design
dut: QueueExt
profile:
  stateful: true
  multi_cycle: true
  backpressure: true
  flush_redirect: true
  same_cycle_concurrency: true
  nondeterminism: false
channels:
  - id: CH-ENQ
    requirement: Q-ENQ
    signals: "in_valid, in_ready, in_data"
    assume: "in_valid && !in_ready 时 in_data 保持稳定"
    guarantee: "复位期间不接收新请求"
    handshake: "posedge clk && in_valid && in_ready"
    invalid_payload: "in_valid=0 时不解释 in_data"
objects_state:
  - id: ST-FIFO
    kind: state
    requirement: Q-ENQ
    states: [empty, partial, full]
    reset: "empty"
    invariant: "0 <= count <= DEPTH"
operations:
  - id: OP-ENQ
    requirement: Q-ENQ
    api: offer
    touches: [ST-FIFO]
    initiator: upstream
    accept: "in_valid && in_ready"
    effective: "accept && !flush"
    read_at: "posedge clk"
    effect: "append in_data to tail"
    visible_at: "next cycle"
    default: "state unchanged"
hazards:
  - id: HZ-ENQ-FLUSH
    requirements: [Q-ENQ, Q-FLUSH]
    operations: [OP-ENQ]
    interactions: ["OP-ENQ @ ST-FIFO.empty", "OP-ENQ @ ST-FIFO.partial", "OP-ENQ @ ST-FIFO.full"]
    rule: "flush overrides same-cycle enqueue"
    flush_effect: "drop enqueued item and clear count"
events:
  - id: EV-ENQ
    requirement: Q-ENQ
    predicate: "in_valid && in_ready"
    rtl: "io_in_valid & io_in_ready"
    sample_at: "posedge clk"
lemma_dispositions:
  - id: L-QUEUE-CONS-01
    status: APPLIES
    targets: [ST-FIFO]
    evidence: "ST-FIFO 存在有限容量，须检查占用范围和收发守恒"
  - id: L-ARB-FAIR-01
    status: NOT_APPLICABLE
    evidence: "单入单出队列，不满足 >=2 并发请求源仲裁前提"
  - id: L-RST-UNINIT-01
    status: WAIVED
    evidence: "上游复位控制器规范 §3.1 保证复位释放后 4 拍内完成配置写后再开放使能"
```

设计规格的 `lemma_dispositions` 可选。用 `UTProject(action="lemmas", lemma_view="candidates")` 按接口与当前 profile 初筛；省略 `lemma_view` 查看配置层的索引和外部包建议。用 `UTProject(action="lemmas", lemma_ids=["L-QUEUE-CONS-01"])` 展开触发与观测方法。只登记已作判断的条目；`NOT_APPLICABLE` 要说明不适用条件，`WAIVED` 要给出上游、配置或协议依据，不得用当前 RTL 自证。引理不放入 `inputs/`，不计入 `basis: confirmed`。

每条 `APPLIES` 用 `targets` 列出适用的设计锚点（`CH/ST/OP/HZ/EV`）或整个 DUT 的名称。`evidence` 说明对应接口责任、触发条件和例外；信号同名不能证明适用。逐对象实例化为 CK，同一对象可按不同性质拆成多个 CK，每条实测 CK 至少一个 `planned` 单元。以下是 QueueExt 的纯引理片段：

```yaml
checkpoints:
  - id: CK-COUNT
    lemma: L-QUEUE-CONS-01
    target: ST-FIFO
    stimulus: 非空非满时同拍收发，不施加复位或冲刷
    observation: 记录实际入队与出队握手以及更新后占用量
    comparison: 更新后占用量等于独立历史计数加入队数减出队数
scenarios:
  - id: S-BOTH
    checkpoint: CK-COUNT
    stimulus: 先接受一个条目，再同时请求入队与出队
    expected: 两侧握手后占用不变
    oracle: 从复位起独立累计净入队数
    completion: 两侧均握手且在更新后比较占用
    status: active
behavior_matrix:
  - {id: M-BOTH, scenario: S-BOTH, checkpoint: CK-COUNT, outcome: 同拍收发守恒, status: planned}
```

若该对象整体交由其他层，在 `checkpoints` 改写为 `- {id: CK-COUNT, lemma: L-QUEUE-CONS-01, target: ST-FIFO, status: deferred, layer: formal, reason: 需无界证明所有并发序列的容量守恒}`；移交层可为 `formal/static/it/system`，该对象不再列入 UT 实测场景或矩阵。`DEFERRED` 不算 PASS。

交付报告从当前全量的 `ut_check` 与覆盖证据逐 CK 汇总 `lemma_results`，所有适用对象都通过才算该引理通过。处置、自检和常驻契约检查不能代替矩阵实测。合法输入下违反适用引理可独立判错，按 `guide_doc/ut_results.md` 提交实测失败的 CK 和同节点波形。

```yaml
kind: spec_ledger
dut: QueueExt
entries:
  - id: Q-RESET
    status: exploration-observed
    evidence: "results/<actual-run-id>"
    note: "已在探索性用例观察到同步清空行为，待接口负责人正式定稿"
```
