

# 设计文档写作

香山与通用工作流使用同一文档契约。输入准备分别见 guide_doc/xiangshan_input_guide.md 和 guide_doc/generic_generation_guide.md；本阶段只负责从当前证据生成设计文档与质量报告。

## 必须交付

- `{OUT}/{DUT}_design_document_zh.md`：按 guide_doc/chip_design_document_template_zh.md 的固定标题顺序写作，P-* 和 CASE-* 只在指定位置重复。
- `{OUT}/{DUT}_document_quality_review.md`：记录输入证据、实际复核发现、使用的源文件与开放项。最终检查结果由 finalize 自动写入，不预先声明工具通过。

`{OUT}` 是当前阶段给出的输出目录。示例使用 `outputs`，实际使用时替换为本次目录。只使用当前 manifest 对应的配置和源码；源文件存在不代表已编译、仿真或证明。

## 写作与验收约束

1. 正文从职责、边界、事务与资源解释 DUT；用逻辑接口名和 P-/E-/CK-/OPEN-* 引用。逻辑 `clock`、`reset` 不自动代表同名 RTL 端口。
2. 可用 `{OUT}/evidence/ports.md` 表格填写附录 A，补全逻辑分组与协议。需要时运行 ports/generic_ports 重新生成。每个实际端口在端口映射表中恰好一行，方向/位宽须与当前 `ports.csv` 完全一致，源码位置须覆盖真实声明。通用 RTL 的 `ports.csv` 还提供 `signedness`、`canonical_type`、packed/unpacked 维度等类型信息；XiangShan 使用其端口证据实际提供的字段，不自行补造类型信息。不得用通配符、逻辑别名或端口组代替精确映射。无端口模块保留表头并说明没有端口。逐信号属性另表填写，来源及证据写法见 guide_doc/interface_definition.md。
3. 每个 P-* 写明激励、处理、输出/公开状态、时延/顺序、边界/恢复和配置裁剪；不适用时给出源码依据。全文遵循 guide_doc/chip_design_document_template_zh.md 的内容边界，以端口、事务历史和可观察事件描述行为，省略内部控制 FSM 的定义与运转。改写时同步 P/CK/COV/CASE 追溯。
4. 对有缓冲的路径分别描述入口接受、缓冲出队、目标接受、响应进入缓冲和响应被原请求方消费。未命中目标不必然阻止入口接受；以实际 ready/valid 和容量条件为准。
5. 核查空/满状态、同周期入出队和旁路；核查路由控制是随请求锁存还是实时输入。明确哪些性质由 RTL 保证，哪些依赖输入稳定、区域互斥、公平性或合法响应等环境假设。
6. Testplan 每行关联 FC、CK、P-*、激励、可观察结果和关闭条件。Coverage 的采样事件须与分箱相容：完成分箱按握手采样，等待、饥饿或空选择分箱按其有效等待条件采样，不能要求这些分箱发生完成握手。仅在对应检查通过时计入覆盖。
7. 相关源码结论引用 manifest 中的 E-REL-*，在附录 C 定义相应源路径、行范围和该文件自己的摘要；顶层 RTL 摘要不能代替相关源码摘要。
8. 未运行的综合、仿真、回归、断言编译、formal 和 coverage 保持 Unrun/Open。不能把结构检查或复核记录称为功能签核。
9. 保留每个 Markdown 标题前后空行；删除模板 HTML 说明、方括号占位符和 TODO/TBD。仅保留工具生成的 metadata、related-source 和 acceptance 标记。Mermaid 保存为闭合源码块，不生成图片。
10. 写完执行 metadata 或 generic_metadata。需要草稿诊断时用 validate 或 generic_validate；下一阶段按 guide_doc/source_review_guide.md 对照源码复核。
11. 语义复核会为每个 P-* 保存结构化赋值 `facts`。填写 `lhs`/`rhs`、赋值运算符、过程类型、时钟事件、全部条件分支和源码范围，格式见 guide_doc/source_review_guide.md；每个 fact 与七类 check 的范围都须与该 P-* 正文引用的至少一个 E-* 范围在同一文件内相交。无法由工具确定的复杂关系写 `fact_status: no_deterministic_fact`、`facts: []`，并在 `fact_reason` 中引用状态为 Open/Deferred 的 OPEN-*；此时七类 check 仍须引用与正文 E-* 相交的源码，OPEN-* 不能替代实际源码引用。

