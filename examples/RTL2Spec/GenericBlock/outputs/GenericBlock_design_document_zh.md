
# GenericBlock 设计与功能检测点文档

> 模板结构版本：v8.0.0

## 文档摘要

**模块职责**

GenericBlock 在当前配置下实现一个 32 位同步写寄存器。它在时钟上升沿按同步复位和写使能更新寄存值，并通过输出端口持续暴露该值。RTL 未给出系统位置或外部对端，完整构建配置见附录 B。

**输入与生产者**

- `register.write`：外部输入源提供写使能和待写入数据，具体对端未提供。
- `register.clock_reset`：集成环境提供时钟和同步复位，具体控制模块未提供。

**输出与消费者**

- `register.value`：DUT 持续输出当前寄存值，具体消费者及其采样约定未提供。

**关键概念**

- **写接受**：在 `时钟` 上升沿采样到 `复位=0` 且 `写使能=1` 时，寄存器采样 `输入数据`。
- **同步复位**：只在 `时钟` 上升沿采样到 `复位=1` 时清零，且优先于写使能。

**关键延迟与容量**

- 典型时延：输入在满足条件的上升沿被采样，`寄存输出` 在该沿的非阻塞赋值更新后反映新值。
- 吞吐与容量：每个上升沿最多写入一个 32 位值。内部存储容量为一个 32 位寄存值，无 ready/valid 背压。

**验证范围**

本文定义复位优先级、写入、保持和边界检查计划。未运行仿真、综合、回归、断言编译、形式化或覆盖率工具。

**开放项**

- `OPEN-ENV-01`：未提供系统接口定义，外部对端、下游采样约定、时钟质量、输入时序和电源域待集成资料确认。
- `OPEN-RESET-INIT-01`：RTL 未规定上电初值，需确认集成方是否保证先采样同步复位再依赖输出。
- `OPEN-WIDTH-RANGE-01`：本次配置固定 WIDTH=32。RTL 未声明其他 WIDTH 值的支持范围。
- `OPEN-VERIFY-01`：动态验证、综合、断言编译、形式化和覆盖率均未执行。

## 设计概览

### 职责与边界

GenericBlock 的可证实边界是一组同步写入输入、一个时钟和一个同步复位输入，以及一个持续输出的寄存值。数据存储和复位/使能优先级均由本模块实现。上游驱动方、下游消费者、系统连接和标准协议身份没有架构或用户定义证据，因此本文只描述逻辑接口，不指定实际模块对端。P-REGISTER-UPDATE、E-RTL-01、E-RTL-02。

### 事务模型

1. **产生**：外部输入源驱动 `输入数据`、`写使能` 和 `复位`。RTL 未定义 valid 信号或请求封装。
2. **接受**：入口没有 ready/valid 握手。仅当 `时钟` 上升沿采样到 `复位=0`、`写使能=1` 时，输入数据被寄存器接受。该寄存器就是唯一目标存储，因此入口接受与目标存储接受发生在同一个采样沿。
3. **处理**：目标寄存器保存采样到的 32 位数据。若同一沿采样到 `复位=1`，复位优先，寄存值清零。
4. **完成**：没有独立响应或完成握手。写入后 `寄存输出` 持续呈现当前寄存值，消费者可在后续观察该输出。具体消费时机由集成方约定。
5. **取消与恢复**：没有排队请求或在途事务可取消。采样到同步复位时，当前寄存值清零。复位释放后，寄存器继续按写使能更新或保持。

### 数据与控制通路

| 逻辑接口 | 接口用途 | 生产者 / 消费者 | 方向 | 事务阶段 | 有效与背压约束 |
| --- | --- | --- | --- | --- | --- |
| `register.clock_reset` | 为寄存器提供采样边沿和同步清零条件 | 外部时序环境 / DUT | 控制 | 采样与复位 | 上升沿采样。复位高有效且同步。无握手 |
| `register.write` | 在使能时提供待存储数据 | 外部输入源（未指定） / DUT | 输入 | 产生与接受 | 上升沿且复位为低、写使能为高时接受。无 ready 或背压 |
| `register.value` | 持续提供当前寄存值 | DUT / 外部消费者（未指定） | 输出 | 结果观察 | 无响应握手。输出保持当前值直到下一次写入或复位 |

