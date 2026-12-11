

# [DUT] 设计与功能检测点文档

<!-- MAINTAINER: 这是正式输出的唯一结构契约。HTML 注释只属于模板和生成约束，生成的设计文档必须删除这些注释；工具审计 marker（metadata 和 related-source）可由工具保留。 -->
> 模板结构版本：v8.0.0
>
> 正式输出顺序固定为：文档摘要、设计概览、功能行为、验证策略与 Testplan、形式化属性契约、Sign-off 与开放项、附录 A 至附录 E。正文只使用逻辑接口名；完整端口、源码路径、参数、证据和版本变更放在附录。无法证实的内容写入 `OPEN-*`。

<!-- GENERATOR: 全文（包括概览、P-*、表格/图、Testplan、属性、Coverage、追溯及场景）不写内部控制 FSM 的状态名、编码、状态寄存器及复位状态、转换、进入/退出条件或运转过程；不换用抽象状态名逐状态复述，也不以内部 FSM 为触发条件、预期结果或采样点。用端口、事务历史和可观察事件表达条件与结果；删除隐去状态名后仍描述控制阶段进入/退出的内容。完成、接受与复位义务须核对公开输出的实际驱动式、完整条件及寄存延迟；区分内部控制退出条件与公开完成输出，配置对输出的作用须有驱动路径依据。保留有证据的接受、ready/valid、背压、payload 保持、延迟、吞吐、顺序、复位及 flush/drain/replay 的事务与完成结果，以及外部协议公开状态/编码。内部存储、资源生命周期、计数器和替换策略可保留，但其中的内部控制 FSM 运转仍须删除。修改行为时同步 P/CK/COV/CASE 追溯。 -->

## 文档摘要

<!-- GENERATOR: 删除本模板注释、方括号占位符和生成过程说明。摘要只给结论，不能替代正文或附录。 -->

**模块职责**

[说明 DUT 在系统中的位置、核心变换，以及当前实例影响使用的能力或限制；完整配置见附录 B。]

**输入与生产者**

- `[逻辑接口]`：由[生产者]提供，用于[目的]。
- `[控制接口]`：由[控制模块]提供，用于[目的]。

**输出与消费者**

- `[逻辑接口]`：由[消费者]接收，用于[目的]。
- `[状态或完成]`：由[观察者]消费，用于[目的]。

**关键概念**

- **[概念]**：[可由证据支持的一句话定义。]
- **[结构]**：[可由证据支持的一句话定义。]

**关键延迟与容量**

- 典型时延：[固定、组合或可变时延及来源。]
- 吞吐与容量：[每周期带宽、entry、最大在途事务。]

**验证范围**

[列出本次覆盖的功能、边界、恢复路径和明确未覆盖内容。]

**开放项**

[列出阻塞理解或签核的 `OPEN-*`；没有时写“无”。]

## 设计概览

### 职责与边界

[先说明 DUT 在当前系统或子系统中的位置、职责、输入输出边界和不负责的工作。上游、下游及系统位置必须有架构资料、用户定义或 RTL 连接证据；只有 RTL 时，只说明 DUT 可见的逻辑边界，不猜测模块对端或系统连接。复杂模块可用 Mermaid 简图说明外部对端和内部功能组之间的关系。正文使用逻辑接口名，并引用行为或证据 ID；不要写完整 RTL 端口、源文件路径或无法证实的设计意图。]

### 事务模型

<!-- CONDITIONAL: 五阶段必须回答产生、接受、处理、完成和取消/恢复。存在 ready/valid 时必须写接受条件、backpressure 和 payload 保持。 -->

1. **产生**：[生产者何时准备事务及其有效条件。]
2. **接受**：[DUT 何时接受；ready/valid 的同时条件；未接受时 payload 如何保持。]
3. **处理**：[数据和控制经过的功能阶段。]
4. **完成**：[消费者如何确认结果、状态或错误。]
5. **取消与恢复**：[flush、replay、cancel、error 或 reset 对存活事务和取消事务的影响及优先级。]

### 数据与控制通路