## 确定性验收规则

以下规则从草稿阶段开始适用于两种工作流。可判定的缺失或矛盾必须修复；工具不判断自然语言结论是否真实，也不要求为不存在的功能制造行为或测试。

- 每个 P-* 保留模板规定的七个加粗字段，各出现一次且有内容。无适用工作时写原因，例如“不适用：组合路径没有存储”；单独的 N/A、无、TODO/TBD 不能代替行为说明。证据字段引用 E-* 或明确的 OPEN-* 缺口。
- 文档摘要、职责与边界、事务模型、时序与状态、验证策略以及 Assume/Assert/Cover 必须各有实质说明；只有表头、空段落或单独的 N/A 不能满足正文契约。
- 使用模板中的表头、列顺序和完整单元格。普通文字可以自由组织，也可增加说明表；没有条目的开放项、参数、状态等表保留表头并在附近解释。状态表仅填写公开状态/协议编码，无此内容时删除示例行并引用证据说明不适用。说明表不替代规范表。
- FG/FC 在“功能分组”定义；CK 在 Testplan 定义（每行一个，包括 Cover 检查）；P/CASE 在对应标题定义；COV、OPEN、E、IO、PARAM、STATE、CHANGE 在各自规范表定义。定义唯一，其他位置可以重复引用。OPEN 的状态为 Open、Closed 或 Deferred；复核的 open 项只能引用 Open/Deferred 条目。
- 一个 CK 可关联多个 FC/P/CASE/COV，多个端口可共享一个逻辑接口。附录 D 的 CK 行与 Testplan 中的 FC、CASE、COV 集合一致；FC 行的 FG 与功能分组一致，P 与关联检查的行为集合一致。Testplan 行号从 1 开始，可写 `1,3-5`。场景表列出的 FC/CK 不能与计划矛盾。每个 P 至少进入一个检查，或引用说明规划缺口的 OPEN-*；不强制每个行为都具有恢复场景、formal 属性或独立覆盖项。
- 逻辑接口在“数据与控制通路”表中唯一命名，逐组说明用途。用户给出 `purpose` 时保留原文。附录 A 端口表按逻辑接口连续排列，移动整行以保留 IO-ID 和证据。源位置使用行号从 1 开始的 `工作区相对路径:起行-止行`，或 Markdown 链接（链接目标相对当前文档，形式为 `相对路径#L3-L5`）；单行可省略止行。位置必须存在于当前输入证据中。端口位置须包含 ports 骨架定位的声明；允许引用等价的原始输入、捕获 RTL 或预处理视图。
- 不保留模板占位符或 TODO/TBD。真实 RTL 下标（如 `data[7:0]`）、代码示例和合理的不适用说明不会因为包含括号或 N/A 而被拒绝。
- 本工作流没有运行仿真、formal、综合或覆盖统计。Coverage 状态使用 Planned、Unrun、Open、Blocked 或 NotApplicable；属性/CK 实现状态使用 Planned、Implemented、Unrun、Blocked 或 NotApplicable，签核使用 OPEN、Blocked 或 NotApplicable。NotApplicable 必须有相邻的适用性说明；Implemented 仅表示已写实现，不表示已编译或通过。正式属性类型为 Assume、Assert 或 Cover。
- 设计文档保留全部签核行。Formal / assertion 和 Regression / coverage 使用 Unrun、Open、Blocked、Planned 或有说明的 NotApplicable。I/O mapping、Testplan 等文档检查可以 Pass；文档状态可为 Draft、Review、Frozen，但 Frozen 不代表硬件验证完成。质量报告若重复记录状态，使用 `项目 | 状态 | 依据`（英文可用 `Item | Status | Evidence`）表，并与设计文档一致。Proved、Covered、验证 Pass/Closed 等声明不能由自述文字或文件名证明。