在 `register.write` 上被接受的数据写入 `register.value` 对应的存储寄存器。复位控制对写入具有优先级。没有独立目标接口、请求队列、响应队列、旁路通路或消费者应答。E-RTL-01。

### 关键资源与冲突

| 资源 | 类型 / 容量 | 写入 / 产生 | 读取 / 消费 | 冲突 / 优先级 | 观测点 |
| --- | --- | --- | --- | --- | --- |
| 当前寄存值 | 32 位寄存器 / 1 个值 | 上升沿采样复位=0 且写使能=1 | 由 register.value 连续观察 | 复位=1 时清零并优先于写入。复位=0 且写使能=0 时保持 | `register.value` |

每次写入或同步清零都会替换旧值。读取输出没有副作用，下一次写入也不需要消费者先释放存储。按 RTL 采样语义，若另一个寄存器在同一上升沿采样该输出，它取得沿前值。检查本次写入须在本沿的非阻塞赋值更新后比较。E-RTL-01。

### 时序与状态

下表给出每个时钟上升沿的三个互斥结果，假定控制输入为已知电平。

| 采样条件 | 动作 | 沿后可观察结果 |
| --- | --- | --- |
| `复位=1`，写使能任意 | 清零寄存值。复位优先 | `寄存输出=0` |
| `复位=0` 且 `写使能=1` | 采样并保存 `输入数据` | 非阻塞更新后 `寄存输出=输入数据` |
| `复位=0` 且 `写使能=0` | 不写入 | `寄存输出` 保持沿前值 |

复位脉冲若完整落在相邻上升沿之间，寄存值保持。对外可见的是 32 位数据，没有单独的状态编码。复位释放本身不产生额外动作，释放后的第一个上升沿仍按写使能决定写入或保持。时钟频率、物理建立/保持时间和下游采样要求属于集成约定，当前输入资料未定义。E-RTL-01、OPEN-ENV-01。

## 功能行为

### P-REGISTER-UPDATE：同步写入、保持与复位优先级

该行为覆盖单个寄存器的写入、保持和同步复位。寄存器既是输入被接受的位置，也是唯一存储目标。模块没有单独的事务响应。

**激励条件**：在 `时钟` 上升沿前驱动 `复位`、`写使能` 和 32 位 `输入数据`。需观察写入时令复位为低、写使能为高。需观察保持时令复位和写使能均为低。需观察复位优先级时令复位为高，写使能可同时为高。

**处理过程**：每个上升沿先判复位。复位有效时写入全零。复位无效时按该沿的实时使能决定是否采样整个输入字，使能不跨拍锁存。关闭写入时保留原值。

**输出与状态结果**：`register.value` 在复位沿后为全零，在有效写入沿后为采样数据，其余上升沿保持旧值。模块没有上电初始化，在首次复位或写入已知值前，消费者无法依赖确定的输出。见 OPEN-RESET-INIT-01。

**时延与顺序**：数据在满足写条件的上升沿被采样，并在该沿的非阻塞赋值生效后出现在 `寄存输出`。连续使能时可每周期更新一个值。输出不提供独立消费确认。

**边界与恢复**：复位与写使能同时为高时复位优先，数据不写入且沿后输出为零。复位在时钟沿之间变化不触发清零。复位释放后按写使能正常写入或保持。没有等待、满空、背压、flush、replay 或在途事务恢复。

**配置裁剪**：本次构建将参数 WIDTH 覆盖为 32，故当前输入数据/寄存输出均为 32 位。RTL 声明的默认 WIDTH 为 8。没有运行时宽度配置或其他特性门控。其他 WIDTH 值的受支持范围未说明，见 OPEN-WIDTH-RANGE-01。

