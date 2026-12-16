
# GenericBlock 设计文档

> 模板结构版本：v14.0.0

配套文档：[验证计划](GenericBlock_verification_plan_zh.md)。

## 产品概述

**模块职责**

GenericBlock 在当前配置下实现一个 32 位同步写寄存器。它在时钟上升沿按同步复位和写使能更新寄存值，并通过输出端口持续暴露该值。RTL 未给出系统位置或外部对端，完整构建配置见参数说明。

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

**开放项**

- `OPEN-ENV-01`：未提供系统接口定义，外部对端、下游采样约定、时钟质量、输入时序和电源域待集成资料确认。
- `OPEN-RESET-INIT-01`：RTL 未规定上电初值，需确认集成方是否保证先采样同步复位再依赖输出。
- `OPEN-WIDTH-RANGE-01`：本次配置固定 WIDTH=32。RTL 未声明其他 WIDTH 值的支持范围。
- `OPEN-VERIFY-01`：动态验证、综合、断言编译、形式化和覆盖率均未执行。

### 职责与边界

GenericBlock 的可证实边界是一组同步写入输入、一个时钟和一个同步复位输入，以及一个持续输出的寄存值。数据存储和复位/使能优先级均由本模块实现。上游驱动方、下游消费者、系统连接和标准协议身份没有架构或用户定义证据，因此本文只描述逻辑接口，不指定实际模块对端。P-REGISTER-UPDATE、E-RTL-01、E-RTL-02。

## 功能说明

### 事务模型

1. **产生**：外部输入源驱动 `输入数据`、`写使能` 和 `复位`。RTL 未定义 valid 信号或请求封装。
2. **接受**：入口没有 ready/valid 握手。仅当 `时钟` 上升沿采样到 `复位=0`、`写使能=1` 时，输入数据被寄存器接受。该寄存器就是唯一目标存储，因此入口接受与目标存储接受发生在同一个采样沿。
3. **处理**：目标寄存器保存采样到的 32 位数据。若同一沿采样到 `复位=1`，复位优先，寄存值清零。
4. **完成**：没有独立响应或完成握手。写入后 `寄存输出` 持续呈现当前寄存值，消费者可在后续观察该输出。具体消费时机由集成方约定。
5. **取消与恢复**：没有排队请求或在途事务可取消。采样到同步复位时，当前寄存值清零。复位释放后，寄存器继续按写使能更新或保持。

### 数据与控制通路

#### 逻辑接口与事务约束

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

T0 到 T3 分别表示四个连续上升沿。每列的前三行是该沿采样的输入，末行是非阻塞赋值生效后的输出。图中只展开数据位 0，便于看清 T2 的输入变化和 T3 的优先级。

```wavedrom
{"signal":[
  {"name":"复位（沿前）","wave":"1001"},
  {"name":"写使能（沿前）","wave":"1101"},
  {"name":"输入位0（沿前）","wave":"0101"},
  {"name":"输出位0（沿后）","wave":"0110"}
]}
```

FIG-REGISTER-EDGES｜四个采样沿上，何时写入、保持或清零？｜条件：WIDTH=32，输入在每个上升沿前稳定，图示第 0 位，沿后读取输出｜结论：T1 写入 1，T2 输入变为 0 时仍保持 1，T3 同时请求复位和写入时清零｜依据：P-REGISTER-UPDATE, E-RTL-01, E-RTL-02

复位脉冲若完整落在相邻上升沿之间，寄存值保持。对外可见的是 32 位数据，没有单独的状态编码。复位释放本身不产生额外动作，释放后的第一个上升沿仍按写使能决定写入或保持。时钟频率、物理建立/保持时间和下游采样要求属于集成约定，当前输入资料未定义。E-RTL-01、OPEN-ENV-01。

### P-REGISTER-UPDATE：同步写入、保持与复位优先级

该行为覆盖单个寄存器的写入、保持和同步复位。寄存器既是输入被接受的位置，也是唯一存储目标。模块没有单独的事务响应。

**激励条件**：在 `时钟` 上升沿前驱动 `复位`、`写使能` 和 32 位 `输入数据`。需观察写入时令复位为低、写使能为高。需观察保持时令复位和写使能均为低。需观察复位优先级时令复位为高，写使能可同时为高。

**处理过程**：每个上升沿先判复位。复位有效时写入全零。复位无效时按该沿的实时使能决定是否采样整个输入字，使能不跨拍锁存。关闭写入时保留原值。

**输出与状态结果**：`register.value` 在复位沿后为全零，在有效写入沿后为采样数据，其余上升沿保持旧值。模块没有上电初始化，在首次复位或写入已知值前，消费者无法依赖确定的输出。见 OPEN-RESET-INIT-01。

