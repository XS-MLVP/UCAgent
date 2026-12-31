
# Verification · 验证计划规范

[DVSpec 规范总览](../../../../README.md) · [字段定义](../Model/README.md) · [验证计划模板](verification_plan_zh.md) · [完整验证计划](../Model/example/GenericBlock_verification_plan_zh.md) · [从目标和功能树读计划](#plan-views)

验证计划以[设计功能和预期行为](../Design/README.md#feature-tree)为起点，说明验证范围、风险、目标及手段、判错条件、覆盖要求和未决问题。读者应能按功能检查遗漏，也能按目标找到具体安排。正文给出重点和风险，较长的步骤、分档表和来源可通过链接查阅。计划中的门槛不是实测结果。

模板的 `header` 标明模块、配置和配套文档，`features` 按功能列出行为与场景的评审结论，`targets` 按目标列出各项关联，`details` 展开场景步骤、判据、覆盖和未决问题。这四处是展示位置，不是 YAML 字段。

对有 [CSR 访问视图](../Model/README.md#yaml-csr-view)的模块，在计划明细中从每个字段反查 `BEH.CHK` 和绑定它的 `TP`，或给出不单独检查的原因。一个检查可比较整个字，但必须能发现所关联字段的错误。排除的编号比较另列，不能算作已覆盖。

以下用一个寄存器说明从设计到计划的过程。各步只摘录相关字段，合在一起的完整文件见 [YAML 示例](../Model/example/GenericBlock_model.yaml)。

<a id="example"></a>

## 1. 从设计行为确定验证目标

[示例 RTL](../Model/example/inputs/GenericBlock/GenericBlock.sv) 的默认位宽是 8 位，[本例配置](../Model/example/GenericBlock_model.yaml#L3-L5) 将 `WIDTH` 设为 32。时钟从低变高的瞬间称为上升沿，相邻两个上升沿之间称为一拍。

```systemverilog
module GenericBlock #(
    parameter int WIDTH = 8
) (
    input logic clock,
    input logic reset,
    input logic enable,
    input logic [WIDTH-1:0] data_in,
    output logic [WIDTH-1:0] data_out
);
    always_ff @(posedge clock) begin
        if (reset)
            data_out <= '0;
        else if (enable)
            data_out <= data_in;
    end
endmodule
```

可对照[完整记录](../Model/example/GenericBlock_model.yaml)、[验证计划](../Model/example/GenericBlock_verification_plan_zh.md)和[追溯索引](../Model/example/GenericBlock_trace.md)阅读。

### 步骤一：核对功能树 FEAT

先核对设计中列出的功能。若只有规格或 RTL，先按[设计描述规范](../Design/README.md#feature-tree)整理功能树，验证计划直接引用这棵树。

从输入端看，`reset` 决定是否清零，`enable` 在非复位时决定是否写入。再从输出端问：如果两者都无效，寄存器该怎么办？这样就不会只看到两处赋值，漏掉第三种结果“保持”。

| 功能显示标签 | 职责 | 直接上级 ID |
| --- | --- | --- |
| `L1:FEAT-REG` | 保存一个 32 位数据字 | 无，作为总览 |
| `L2:FEAT-RESET` | 同步清零，包括与写入冲突时的处理 | `FEAT-REG` |
| `L2:FEAT-UPDATE` | 按使能写入新值或保留旧值 | `FEAT-REG` |

`title` 是名称，`parent` 指向上级，`summary` 概括职责，`flow` 说明一笔操作如何完成。`highlights` 引用下一步定义的行为。`L1`、`L2` 是根据 `parent` 算出的层级，不写入 ID。

以复位子功能为例，`parent` 引用[同一功能树](../Model/example/GenericBlock_model.yaml#L13-L30)中的寄存器。

```yaml
features:
  FEAT-RESET:
    title: 同步复位
    parent: FEAT-REG
    summary: 复位能清除已有数据，也能阻止同拍的写入。
    highlights: [BEH-CLEAR]
    flow: 上游让 reset 在上升沿有效。此时 data_in 不参与更新，下游在沿后读到零。
```

### 步骤二：核对每条 BEH 及其依据 SRC

按功能展开[预期行为](../Design/README.md#behavior)，沿[来源记录](../Traceability/README.md#source-identity)核实条件、结果和时序。本例只有 RTL。若代码本身把优先级写反了，照着它推导的预期也会错。即使检查全部通过，也不能证明设计符合独立规格。

两个子功能共包含三条可以独立判断的行为：

```text
L1:FEAT-REG
│
├── L2:FEAT-RESET
│   └── BEH-CLEAR
│
└── L2:FEAT-UPDATE
    ├── BEH-LOAD
    └── BEH-HOLD
```

| 预期行为 | `clock` 上升沿采到的条件 | 寄存器更新后的预期结果 | 来源 |
| --- | --- | --- | --- |
| `BEH-CLEAR` | `reset=1`，`enable` 任意 | `data_out` 清零，忽略本次写入 | [SRC-RESET](../Model/example/GenericBlock_trace.md#SRC-RESET)：复位分支优先 |
| `BEH-LOAD` | `reset=0`、`enable=1` | `data_out` 等于该上升沿采到的 `data_in` | [SRC-WRITE](../Model/example/GenericBlock_trace.md#SRC-WRITE)：整字写入 |
| `BEH-HOLD` | `reset=0`、`enable=0` | 保持原值，直到下一次写入或复位 | [SRC-WRITE](../Model/example/GenericBlock_trace.md#SRC-WRITE)：没有其他赋值分支 |

`SRC` 和 `BEH` 在 YAML 中分别写入 [`sources`](../Model/README.md#yaml-source) 和 [`behaviors`](../Model/README.md#yaml-behavior)。这里先写设计规则，第 2 节再补每条行为必填的 `checks`：

```yaml
sources:
  SRC-RESET:
    kind: implementation
    path: inputs/GenericBlock/GenericBlock.sv
    sha256: b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6
    ranges:
      - [5, 7]
      - [11, 14]
    basis: 上升沿先判断 reset 并清零，只有 else 分支才检查 enable。
behaviors:
  BEH-CLEAR:
    feature: FEAT-RESET
    when: reset=1，enable 任意
    expect: 输出清零，忽略写入
    timing: 本次上升沿后清零
    flow: 复位选择零值而不是输入数据；即便使能为高，写入也不会生效
    ports: [clock, reset, enable, data_out]
    sources: [SRC-RESET]
```

<a id="testpoints"></a>

### 步骤三：从可能的错误确定 TP

逐条检查 `BEH`，列出可能独立出错的地方。同一条行为在不同条件下可能暴露不同的错误。

| 设计行为 | 潜在错误 |
| --- | --- |
| BEH-CLEAR | 复位后没有清零 |
| BEH-CLEAR | 复位和写入同时发生时，写入错误地优先 |
| BEH-LOAD | 复位解除后的第一拍无法正常写入 |
| BEH-LOAD | 连续两拍写入时漏掉一次写入 |
| BEH-HOLD | 禁止写入时仍然更新了数据 |

把要一起验证的风险归入同一个 `TP`，不必照抄功能树。本例的 `TP-RESET` 既要核对 `FEAT-RESET` 下的清零行为，还要核对 `FEAT-UPDATE` 下的写入行为。`TP-UPDATE` 也要查写入，但关心的是连续两拍有没有漏写。其他模块的划分例子见[为什么同时需要 FEAT 和 TP](../../../../README.md#feat-tp)。

先写目标、优先级和验证手段，第 4 节再填 `bindings`：

```yaml
testpoints:
  TP-RESET:
    goal: 复位压过写入，解除后第一拍即可写入
    priority: P0
    method: simulation
  TP-UPDATE:
    goal: 连续写入时每拍都更新，禁止写入后不再变化
    priority: P1
    method: simulation
```

`goal` 写要验证的要求，`priority` 表示优先级。后续操作依赖可靠的初始状态，所以本例把复位列为 P0。`method` 是必填字段，`simulation` 是它的取值，表示用仿真验证；另两种取值是 `formal`（形式验证）和 `review`（审阅）。具体比较方法写在 `BEH.CHK` 中。

## 2. 正确性：设计场景和检查方法

<a id="scenarios"></a>

### 步骤一：根据 BEH 和 TP 推导 SCN

设计场景时，先想一个错误实现，再选能把它和正确实现区分开的输入。对 `TP-RESET`，只做一次复位不够：

| 场景 | 前提和操作 | 能暴露的错误 |
| --- | --- | --- |
| `SCN-RESET` | 先写非零 A，再让 `reset=1, enable=0` | 如果初值就是零，复位失效也可能看不出来 |
| `SCN-BOTH` | 先写 A，再同时请求复位和写入 B。A、B 非零且不同 | 输出 A 表示保留旧值，B 表示写入抢先，只有零才正确 |
| `SCN-PAIR` | 复位后紧接着写 A，下一拍写 B | 解除复位晚一拍或连续写入漏掉一拍 |

`SCN` 说明前提和操作顺序，激励是用具体信号值实现这些操作。下面只写冲突场景，另见[四个场景的完整定义](../Model/example/GenericBlock_model.yaml#L123-L142)。

```yaml
scenarios:
  SCN-BOTH:
    title: 同时请求复位和写入
    given: 已写入 0x12345678，确保保持旧值与清零可以区分。
    steps: [在同一上升沿前置 reset=1、enable=1，输入不同的非零值 0xA5A5A5A5，保持一拍。]
```

若采用[知识库建议](../Extensions/README.md#catalog)，需按接口的接受条件细化场景。例如，寄存器连续写入要求相邻两个上升沿都采到 `reset=0, enable=1`；对握手接口，连续两拍拉高 `valid` 未必连续接收，还要看 `ready`。是否采纳候选要有设计依据，见[候选评审](../Model/example/GenericBlock_model.yaml#L307)。

<a id="behavior-checks"></a>

### 步骤二：从 BEH 推导 CHK

`SCN` 说明怎样施加输入，`CHK` 说明观察到什么才算正确。两者可能提到同一个信号和时钟沿，但用途不同：场景要求在沿前拉高 `reset`，检查则以沿上实际采到的 `reset` 为准。

从 `BEH` 的生效条件和时序确定检查时机，再根据预期结果选择观察对象和比较方法：

```text
BEH                         CHK

when ───────┐
            ├─────────────► sample
timing ─────┘

expect ─────┬─────────────► observe
            └─────────────► compare
```

<a id="check-names"></a>

`CHK` 代表一条 `BEH` 下的局部检查名。按判据取[小写局部名](../Model/README.md#identifiers)，例如 `zero` 表示比对零值，`input` 表示比对本拍输入。验证关联引用检查时写全名。

| BEH.CHK | 采样时机 | 比较方法 |
|---|---|---|
| `BEH-CLEAR.zero` | `reset=1` 的上升沿更新后 | 输出的 32 位全部为确定的零 |
| `BEH-LOAD.input` | `reset=0` 且 `enable=1` 的上升沿更新后 | 输出等于该上升沿采到的输入 |
| `BEH-HOLD.previous` | `reset=0` 且 `enable=0` 的上升沿更新后 | 输出等于更新前的保存值 |

`TP-RESET` 只用前两项。`SCN-RESET` 和 `SCN-BOTH` 都要检查清零，复用 `BEH-CLEAR.zero`。反过来，同一个场景也能检查多个行为。例如在 `SCN-PAIR` 中，若还要核对起始拍的清零，可另加一项关联；本例只安排了后两拍的写入检查。

给第 1 节的 `behaviors` 补上 `checks`。`sample` 规定检查时机，`observe` 指出观察对象，`compare` 给出通过条件。可选的 `implementation_hint` 提醒测试作者怎样实现检查，不能代替判据。

```yaml
behaviors:
  BEH-CLEAR:
    checks:
      zero:
        sample: 每个 reset=1 的上升沿完成寄存器更新后
        observe: data_out
        checked_ports: [data_out]
        compare: 32 位必须全部为已知零，不因 enable 为高而跳过
```

`BEH.ports` 说明哪些信号与行为有关，`observe` 说明计算和判错要读什么，`checked_ports` 只列判据直接比较的顶层输出或双向端口。上例读取 `reset` 来决定何时检查，但被判定对错的是 `data_out`。不能把全部关联端口复制进比较清单。

<a id="scenario-matrix"></a>

### 步骤三：评审必查的行为与场景组合

先对照设计依据列出必查组合，不要从已有的测试倒推。以下摘自[行为与场景评审](../Model/example/GenericBlock_model.yaml#L143-L163)：

| BEH | SCN | 结论 | 原因 |
|---|---|---|---|
| `BEH-CLEAR` | `SCN-RESET` | 必查 | 排除复位后仍保留旧值的错误 |
| `BEH-CLEAR` | `SCN-BOTH` | 必查 | 单独复位不能验证优先级 |
| `BEH-LOAD` | `SCN-BOTH` | 不适用 | 冲突沿应清零，不能同时要求写入 B |
| `BEH-LOAD` | `SCN-PAIR` | 必查 | 解除复位后第一拍就必须能写入 |

这张表列出本例与 `TP-RESET` 有关的组合，不代表所有 `BEH × SCN`。`scenario_reviews` 中，`required` 要有验证关联，`excluded` 不应安排关联，`unknown` 要引用 `OPEN` 跟进。没有评审记录的组合只是尚未评审，不能当成不适用。

<a id="coverage"></a>

## 3. 功能覆盖：从风险确定采样和分档

即使所有执行过的清零检查都通过了，也可能从未出现过复位与写入冲突。`TP-RESET` 需要分别确认三种情况：单独复位、同拍冲突、解除复位后立即写入。前两种看同一个上升沿，第三种要看相邻两拍。

<a id="point-vs-bin"></a>

### 步骤一：提取需要观察的变量，得到 CP 和 CP.BIN

从 `SRC-RESET` 和 `SRC-WRITE` 可以看出，`reset` 和 `enable` 决定寄存器的操作。两个 `CP` 在每个 `clock` 上升沿采样，复位时也采 `enable`，否则会漏掉冲突。

每个 `CP` 下定义一个或多个 `BIN`。普通档和交叉档都用[小写局部名](../Model/README.md#identifiers)，引用时带上所属 `CP` 或 `CROSS` 的标签。本例把每个信号的 0、1 分成两档：

```text
CP-RESET
├── asserted    reset=1
└── released    reset=0

CP-ENABLE
├── enabled     enable=1
└── disabled    enable=0
```

机器记录中，每个点用独立 ID，`expression` 指定采样量，`sample` 指定事件，`bins` 下的 `match` 定义命中条件：

```yaml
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
```

<a id="cross-sampling"></a>

### 步骤二：根据同拍组合定义 CROSS 和 CROSS.BIN

`CROSS` 组合至少两个采样事件相同的 `CP`。这里的采样事件都是 `clock` 上升沿。判断某个交叉分档是否命中时，必须使用**同一个上升沿**的样本。第一拍 `reset=1`、第二拍 `enable=1`，不能拼成一次冲突。

```text
CP-RESET ────┐
             ├── CROSS-CMD
CP-ENABLE ───┘       │
                     ├── idle
                     ├── write
                     ├── reset
                     └── both
```

| reset | enable | CROSS.BIN | 含义 |
|---|---|---|---|
| 0 | 0 | CROSS-CMD.idle | 保持 |
| 0 | 1 | CROSS-CMD.write | 写入 |
| 1 | 0 | CROSS-CMD.reset | 单独复位 |
| 1 | 1 | CROSS-CMD.both | 复位与写入冲突 |

[CROSS-CMD](../Model/example/GenericBlock_model.yaml#L252-L277) 的 `points` 列出参与交叉的 `CP`，`mode: full` 要求列全组合。以冲突档为例，`combinations` 按 `points` 的顺序引用两个普通分档：

```yaml
crosses:
  CROSS-CMD:
    bins:
      both:
        label: 复位与写入同时请求
        combinations:
          - [CP-RESET.asserted, CP-ENABLE.enabled]
        at_least: 1
```

### 步骤三：根据相邻两拍定义时序分档（Transition Bin）

四个交叉分档全部命中，也不能说明复位解除后的第一拍曾经写入。把每拍的 `{reset, enable}` 按顺序记成两位命令，下面的序列就漏掉了立即写入：

```text
第1拍    第2拍    第3拍
 10  ──►  00  ──►  01
复位      空闲      写入
```

因此增加 `CP-SEQUENCE`，每个上升沿采一次两位命令。时序分档仍是 `CP.BIN`，用 `match.kind=transition` 表示连续样本的变化。

```text
CP-SEQUENCE
│
├── first
│   └── {10, 11} → 01
│
└── pair
    └── 01 → 01，且两次输入数据不同
```

`SCN-PAIR` 的命令依次为 `10 → 01 → 01`。第 2 拍能命中 `TP-RESET` 要求的 `CP-SEQUENCE.first`；第 3 拍若写入不同数据，还能命中 `TP-UPDATE` 要求的 `CP-SEQUENCE.pair`。两个目标共用一个覆盖点，关注不同分档。

见 [CP-SEQUENCE 的 YAML 定义](../Model/example/GenericBlock_model.yaml#L223-L250)。`steps` 匹配同一场景内的连续样本，`guard` 在末步判断两次写入的数据是否不同。

### 步骤四：按分档统计达标情况

每次采样先判断命中哪些分档，再把各档的累计命中次数与各自的 `at_least` 比较。一档多命中几次，不能弥补另一档的漏测。

以 [CROSS-CMD](../Model/example/GenericBlock_model.yaml#L252-L277) 为例，假设四档的命中次数如下。这是计算示例，不是仿真结果。

| 交叉分档 | 要求次数 | 假设命中次数 | 结果 |
|---|---|---|---|
| `CROSS-CMD.idle` | 1 | 10 | 达标 |
| `CROSS-CMD.write` | 1 | 5 | 达标 |
| `CROSS-CMD.reset` | 1 | 2 | 达标 |
| `CROSS-CMD.both` | 1 | 0 | 未达标 |

只统计这个交叉、每档等权时，达标率为 3/4，即 75%。如果只看 `TP-RESET` 在这个交叉中要求的 `reset` 和 `both` 两档，则是 1/2。两者的分母不同，都不能当作整个模块的覆盖率。`ignore` 档不要求命中；`illegal` 档一旦出现就要报告。

同一采样事件对同一档只计一次，即使多个目标共用这份证据。需要主动制造的错误输入也可以是 `cover` 档。例如要求 DUT 拒绝无效请求，就要统计请求确实到达，并另查拒绝行为；不应把该输入本身标成 `illegal`。

统计时保留配置、实例、场景、采样事件和完整档名。一个场景命中某档，不能证明另一个场景也已执行。报告须注明统计范围和分母，单列非法命中和未决项。

<a id="binding"></a>

## 4. 建立验证关联（Binding）

把前面定义的场景、检查和分档放进各目标的 `bindings`，就得到这份寄存器验证计划。表中每项关联对应一次**安排**，不代表规定了测试次数。

| TP | SCN | BEH.CHK | 需要命中的档 |
| --- | --- | --- | --- |
| `TP-RESET` | `SCN-RESET` | `BEH-CLEAR.zero` | `CROSS-CMD.reset` |
| `TP-RESET` | `SCN-BOTH` | `BEH-CLEAR.zero` | `CROSS-CMD.both` |
| `TP-RESET` | `SCN-PAIR` | `BEH-LOAD.input` | `CP-SEQUENCE.first` |
| `TP-UPDATE` | `SCN-PAIR` | `BEH-LOAD.input` | `CROSS-CMD.write`、`CP-DATA.low`、`CP-DATA.high`、`CP-SEQUENCE.pair` |
| `TP-UPDATE` | `SCN-HOLD` | `BEH-HOLD.previous` | `CROSS-CMD.idle` |

第三、四项使用相同的场景和检查，但目标不同。`TP-RESET` 关心复位解除后能否立即写入，`TP-UPDATE` 关心连续写入和数据范围。下面是补全后的复位目标：

```yaml
testpoints:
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
```

<a id="check-bins"></a>

仿真目标下的每项关联选一个 `SCN`、一个 `BEH.CHK`，按需引用零个或多个 `BIN`。在同一份计划里，`(TP, SCN, BEH.CHK)` 唯一；新增分档就补进已有的 `bins`。形式验证或审阅不需要激励时，`SCN` 可以省略。

检查和计数各自执行，不要等分档命中才检查。例如连续写入时，每拍都要比较输出，第二拍才能判断是否命中连续写入档。

<a id="plan-views"></a>

## 5. 从验证目标和功能树读计划

两张图展示[同一份计划](../Model/example/GenericBlock_verification_plan_zh.md)的两种查法。箭头表示查找方向，不是执行顺序；虚线表示按需追踪的分档或未决问题。图中的 `BEH.CHK`、`CP.BIN` 和 `CROSS.BIN` 表示引用格式，实际写法见[标签与术语](../../../../README.md#glossary)。

### 从 TP 查看验证安排

```mermaid
flowchart TB
    TP -->|验证关联| LINK["(TP, SCN, BEH.CHK)"]
    LINK -->|仿真必填| SCN
    LINK --> CHK["BEH.CHK"]
    CHK --> BEH
    BEH --> FEAT
    BEH --> SRC
    LINK -.-> SLOT["CP.BIN"]
    SLOT --> CP
    LINK -.-> XSLOT["CROSS.BIN"]
    XSLOT --> CROSS
    CROSS --> CP
    LINK -.-> OPEN
```

从 [TP-RESET](../Model/example/GenericBlock_verification_plan_zh.md#TP-RESET) 的冲突关联出发，沿 `SCN-BOTH` 找到输入步骤，沿 `BEH-CLEAR.zero` 找到清零判据及其设计依据，沿 `CROSS-CMD.both` 找到如何判断两个请求确实在同一拍出现。后两项分别规定如何判错和如何计数。

### 从 FEAT 核对有无遗漏

```mermaid
flowchart TB
    FEAT["L1:FEAT"] --> SUB["L2:FEAT"]
    SUB --> BEH
    BEH --> SRC
    BEH --> PAIR["BEH × SCN"]
    SCN --> PAIR
    PAIR -.-> OPEN
    BEH --> CHK["BEH.CHK"]
    CHK -->|反查验证关联| LINK["(TP, SCN, BEH.CHK)"]
    LINK --> TP
    LINK -.-> SLOTS["CP.BIN / CROSS.BIN"]
```

图中展开了一个二级功能。实际评审时，逐级检查每个功能直接拥有的行为，包括父功能自己的行为。先依据 `SRC` 评审哪些 `BEH × SCN` 必查，再从每项检查反查有哪些目标安排了它。将带场景的关联按行为和场景去重，与[必查组合](#scenario-matrix)对照，既能找出漏项，也能发现不该安排的组合。

例如，[同步复位](../Model/example/GenericBlock_verification_plan_zh.md#FEAT-RESET)下只有一条 `BEH-CLEAR`。即使它已经关联了 `TP-RESET`，仍要确认单独复位和同拍冲突这两个必查场景都已安排。仅凭功能或行为已有目标，不能断定计划完整。

<a id="plan-review"></a>

### 评审验证计划

从设计接口反查计划，而非只看已建的目标。若三路查询只比较了第一路，即使索引值分档都命中，另外两路接反仍可能漏检。逐组确认每个通道的选择、边界、并发与取消；无法确定的单独列为 `OPEN`。端口有判据也不能证明所有位、所有模式均已安排。

再按[验证关联](../Model/README.md#yaml-binding)逐项核对比较对象和实施前提。默认取 CHK 的 `checked_ports` 和 TP 的 `prerequisites`。例如一个 PC 读检查适用于十路输出，`SCN-PC-LANES` 检查全部十路，可直接继承；`SCN-PC-WRAP` 只比较普通口 1 和目标口 0，应在该关联列出这两个实际端口。如果只有回绕场景需要看到内部指针，就只给它填写完整的内部观测前提。不能因为另一个场景比较过十路，就把十路都计入本次安排。

核对每条[候选引用](../Model/README.md#yaml-plan-link)究竟直接检查哪个字段，哪些只作条件。若以 ROB 内部冲刷为起点验证重定向，列出内部触发事件、接收端和 CSR 响应约束。没有观察到触发，不能算作通过；没有规定等待上限，不能将测试环境超时当成设计违例。

沿功能树逐级核对每条行为，再检查计划能否暴露预想的错误。第一种遗漏可以通过[模型校验](../Model/README.md#validation)发现，后两种还要核对场景、采样和判据的实际含义：

| 计划中的问题 | 怎么发现 |
| --- | --- |
| 删掉单独复位，只保留冲突复位 | `BEH-CLEAR` 仍有人查，但必查的 `BEH-CLEAR × SCN-RESET` 没有关联。逐对核对 `scenario_reviews` |
| 把 `SCN-BOTH` 绑定到 `CROSS-CMD.reset` | 场景要求 `enable=1`，分档要求 `enable=0`，同一拍无法满足。逐档检查可达性 |
| 连写 A、B 后只比较末值 | 漏写 A 也会通过。`BEH-LOAD.input` 要在每次写入后比较 |

如果规则不变，只是新增一项风险、操作顺序或判断方法，分别补 `TP`、`SCN` 或 `BEH.CHK`，再更新关联。改变采样对象或事件时另建 `CP`；只细分取值时在原 `CP` 下增改 `BIN`，同时核对交叉和引用。若设计本身改变，先[追踪变更影响](../Traceability/README.md#review)。

<a id="execution"></a>

## 6. 从计划到测试用例（Test Case）

验证关联记录验证安排，不是可执行的用例。一个用例可以实现多项关联；一项关联也可能需要多组数据或多个用例。下面只演示如何落实计划，不是测试记录。

### 复位与写入冲突

取[第二项关联](../Model/example/GenericBlock_model.yaml#L300-L302)，按 `SCN-BOTH` 先在非复位状态写入 A（`0x12345678`），确认已写入。下一上升沿前设 `reset=1`、`enable=1`，送入 B（`0xA5A5A5A5`）。

```text
操作前状态        冲突沿输入                         冲突沿更新后期望
0x12345678   +    reset=1, enable=1, data_in=B   →   data_out=0x00000000
```

沿上读取实际输入，沿后等寄存器更新稳定再比较输出。这两次观察可以得出不同的结论：

| `{reset, enable}` | 沿后输出 | `CROSS-CMD.both` | `BEH-CLEAR.zero` |
|---|---|---|---|
| `11` | 全零 | 命中 | 通过 |
| `11` | A 或 B | 命中 | 失败：保留旧值或误写新值 |
| `10` | 全零 | 未命中 | 清零通过，但没测到冲突 |
| `01` | B | 未命中 | 清零条件未触发，不能记为清零通过 |

第二种情况是冲突已发生、结果不符合预期；后两种情况则没有制造出冲突，应先核对激励和采样时机。两类问题需要分别处理。

执行时按目标的 `method` 选择验证手段。不要把无场景的审阅或形式验证自动改为仿真。仿真时分别记录场景是否触发、检查是否执行、执行后是否通过，以及各档是否达到门槛。缺少判据时跟进 `OPEN`，不能凭没有报错或覆盖达标判定 DUT 正确。