源码语义复核仍需检查接受条件、背压、复位、配置和环境假设是否被正确解释；上述规则不证明 RTL 无 Bug。

## 优秀 Databook 的可借鉴写法

以下短摘录只示范怎样组织信息，不是当前 DUT 的行为依据。生成文档时仍须依据本次 RTL、配置、用户接口定义和架构资料重新核实；不能把参考 IP 的协议、参数或行为移植到目标设计。

| 参考内容 | 可借鉴的写法 | RTL2Spec 中的落点 |
| --- | --- | --- |
| IOMMU-ACD DataBook v7，§3，第 7 页：`TRANS_SLV` 与 `TRANS_MST` 均标为 `AMBA-ACE5-Lite` | 同一协议的两个端口分别说明方向角色、对端和用途。ACD §1–2 还先交代系统位置和功能组，再展开事务。 | “职责与边界”说明系统位置；“数据与控制通路”分组写接口角色及功能组路径。无架构依据时只写 RTL 可证实的信息。 |
| DW_apb_gpio Databook，Chapter 5，第 79 页：`Asynchronous assertion, synchronous de-assertion.` | 信号说明除了方向和电平，还要交代采样时钟、存在条件以及复位同步责任；该手册还明确同步释放需要外部提供。 | 附录 A 按信号属性和接口责任说明 DUT 保证与集成方义务。未有证据的时钟、电源域或外部同步关系登记为待确认。 |
| DW_apb_timers Databook，§2.3.4：`Use this mode if you want a fixed, timed interrupt.` | 先说明模式的用途，再解释使能、重装载和到期行为；§6.1 用有序步骤解释特定 PWM 配置。 | 功能行为描述触发条件及可见结果；需要多次寄存器访问时，把安全的配置顺序写在行为和场景中。 |
| DW_apb_wdt Databook，§2.4.1，第 29 页：`If the interrupt is not cleared by the time a second timeout occurs` | 把会改变结果的配置和事件先后关系并列，配合时序图说明第二次超时时的中断、复位结果。 | “时序与状态”用条件—动作—结果表说明模式、历史或同周期竞争导致的分支，并据此建立检查点。 |
| DW_apb Databook，§4.9–4.10、第 39–53 页，以及 Integration Considerations | 将普通传输、背靠背传输和不同集成条件分开说明，避免用一段泛化的“支持 APB”代替实际时序。 | 对有握手、等待、流水或配置门控的 DUT，说明接受、完成、背压、时序及双方责任；只记录有证据的协议特性和例外。 |

写作时按读者的问题组织正文：先说 DUT 在系统中的位置和责任边界，再说明外部接口和内部功能组，最后沿一笔请求讲正常路径、等待、失败和恢复。参数表、信号属性、寄存器字段及证据放在相应参考章节或附录，方便读者查找。简单组合模块不需要为了模仿完整 IP 手册而添加无关的架构图、寄存器章或软件流程。

例如，IOMMU-ACD DataBook v7 将地址翻译请求按可观察结果拆成不同路径。写同类 RTL 时，可在“数据与控制通路”或对应 P-* 中用小表说明：

| 可观察条件 | 事务后续 | 对外结果 |
| --- | --- | --- |
| 本地翻译查询命中，后续检查通过 | 将翻译结果交给请求处理路径 | 请求可继续处理 |
| 本地查询未命中 | 向 ATD 发出页表遍历请求；收到应答后返回翻译结果并请求更新本地翻译项 | 有外部等待，不能把查询 miss 当作请求失败 |
| 查询命中但权限或其他检查失败 | 不按正常翻译结果放行，并生成故障上报 | 返回错误响应并向 ATD 报告故障 |

这张表只展示如何表达条件分支，不是 RTL2Spec 的固定章节或通用协议。具体等待边界、错误码、事务是否保留及故障接口必须按目标设计证据填写；无相关分支时不要照抄示例。