**证据**：E-RTL-01、E-RTL-02、E-REL-A63E93E7094D。完整位置见附录 C。

## 验证策略与 Testplan

### 验证策略

以参考寄存值模型检查同步复位、使能写入和保持，重点检查复位对写使能的优先级。激励在采样沿前稳定，并在非阻塞更新后观察输出。覆盖计划仅描述待执行目标，不代表仿真、断言或覆盖率已经运行。

**优先级原则**

- `P0`：复位优先级、有效写入后的数据一致性和未使能保持。
- `P1`：连续写入、复位与使能同高、复位沿间变化和复位释放后的首个采样沿。
- `P2`：补充 32 位代表性数据模式和随机值。

### 验证架构与采样点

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

## Sign-off 与开放项

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| `OPEN-ENV-01` | 未提供外部对端、下游采样、时钟质量、输入时序或电源域的接口定义 | 系统集成责任和物理时序约束 | 由集成方提供接口定义或架构资料，并核对采样与电源约束 | Open |
| `OPEN-RESET-INIT-01` | RTL 未提供上电初始化值，尚未确认系统是否保证在依赖寄存输出前采样同步复位 | 初始输出使用责任 | 由集成方确认复位启动顺序并记录系统复位要求 | Open |
| `OPEN-WIDTH-RANGE-01` | RTL 未声明 WIDTH 的支持范围。本次仅构建 WIDTH=32 | 其他参数配置的端口与实现适用性 | 给出受支持参数范围，并对目标配置重新生成证据和评审 | Open |
| `OPEN-VERIFY-01` | 仿真、综合、回归、断言编译、formal 和 coverage 未执行 | 行为及实现签核 | 对目标配置运行相应工具并保存可复核工件 | Open |

### 签核状态

| 项目 | 状态 | 依据 |
| --- | --- | --- |
| I/O mapping | Pass | 5 个端口均与附录 A 的名称、方向和位宽相符。E-RTL-02 |
| Testplan | Review | P-REGISTER-UPDATE 与 FC/CK/COV/CASE 已追溯。未执行动态检查 |
| Formal / assertion | Unrun | `OPEN-VERIFY-01` |
| Regression / coverage | Unrun | `OPEN-VERIFY-01` |
| 当前文档状态 | Review | 本版供 Generic 配置的接口和行为评审。签核缺口见上表 |

## 附录 A：I/O 定义与接口约束

| IO-ID | 正文逻辑接口 | 源字段 / 端口分组 | 定义位置 | 方向 / 位宽 | 配置状态 | 精确 RTL I/O | 协议 / 对端 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `IO-000` | `register.clock_reset` | 时钟与复位 | `inputs/GenericBlock/GenericBlock.sv:5` | `I/1` | Generated | `clock` | 时钟输入。外部驱动方未提供 | E-RTL-02 |
| `IO-001` | `register.clock_reset` | 时钟与复位 | `inputs/GenericBlock/GenericBlock.sv:6` | `I/1` | Generated | `reset` | 同步高有效复位。控制来源未提供 | E-RTL-02 |
| `IO-002` | `register.write` | 写入控制 | `inputs/GenericBlock/GenericBlock.sv:7` | `I/1` | Generated | `enable` | 自定义同步写控制。输入源未提供 | E-RTL-02 |
| `IO-003` | `register.write` | 写入数据 | `inputs/GenericBlock/GenericBlock.sv:8` | `I/32` | Generated | `data_in` | 自定义同步写数据。输入源未提供 | E-RTL-02 |
| `IO-004` | `register.value` | 寄存值输出 | `inputs/GenericBlock/GenericBlock.sv:9` | `O/32` | Generated | `data_out` | 持续输出当前寄存值。消费者未提供 | E-RTL-02 |