<!-- GENERATOR: 按功能和对端分组，每组写明整体用途、谁驱动和谁采样。用户提供 purpose 时原文填入“接口用途”；其余按当前实现说明，证据不足时标出待确认点。用途可独立于协议身份描述。多组件设计按实际数据经过的功能组说明正常路径和关键分支；对端身份仅在证据充分时填写。 -->

| 逻辑接口 | 接口用途 | 生产者 / 消费者 | 方向 | 事务阶段 | 有效与背压约束 |
| --- | --- | --- | --- | --- | --- |
| `[ingress]` | [整组输入共同完成的功能] | [生产者] / DUT | 输入 | [产生/接受] | [valid/ready、payload 保持或 N/A] |
| `[egress]` | [对端从这组输出获得什么] | DUT / [消费者] | 输出 | [完成] | [ready/valid、结果保持或 N/A] |
| `[recovery]` | [何种请求触发恢复] | [控制模块] / DUT | 控制 | [取消/恢复] | [优先级和存活事务规则] |

[沿着逻辑接口说明正常数据路径、控制路径、错误路径和被取消事务的去向。多组件设计说明每个功能组的职责，以及命中、未命中、等待、权限失败等会改变事务去向的分支；组合直连设计只画端口边界和变换。]

### 关键资源与冲突

<!-- GENERATOR: 记录真正影响事务容量、顺序、仲裁或恢复的资源；组合直连模块明确写不适用并给出证据。 -->

| 资源 | 类型 / 容量 | 写入 / 产生 | 读取 / 消费 | 冲突 / 优先级 | 观测点 |
| --- | --- | --- | --- | --- | --- |
| `[resource]` | `[Queue/SRAM/entry/none]` | `[condition]` | `[condition]` | `[conflict and priority]` | `[logical interface or observable event]` |

### 时序与状态

[描述输入事件到输出或完成事件的组合/周期关系、延迟、吞吐、顺序、同周期优先级及 reset 释放后的外部输出、数据有效性与事务接受。公开状态/协议编码可在此解释；无公开状态时说明不适用，仍须写明接口时序。同一请求因模式、配置或事务历史而产生不同结果时，用条件—动作—结果表并列关键分支。]

<!-- CONDITIONAL: 有等待、流水或接受与完成分离时，为代表性事务补逐拍表：采样域/边沿｜前置条件｜输入动作或保持义务｜可观察结果｜是否接受/完成。区分沿前采样与沿后寄存结果；可变等待用事件条件而非固定拍数。组合直连只写稳定后的观察条件，不造握手或逐拍表。 -->

```mermaid
flowchart LR
    P[Producer]
    C[Consumer]
    R[Recovery control]
    subgraph DUT["DUT: [名称]"]
        IN[Ingress]
        CORE[Processing or storage]
        OUT[Egress]
        IN --> CORE --> OUT
    end
    P -->|logical ingress| IN
    OUT -->|logical egress| C
    R -.->|flush / cancel / error| CORE
```

## 功能行为

<!-- STRUCTURE: repeat min=1 -->
<!-- GENERATOR: 每个 P-* 是一个独立行为。有软件访问时引用附录 B 的字段，说明什么访问真正生效，读写或竞争后外部能看到什么。 -->

### P-[NAME]：[行为名称]

[说明行为目的和在数据通路中的位置。]

**激励条件**：[输入有效条件、资源条件、控制输入、事务历史和可观察事件。]

**处理过程**：[按外部时序或优先级描述事务与数据处理，不逐状态复述控制过程。]

**输出与状态结果**：[输出、公开状态、资源效果和消费者可观察结果。]

**时延与顺序**：[组合/固定/可变时延、顺序保持、backpressure 行为。]

<!-- CONDITIONAL: 分次访问的 P-* 区分单次握手、快照捕获、拼接顺序、整值提交和消费时刻。定量行为给模式、单位、起止采样沿、公式和一个能区分 N 与 N+1 的算例。相位或停钟影响结果时写必然/可能/不可能及允许结果集合，不用 OPEN-* 代替已知的不确定性。模式或历史改变同一动作的结果时，并列条件、动作和结果，再据此设计 CK。 -->

**边界与恢复**：[满/空、同周期竞争、flush/replay/cancel/error、存活事务、取消事务和优先级。]