**时延与顺序**：数据在满足写条件的上升沿被采样，并在该沿的非阻塞赋值生效后出现在 `寄存输出`。连续使能时可每周期更新一个值。输出不提供独立消费确认。

**边界与恢复**：复位与写使能同时为高时复位优先，数据不写入且沿后输出为零。复位在时钟沿之间变化不触发清零。复位释放后按写使能正常写入或保持。没有等待、满空、背压、flush、replay 或在途事务恢复。

**配置裁剪**：本次构建将参数 WIDTH 覆盖为 32，故当前输入数据/寄存输出均为 32 位。RTL 声明的默认 WIDTH 为 8。没有运行时宽度配置或其他特性门控。其他 WIDTH 值的受支持范围未说明，见 OPEN-WIDTH-RANGE-01。

**证据**：E-RTL-01、E-RTL-02、E-REL-A63E93E7094D。完整位置见追溯附录。

## 参数说明

### 当前实例配置

| 参数 ID | 参数 / 派生常量 | 配置值 | 约束或裁剪 | 证据 |
| --- | --- | --- | --- | --- |
| `PARAM-01` | `WIDTH` | 32 | rtl2spec.json 覆盖 RTL 默认值 8。决定 data_in 与 data_out 位宽。本次评审只覆盖 WIDTH=32。其他值的支持范围未声明。 | E-RTL-02、E-REL-A63E93E7094D |

### 配置对接口的影响

`WIDTH` 同时决定写入数据和寄存输出的位宽。当前配置下，`register.write` 的数据与 `register.value` 都是 32 位；若漏掉参数覆盖，按源码默认值展开只能得到 8 位。复位和写使能始终各占 1 位（E-RTL-02、E-REL-A63E93E7094D）。

## 信号说明

### 分组信号与端口索引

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

没有用户接口定义文件，因此没有用户要求表。未提供的对端和电源域信息不从 RTL 推断。

## 寄存器说明

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| 软件寄存器映射 | None | 没有软件地址/读写接口或地址译码。E-RTL-02 |

## 使用流程

### 初始化到首次结果

按 FIG-REGISTER-EDGES 驱动四个连续上升沿。下表把图中的第 0 位扩展成完整的 32 位示例，所有输出均为非阻塞赋值生效后的预期值（P-REGISTER-UPDATE、E-RTL-01）。

| 上升沿 | 复位 | 写使能 | 沿前输入数据 | 沿后寄存输出 | 判定依据 |
| --- | --- | --- | --- | --- | --- |
| T0 | 1 | 1 | `0x00000000` | `0x00000000` | 建立已知初值，不假定上电值 |
| T1 | 0 | 1 | `0x55555555` | `0x55555555` | 释放复位后的首沿即可写入 |
| T2 | 0 | 0 | `0xAAAAAAAA` | `0x55555555` | 输入逐位取反，禁写时仍保留 T1 的值 |
| T3 | 1 | 1 | `0xFFFFFFFF` | `0x00000000` | 写入与复位冲突，复位优先 |

## 验证说明

图和表由 RTL 推导，未运行仿真、综合、回归、断言编译、形式化或覆盖率工具。

检查点、覆盖目标和执行状态见[验证计划](GenericBlock_verification_plan_zh.md)。

## 集成注意事项

使复位覆盖有效上升沿，写入时在该沿提供使能和数据；消费者不能把连续输出误作一次应答。系统级采样约定未提供（P-REGISTER-UPDATE、E-RTL-01）。

| 接口组 | 采样域 / 边沿 | 复位极性及断言 / 释放 | DUT 保证 | 集成方义务 | 证据 |
| --- | --- | --- | --- | --- | --- |
| `register.clock_reset` | `clock` 上升沿 | reset 高有效。断言和释放都在时钟沿采样 | 仅在采样到 reset=1 的上升沿清零。沿间变化不立即清零 | 提供有上升沿的时钟，并按系统时序约束驱动 reset | E-RTL-01、OPEN-ENV-01 |
| `register.write` | `clock` 上升沿 | reset 高时禁止写入 | reset=0 且 enable=1 时采样 data_in，reset=0 且 enable=0 时保持 | 在目标上升沿满足项目要求的输入稳定性。具体物理时序未由 RTL 定义 | E-RTL-01、OPEN-ENV-01 |
| `register.value` | 寄存器在 `clock` 上升沿更新 | 上升沿采样 reset=1 后输出更新为零 | 输出保持当前寄存值，写入或复位后在该沿的寄存更新后变化 | 由集成方决定下游采样方式。下游端口及其采样约定未提供 | E-RTL-01、OPEN-ENV-01 |

### 编码、状态与复位

| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |
| --- | --- | --- | --- | --- | --- |