当前端口表完整覆盖 ports.csv 的 5 个端口。没有 ready/valid、地址、响应或错误端口，也没有用户提供的接口定义或标准协议声明。

| 逻辑接口 | 精确 RTL I/O | 信号属性 | 属性值 | 来源 | 核对依据或开放项 |
| --- | --- | --- | --- | --- | --- |
| `register.clock_reset` | `clock` | `synchronous_to` | `none` | RTL | E-RTL-01：该端口定义时钟事件 `posedge clock`。 |
| `register.clock_reset` | `clock` | `exists_when` | `always` | RTL | E-RTL-02：当前顶层端口无条件声明。 |
| `register.clock_reset` | `reset` | `active_state` | `high` | RTL | E-RTL-01：条件判断 reset 为真时清零。 |
| `register.clock_reset` | `reset` | `synchronous_to` | `clock 上升沿` | RTL | E-RTL-01：reset 仅在 posedge clock 过程内判断。 |
| `register.clock_reset` | `reset` | `exists_when` | `always` | RTL | E-RTL-02：当前顶层端口无条件声明。 |
| `register.write` | `enable` | `active_state` | `high` | RTL | E-RTL-01：写条件判断 enable 为真。 |
| `register.write` | `enable` | `synchronous_to` | `clock 上升沿` | RTL | E-RTL-01：enable 在 posedge clock 过程中采样。 |
| `register.write` | `enable` | `exists_when` | `always` | RTL | E-RTL-02：当前顶层端口无条件声明。 |
| `register.write` | `data_in` | `active_state` | `not_applicable` | RTL | E-RTL-01：数据总线不使用有效电平。 |
| `register.write` | `data_in` | `synchronous_to` | `clock 上升沿` | RTL | E-RTL-01：仅在使能分支被上升沿采样。 |
| `register.write` | `data_in` | `exists_when` | `always` | RTL | E-RTL-02：当前顶层端口无条件声明。 |
| `register.value` | `data_out` | `active_state` | `not_applicable` | RTL | E-RTL-01：输出是数据值，不使用有效电平。 |
| `register.value` | `data_out` | `synchronous_to` | `clock 上升沿` | RTL | E-RTL-01：由 posedge clock 过程中的非阻塞赋值更新。 |
| `register.value` | `data_out` | `registered` | `yes` | RTL | E-RTL-01：输出由 always_ff 时序赋值驱动。 |
| `register.value` | `data_out` | `exists_when` | `always` | RTL | E-RTL-02：当前顶层端口无条件声明。 |

| 接口组 | 采样域 / 边沿 | 复位极性及断言 / 释放 | DUT 保证 | 集成方义务 | 证据 |
| --- | --- | --- | --- | --- | --- |
| `register.clock_reset` | `clock` 上升沿 | reset 高有效。断言和释放都在时钟沿采样 | 仅在采样到 reset=1 的上升沿清零。沿间变化不立即清零 | 提供有上升沿的时钟，并按系统时序约束驱动 reset | E-RTL-01、OPEN-ENV-01 |
| `register.write` | `clock` 上升沿 | reset 高时禁止写入 | reset=0 且 enable=1 时采样 data_in，reset=0 且 enable=0 时保持 | 在目标上升沿满足项目要求的输入稳定性。具体物理时序未由 RTL 定义 | E-RTL-01、OPEN-ENV-01 |
| `register.value` | 寄存器在 `clock` 上升沿更新 | 上升沿采样 reset=1 后输出更新为零 | 输出保持当前寄存值，写入或复位后在该沿的寄存更新后变化 | 由集成方决定下游采样方式。下游端口及其采样约定未提供 | E-RTL-01、OPEN-ENV-01 |

没有用户接口定义文件，因此没有用户要求表。未提供的对端和电源域信息不从 RTL 推断。

## 附录 B：参数、编码、状态与复位

### 参数与配置