**配置裁剪**：[区分构建时裁剪与运行时关闭。分别说明当前配置下端口/地址是否存在、读返回什么、写是否生效、输出如何变化；未知项引用 OPEN-*，不推断其他配置。]

**证据**：[E-*]。完整位置见附录 C。

## 验证策略与 Testplan

### 验证策略

[按 P0/P1/P2 风险说明使用 assertion、scoreboard、reference model、simulation、formal 或 coverage 的原因。不要在这里重新定义功能行为。]

**优先级原则**

- `P0`：[数据、顺序、死锁或恢复失败风险。]
- `P1`：[边界、竞争、配置或性能风险。]
- `P2`：[可观测性和非关键覆盖风险。]

### 验证架构与采样点

<!-- GENERATOR: 描述验证组件的职责和可复核工件，不把验证环境实现细节写成 DUT 设计事实。 -->

| 组件 | 责任 | 输入 / 输出 | 采样点或工件 |
| --- | --- | --- | --- |
| `stimulus` | [产生合法和边界事务] | [逻辑接口] | [输入采样条件] |
| `monitor` | [采集接受、完成、取消事件] | [逻辑接口 / 状态] | [事件或 transaction] |
| `checker` | [比较结果、顺序和错误] | [monitor / reference] | [检查工件] |
| `formal harness` | [定义时钟、复位、约束和观察范围] | [DUT / assumptions] | [属性编译或证明工件] |

### 功能分组

`<FG-API>`

- FC-INPUT-CONTRACT：[接口和协议风险。]

`<FG-CORE>`

- FC-BEHAVIOR：[核心行为风险。]

`<FG-RECOVERY>`

- FC-RECOVERY：[取消、错误和恢复风险。]

### Testplan

<!-- GENERATOR: 每行一个 CK；激励条件、观察结果和关闭条件必须可判定，并引用正文 P-*。 -->

| 优先级 | FC | CK | Style | 关联行为 | 检查机制 | 激励 / 前置条件 | 可观察结果 | Coverage / 场景 | 关闭标准 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P0 | `FC-INPUT-CONTRACT` | `CK-API-INPUT` | Assume | `P-[NAME]` | Assertion | [合法协议条件] | [逻辑接口观察] | `COV-NORMAL` / `CASE-NORMAL` | [可判定条件] |
| P0 | `FC-BEHAVIOR` | `CK-EVENT-RESULT` | Seq | `P-[NAME]` | Scoreboard | [事务激励] | [结果和顺序] | `COV-NORMAL` / `CASE-NORMAL` | [可判定条件] |
| P1 | `FC-RECOVERY` | `CK-RECOVERY` | Seq | `P-[NAME]` | Assertion + scoreboard | [flush/replay/cancel/error] | [存活/取消事务结果] | `COV-RECOVERY` / `CASE-RECOVERY` | [可判定条件] |
| P1 | `FC-BEHAVIOR` | `CK-COVER-BOUNDARY` | Cover | `P-[NAME]` | Coverage | [边界输入] | [可观察结果] | `COV-BOUNDARY` / `CASE-BOUNDARY` | [覆盖关闭条件] |

### Coverage Summary

| Coverage ID | 目标行为 | 观察事件 | 重要取值 / 分箱 | 依赖 / 交叉 | 非法 / 忽略条件 | 有效性保护 | 关闭标准 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `COV-NORMAL` | [正常事务] | [完成且通过检查的事件] | [代表值] | [功能交叉] | [忽略条件] | [checker/scoreboard 通过] | [命中要求] | Planned |
| `COV-BOUNDARY` | [边界和背压] | [边界握手或等待事件] | [满/空/最大并发] | [边界交叉] | [忽略条件] | [结果有效] | [命中要求] | Planned |
| `COV-RECOVERY` | [恢复和错误] | [恢复完成事件] | [flush/replay/error] | [恢复类型 x 在途事务历史] | [非法激励] | [恢复检查通过] | [命中要求] | Planned |

## 形式化属性契约

<!-- GENERATOR: 公式可写为伪代码，但必须绑定逻辑接口和 P-/CK-ID；未编译、未证明或未覆盖不得声称通过。 -->

### 契约边界与执行条件