## 软件寄存器映射

附录 C 的范围表须有一行 `软件寄存器映射 | Present 或 None | 理由及 E-*`。只描述当前实例；无软件寄存器时选择 None，不造地址。Present 时，在附录 B 的“参数与配置”下各放一张非空表，确切表头和成品见 guide_doc/peripheral_example.md。

- 地址总览逐行给出字节偏移、唯一寄存器名、正整数位宽、`R/W/RW`、精确地址输入端口、同址别名目标（无则 `-`）、当前存在条件及一个 `E-*`。每个独立的软件可寻址字节窗口可有自己的行。不同读写方向可共用偏移；同方向的同址别名须指向同端口同宽、包含该方向的原始视图，并由源码复核确认等价，不串接别名。
- 数字使用无符号十进制或 `0x` 十六进制。每个译码证据定位到当前顶层的一段具体比较（不超过 100 行）：通用输入引用 `{OUT}/evidence/{DUT}.preprocessed.sv`，香山引用 `{OUT}/evidence/{DUT}.sv`。可核对完整字节地址端口与常量的正向相等比较（如 `assign sel = en && addr == OFF`、if 或条件表达式的判定条件），以及普通 case 的常量标签。证据范围须唯一确定该偏移；这不证明读写路径、地址单位或字段副作用。掩码、字寻址换算、间接译码或不明确的映射不能借一个相近常量作证：偏移格写 `OPEN-DECODE-*` **代替数字**，保留真实证据，在开放项表登记 Open/Deferred、影响与人工关闭动作。
- 字段以 `msb:lsb` 或单个位号列出，不越界、不重叠。访问为与视图方向相容的 `RO/WO/RW`；读清、写一清等效果用读写列说明。复位格写能放入该字段的数值、`无存储`、`无复位` 或一个未关闭的 `OPEN-*`；字段引用定义过的 `P-*` 和 `E-*`。

有分次访问或定时计数时，用 guide_doc/counter_example.md 对照快照、提交、计数起止沿与算例。同一动作随模式、屏蔽或事务历史得到不同结果时，把决定结果的条件并列成决策表，不枚举内部 FSM。

相位相关的结果用允许集合描述。例如，**仅当当前 RTL 确实要求连续两个有效采样沿才报告事件**，可在单脉冲、无复位、采样值稳定的前提下写：覆盖不足两个采样沿时不可能报告；只给脉宽、不固定相位而可能覆盖一个或两个沿时，允许报告或不报告；确认连续两个采样沿均有效后则必须按已知延迟报告。CK 检查实际采样序列，Coverage 区分两种相位。不能把物理建立/保持时间或固定延迟当成 RTL 已证明的事实；已知的条件性保证不是开放项。

## 完整设计文档示例

先按 DUT 选择写法。组合直连参照本页，不生成寄存器表、等待周期或软件流程。带软件寄存器、等待或配置门控的设计，参照 guide_doc/peripheral_example.md 的完整 RTL 与成品：沿译码和读写使能填写附录 B，沿接口驱动填写逐拍表和附录 A 的双方责任，再把一条实际用法及其反例串到附录 E。没有寄存器的流水接口仍可单独使用逐拍表。说明表补在现有章节内，不替代规范表；只采用对当前设计适用且有证据的部分。

下面是单纯组合转发的教学示例。输入 RTL 如下；摘要与配置值仅用于展示布局，实际值必须由当前证据和 metadata 提供。不可将本例的行为或摘要复制为 DUT 事实。

```verilog
module ExampleBlock (
  input clock,
  input reset,
  input [7:0] io_data,
  output [7:0] io_result
);
assign io_result = io_data;
endmodule
```

````markdown

# ExampleBlock 设计与功能检测点文档

> 模板结构版本：v8.0.0

## 文档摘要


**模块职责**

ExampleBlock 将输入数据组合转发到结果端口，不包含状态、握手或恢复事务。

**输入与生产者**