| 参数 ID | 参数 / 派生常量 | 配置值 | 约束或裁剪 | 证据 |
| --- | --- | --- | --- | --- |
| `PARAM-01` | `WIDTH` | 32 | rtl2spec.json 覆盖 RTL 默认值 8。决定 data_in 与 data_out 位宽。本次评审只覆盖 WIDTH=32。其他值的支持范围未声明。 | E-RTL-02、E-REL-A63E93E7094D |

当前配置没有软件可寻址寄存器或地址译码。内部 data_out 寄存器通过逻辑输出暴露，不构成软件寄存器映射。

### 编码、状态与复位

| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |
| --- | --- | --- | --- | --- | --- |

没有公开协议状态或编码，因此该表不适用。寄存数据的同步复位行为见 P-REGISTER-UPDATE 与附录 A。不将内部存储值描述为控制状态。

## 附录 C：范围、文档控制、证据与版本变更

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 使用模板版本 | v8.0.0 |
| DUT / 顶层模块 | `GenericBlock` |
| Elaborated RTL 顶层 | `GenericBlock` |
| 文档状态 | Review |
| RTL/source 基线 | `db45e03143356d4b0d94e25a5da6dadb05f0642647b20dbd94245b3b74eb2637` |
| 适用配置 | `Generic` |
| RTL 生成状态 | `provided` |
| RTL 证据 | `outputs/evidence/manifest.json`。5 ports。pyslang 9.1.0 |
| Mermaid 图形源码 | 0 |
| 生成日期 | 2026-12-11 |

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| DUT 边界 | `同步写寄存器及其五个 RTL 端口` | 本文限于当前顶层和 WIDTH=32 配置，E-RTL-01、E-RTL-02 |
| 相关模块源码（支撑正文的） | 无相关 HDL 模块。配置文件单独登记 | 没有额外 RTL 依赖。rtl2spec.json 支持本次参数配置，E-REL-A63E93E7094D |
| 未覆盖验证 | 仿真、综合、回归、断言编译、formal、coverage | 本次均未执行，OPEN-VERIFY-01 |
| 特性门控 | 不适用 | 没有运行时模式或条件编译特性。WIDTH 决定数据端口与寄存值的宽度，E-RTL-02、E-REL-A63E93E7094D |
| 软件寄存器映射 | None | 没有软件地址/读写接口或地址译码。E-RTL-02 |

### 证据与版本变更

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| `E-RTL-01` | RTL behavior | `outputs/evidence/GenericBlock.sv:11-16` | `Generic` / WIDTH=32 | posedge 时序过程、同步复位优先级、使能写入和无赋值保持 |
| `E-RTL-02` | RTL ports / parameter | `outputs/evidence/GenericBlock.sv:2-9` | `Generic` / WIDTH=32 | 参数默认值及五个端口的声明 |
| `E-REL-A63E93E7094D` | Related configuration source | `inputs/GenericBlock/rtl2spec.json:1-6` | `Generic` | 选定 GenericBlock.sv、无 include/defines、WIDTH 覆盖为 32。SHA-256 `84ee98184d1ab25d16bbfec7a40ba397146f841196265eee1de32edfb7e8a076` |

| 版本变更 ID | 变更类型 | 本次变更 | 影响范围 | 依据 |
| --- | --- | --- | --- | --- |
| `CHANGE-01` | Initial | 创建 GenericBlock 中文设计文档与功能检测点计划 | 全部章节 | E-RTL-01、E-RTL-02、E-REL-A63E93E7094D、OPEN-ENV-01、OPEN-WIDTH-RANGE-01、OPEN-VERIFY-01 |

## 附录 D：CK 追溯矩阵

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

## 附录 E：场景视角 Test Case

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

<!-- rtl2spec: {"config": "Generic", "date": "2026-12-11", "generation_status": "provided", "module": "GenericBlock", "rtl_sha256": "b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6", "source_baseline": "db45e03143356d4b0d94e25a5da6dadb05f0642647b20dbd94245b3b74eb2637", "template_version": "v8.0.0"} -->
