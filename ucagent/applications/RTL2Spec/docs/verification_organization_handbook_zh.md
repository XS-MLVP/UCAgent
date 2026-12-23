
# 芯片验证计划参考手册

验证计划要说清楚四件事：设计有什么要求，怎样让错误显现，怎样判定结果，怎样确认关键情况确实发生过。手册用一个 32 位寄存器 `GenericBlock`，从复位和写入的优先级讲到一份可追溯的验证计划。

## 术语与基本概念

被测设计（DUT）是要验证的模块。规格说明（Spec）写明设计要求，寄存器传输级代码（RTL）描述具体实现。下文用标签引用计划里的定义，`*` 代表自取的名字。点号左边是所属对象，右边是它内部的局部名，如 `BEH-CLEAR.zero`。

| 术语 | 它回答的问题 | 标签或引用方式 |
| --- | --- | --- |
| [功能 / 特性（Feature）](#feature-tree) | 模块提供什么能力？能分成哪些子功能？ | `L1:FEAT-REG`、`L2:FEAT-RESET` 显示层级；引用只写 `FEAT-*` |
| [来源（Source）](#source-identity) | 这条结论依据哪个版本的哪份文件、其中哪几段原文？ | `SRC-*` |
| 预期行为（Expected Behavior） | 满足什么条件时，模块应该在何时产生什么结果？ | `BEH-*` |
| 验证目标（Testpoint） | 哪个设计要求或风险值得专门验证？ | `TP-*` |
| 场景（Scenario） | 从什么状态出发，按什么顺序施加哪些输入？ | `SCN-*` |
| [正确性检查（Check）](#behavior-checks) | 何时观察什么结果，怎样判断它是否符合预期？ | [`BEH.CHK`](#check-names)，如 `BEH-CLEAR.zero` |
| [功能覆盖点（Coverpoint）](#point-vs-bin) | 何时、在什么条件下测量什么量？ | `CP-*`，如 `CP-RESET` 在每个上升沿采样 `reset` |
| [普通分档（Bin）](#point-vs-bin) | 一个覆盖点的哪些取值或变化序列算作同一种情况？ | `CP.BIN`，如 `CP-RESET.asserted` |
| [交叉覆盖（Cross）](#cross-sampling) | 需要在同一次采样中组合哪些覆盖点？ | `CROSS-*`，例如 `CROSS-CMD` 组合复位与写使能两个点 |
| [交叉分档（Cross Bin）](#cross-sampling) | 各覆盖点分别命中哪一档，才算命中这个组合？ | `CROSS.BIN`，如 `CROSS-CMD.both` |
| [验证关联（Binding）](#binding) | 为了验证这个目标，在哪个场景下用哪项检查？还要覆盖哪些情况？ | 归属一个 `TP`，不单独编号。见[检查与分档的关系](#check-bins) |
| 候选评审 | 一条知识库建议适合当前对象吗？ | `reviews`，按对象和通用配对定位 |
| [行为与场景评审](#scenario-matrix) | 在这个具体场景里，是否必须检查这条行为？ | `scenario_reviews`，每对 `BEH`、`SCN` 最多一项 |
| 未决问题（Open issue） | 哪项结论还不能确定，影响什么，怎样解决？ | `OPEN-*` |
| 测试用例（Test case） | 怎样把计划落实成可执行的测试？ | 在执行阶段引用具体的验证关联，计划阶段不分配用例 ID |

### 同一次操作中的预期、场景、检查和覆盖

假设一个寄存器规定复位优先于写入。要验证这条规定，就得让复位和写入请求发生冲突。下面四句话描述的是同一次操作，但用途不同。

| 概念 | 在这个问题里是什么意思？ |
| --- | --- |
| 预期行为 | 上升沿采到复位有效，更新后输出就应清零，即使此时也请求写入 |
| 场景 | 先存入非零值 A，再同时请求复位和写入另一个非零值 B |
| 正确性检查 | 等寄存器更新完成，逐位检查输出是否全为零 |
| 功能覆盖 | 统计有没有在同一个上升沿采到复位和写使能同时有效 |

假设这次输出错误地变成了 B。同一拍可以得出两个不同的结论：

```text
上升沿：复位和写入请求同时有效，输入为 B
├── 看沿上的输入：两种请求相遇了吗？ → 是，冲突分档命中
└── 等更新后看输出：结果清零了吗？   → 否，清零检查失败
```

反过来，如果只试过单独复位，即使每次都正确清零，也不知道发生冲突时会怎样。检查和覆盖分别回答“做得对吗”和“这种情况出现过吗”。

## 总体架构

**写计划时，从 `TP` 看一项风险怎么查；评审时，从 `FEAT` 看哪些要求还没安排。** 两张图展示同一份计划。箭头表示查找方向，不表示执行顺序；虚线表示按需追踪的分档或未决问题。

### 从 TP 查看验证安排

```mermaid
flowchart TB
    TP -->|验证关联| LINK["(TP, SCN, BEH.CHK)"]
    LINK --> SCN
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

一项仿真关联选一个场景和一项检查，可以再引用多个分档。以复位冲突为例，沿 `SCN-BOTH` 找到输入步骤，沿 `BEH-CLEAR.zero` 找到清零判据和设计依据，沿 `CROSS-CMD.both` 确认两个请求是否同拍出现。

### 从 FEAT 核对有无遗漏

```mermaid
flowchart TB
    FEAT["L1:FEAT"] --> SUB["L2:FEAT"]
    FEAT --> BEH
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

逐级展开功能，分别核对本级和子功能的行为。每条 `BEH` 只归属一个直接功能。先根据 `SRC` 评审哪些 `BEH × SCN` 必查，再反查计划中实际安排的组合。两者相减就能找出漏项：例如只安排了单独复位，清零虽然有人查，复位与写入冲突时的优先级却没人查。

## 1. 从 RTL 和 Spec 确定功能、行为与验证目标

[示例 RTL](../examples/GenericBlock/GenericBlock.sv) 的默认位宽是 8 位，[本例配置](../examples/GenericBlock/rtl2spec.json) 将 `WIDTH` 设为 32。时钟从低变高的瞬间称为上升沿，相邻两个上升沿之间称为一拍。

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

下文的 JSON 片段按步骤展示本次新增或补充的字段，不能单独作为完整计划提交。可对照[完整记录](../examples/GenericBlock/model/GenericBlock_model.json)、[验证计划](../examples/GenericBlock/model/GenericBlock_verification_plan_zh.md)和[追溯索引](../examples/GenericBlock/model/GenericBlock_trace.md)阅读。

<a id="feature-tree"></a>

### 步骤一：按设计职责划分 FEAT

阅读 Spec 和 RTL，从使用者能理解的职责出发列出 `FEAT`。顶层功能可继续拆成子功能；用 `parent` 指向直接上级。

从输入端看，`reset` 决定是否清零，`enable` 在非复位时决定是否写入。再从输出端问：如果两者都无效，寄存器该怎么办？这样就不会只看到两处赋值，漏掉第三种结果“保持”。

| 功能显示标签 | 职责 | 直接上级 ID |
| --- | --- | --- |
| `L1:FEAT-REG` | 保存一个 32 位数据字 | 无，作为总览 |
| `L2:FEAT-RESET` | 同步清零，包括与写入冲突时的处理 | `FEAT-REG` |
| `L2:FEAT-UPDATE` | 按使能写入新值或保留旧值 | `FEAT-REG` |

```text
L1:FEAT-REG
├── L2:FEAT-RESET
└── L2:FEAT-UPDATE
```

`title` 是名称，`parent` 指向上级，`summary` 概括职责，`flow` 说明一笔操作如何完成。`highlights` 引用下一步定义的行为。`L1`、`L2` 是根据 `parent` 算出的层级，不写入 ID。

```json
{
  "features": {
    "FEAT-REG": {
      "title": "数据寄存器",
      "summary": "每个上升沿，寄存器先判断是否复位，再看是否允许写入。即使两个请求同时到达，也只执行清零。",
      "highlights": [],
      "flow": "复位解除后，假设上游把 A 放到 data_in 并拉高 enable。上升沿后，下游从 data_out 读到 A。下一拍，上游把输入换成 B，同时拉低使能，下游读到的仍是 A。寄存器不会暂存 B；要在恢复时写入 B，上游必须在再次允许写入的上升沿提供 B。"
    },
    "FEAT-RESET": {
      "title": "同步复位", "parent": "FEAT-REG",
      "summary": "复位能清除已有数据，也能阻止同拍的写入。",
      "highlights": ["BEH-CLEAR"],
      "flow": "上游让 reset 在上升沿有效。此时 data_in 不参与更新，下游在沿后读到零。"
    },
    "FEAT-UPDATE": {
      "title": "写入与保持", "parent": "FEAT-REG",
      "summary": "复位无效时，写使能决定是接收新数据还是保留原值。",
      "highlights": ["BEH-LOAD", "BEH-HOLD"],
      "flow": "上游在上升沿前稳定 enable 和 data_in，下游在寄存器更新稳定后读取 data_out。"
    }
  }
}
```


<a id="source-identity"></a>

### 步骤二：把规则写成 BEH，并登记 SRC

`BEH` 记录可判断的设计规则：什么条件下，模块何时应产生什么结果。一条行为只归属一个直接功能（FEAT），可被多个验证目标（TP）复用。

`SRC` 记录依据及版本、文件位置。来源可以是 Spec、适用标准或 RTL。RTL 只能证明当前实现写了什么；若没有独立 Spec，文档要说明预期是从实现推导的。

本例没有独立规格，以下预期从 RTL 推导。寄存器先判断 `reset`，只在不复位时才判断 `enable`。两条来源分别记录优先级和数据更新规则：

- `SRC-RESET`：[控制信号声明](../examples/GenericBlock/GenericBlock.sv#L5-L7)和[复位分支](../examples/GenericBlock/GenericBlock.sv#L11-L14)。看哪个时钟沿生效、复位和写入谁优先。
- `SRC-WRITE`：[数据端口声明](../examples/GenericBlock/GenericBlock.sv#L8-L9)和[完整更新逻辑](../examples/GenericBlock/GenericBlock.sv#L11-L16)。看写入多少位，以及没有写入时是否还有别的赋值。

若 Spec 与 RTL 对同一条件给出不同结论，记录两边依据并登记 `OPEN`，标记矛盾。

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
| `BEH-CLEAR` | `reset=1`，`enable` 任意 | `data_out` 清零，忽略本次写入 | [SRC-RESET](../examples/GenericBlock/model/GenericBlock_trace.md#SRC-RESET)：复位分支优先 |
| `BEH-LOAD` | `reset=0`、`enable=1` | `data_out` 等于该上升沿采到的 `data_in` | [SRC-WRITE](../examples/GenericBlock/model/GenericBlock_trace.md#SRC-WRITE)：整字写入 |
| `BEH-HOLD` | `reset=0`、`enable=0` | 保持原值，直到下一次写入或复位 | [SRC-WRITE](../examples/GenericBlock/model/GenericBlock_trace.md#SRC-WRITE)：没有其他赋值分支 |

`SRC` 和 `BEH` 在 JSON 中分别写入 `sources` 和 `behaviors`：

```json
{
  "sources": {
    "SRC-RESET": {
      "kind": "implementation",
      "path": "inputs/GenericBlock/GenericBlock.sv",
      "sha256": "b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6",
      "ranges": [[5, 7], [11, 14]],
      "basis": "上升沿先判断 reset 并清零，只有 else 分支才检查 enable。"
    },
    "SRC-WRITE": {
      "kind": "implementation",
      "path": "inputs/GenericBlock/GenericBlock.sv",
      "sha256": "b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6",
      "ranges": [[8, 9], [11, 16]],
      "basis": "输入输出等宽。写入分支对整字赋值，两个条件都不成立时没有其他赋值。"
    }
  },
  "behaviors": {
    "BEH-CLEAR": {
      "feature": "FEAT-RESET",
      "when": "reset=1，enable 任意",
      "expect": "输出清零，忽略写入",
      "timing": "本次上升沿后清零",
      "flow": "复位选择零值而不是输入数据；即便使能为高，写入也不会生效",
      "ports": ["clock", "reset", "enable", "data_out"],
      "sources": ["SRC-RESET"]
    },
    "BEH-LOAD": {
      "feature": "FEAT-UPDATE",
      "when": "reset=0，enable=1",
      "expect": "保存本拍输入的新值",
      "timing": "本次上升沿后更新，可连续写入",
      "flow": "上游稳定数据并拉高使能；寄存器采样整字，更新后下游才能读到新值",
      "ports": ["enable", "data_in", "data_out"],
      "sources": ["SRC-WRITE"]
    },
    "BEH-HOLD": {
      "feature": "FEAT-UPDATE",
      "when": "reset=0，enable=0",
      "expect": "保持原值",
      "timing": "直到下一次写入或复位",
      "flow": "使能为低时，即使上游改变输入，下游仍读到原来的字",
      "ports": ["enable", "data_in", "data_out"],
      "sources": ["SRC-WRITE"]
    }
  }
}
```

| 字段 | 怎么读？ |
| --- | --- |
| `kind`、`path`、`sha256` | 资料类型、文件路径和内容摘要。`implementation` 表示来自实现，不是独立规格 |
| `ranges`、`basis` | 要合起来读的行段和原文要点。`[5, 7]` 包括第 5、6、7 行 |
| `feature`、`flow` | 行为属于哪个功能，输入和控制信号怎样影响结果 |
| `when`、`expect`、`timing` | 哪些条件下，应该发生什么，什么时候生效 |
| `ports`、`sources` | 这条行为涉及的端口名和引用的来源 ID。它们指向已有定义，不复制原文 |

### 步骤三：从可能的错误确定 TP

逐条检查 `BEH`，列出可能独立出错的地方。同一条行为在不同条件下可能暴露不同的错误。

| 设计行为 | 潜在错误 |
| --- | --- |
| BEH-CLEAR | 复位后没有清零 |
| BEH-CLEAR | 复位和写入同时发生时，写入错误地优先 |
| BEH-LOAD | 复位解除后的第一拍无法正常写入 |
| BEH-LOAD | 连续两拍写入时漏掉一次写入 |
| BEH-HOLD | 禁止写入时仍然更新了数据 |

我们可以按照风险之间的关联，将它们归纳成两个验证目标：

```text
TP-RESET
├── 复位后正确清零
├── 复位优先于写入
└── 复位解除后立即恢复写入

TP-UPDATE
├── 正常写入
├── 连续写入
└── 禁止写入时保持原值
```

`FEAT` 按设计职责组织，`TP` 按风险组织，两者没有上下级关系。`TP-RESET` 既要核对 `FEAT-RESET` 下的清零行为，还要核对 `FEAT-UPDATE` 下的写入行为。`TP-UPDATE` 也要查写入，但关心的是连续两拍有没有漏写。

先写目标、优先级和验证手段，第 4 节再填 `bindings`：

```json
{
  "testpoints": {
    "TP-RESET": {
      "goal": "复位压过写入，解除后第一拍即可写入",
      "priority": "P0",
      "method": "simulation"
    },
    "TP-UPDATE": {
      "goal": "连续写入时每拍都更新，禁止写入后不再变化",
      "priority": "P1",
      "method": "simulation"
    }
  }
}
```

`goal` 写要验证的要求，`priority` 表示优先级。后续操作依赖可靠的初始状态，所以本例把复位列为 P0。`method` 是必填字段，`simulation` 是它的取值，表示用仿真验证；另两种取值是 `formal`（形式验证）和 `review`（审阅）。具体比较方法写在 `BEH.CHK` 中。

## 2. 正确性：设计场景和检查方法

### 步骤一：根据 BEH 和 TP 推导 SCN

以 `TP-RESET` 为例。复位期间要查 `BEH-CLEAR`，解除复位后要查 `BEH-LOAD`。分别从行为的生效条件、控制信号的组合和前后两拍的关系设计场景。

#### 从行为的生效条件推导基本场景

`BEH-CLEAR` 要求在上升沿采到 `reset=1` 后清零。如果寄存器原本就是零，即使复位逻辑没有工作，也可能观察到零。因此，先让寄存器保存一个非零值。

```text
SCN-RESET:
  given: 寄存器中已保存非零值 A
  steps:
    - 设置 reset=1, enable=0
    - 经过一个时钟上升沿
```

设计场景时，先选能让正确行为和潜在错误产生不同结果的初始状态和输入。

#### 从控制条件组合推导冲突场景

`BEH-CLEAR` 的生效条件是 `reset=1`，`enable` 任意。这里的“任意”包含两种情况。

| reset | enable | 预期行为 |
|---|---|---|
| 1 | 0 | 清零 |
| 1 | 1 | 清零 |

如果误把写入判断放到复位之前：

```systemverilog
if (enable)
    data_out <= data_in;
else if (reset)
    data_out <= '0;
```

单独复位的测试仍然能通过。要暴露这个错误，必须同时请求复位和写入：

```text
SCN-BOTH:
  given: 寄存器中已保存非零值 A
  steps:
    - 设置 reset=1, enable=1
    - 设置 data_in=B，其中 B 非零且不等于 A
    - 经过一个时钟上升沿
```

让 A、B 都非零且互不相同，可以区分三种结果：

| 实际输出 | 可能发生的行为 |
|---|---|
| 0 | 正确清零 |
| A | 错误地保持原值 |
| B | 错误地执行了写入 |

#### 从行为之间的时序关系推导恢复场景

前两个场景都发生在复位期间。RTL 的 `else if (enable)` 没有额外的等待条件。要暴露恢复晚一拍的错误，就在解除复位的第一个上升沿尝试写入，不插入空拍。

| 输入信号 | 第 1 拍 | 第 2 拍 | 第 3 拍 |
| --- | --- | --- | --- |
| reset | 1 | 0 | 0 |
| enable | 0 | 1 | 1 |
| data_in | - | A | B |

```text
SCN-PAIR:
  steps:
    - 执行一次复位
    - 紧接着解除复位并写入 A
    - 下一拍继续写入 B
```

前两拍就能验证 `TP-RESET` 的恢复要求。增加第三拍，是为了让 `TP-UPDATE` 复用同一个场景，验证连续写入。检查时要逐拍读回 A、B，只看最后的 B 就会漏掉第一拍的错误。

`TP-RESET` 用到以下三个场景。`title` 是名称，`given` 说明初始条件，`steps` 按执行顺序列出操作。

```json
{
  "scenarios": {
    "SCN-BOTH": {
      "title": "同时请求复位和写入",
      "given": "已写入 0x12345678，确保保持旧值与清零可以区分。",
      "steps": [
        "在同一上升沿前置 reset=1、enable=1，输入不同的非零值 0xA5A5A5A5，保持一拍。"
      ]
    },
    "SCN-RESET": {
      "title": "单独复位",
      "given": "已写入非零值 0x12345678。",
      "steps": ["在上升沿前置 reset=1、enable=0，保持一拍。"]
    },
    "SCN-PAIR": {
      "title": "复位后连续写入两次",
      "given": "每一步均在上升沿前稳定输入并保持到采样结束。",
      "steps": [
        "先置 reset=1、enable=0，经过一个上升沿。",
        "紧接着解除复位，置 enable=1，写入 0x12345678。",
        "下一拍保持使能为高，不插入空拍，改写 0xA5A5A5A5。"
      ]
    }
  }
}
```

知识库能提示常见风险。例如 [候选评审](../examples/GenericBlock/model/GenericBlock_model.json#L196-L206) 中的 `reset_value.simultaneous` 提醒检查同拍冲突，`register_load.after_reset` 提醒检查恢复后的首次写入。是否适用仍要对照本模块的 `SRC` 判断，不能只靠目标名称生成计划。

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

`CHK` 是一条 `BEH` 下的局部检查名。按判据命名，例如 `zero` 表示比对零值，`input` 表示比对本拍输入。跨行为引用时写全名。

| BEH.CHK | 采样时机 | 比较方法 |
|---|---|---|
| `BEH-CLEAR.zero` | `reset=1` 的上升沿更新后 | 输出的 32 位全部为确定的零 |
| `BEH-LOAD.input` | `reset=0` 且 `enable=1` 的上升沿更新后 | 输出等于该上升沿采到的输入 |
| `BEH-HOLD.previous` | `reset=0` 且 `enable=0` 的上升沿更新后 | 输出等于更新前的保存值 |

`TP-RESET` 只用前两项。`SCN-RESET` 和 `SCN-BOTH` 都要检查清零，复用 `BEH-CLEAR.zero`。反过来，同一个场景也能检查多个行为。例如在 `SCN-PAIR` 中，若还要核对起始拍的清零，可另加一项关联；本例只安排了后两拍的写入检查。

给第 1 节的 `behaviors` 补上 `checks`。`sample` 规定检查时机，`observe` 指出观察对象，`compare` 给出通过条件。可选的 `implementation_hint` 提醒测试作者怎样实现检查，不能代替判据。

```json
{
  "behaviors": {
    "BEH-CLEAR": {
      "checks": {
        "zero": {
          "sample": "每个 reset=1 的上升沿完成寄存器更新后",
          "observe": "data_out",
          "compare": "32 位必须全部为已知零，不因 enable 为高而跳过"
        }
      }
    },
    "BEH-LOAD": {
      "checks": {
        "input": {
          "sample": "每个 reset=0 且 enable=1 的上升沿完成寄存器更新后",
          "observe": "data_out",
          "compare": "逐位比较本沿采到的 data_in；连续写入必须逐拍检查，遇未知位也报错",
          "implementation_hint": "在沿前保存期望字，沿后等寄存器更新稳定再比较"
        }
      }
    },
    "BEH-HOLD": {
      "checks": {
        "previous": {
          "sample": "reset=0 且 enable=0 的上升沿更新后",
          "observe": "data_out",
          "compare": "与已知的沿前保存值逐位比较，不与当前输入比较"
        }
      }
    }
  }
}
```

<a id="scenario-matrix"></a>

### 步骤三：评审必查的行为与场景组合

先对照设计依据列出必查组合，不要从已有的测试倒推。以下摘自[行为与场景评审](../examples/GenericBlock/model/GenericBlock_model.json#L107-L113)：

| BEH | SCN | 结论 | 原因 |
|---|---|---|---|
| `BEH-CLEAR` | `SCN-RESET` | 必查 | 排除复位后仍保留旧值的错误 |
| `BEH-CLEAR` | `SCN-BOTH` | 必查 | 单独复位不能验证优先级 |
| `BEH-LOAD` | `SCN-BOTH` | 不适用 | 冲突沿应清零，不能同时要求写入 B |
| `BEH-LOAD` | `SCN-PAIR` | 必查 | 解除复位后第一拍就必须能写入 |

这张表列出本例与 `TP-RESET` 有关的组合，不代表所有 `BEH × SCN`。`scenario_reviews` 中，`required` 要有验证关联，`excluded` 不应安排关联，`unknown` 要引用 `OPEN` 跟进。没有评审记录的组合只是尚未评审，不能当成不适用。

## 3. 功能覆盖：从风险确定采样和分档

即使所有执行过的清零检查都通过了，也可能从未出现过复位与写入冲突。`TP-RESET` 需要分别确认三种情况：单独复位、同拍冲突、解除复位后立即写入。前两种看同一个上升沿，第三种要看相邻两拍。

<a id="point-vs-bin"></a>

### 步骤一：提取需要观察的变量，得到 CP 和 CP.BIN

从 `SRC-RESET` 和 `SRC-WRITE` 可以看出，`reset` 和 `enable` 决定寄存器的操作。两个 `CP` 在每个 `clock` 上升沿采样，复位时也采 `enable`，否则会漏掉冲突。

```text
reset  ──────► CP-RESET
enable ──────► CP-ENABLE
```

每个 `CP` 下定义一个或多个 `BIN`。本例把每个信号的 0、1 分成两档：

```text
CP-RESET
├── asserted    reset=1
└── released    reset=0

CP-ENABLE
├── enabled     enable=1
└── disabled    enable=0
```

机器记录中，每个点用独立 ID，`expression` 指定采样量，`sample` 指定事件，`bins` 下的 `match` 定义命中条件：

```json
{
  "coverpoints": {
    "CP-RESET": {
      "sources": ["SRC-RESET"],
      "rationale": "分别记录复位有效和无效的采样沿，区分复位期间和正常工作的请求。",
      "sample": "每个 clock 上升沿",
      "expression": "reset",
      "bins": {
        "released": {"label": "未复位", "match": {"kind": "value", "value": 0}, "at_least": 1},
        "asserted": {"label": "复位", "match": {"kind": "value", "value": 1}, "at_least": 1}
      }
    },
    "CP-ENABLE": {
      "sources": ["SRC-WRITE"],
      "rationale": "区分有无写请求。复位时也要采样，否则会漏掉被复位压过的写请求。",
      "sample": "每个 clock 上升沿",
      "expression": "enable",
      "bins": {
        "disabled": {"label": "禁止写入", "match": {"kind": "value", "value": 0}, "at_least": 1},
        "enabled": {"label": "请求写入", "match": {"kind": "value", "value": 1}, "at_least": 1}
      }
    }
  }
}
```

这两个覆盖点可由多个目标复用。下面的例子中，目标通过交叉分档间接引用它们的普通分档。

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

`points` 列出参与交叉的 `CP`，`mode` 为 `full` 表示列全组合。每个交叉分档在 `combinations` 中引用各点的普通分档：

```json
{
  "crosses": {
    "CROSS-CMD": {
      "behaviors": ["BEH-CLEAR", "BEH-LOAD", "BEH-HOLD"],
      "rationale": "分别测过复位和写请求，仍可能从未发生冲突。按同一拍的两个输入区分四种组合。",
      "points": ["CP-RESET", "CP-ENABLE"],
      "mode": "full",
      "bins": {
        "idle": {"label": "保持", "combinations": [["CP-RESET.released", "CP-ENABLE.disabled"]], "at_least": 1},
        "write": {"label": "正常写入", "combinations": [["CP-RESET.released", "CP-ENABLE.enabled"]], "at_least": 1},
        "reset": {"label": "单独复位", "combinations": [["CP-RESET.asserted", "CP-ENABLE.disabled"]], "at_least": 1},
        "both": {"label": "复位与写入同时请求", "combinations": [["CP-RESET.asserted", "CP-ENABLE.enabled"]], "at_least": 1}
      }
    }
  }
}
```

`TP-RESET` 引用后两个分档，`TP-UPDATE` 引用前两个。`CROSS-CMD.both` 统计的是复位和写请求同时出现，不是两项操作都成功执行。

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

`steps` 按顺序匹配同一场景内的连续样本。`first` 允许前一拍为 `10` 或 `11`，后一拍必须为 `01`。`pair` 还用 `guard` 要求两笔写入的数据不同。

```json
{
  "coverpoints": {
    "CP-SEQUENCE": {
      "behaviors": ["BEH-LOAD"],
      "rationale": "单拍写入不能说明相邻两拍都写过，需分别确认连续写入和复位解除后立即写入。",
      "sample": "每个 clock 上升沿",
      "expression": "按 reset、enable 顺序拼接的两位命令",
      "bins": {
        "pair": {
          "label": "连续两拍写入不同数据", "at_least": 1,
          "match": {
            "kind": "transition", "guard": "两次 data_in 不同",
            "steps": [{"kind": "value", "value": "01"}, {"kind": "value", "value": "01"}]
          }
        },
        "first": {
          "label": "解除复位后立即写入", "sources": ["SRC-RESET"], "at_least": 1,
          "match": {
            "kind": "transition",
            "steps": [{"kind": "set", "values": ["10", "11"]}, {"kind": "value", "value": "01"}]
          }
        }
      }
    }
  }
}
```

### 步骤四：按分档统计达标情况

每次采样先判断命中哪些分档，再把各档的累计命中次数与各自的 `at_least` 比较。一档多命中几次，不能弥补另一档的漏测。

以 [CROSS-CMD](../examples/GenericBlock/model/GenericBlock_model.json#L153-L163) 为例，假设四档的命中次数如下。这是计算示例，不是仿真结果。

| 交叉分档 | 要求次数 | 假设命中次数 | 结果 |
|---|---|---|---|
| `CROSS-CMD.idle` | 1 | 10 | 达标 |
| `CROSS-CMD.write` | 1 | 5 | 达标 |
| `CROSS-CMD.reset` | 1 | 2 | 达标 |
| `CROSS-CMD.both` | 1 | 0 | 未达标 |

只统计这个交叉、每档等权时，达标率为 3/4，即 75%。如果只看 `TP-RESET` 在这个交叉中要求的 `reset` 和 `both` 两档，则是 1/2。两者的分母不同，都不能当作整个模块的覆盖率。`ignore` 档不要求命中；`illegal` 档一旦出现就要报告。

<a id="binding"></a>

## 4. 建立验证关联（Binding）

把 `TP-RESET` 的三项要求与场景、检查和覆盖分档配对。单独复位和冲突复位共用清零检查，但必须分别统计是否发生。

| 验证需求 | SCN | BEH.CHK | BIN |
|---|---|---|---|
| 单独复位能够清零 | SCN-RESET | BEH-CLEAR.zero | CROSS-CMD.reset |
| 复位优先于写入 | SCN-BOTH | BEH-CLEAR.zero | CROSS-CMD.both |
| 复位解除后立即恢复写入 | SCN-PAIR | BEH-LOAD.input | CP-SEQUENCE.first |

在 `testpoints` 中补全 `TP-RESET`，得到三项关联：

```json
{
  "TP-RESET": {
    "goal": "复位压过写入，解除后第一拍即可写入",
    "priority": "P0",
    "method": "simulation",
    "bindings": [
      {
        "scenario": "SCN-RESET",
        "check": "BEH-CLEAR.zero",
        "bins": ["CROSS-CMD.reset"]
      },
      {
        "scenario": "SCN-BOTH",
        "check": "BEH-CLEAR.zero",
        "bins": ["CROSS-CMD.both"]
      },
      {
        "scenario": "SCN-PAIR",
        "check": "BEH-LOAD.input",
        "bins": ["CP-SEQUENCE.first"]
      }
    ]
  }
}
```

<a id="check-bins"></a>

仿真目标下的每项关联选一个 `SCN`、一个 `BEH.CHK`，按需引用零个或多个 `BIN`。在同一份计划里，`(TP, SCN, BEH.CHK)` 唯一；新增分档就补进已有的 `bins`。形式验证或审阅不需要激励时，`SCN` 可以省略。

检查和计数各自执行，不要等分档命中才检查。例如连续写入时，每拍都要比较输出，第二拍才能判断是否命中连续写入档。

## 5. 从计划到测试用例（Test Case）

Binding 记录验证安排，不是可执行的用例。一个用例可以实现多项关联；一项关联也可能需要多组数据或多个用例。下面推演下游如何使用计划，不代表 RTL2Spec 已生成或运行测试。

### 复位与写入冲突

以 `TP-RESET` 下的冲突关联为例：

```json
{
    "scenario": "SCN-BOTH",
    "check": "BEH-CLEAR.zero",
    "bins": ["CROSS-CMD.both"]
}
```

按 `SCN-BOTH` 先在非复位状态写入 A（`0x12345678`），确认已写入。下一上升沿前设 `reset=1`、`enable=1`，送入 B（`0xA5A5A5A5`）。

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

### 计划评审与执行验收

**评审计划时**，从每个末级 `FEAT` 核对行为和依据。没有可确认行为时，登记有来源的 `OPEN`。每条 `BEH` 要有验证安排或明确的未决原因；每个必查的 `BEH × SCN` 都要能找到对应的关联。`SRC` 用于追溯设计依据，不用引用的源码行数代替功能完整性。

**执行仿真后**，逐项核对场景是否实际触发、检查是否执行并通过、必达分档是否各自达到门槛。未触发的场景要补测，失败的检查要查明原因。仅凭计划齐全、覆盖达标或没有报错，都不能判定 DUT 正确。
