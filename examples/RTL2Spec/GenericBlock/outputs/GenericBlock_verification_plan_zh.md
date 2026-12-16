
# GenericBlock 验证计划

> 模板结构版本：v14.0.0

适用范围、接口、行为、开放项和证据索引见同一基线的[设计文档](GenericBlock_design_document_zh.md)。

## 验证策略与 Testplan

### 验证策略

以参考寄存值模型检查同步复位、使能写入和保持，重点检查复位对写使能的优先级。激励在采样沿前稳定，并在非阻塞更新后观察输出。覆盖计划仅描述待执行目标，不代表仿真、断言或覆盖率已经运行。

**优先级原则**

- `P0`：在有效写入、禁止写入和复位三种条件下比较全部 32 位，检查沿间脉冲及复位与写使能冲突。
- `P1`：检查采样输入是否已知，并覆盖复位与写使能同时有效的上升沿。

### 验证架构与采样点

按[四沿示例](GenericBlock_design_document_zh.md#初始化到首次结果)复现 FIG-REGISTER-EDGES。参考模型在上升沿先判复位，再判写使能；监视器在非阻塞更新后比较全部 32 位。

T0 的输入和预期输出都是零，只能初始化模型，不能区分写入和复位。T1 用 CK-WRITE-ACCEPT 核对写入，T2 用 CK-HOLD 排除误写。T3 的前值、写入值和复位值互不相同，CK-RESET-PRIORITY 才能区分误保持、误写入和正确清零。

| 组件 | 责任 | 输入 / 输出 | 采样点或工件 |
| --- | --- | --- | --- |
| `stimulus` | 驱动时钟控制、复位、使能和写入数据 | `register.clock_reset`、`register.write` | 上升沿前设置输入 |
| `monitor` | 记录采样条件及输出变化 | 全部逻辑接口 | 上升沿条件与非阻塞更新后的 `register.value` |
| `checker` | 维护一个 32 位期望值并比较复位、写入和保持结果 | monitor 事件 / 参考值 | 每个上升沿更新期望值后比较输出 |
| `formal harness` | 约束采样输入为已知值并观察寄存值转移 | DUT / `CK-INPUT-KNOWN` | 尚未实现或运行，见 OPEN-VERIFY-01 |

### 功能分组

`<FG-REGISTER>`

- FC-INPUT-CONTRACT：沿前准备控制和数据，沿后观察结果。有已知前值时才比较保持分支。
- FC-REGISTER-UPDATE：同步复位优先、有效写入更新、禁止写入保持。

### Testplan

| 优先级 | FC | CK | Style | 关联行为 | 检查机制 | 激励 / 前置条件 | 可观察结果 | Coverage / 场景 | 关闭标准 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P1 | `FC-INPUT-CONTRACT` | `CK-INPUT-KNOWN` | Assume | `P-REGISTER-UPDATE` | Assertion | 复位须已知，复位为低时写使能须已知，仅在有效写入沿检查数据已知 | 检查器只在有效采样事件比较 | `COV-WRITE` / `CASE-NORMAL` | 环境约束已实现并由属性编译或仿真工件记录 |
| P0 | `FC-REGISTER-UPDATE` | `CK-RESET-PRIORITY` | Assert | `P-REGISTER-UPDATE` | 波形监视与参考模型 | 先建立非零值，再施加仅在两个上升沿之间有效的复位脉冲，另测跨越上升沿的复位并遍历两种使能值 | 沿间脉冲期间及释放时输出恒定，覆盖上升沿时沿后为零 | `COV-RESET-PRIORITY` / `CASE-RESET-PRIORITY` | 两种复位时序和两种沿上使能取值均与参考模型相符 |
| P0 | `FC-REGISTER-UPDATE` | `CK-WRITE-ACCEPT` | Assert | `P-REGISTER-UPDATE` | Scoreboard | 复位=0 且写使能=1，施加代表性 32 位数据 | 沿后寄存输出等于该沿采样的输入数据 | `COV-WRITE` / `CASE-NORMAL`、`CASE-RESET-PRIORITY` | 所有计划数据值均与参考值一致 |
| P0 | `FC-REGISTER-UPDATE` | `CK-HOLD` | Assert | `P-REGISTER-UPDATE` | Scoreboard | 分别建立零值和非零值，再令复位=0、写使能=0 并改变输入 | 沿后寄存输出保持沿前值 | `COV-HOLD` / `CASE-BOUNDARY`、`CASE-RESET-PRIORITY` | 禁止写入的采样沿均保持原值 |
| P1 | `FC-REGISTER-UPDATE` | `CK-COVER-RESET-ENABLE` | Cover | `P-REGISTER-UPDATE` | Coverage | 在上升沿令复位=1 且写使能=1 | 沿后寄存输出为零且不采纳输入数据 | `COV-RESET-PRIORITY` / `CASE-RESET-PRIORITY` | 条件命中且对应断言/参考模型检查通过 |

### Coverage Summary

| Coverage ID | 目标行为 | 观察事件 | 重要取值 / 分箱 | 依赖 / 交叉 | 非法 / 忽略条件 | 有效性保护 | 关闭标准 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `COV-WRITE` | 有效写入 | 复位=0、写使能=1 的上升沿及沿后比较 | 0x00000000、0xffffffff、0xaaaaaaaa、0x55555555 | 输入数据取值 x 前一寄存值 | 未知输入不采样 | `CK-WRITE-ACCEPT` 通过 | 代表值分箱均命中 | Planned |
| `COV-HOLD` | 禁止写入保持 | 复位=0、写使能=0 的上升沿 | 前值为零、前值非零 | 前一写入值 x 本沿输入值 | 不要求写入或完成握手 | 已知前值且 `CK-HOLD` 通过 | 零值和非零值保持均命中 | Planned |
| `COV-RESET-PRIORITY` | 复位采样与优先级 | 沿间脉冲在复位释放后计数，跨沿复位在上升沿更新后计数 | 沿间脉冲、沿上复位且使能为低、沿上复位且使能为高 | 已知非零前值 × 脉冲相位 | 没有上升沿的脉冲只进沿间分箱 | 脉冲全程监视输出，按 `CK-RESET-PRIORITY` 核对结果 | 三个分箱各有一次相符记录 | Planned |

## 形式化属性契约

### 契约边界与执行条件

| 项目 | 约束或定义 | 依据 / 状态 |
| --- | --- | --- |
| 时钟与复位 | 在 `时钟上升沿` 采样。复位高有效、同步断言和释放语义由上升沿判断体现 | E-RTL-01 |
| X 态与未知值 | 以已知复位判定三条分支。仅在非复位沿要求使能已知，仅在有效写入沿要求数据已知。建立已知前值后开始保持检查 | OPEN-VERIFY-01 |
| 公平性与等待界限 | 不适用。无仲裁和等待事务 | E-RTL-01 |
| Harness 边界 | 输入为复位、写使能、输入数据，输出观察寄存输出。未提供项目级 harness | OPEN-VERIFY-01 |

### 属性实现状态

| CK | 类型 | 契约 | 当前实现 | 属性状态 | 签核状态 |
| --- | --- | --- | --- | --- | --- |
| `CK-INPUT-KNOWN` | Assume | 采样沿的复位、参与分支判定的使能及本沿接受的数据均为已知值 | 尚未实现 | Planned | OPEN |
| `CK-RESET-PRIORITY` | Assert | 复位脉冲完全处于沿间时不改变输出，采样到复位的上升沿后输出为零，与使能无关 | 尚未实现 | Planned | OPEN |
| `CK-WRITE-ACCEPT` | Assert | 上升沿复位=0 且写使能=1 后寄存输出等于采样的输入数据 | 尚未实现 | Planned | OPEN |
| `CK-HOLD` | Assert | 上升沿复位=0 且写使能=0 后寄存输出保持沿前值 | 尚未实现 | Planned | OPEN |
| `CK-COVER-RESET-ENABLE` | Cover | 覆盖复位与写使能同时为高的采样沿 | 尚未实现 | Planned | OPEN |

### Assume

`CK-INPUT-KNOWN`：采样时复位取已知值。复位无效时要求使能已知，有效写入时要求输入数据已知。复位分支允许任意输入数据。首次复位或已知数据写入前，参考模型将寄存值标为未知，暂停定值保持检查。

### Assert

`CK-RESET-PRIORITY`：在非零寄存值上施加沿间复位脉冲时，监视器应观察到全程保持。采样到复位=1 的上升沿之后，寄存输出为零。 `CK-WRITE-ACCEPT`：复位=0 且写使能=1 时，沿后寄存输出等于该沿采样的输入数据。 `CK-HOLD`：复位=0 且写使能=0 时，沿后寄存输出等于沿前值。上述属性均尚未编译或证明。

### Cover

`CK-COVER-RESET-ENABLE`：在复位=1 且写使能=1 的上升沿到达覆盖点，并在对应检查通过后计入 `COV-RESET-PRIORITY`。覆盖目标尚未运行。

## 签核状态

| 项目 | 状态 | 依据 |
| --- | --- | --- |
| I/O mapping | Pass | 5 个端口均与信号说明的名称、方向和位宽相符。E-RTL-02 |
| Testplan | Review | P-REGISTER-UPDATE 与 FC/CK/COV/CASE 已追溯。未执行动态检查 |
| Formal / assertion | Unrun | `OPEN-VERIFY-01` |
| Regression / coverage | Unrun | `OPEN-VERIFY-01` |
| 当前文档状态 | Review | 本版供 Generic 配置的接口和行为评审。签核缺口见上表 |

## 附录 A：CK 追溯矩阵

### 功能组与 FC

| FC | 所属 FG | 验证目标 | 关联行为 | Testplan 行 |
| --- | --- | --- | --- | --- |
| `FC-INPUT-CONTRACT` | `FG-REGISTER` | 采样沿的输入定义域 | `P-REGISTER-UPDATE` | 1 |
| `FC-REGISTER-UPDATE` | `FG-REGISTER` | 同步复位、有效写入和禁止写入保持 | `P-REGISTER-UPDATE` | 2-5 |

### CK 追溯

| CK | FC | 检查目标 | Style | 属性状态 | Test Case | Coverage | 签核状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `CK-INPUT-KNOWN` | `FC-INPUT-CONTRACT` | 输入在采样沿为已知值 | Assume | Planned | `CASE-NORMAL` | `COV-WRITE` | OPEN |
| `CK-RESET-PRIORITY` | `FC-REGISTER-UPDATE` | 复位高时清零且忽略写使能 | Assert | Planned | `CASE-RESET-PRIORITY` | `COV-RESET-PRIORITY` | OPEN |
| `CK-WRITE-ACCEPT` | `FC-REGISTER-UPDATE` | 有效写入后输出等于采样输入 | Assert | Planned | `CASE-NORMAL`、`CASE-RESET-PRIORITY` | `COV-WRITE` | OPEN |
| `CK-HOLD` | `FC-REGISTER-UPDATE` | 未使能时保持前值 | Assert | Planned | `CASE-BOUNDARY`、`CASE-RESET-PRIORITY` | `COV-HOLD` | OPEN |
| `CK-COVER-RESET-ENABLE` | `FC-REGISTER-UPDATE` | 复位与使能同高条件可达 | Cover | Planned | `CASE-RESET-PRIORITY` | `COV-RESET-PRIORITY` | OPEN |

## 附录 B：场景视角 Test Case

### CASE-NORMAL：同步写入与连续更新

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 外部输入源、DUT、外部消费者（身份未提供） | 时钟有上升沿。输入在采样沿符合集成时序约束 | 复位=0、写使能=1、输入数据为代表值 | 沿后寄存输出等于该沿采样的输入数据 | `FC-INPUT-CONTRACT`、`CK-INPUT-KNOWN`、`FC-REGISTER-UPDATE`、`CK-WRITE-ACCEPT` |

**参与者与前置条件**：输入源在目标上升沿前提供已知数据。消费者在寄存器更新后观察输出。具体对端和物理时序约束由集成资料确定。

1. 在复位=1 的上升沿初始化寄存值为零。
2. 在连续四个上升沿前保持复位为低、使能为高，依次准备 0x00000000、0xffffffff、0xaaaaaaaa、0x55555555。
3. 在各沿记录已知输入，待非阻塞更新后逐拍比较输出，检查最高位与最低位均按采样值更新。

**验收标准**：每个有效写入后的寄存输出等于采样输入。引用 P-REGISTER-UPDATE、CK-WRITE-ACCEPT、COV-WRITE。

### CASE-BOUNDARY：禁止写入时保持寄存值

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 外部输入源、DUT、外部消费者（身份未提供） | 已建立已知的零值或非零寄存值 | 复位=0、写使能=0，输入数据改为不同值 | 寄存输出保持先前寄存值 | `FC-REGISTER-UPDATE`、`CK-HOLD` |

**参与者与前置条件**：分别用全零和 0x80000001 作为已写入的前值，各执行以下步骤。

1. 改变输入数据为与寄存值不同的值。
2. 在写使能=0 时经过上升沿。
3. 沿后比较寄存输出与沿前值，只按本次保持条件采样覆盖。

**验收标准**：每个禁止写入的采样沿后寄存输出保持不变。引用 P-REGISTER-UPDATE、CK-HOLD、COV-HOLD。

### CASE-RESET-PRIORITY：复位与写使能同时有效

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 外部输入源、DUT、外部消费者（身份未提供） | 寄存值已建立为非零值 | 复位=1、写使能=1、输入数据为非零值 | 沿后寄存输出为零，输入数据未写入 | `FC-REGISTER-UPDATE`、`CK-RESET-PRIORITY`、`CK-COVER-RESET-ENABLE`、`CK-HOLD`、`CK-WRITE-ACCEPT` |

**参与者与前置条件**：每轮先写入 0x80000001。该值与清零结果和候选输入 0xffffffff 均不同，能从输出辨别保持、复位和写入。

1. 关闭写使能。将复位拉高再拉低，使整个脉冲处在两个上升沿之间，监视整个脉冲与下一上升沿后的输出均为 0x80000001。
2. 输入设为 0xffffffff。将复位保持到下一上升沿，分别在使能为低和为高时重复此轮。每轮都应在采样沿前保持旧值、沿后观察到零。
3. 在复位释放后的首个上升沿分别测试保持与写入。使能为低应维持零，使能为高应采入 0xffffffff。

**验收标准**：沿间脉冲全程保持，跨沿复位清零。释放后的首沿可保持或写入，结果取决于该沿写使能。见 P-REGISTER-UPDATE、CK-RESET-PRIORITY、CK-COVER-RESET-ENABLE、COV-RESET-PRIORITY。

<!-- rtl2spec: {"config": "Generic", "date": "2026-12-16", "generation_status": "provided", "module": "GenericBlock", "rtl_sha256": "b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6", "source_baseline": "db45e03143356d4b0d94e25a5da6dadb05f0642647b20dbd94245b3b74eb2637", "template_version": "v14.0.0"} -->