- `input.data`：由测试激励提供，用于传递数据。
- `control.clock`、`control.reset`：由测试控制提供；此实现保留这两个输入但不使用它们。

**输出与消费者**

- `output.data`：由检查器接收，与当前输入数据比较。

**关键概念**

- **组合转发**：输入值直接连接到输出值。
- **直连路径**：输入值直接连接到输出值。

**关键延迟与容量**

- 典型时延：组合路径，零拍。
- 吞吐与容量：无握手、队列或时钟采样吞吐定义；输出连续跟随输入。

**验证范围**

覆盖组合转发、全零/全一边界；未执行形式化和覆盖率工具。

**开放项**

OPEN-FORMAL-01：未运行形式化工具。

## 设计概览

### 职责与边界

DUT 只负责组合转发；输入和输出均为逻辑数据接口，边界外的复位、时钟和验证环境不参与该路径。当前 RTL 没有说明实际系统对端，因此图中的生产者和检查器只表示逻辑角色，不代表 SoC 模块连接；也没有证据表明数据接口采用某个标准协议。P-FORWARD、E-RTL-01。

### 事务模型


1. **产生**：测试激励稳定 input.data。
2. **接受**：模块无 ready/valid，输入值改变即进入组合路径。
3. **处理**：input.data 直接经过组合连接。
4. **完成**：检查器采样 output.data。
5. **取消与恢复**：无 flush、replay、cancel、error 或状态资源，故无存活或取消事务。

### 数据与控制通路


| 逻辑接口 | 接口用途 | 生产者 / 消费者 | 方向 | 事务阶段 | 有效与背压约束 |
| --- | --- | --- | --- | --- | --- |
| `input.data` | 提供需组合转发的数据 | 测试激励 / DUT | 输入 | 连续观察 | 无握手；组合值稳定 |
| `output.data` | 送出与当前输入一致的数据 | DUT / 检查器 | 输出 | 组合输出 | 无握手；组合值稳定 |
| `control.clock` | 预留时钟输入，当前数据通路无时序采样 | 测试控制 / DUT | 控制 | 不适用 | 未使用，无采样边沿 |
| `control.reset` | 预留复位输入，当前数据通路无状态可复位 | 测试控制 / DUT | 控制 | 不适用 | 无状态 |

input.data 通过组合路径到达 output.data；没有控制、错误或取消路径。P-FORWARD。

### 关键资源与冲突

| 资源 | 类型 / 容量 | 写入 / 产生 | 读取 / 消费 | 冲突 / 优先级 | 观测点 |
| --- | --- | --- | --- | --- | --- |
| 无 | `none` | 不适用 | 不适用 | 不适用 | `input.data` / `output.data` |

### 时序与状态

组合路径零个寄存器周期，输出在组合传播稳定后反映当前输入；复位与时钟不影响此关系。无公开状态/协议编码，相关表不适用。E-RTL-01。

```mermaid
flowchart LR
    P[生产者]
    C[检查器]
    subgraph DUT[ExampleBlock]
        IN[input.data]
        CORE[组合连接]
        OUT[output.data]
        IN --> CORE --> OUT
    end
    P -->|logical ingress| IN
    OUT -->|logical egress| C
```

## 功能行为


### P-FORWARD：组合转发

当前输入值连续传递到输出。该路径没有请求接收或事务完成握手。

**激励条件**：生产者改变 input.data，并在检查器采样前保持稳定。

**处理过程**：连续赋值直接连接输入与输出，不锁存数据。

**输出与状态结果**：组合传播稳定后 output.data 等于 input.data；没有内部状态。

**时延与顺序**：零个寄存器周期；仿真需等待组合传播稳定，不在驱动发生的同一调度事件中比较。

**边界与恢复**：全零与全一都直接转发；改变 control.reset 不清零或屏蔽输出。无恢复、取消或背压状态。

**配置裁剪**：无可覆盖参数和条件编译分支，当前数据宽度固定为 8 位。

**证据**：E-RTL-01。完整位置见附录 C。

## 验证策略与 Testplan

### 验证策略