| 项目 | 约束或定义 | 依据 / 状态 |
| --- | --- | --- |
| 时钟与复位 | [时钟、复位极性、释放条件] | [E-* / OPEN-*] |
| X 态与未知值 | [采样、屏蔽或禁止规则] | [E-* / OPEN-*] |
| 公平性与等待界限 | [仲裁、公平性或最大等待周期] | [参数 / OPEN-*] |
| Harness 边界 | [绑定层级、假设输入、观察输出] | [路径 / OPEN-*] |

### 属性实现状态

| CK | 类型 | 契约 | 当前实现 | 属性状态 | 签核状态 |
| --- | --- | --- | --- | --- | --- |
| `CK-API-INPUT` | Assume | [协议和输入稳定] | [待实现/位置] | Planned | OPEN |
| `CK-EVENT-RESULT` | Assert | [结果和顺序] | [待实现/位置] | Planned | OPEN |
| `CK-RECOVERY` | Assert | [取消与恢复隔离] | [待实现/位置] | Planned | OPEN |
| `CK-COVER-BOUNDARY` | Cover | [边界路径可达] | [待实现/位置] | Planned | OPEN |

### Assume

[写时钟、复位、历史有效条件和输入假设；不约束 DUT 输出正确性。]

### Assert

[写每个 Assert 的触发、结果、存活事务、取消事务、顺序和同周期优先级。]

### Cover

[写每个 Cover 的有效采样事件、分箱、交叉和关闭工件。]

## Sign-off 与开放项

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| `OPEN-[TYPE]-[N]` | [缺失证据、冲突或疑似缺陷] | [I/O、行为或验证] | [具体动作和工件] | Open |

### 签核状态

| 项目 | 状态 | 依据 |
| --- | --- | --- |
| I/O mapping | [Pass / Blocked] | [Appendix A / E-* / OPEN-*] |
| Testplan | [Pass / Review] | [FC / CK 追溯] |
| Formal / assertion | [Pass / Unrun / Blocked] | [编译、证明或 OPEN-*] |
| Regression / coverage | [Pass / Unrun / Blocked] | [测试或覆盖工件] |
| 当前文档状态 | [Draft / Review / Frozen] | [质量报告或 OPEN-*] |

## 附录 A：I/O 定义与接口约束

<!-- GENERATOR: 从 evidence/ports.md 填入完整端口表，每个 ports.csv 端口恰好一行，名称、方向和位宽完全一致；固定 unpacked 数组在方向/位宽后保留维度，如 I/8[0:3]。不存在于当前 RTL 的裁剪接口在附录 B 说明，不加入本表。 -->

| IO-ID | 正文逻辑接口 | 源字段 / 端口分组 | 定义位置 | 方向 / 位宽 | 配置状态 | 精确 RTL I/O | 协议 / 对端 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `IO-CLOCK` | `clock` | `clock` | `[evidence path:line]` | `I/1` | Generated | `clock` | 时钟 | `E-RTL-02` |
| `IO-RESET` | `reset` | `reset` | `[evidence path:line]` | `I/1` | Generated | `reset` | 复位 | `E-RTL-02` |
| `IO-INPUT-01` | `[ingress]` | `[source field]` | `[path:line]` | `[I/width]` | Generated | `[exact port]` | `[protocol or reason for no protocol]` | `[E-*]` |
| `IO-OUTPUT-01` | `[egress]` | `[source field]` | `[path:line]` | `[O/width]` | Generated | `[exact port]` | `[protocol or reason for no protocol]` | `[E-*]` |

[同一逻辑接口的端口连续列出，保留各行 IO-ID 与证据。补充索引范围、ready/valid 接受条件、backpressure 和 payload 保持约束。]

<!-- CONDITIONAL: 仅当用户提供 inputs/{DUT}.interfaces.json 时，保留 ports.md 中按定义填写的端口映射，并在附录 A 端口表后放入其中的用户要求表。逐条写实际核对依据或开放项；正文引用相同逻辑接口名。格式与示例见 guide_doc/interface_definition.md。 -->

<!-- CONDITIONAL: 有信号级属性时增加一张表：逻辑接口｜精确 RTL I/O｜信号属性｜属性值｜来源｜核对依据或开放项。每个端口每种属性一行。保留 ports.md 中的用户声明，逐项核对有效电平、采样或驱动时钟、边界寄存、存在条件、电源域。只有 RTL 时也可记录有实现证据的属性，来源填 RTL；未提供的集成信息留待确认。填写方法见 guide_doc/interface_definition.md。 -->

