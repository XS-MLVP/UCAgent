
# 设计合同与验证场景

## 写在哪里、怎么确认

沿用输入盘点返回的 `design_spec` 和 `verification_spec` 路径。在 Markdown 正文中
分别维护一个 `kind: design`、`kind: verification` 的 YAML 块，`dut` 必须等于本次
DUT 名称。共享文档可有其他 DUT 的块，但本 DUT 的同类块只能有一份。

设计要求从适用规格、协议和上下游合同推导，再反查 RTL/端口遗漏；不能从已有测试
名反推需求全集。每条要求写前提、行为、观察和时间关系；正文补充参数、单位、身份、
复位、背压、取消边界、禁止副作用和责任移交。纯环境假设和明确由上层承担的条件写在前提或责任边界。适用但判据未定的边界单列待确认，不能按出域处理。

每个输入事务/行为族写本层、出域（谁承接）或未证明的来源映射。行为族、需求 ID、场景、
参数实例与运行判定分开；旧 ID 都有归属不证明应有行为已全。观察点同时对照独立语义、
源码读写者和实际导出端口；消费者需要但端口装不下的字段保持未证明，关闭须有独立依据。

按 **FG 功能组 → FC 功能点 → CK 检查点** 组织设计。`behavior_groups` 的 `requirements` 列出所属 FC，每个 FC 只归一组；`checkpoints` 用 `requirement` 指向所属 FC。新 ID 建议分别用 `FG-`、`FC-`、`CK-`，实际归属只看引用，不从场景名前缀推断。逐行映射见 `guide_doc/ut_stages.md`。

`basis` 只允许：

- `confirmed`：独立依据已核对。source 指向启动时已提供且内容未变化的工作区输入文件
  （可加 `#条款`），先调用 `UTProject(action="inspect")`。HTTP(S) URL 或本轮自写文档
  不构成已确认来源；需要用户提供其本地资料并重启后再确认。仅有 RTL、端口形状或
  本份合同自身，不能作为 confirmed 的来源。
  RTL 头文件也不构成独立依据，改用文档名的符号链接不能改变实际来源身份。
- `inferred`：从实现推断的候选行为。保留实际来源及 `next_action`，不冒充 oracle。
- `open`：关键规则尚未确定。写明缺什么和下一确认动作；不为通过验收伪造依据。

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
checkpoints:
  - id: CK-ORDER
    requirement: Q-ORDER
    stimulus: 合法握手接受相互可区分的不同条目
    observation: 在真实出队握手沿取得 payload、顺序与额外响应快照
    comparison: 与独立输入 FIFO 逐身份比较，再核对所有在途条目已结清
  - id: CK-RESET
    requirement: Q-RESET
    stimulus: 合同确认后在有在途条目的状态施加复位
    observation: 待确认复位沿前后输出和新事务身份
    comparison: 待接口负责人确认终态，当前不得算作已完成检查
```

## 可观察性与剩余范围

payload 可从实际输出端口完整观察。Q-RESET 未确认，不计入通过范围；确认后补齐
复位期间与复位后新身份事务的检查，不能把队列清空现象当作正确性依据。
````

## 场景与完成义务

先按事务/历史类别 × 响应结果域划分行为矩阵，再实现定向边界和有区分性的组合。
每个场景有唯一 id 和一个已声明 requirement，写清合法 stimulus、独立 expected、
oracle 来源和 completion；正文补充观察点、禁止副作用、checker/模型位置及覆盖 bin。
需要多个需求时拆成明确关联的场景，不使用含义不明的“其他”兜底。

从 CK 到 `outcome` 再到比较代码，保留“每笔”“仅一次”“何时有效”等约束。重复事务按接受顺序、身份或输入窗口逐笔核对，先后顺序、宽度、响应时刻有独立要求时分项比较。固定时序核对指定拍，可变时延按允许窗口检查；不要把超时上界当成允许迟到的依据。

矩阵逐格说明计划、缺口或不适用；gap 写缺什么与怎么补，na/出域写依据与承接，尚未分类的
输入、字段和历史单列。结果域只取本合同适用项。实际 PASS/FAIL 留在 `docs/reviews/` 或交付报告，引用同轮 run/nodeid；写入 `docs/spec/` 会改变该运行的输入。
先问哪两种实现可能在现有样本上表现相同，再选能区分它们的合法输入。可交换运算在边界两侧交换不相等的操作数，逐次核对独立答案；非交换运算分别求值。状态机对照持续有效与撤销后再次有效，配置型接口只改变一项设置，检查相应的数据、标志或持续时间。只选合同适用项。
`behavior_matrix` 每行写唯一稳定的 `id`、`scenario`、`checkpoint`、`outcome` 和 `status`。场景和 CK 必须属于同一 FC，每个场景和 CK 都要有处置。同一场景、同一 CK 下不同必验结果分行，不重复 `outcome`。`planned` 仅用于 `active` 场景；`gap/na/out-of-domain` 要有 `reason`。比较器注错属于 `selftest`，不列为 DUT 结果。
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

用 `@pytest.mark.scenario("Q-ONE")` 关联场景，测试或 env 接收 pytest fixture `ut_check`，在真实比较位置调用 `ut_check("M-ONE", expected=独立答案, actual=实测值)`。它用 Toffee Scoreboard 比较并保留失败。每个 `planned` 单元都要在本 DUT 的功能用例中实际比较；同一节点可以比较多个单元，失败后没走到的单元仍缺证据。不得传两份预期或用常量代替 DUT 快照。完整用例见 `guide_doc/ut_environment.md`。