用已知输入值验证组合等值关系；覆盖全零、全一和代表性的中间值。复位切换时仍检查等值关系，不制造不存在的恢复事务。

**优先级原则**

- `P0`：组合等值检查及输入有效性约束。
- `P1`：全零/全一边界及复位不影响路径的检查。
- `P2`：补充随机已知值，提高数据取值覆盖。

### 验证架构与采样点

| 组件 | 责任 | 输入 / 输出 | 采样点或工件 |
| --- | --- | --- | --- |
| `stimulus` | 产生合法和边界值 | `input.data` | 输入值 |
| `monitor` | 采集组合输出 | `output.data` | 输出值 |
| `checker` | 比较输入和输出 | 输入 / 输出 | 等值检查 |
| `formal harness` | 不适用 | N/A | 未执行 |

### 功能分组

`<FG-API>`

- FC-INPUT-CONTRACT：采样前输入为稳定的已知 8 位数据。

`<FG-CORE>`

- FC-BEHAVIOR：组合输出始终与稳定输入一致。

`<FG-RECOVERY>`

- FC-RECOVERY：确认复位未参与数据路径，没有取消或恢复事务。

### Testplan


| 优先级 | FC | CK | Style | 关联行为 | 检查机制 | 激励 / 前置条件 | 可观察结果 | Coverage / 场景 | 关闭标准 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P0 | `FC-INPUT-CONTRACT` | `CK-API-INPUT` | Assume | `P-FORWARD` | Assertion | 输入为已知 8 位值 | output.data | `COV-NORMAL` / `CASE-NORMAL` | 测试通过 |
| P0 | `FC-BEHAVIOR` | `CK-EVENT-RESULT` | Seq | `P-FORWARD` | Scoreboard | 输入变化 | 输出等于输入 | `COV-NORMAL` / `CASE-NORMAL` | 测试通过 |
| P1 | `FC-RECOVERY` | `CK-RECOVERY` | Seq | `P-FORWARD` | Scoreboard | 保持非零输入并切换复位 | 输出仍等于输入 | `COV-RECOVERY` / `CASE-RECOVERY` | 两种复位电平下等值检查通过 |
| P1 | `FC-BEHAVIOR` | `CK-COVER-BOUNDARY` | Cover | `P-FORWARD` | Coverage | 驱动全零和全一数据 | 稳定输出与输入一致 | `COV-BOUNDARY` / `CASE-BOUNDARY` | 两个边界分箱在等值检查通过后命中 |

### Coverage Summary

| Coverage ID | 目标行为 | 观察事件 | 重要取值 / 分箱 | 依赖 / 交叉 | 非法 / 忽略条件 | 有效性保护 | 关闭标准 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `COV-NORMAL` | 正常组合路径 | 组合稳定后的等值检查 | 0x55、0xaa | 输入取值 | 未知输入不采样 | 等值检查通过 | 两个代表值均命中 | Planned |
| `COV-BOUNDARY` | 全零/全一边界 | 组合稳定后的等值检查 | 0x00、0xff | 输入 x 输出 | 未知输入不采样 | 等值检查通过 | 两个边界值均命中 | Planned |
| `COV-RECOVERY` | 复位不影响转发 | 复位切换后组合稳定 | reset=0、reset=1 | 复位电平 x 非零输入 | 未知输入不采样 | 等值检查通过 | 两种复位电平均命中 | Planned |

## 形式化属性契约

### 契约边界与执行条件

| 项目 | 约束或定义 | 依据 / 状态 |
| --- | --- | --- |
| 时钟与复位 | 时钟和复位输入均未用于数据路径 | `E-RTL-01` |
| X 态与未知值 | 仅采样已知输入 | `OPEN-FORMAL-01` |
| 公平性与等待界限 | 不适用，无仲裁 | `E-RTL-01` |
| Harness 边界 | 组合输入到输出 | `E-RTL-01` |

### 属性实现状态