没有公开协议状态或编码，因此该表不适用。寄存数据的同步复位行为见 P-REGISTER-UPDATE 与信号说明。不将内部存储值描述为控制状态。

## 附录：文档控制与追溯

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| `OPEN-ENV-01` | 未提供外部对端、下游采样、时钟质量、输入时序或电源域的接口定义 | 系统集成责任和物理时序约束 | 由集成方提供接口定义或架构资料，并核对采样与电源约束 | Open |
| `OPEN-RESET-INIT-01` | RTL 未提供上电初始化值，尚未确认系统是否保证在依赖寄存输出前采样同步复位 | 初始输出使用责任 | 由集成方确认复位启动顺序并记录系统复位要求 | Open |
| `OPEN-WIDTH-RANGE-01` | RTL 未声明 WIDTH 的支持范围。本次仅构建 WIDTH=32 | 其他参数配置的端口与实现适用性 | 给出受支持参数范围，并对目标配置重新生成证据和评审 | Open |
| `OPEN-VERIFY-01` | 仿真、综合、回归、断言编译、formal 和 coverage 未执行 | 行为及实现签核 | 对目标配置运行相应工具并保存可复核工件 | Open |

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 使用模板版本 | v14.0.0 |
| DUT / 顶层模块 | `GenericBlock` |
| Elaborated RTL 顶层 | `GenericBlock` |
| 文档状态 | Review |
| RTL/source 基线 | `db45e03143356d4b0d94e25a5da6dadb05f0642647b20dbd94245b3b74eb2637` |
| 适用配置 | `Generic` |
| RTL 生成状态 | `provided` |
| RTL 证据 | `outputs/evidence/manifest.json`。5 ports。pyslang 9.1.0 |
| 设计图数 | 1 |
| 生成日期 | 2026-12-16 |

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| DUT 边界 | `同步写寄存器及其五个 RTL 端口` | 本文限于当前顶层和 WIDTH=32 配置，E-RTL-01、E-RTL-02 |
| 相关模块源码（支撑正文的） | 无相关 HDL 模块。配置文件单独登记 | 没有额外 RTL 依赖。rtl2spec.json 支持本次参数配置，E-REL-A63E93E7094D |
| 未覆盖验证 | 仿真、综合、回归、断言编译、formal、coverage | 本次均未执行，OPEN-VERIFY-01 |
| 特性门控 | 不适用 | 没有运行时模式或条件编译特性。WIDTH 决定数据端口与寄存值的宽度，E-RTL-02、E-REL-A63E93E7094D |

### 证据与版本变更

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| `E-RTL-01` | RTL behavior | `outputs/evidence/GenericBlock.sv:11-16` | `Generic` / WIDTH=32 | posedge 时序过程、同步复位优先级、使能写入和无赋值保持 |
| `E-RTL-02` | RTL ports / parameter | `outputs/evidence/GenericBlock.sv:2-9` | `Generic` / WIDTH=32 | 参数默认值及五个端口的声明 |
| `E-REL-A63E93E7094D` | Related configuration source | `inputs/GenericBlock/rtl2spec.json:1-6` | `Generic` | 选定 GenericBlock.sv、无 include/defines、WIDTH 覆盖为 32。SHA-256 `84ee98184d1ab25d16bbfec7a40ba397146f841196265eee1de32edfb7e8a076` |

| 版本变更 ID | 变更类型 | 本次变更 | 影响范围 | 依据 |
| --- | --- | --- | --- | --- |
| `CHANGE-01` | Initial | 按 WIDTH=32 展开端口，补入写入、保持和复位的逐沿时序图及配套检查点 | 全部章节 | E-RTL-01、E-RTL-02、E-REL-A63E93E7094D、OPEN-ENV-01、OPEN-WIDTH-RANGE-01、OPEN-VERIFY-01 |
| `CHANGE-02` | Review | 按 Databook 重排章节，说明首次写入步骤和同步复位接入条件；寄存值不是软件可寻址寄存器 | 使用流程、寄存器说明与集成注意事项 | E-RTL-01、E-RTL-02 |
| `CHANGE-03` | Review | 补充参数覆盖对接口的影响和四个采样沿的全字示例，区分初始化与复位优先级检查 | 参数说明、使用流程与验证计划 | E-RTL-01、E-RTL-02、E-REL-A63E93E7094D |

<!-- rtl2spec: {"config": "Generic", "date": "2026-12-16", "generation_status": "provided", "module": "GenericBlock", "rtl_sha256": "b40a222db23cf24833aad3d24f55d822a2aadae2cc102ae61c00eda48458fbc6", "source_baseline": "db45e03143356d4b0d94e25a5da6dadb05f0642647b20dbd94245b3b74eb2637", "template_version": "v14.0.0"} -->