<!-- CONDITIONAL: 有采样或复位约束时，在端口表之后按逻辑接口组写：接口组｜采样域/边沿｜复位极性及断言/释放｜DUT 保证｜集成方义务｜证据。区分输出立即变化与等时钟沿才变化；跨域同步由哪一侧负责须有依据，不从缺少同步器推断系统连接。 -->

<!-- GENERATOR: 只有用户接口定义或权威设计资料明确标出标准及版本时，才填写标准协议身份。RTL 的端口名、ready/valid 形态或相似时序不足以证明标准兼容。标准接口须说明当前设计实际支持的特性、未支持或改变的行为；自定义接口直接说明本设计的握手、时钟、复位和双方责任，不套用标准协议约束。 -->

## 附录 B：参数、编码、状态与复位

### 参数与配置

| 参数 ID | 参数 / 派生常量 | 配置值 | 约束或裁剪 | 证据 |
| --- | --- | --- | --- | --- |
| `PARAM-01` | `[name]` | `[当前构建值]` | `[合法范围、作用的特性、运行时条件及可观察差异]` | `[E-*]` |

<!-- CONDITIONAL: 附录 C 声明 Present 时，在参数表后按 guide_doc/generation_guide.md 的“软件寄存器映射”写两张表。地址表列：字节偏移｜寄存器｜位宽｜方向｜地址端口｜同址别名目标｜存在条件｜译码证据。字段表列：寄存器｜位段｜字段｜访问｜复位值｜读返回 / 副作用｜写生效条件 / 效果｜行为及证据。说明分次访问的字节顺序、原子性、未映射地址和同拍冲突；None 时不列空表或内部寄存器。 -->

### 编码、状态与复位

| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |
| --- | --- | --- | --- | --- | --- |
| `STATE-01` | `[public status or protocol encoding]` | `[observable condition]` | `[observable condition]` | `[external reset behavior]` | `[E-*]` |

[仅填写外部协议公开状态/编码及其可观察条件和复位结果，不填写内部控制 FSM。无公开状态/编码时删除示例行，保留表头并结合证据说明不适用；其他外部复位义务仍在正文说明。]

## 附录 C：范围、文档控制、证据与版本变更

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 使用模板版本 | v8.0.0 |
| DUT / 顶层模块 | `[name]` |
| Elaborated RTL 顶层 | `[module]` |
| 文档状态 | Draft / Review / Frozen |
| RTL/source 基线 | `[full commit or source digest]` |
| 适用配置 | `[config]` |
| RTL 生成状态 | `[success / partial / provided]` |
| RTL 证据 | `[manifest path, hash, port count]` |
| Mermaid 图形源码 | `[Markdown code fence count]` |
| 生成日期 | `[YYYY-MM-DD]` |

<!-- GENERATOR: RTL 生成状态填写 manifest 中的事实。香山为 success 或 partial；通用 RTL 为 provided。 -->

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| DUT 边界 | `[included / excluded]` | `[reason]` |
| 相关模块源码（支撑正文的） | `[document-cited modules or none]` | `[E-REL-* / none]` |
| 未覆盖验证 | `[items]` | `[OPEN-*]` |
| 特性门控 | `[applied / not applicable]` | `[reason]` |
| 软件寄存器映射 | [Present / None] | [当前配置有无软件寻址接口的理由及 E-*] |

### 证据与版本变更

<!-- GENERATOR: 每个 E-ID 唯一且可定位。相关模块只能列出实际读取并通过 related_sources 记录的源码。 -->

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| `E-RTL-01` | RTL/ports | `[evidence path:line]` | `[commit/config]` | `[fact]` |
| `E-REL-MODULE` | Related source | `[source path:line]` | `[source/config]` | `[fact]` |

| 版本变更 ID | 变更类型 | 本次变更 | 影响范围 | 依据 |
| --- | --- | --- | --- | --- |
| `CHANGE-01` | Initial / Patch / Review | `[document change]` | `[sections]` | `[E-* / OPEN-*]` |