| CK | 类型 | 契约 | 当前实现 | 属性状态 | 签核状态 |
| --- | --- | --- | --- | --- | --- |
| `CK-API-INPUT` | Assume | 输入为已知值 | 未实现 | Planned | OPEN |
| `CK-EVENT-RESULT` | Assert | 输出等于输入 | 未实现 | Planned | OPEN |
| `CK-RECOVERY` | Assert | 复位任意电平下输出等于输入 | 未实现 | Planned | OPEN |
| `CK-COVER-BOUNDARY` | Cover | 边界值可达 | 未实现 | Planned | OPEN |

### Assume

CK-API-INPUT：比较时输入不含 X/Z。仿真驱动需给组合逻辑稳定的时间；形式化检查使用组合约束，无公平性假设。

### Assert

CK-EVENT-RESULT：已知输入条件下输出等于当前输入。CK-RECOVERY：复位保持任意电平时该关系仍成立，不依赖复位历史。属性尚未实现或运行。

### Cover

CK-COVER-BOUNDARY：在组合等值关系成立时分别到达全零和全一输入。此处仅定义目标，尚无覆盖结果。

## Sign-off 与开放项

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| `OPEN-FORMAL-01` | 未运行形式化工具 | Formal / assertion | 编译并运行属性，保存工件 | Open |

### 签核状态

| 项目 | 状态 | 依据 |
| --- | --- | --- |
| I/O mapping | Pass | `E-RTL-01` |
| Testplan | Review | `FC-BEHAVIOR` |
| Formal / assertion | Unrun | `OPEN-FORMAL-01` |
| Regression / coverage | Unrun | `OPEN-FORMAL-01` |
| 当前文档状态 | Draft | `OPEN-FORMAL-01` |

## 附录 A：I/O 定义与接口约束


| IO-ID | 正文逻辑接口 | 源字段 / 端口分组 | 定义位置 | 方向 / 位宽 | 配置状态 | 精确 RTL I/O | 协议 / 对端 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `IO-CLOCK` | `control.clock` | 控制 | `outputs/evidence/ExampleBlock.sv:2` | `I/1` | Generated | `clock` | 未使用，无采样边沿要求 | `E-RTL-01` |
| `IO-RESET` | `control.reset` | 控制 | `outputs/evidence/ExampleBlock.sv:3` | `I/1` | Generated | `reset` | 未使用，无有效极性要求 | `E-RTL-01` |
| `IO-INPUT-01` | `input.data` | 数据 | `outputs/evidence/ExampleBlock.sv:4` | `I/8` | Generated | `io_data` | 连续输入，无握手 | `E-RTL-01` |
| `IO-OUTPUT-01` | `output.data` | 数据 | `outputs/evidence/ExampleBlock.sv:5` | `O/8` | Generated | `io_result` | 连续输出，无背压 | `E-RTL-01` |

端口表覆盖当前 RTL 的全部四个端口，没有额外状态或错误接口。

## 附录 B：参数、编码、状态与复位

### 参数与配置

| 参数 ID | 参数 / 派生常量 | 配置值 | 约束或裁剪 | 证据 |
| --- | --- | --- | --- | --- |
| `PARAM-01` | 数据宽度 | `8` | 声明常量，不是可覆盖参数 | `E-RTL-01` |

### 编码、状态与复位

| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |
| --- | --- | --- | --- | --- | --- |

没有公开状态或协议编码，本表不适用，依据 E-RTL-01；复位电平不改变输出关系。

## 附录 C：范围、文档控制、证据与版本变更

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 使用模板版本 | v8.0.0 |
| DUT / 顶层模块 | `ExampleBlock` |
| Elaborated RTL 顶层 | `ExampleBlock` |
| 文档状态 | Draft |
| RTL/source 基线 | `fixture-commit` |
| 适用配置 | `DefaultConfig` |
| RTL 生成状态 | `success` |
| RTL 证据 | `outputs/evidence/manifest.json；4 ports` |
| Mermaid 图形源码 | `1` |
| 生成日期 | `2026-09-23` |

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| DUT 边界 | `ExampleBlock 组合路径` | `无内部状态` |
| 相关模块源码 | `无` | `无相关源码` |
| 未覆盖验证 | `形式化和覆盖率` | `N/A` |
| 特性门控 | `not applicable` | `无内部状态` |
| 软件寄存器映射 | None | 无软件访问接口，E-RTL-01 |

### 证据与版本变更


| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| `E-RTL-01` | RTL/ports | `outputs/evidence/ExampleBlock.sv:1-8` | `fixture/DefaultConfig` | `组合转发` |

| 版本变更 ID | 变更类型 | 本次变更 | 影响范围 | 依据 |
| --- | --- | --- | --- | --- |
| `CHANGE-01` | Initial | `初始文档` | `全部章节` | `E-RTL-01 / OPEN-FORMAL-01` |

## 附录 D：CK 追溯矩阵

### 功能组与 FC

| FC | 所属 FG | 验证目标 | 关联行为 | Testplan 行 |
| --- | --- | --- | --- | --- |
| `FC-INPUT-CONTRACT` | `FG-API` | 已知且稳定的输入 | `P-FORWARD` | 1 |
| `FC-BEHAVIOR` | `FG-CORE` | 组合等值 | `P-FORWARD` | 2,4 |
| `FC-RECOVERY` | `FG-RECOVERY` | 复位不影响等值 | `P-FORWARD` | 3 |

### CK 追溯

| CK | FC | 检查目标 | Style | 属性状态 | Test Case | Coverage | 签核状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `CK-API-INPUT` | `FC-INPUT-CONTRACT` | 数据一致 | Assume | Planned | `CASE-NORMAL` | `COV-NORMAL` | OPEN |
| `CK-EVENT-RESULT` | `FC-BEHAVIOR` | 数据一致 | Assert/Seq | Planned | `CASE-NORMAL` | `COV-NORMAL` | OPEN |
| `CK-RECOVERY` | `FC-RECOVERY` | 数据一致 | Assert/Seq | Planned | `CASE-RECOVERY` | `COV-RECOVERY` | OPEN |
| `CK-COVER-BOUNDARY` | `FC-BEHAVIOR` | 全零和全一可达 | Cover | Planned | `CASE-BOUNDARY` | `COV-BOUNDARY` | OPEN |

## 附录 E：场景视角 Test Case


### CASE-NORMAL：转发数据

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 生产者、DUT、检查器 | 组合路径稳定 | `input.data` | `output.data` 等于输入 | `FC-BEHAVIOR`, `CK-EVENT-RESULT` |

**参与者与前置条件**：生产者驱动已知数据；检查器等待组合传播稳定后采样。

1. 产生合法 input.data。
2. 组合路径稳定。
3. 观察 output.data。

**验收标准**：output.data 等于 input.data；引用 P-FORWARD、CK-EVENT-RESULT、COV-NORMAL。

### CASE-BOUNDARY：取值边界

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 生产者、DUT、检查器 | 输入可取全零和全一 | `0x00`, `0xff` | 输出保持等值 | `FC-BEHAVIOR`, `CK-COVER-BOUNDARY` |

**参与者与前置条件**：输入取全零和全一。

1. 施加边界值。
2. 观察输出一致。

**验收标准**：输出与输入一致；引用 P-FORWARD、CK-COVER-BOUNDARY、COV-BOUNDARY。

### CASE-RECOVERY：恢复适用性

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 生产者、DUT、检查器 | 输入稳定为非零值 | 切换 control.reset | 输出保持等于输入 | `FC-RECOVERY`, `CK-RECOVERY` |

**参与者与前置条件**：该组合模块没有恢复资源；本场景只检查复位不影响组合路径。

1. 保持 input.data 为 0x55。
2. 分别驱动 control.reset 为 0 和 1，等待组合传播稳定。
3. 两次均比较 output.data 与 input.data。

**验收标准**：两种电平均保持等值；引用 P-FORWARD、CK-RECOVERY、COV-RECOVERY。


### CASE-EXTRA：其他场景

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| N/A | 无额外场景 | N/A | N/A | N/A |

无额外场景。

````