## 附录 D：CK 追溯矩阵

### 功能组与 FC

| FC | 所属 FG | 验证目标 | 关联行为 | Testplan 行 |
| --- | --- | --- | --- | --- |
| `FC-INPUT-CONTRACT` | `FG-API` | [目标] | `P-[NAME]` | [row] |
| `FC-BEHAVIOR` | `FG-CORE` | [目标] | `P-[NAME]` | [row] |
| `FC-RECOVERY` | `FG-RECOVERY` | [目标] | `P-[NAME]` | [row] |

### CK 追溯

| CK | FC | 检查目标 | Style | 属性状态 | Test Case | Coverage | 签核状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `CK-API-INPUT` | `FC-INPUT-CONTRACT` | [目标] | Assume | Planned | `CASE-NORMAL` | `COV-NORMAL` | OPEN |
| `CK-EVENT-RESULT` | `FC-BEHAVIOR` | [目标] | Assert/Seq | Planned | `CASE-NORMAL` | `COV-NORMAL` | OPEN |
| `CK-RECOVERY` | `FC-RECOVERY` | [目标] | Assert/Seq | Planned | `CASE-RECOVERY` | `COV-RECOVERY` | OPEN |
| `CK-COVER-BOUNDARY` | `FC-BEHAVIOR` | [目标] | Cover | Planned | `CASE-BOUNDARY` | `COV-BOUNDARY` | OPEN |

## 附录 E：场景视角 Test Case

<!-- GENERATOR: 场景只描述参与者动作、前置条件、阶段结果和验收标准；功能算法只引用正文 P-*，不在这里重新定义。CASE-NORMAL、CASE-BOUNDARY 和 CASE-RECOVERY 按 DUT 实际能力和本次覆盖范围选择，不适用时删除对应段并在范围或开放项中说明。 -->

<!-- STRUCTURE: repeat min=0 -->

### CASE-NORMAL：[正常场景]

<!-- CONDITIONAL: 若软件或上游必须按顺序操作，给出适用配置、初始条件及可执行步骤：步骤｜软件/上游动作｜等什么事件｜应观察什么。用寄存器/字段名引用附录 B，不重复地址定义。有可验证的误用时，在边界场景对照仅改变一个条件的结果。 -->

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| [生产者、DUT、消费者] | [初始事务历史、配置和资源] | [逻辑接口 / transaction] | [输出或状态] | [`FC-*`, `CK-*`] |

**参与者与前置条件**：[生产者、DUT、消费者和初始事务历史。]

1. [产生合法输入。]
2. [完成接受和处理。]
3. [观察输出或状态结果。]

**验收标准**：[引用 `P-*`、`CK-*` 和 `COV-*` 的可判定结果。]

<!-- STRUCTURE: repeat min=0 -->

### CASE-BOUNDARY：[资源边界场景]

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| [生产者、DUT、消费者] | [满/空、背压、最大并发或竞争] | [边界 transaction] | [保持、优先级和结果] | [`FC-*`, `CK-*`] |

**参与者与前置条件**：[满/空、backpressure、最大并发或同周期竞争。]

1. [施加边界条件。]
2. [观察保持、优先级和结果。]

**验收标准**：[引用 `P-*`、`CK-*` 和 `COV-BOUNDARY`。]

<!-- STRUCTURE: repeat min=0 -->

### CASE-RECOVERY：[异常或恢复场景]

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| [生产者、DUT、消费者] | [flush、replay、cancel、error 或不适用] | [恢复 transaction] | [存活/取消事务和恢复结果] | [`FC-*`, `CK-*`] |

**参与者与前置条件**：[flush、replay、cancel、error 或说明不适用。]

1. [施加恢复事件。]
2. [区分存活事务和取消事务。]
3. [观察恢复后的新事务。]

**验收标准**：[引用 `P-*`、`CK-*` 和 `COV-RECOVERY`。]

<!-- STRUCTURE: repeat min=0 -->

### CASE-[NAME]：[其他场景]

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| [生产者、DUT、消费者] | [场景前置条件] | [逻辑接口 / transaction] | [可观察结果] | [`FC-*`, `CK-*`] |

[补充场景的前置条件、动作、结果和验收标准。]
