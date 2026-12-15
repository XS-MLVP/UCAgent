

# 带等待和寄存器副作用的完整示例

以下依次给出教学 RTL、设计文档和独立验证计划；两份文档使用同一组行为和证据编号。总线是自定义的字节接口，不代表 APB。实例使用参数默认值；实际写作时重新核对当前输入、配置和证据，不复制示例中的地址、优先级或元数据。无软件接口的 DUT 不需要地址表。

```verilog
module EventLatch #(parameter bit HAS_EVENT = 1'b1) (
  input logic clk_i,
  input logic rst_i,
  input logic valid_i,
  input logic grant_i,
  input logic write_i,
  input logic [1:0] addr_i,
  input logic [7:0] wdata_i,
  input logic arm_i,
  input logic event_i,
  output logic ready_o,
  output logic [7:0] rdata_o,
  output logic irq_o
);
  assign ready_o = !rst_i && grant_i;
  assign rdata_o = valid_i && ready_o && !write_i && addr_i == 2'd0
                   ? {7'b0, irq_o} : 8'd0;
  always_ff @(posedge clk_i) begin
    if (rst_i)
      irq_o <= 1'b0;
    else if (HAS_EVENT && arm_i && event_i)
      irq_o <= 1'b1;
    else if (valid_i && ready_o && write_i && addr_i == 2'd1 && wdata_i[0])
      irq_o <= 1'b0;
  end
endmodule
```

`EventLatch_design_document_zh.md`：

````markdown

# EventLatch 设计文档

> 模板结构版本：v14.0.0

配套文档：[验证计划](EventLatch_verification_plan_zh.md)。

## 产品概述

**模块职责**：EventLatch 把已使能的事件记为一位待处理状态。当前实例启用事件捕获；关闭运行时使能只阻止新事件，不清除已有中断。

**输入与生产者**：事件源给出使能和事件，主机发起读写，仲裁方给出访问许可。

**输出与消费者**：主机采样就绪和读数据，中断消费者观察待处理电平。

**关键概念**：捕获是记录外部事件；确认是软件请求清除已记录的事件。总线接受确认写不等于中断一定清零。

**关键延迟与容量**：每个获准的时钟沿最多完成一次访问，无请求队列或等待上限。标志沿后更新，最多表示一个待处理事件。

**开放项**：OPEN-RUN 记录未执行的动态、形式化及覆盖检查。

### 职责与边界

DUT 保存「至少一个事件待处理」，不是事件计数器。逻辑上分为事件输入、获准的主机访问和中断输出；它不负责产生外部许可，也不决定软件何时服务中断。示例明确使用自定义字节接口，不据此推断 APB 或其他标准协议。

## 功能说明

### 事务模型

主机提交请求，等待许可并保持请求内容。请求有效且就绪的上升沿既接受也完成该访问；读在该沿采样，写的寄存效果在沿后可见。等待中没有已接受事务，复位阻止握手；复位后是否重发由主机决定。

### 数据与控制通路

#### 主数据路径

```mermaid
flowchart LR
    Host[主机] -->|request| Bus[字节访问]
    Arb[仲裁方] -->|permit| Bus
    Bus -->|response| Host
    Bus -->|确认写| Flag[待处理标志]
    Event[事件源] -->|event| Flag
    Flag -->|状态读| Bus
    Flag -->|interrupt| Consumer[消费者]
```

FIG-EVENT｜谁能观察和清除待处理事件？｜条件：当前实例，访问须获许可｜结论：主机通过状态读和确认写访问标志，消费者可观察中断｜依据：P-ACCESS, P-PENDING, E-BUS, E-FLAG

#### 逻辑接口与事务约束

| 逻辑接口 | 接口用途 | 生产者 / 消费者 | 方向 | 事务阶段 | 有效与背压约束 |
| --- | --- | --- | --- | --- | --- |
| timing | 提供事件采样时钟和复位 | 集成方 / DUT | 输入 | 全部 | 上升沿采样，高有效复位 |
| request | 提交状态读取或中断确认请求 | 主机 / DUT | 输入 | 产生 | 等待期间保持有效、读写方向、地址与写数据 |
| permit | 许可主机本拍访问 | 仲裁方 / DUT | 输入 | 接受 | 实时许可，不保证最终到来 |
| response | 指示请求能否完成并返回读值 | DUT / 主机 | 输出 | 完成 | 仅在有效且就绪的沿消费读值 |
| event | 送入待捕获的外部事件及其使能 | 事件源 / DUT | 输入 | 捕获 | 使能与事件同沿有效 |
| interrupt | 向消费者报告待处理事件 | DUT / 消费者 | 输出 | 通知 | 寄存电平，保持至复位或有效清除 |

### 关键资源与冲突

| 资源 | 类型 / 容量 | 写入 / 产生 | 读取 / 消费 | 冲突 / 优先级 | 观测点 |
| --- | --- | --- | --- | --- | --- |
| 待处理标志 | 单比特 | 获准捕获的事件 | 状态读；确认写 | 复位优先于置位，置位优先于清除 | interrupt、STATUS 读值 |

### 时序与状态

以下从已有中断且无新事件开始。等待可重复任意次，不是固定的一个周期；如果许可一直有效，每沿可完成一次新访问。

| 采样边沿 | 前置条件 | 主机动作 | 可观察结果 | 接受 / 完成 |
| --- | --- | --- | --- | --- |
| 等待期间的每个上升沿 | 无许可 | 保持 ACK 写请求及数据 | 不就绪；中断仍高 | 否 / 否 |
| 首个获准上升沿 | 非复位、有许可 | 保持同一请求至采样沿 | 沿前就绪、沿后中断低 | 是 / 是 |
| 下一获准上升沿 | 无新事件 | 改读 STATUS | 采样到零，读本身不改变中断 | 是 / 是 |

| 待专家补图 | 关联开放项 | 无法可靠绘制的原因 | 缺少的输入 | 专家补齐动作与验收条件 |
| --- | --- | --- | --- | --- |
| 主机等待许可到首次确认的实测时序 | OPEN-RUN | 单模块给出接受条件，但不决定实际仲裁何时给许可 | 同一实例下请求、许可、就绪及中断的逐沿记录 | 专家标注等待和首次获准两处采样沿，核对确认写的标志结果并附重放激励 |

```rtl-sketch
参考草图（未核验，非实测）｜OPEN-RUN｜主机等待许可到首次确认的实测时序
已知：就绪受复位和许可控制 [E-BUS] ┄?→ 待核：这次运行的首次获准访问在哪一沿？
已知：确认写可能清除待处理标志 [E-FLAG] ┄?→ 待核：该沿有无新事件与清除竞争？
```

### P-ACCESS：字节访问

**激励条件**：请求有效、非复位且获许可，在上升沿完成读或写。

**处理过程**：按寄存器说明的地址译码；只有读 STATUS 选择待处理值，只有符合 ACK 字段条件的写才请求清除。

**输出与状态结果**：读不清中断。写、未命中读、读 ACK 或无握手时读数据均为零；未命中写不改变标志。

**时延与顺序**：就绪和读数据为组合输出。完成沿采到沿前的标志，不是同沿事件更新后的值；没有延后的读响应。

**边界与恢复**：等待期间写不生效；复位期间就绪为低，退出复位后重新按输入判定。

**配置裁剪**：当前实例的地址译码不依赖运行时事件使能；禁止捕获后仍能读取和确认已有事件。

**证据**：E-BUS、E-FLAG。

### P-PENDING：记录与确认事件

**激励条件**：每个上升沿采样复位、使能和事件，同时检查是否完成了有效确认写。

**处理过程**：复位清除；否则获准捕获的事件置位；否则确认写清除；其余保持。

| 沿前条件（非复位，ACK 写一完成） | 同沿事件 | 沿后中断 |
| --- | --- | --- |
| 捕获已使能 | 有 | 高；新事件胜过确认 |
| 捕获已使能 | 无 | 低；确认生效 |
| 捕获未使能 | 有或无 | 低；确认仍有效 |

**输出与状态结果**：中断显示待处理位。重复事件不累加；同沿置位与确认写都发生时，总线写已完成，但中断仍高。

**时延与顺序**：更新在采样沿后可见；仅撤销使能不会撤销中断。

**边界与恢复**：复位沿清除已有事件；等待许可不阻止独立事件捕获。

**配置裁剪**：当前构建允许捕获，运行时使能为零只屏蔽置位，不屏蔽清除；构建常量作用范围见 PARAM-EVENT。

**证据**：E-FLAG、E-BUS、E-PORT。

## 参数说明

### 当前实例配置

| 参数 ID | 参数 / 派生常量 | 配置值 | 约束或裁剪 | 证据 |
| --- | --- | --- | --- | --- |
| PARAM-EVENT | HAS_EVENT | 1（默认构建） | 允许捕获；运行时关闭 arm 仍可读、可确认，中断不会自行清零。参数只门控置位路径，不裁剪端口和地址。 | E-PORT、E-FLAG、E-BUS |

## 信号说明

### 分组信号与端口索引

| IO-ID | 正文逻辑接口 | 源字段 / 端口分组 | 定义位置 | 方向 / 位宽 | 配置状态 | 精确 RTL I/O | 协议 / 对端 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| IO-CLOCK | timing | 时钟 | `outputs/evidence/EventLatch.sv:2` | I/1 | Generated | `clk_i` | 集成方时钟 | E-PORT |
| IO-RESET | timing | 复位 | `outputs/evidence/EventLatch.sv:3` | I/1 | Generated | `rst_i` | 高有效 | E-PORT |
| IO-VALID | request | 有效 | `outputs/evidence/EventLatch.sv:4` | I/1 | Generated | `valid_i` | 主机请求 | E-PORT |
| IO-WRITE | request | 方向 | `outputs/evidence/EventLatch.sv:6` | I/1 | Generated | `write_i` | 高为写 | E-PORT |
| IO-ADDR | request | 地址 | `outputs/evidence/EventLatch.sv:7` | I/2 | Generated | `addr_i` | 字节偏移 | E-PORT |
| IO-WDATA | request | 写数据 | `outputs/evidence/EventLatch.sv:8` | I/8 | Generated | `wdata_i` | 单字节 | E-PORT |
| IO-GRANT | permit | 许可 | `outputs/evidence/EventLatch.sv:5` | I/1 | Generated | `grant_i` | 仲裁方 | E-PORT |
| IO-ARM | event | 捕获使能 | `outputs/evidence/EventLatch.sv:9` | I/1 | Generated | `arm_i` | 事件源 | E-PORT |
| IO-EVENT | event | 事件 | `outputs/evidence/EventLatch.sv:10` | I/1 | Generated | `event_i` | 事件源 | E-PORT |
| IO-READY | response | 就绪 | `outputs/evidence/EventLatch.sv:11` | O/1 | Generated | `ready_o` | 主机采样 | E-PORT |
| IO-RDATA | response | 读数据 | `outputs/evidence/EventLatch.sv:12` | O/8 | Generated | `rdata_o` | 主机采样 | E-PORT |
| IO-IRQ | interrupt | 中断 | `outputs/evidence/EventLatch.sv:13` | O/1 | Generated | `irq_o` | 消费者观察 | E-PORT |

| 逻辑接口 | 精确 RTL I/O | 信号属性 | 属性值 | 来源 | 核对依据或开放项 |
| --- | --- | --- | --- | --- | --- |
| response | `ready_o` | `registered` | `no` | RTL | E-BUS：许可和复位通过组合表达式直接控制就绪。 |
| interrupt | `irq_o` | `registered` | `yes` | RTL | E-FLAG：时序块直接更新中断输出。 |
| interrupt | `irq_o` | `synchronous_to` | `clk_i 上升沿` | RTL | E-FLAG：置位和清零均在该上升沿采样。 |

## 寄存器说明

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| 软件寄存器映射 | Present | 字节地址选择状态读与确认写，E-BUS、E-FLAG |

软件可见地址（相对于接口基址的字节偏移）：

### 地址映射

| 字节偏移 | 寄存器 | 位宽 | 方向 | 地址端口 | 同址别名目标 | 存在条件 | 译码证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0x00 | STATUS | 8 | R | addr_i | - | 始终译码 | E-BUS |
| 0x01 | ACK | 8 | W | addr_i | - | 始终译码 | E-FLAG |

### 字段与访问效果

| 寄存器 | 位段 | 字段 | 访问 | 复位值 | 读返回 / 副作用 | 写生效条件 / 效果 | 行为及证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| STATUS | 0 | pending | RO | 0 | 返回沿前中断，不清除 | 写入忽略 | P-ACCESS、P-PENDING；E-BUS、E-FLAG |
| STATUS | 7:1 | 保留 | RO | 0 | 读零 | 写入忽略 | P-ACCESS；E-BUS、E-FLAG |
| ACK | 0 | clear | WO | 无存储 | 读零，不清除 | 写完成且该位为一才请求清除；同拍新事件优先 | P-PENDING；E-BUS、E-FLAG |
| ACK | 7:1 | 保留 | WO | 无存储 | 读零 | 不参与清除条件 | P-ACCESS；E-BUS、E-FLAG |

其余字节偏移读零、写忽略；无独立错误响应。访问与事件可同沿发生，不能把一次未命中写解释为屏蔽独立事件。

## 使用流程

### 初始化到首次结果

在许可有效且就绪的采样沿读 STATUS；读不会清除中断。需要确认时写 ACK 的 clear 位，同沿若有获准的新事件则置位优先（P-ACCESS、P-PENDING、E-BUS、E-FLAG）。

## 验证说明

接口访问、字段副作用、事件与复位优先级；不验证系统仲裁策略。

检查点、覆盖目标和执行状态见[验证计划](EventLatch_verification_plan_zh.md)。

## 集成注意事项

按接口分别核对复位何时影响就绪、何时清除中断；立即失去就绪不等于标志已经清零（P-ACCESS、P-PENDING）。

| 接口组 | 采样域 / 边沿 | 复位极性及断言 / 释放 | DUT 保证 | 集成方义务 | 证据 |
| --- | --- | --- | --- | --- | --- |
| request、permit、response | 总线上升沿 | 高电平立即屏蔽就绪；释放后就绪重新取决于许可 | 只在握手沿完成 | 等待时保持请求，握手沿采样读值 | E-BUS |
| event、interrupt | 同一上升沿 | 高有效同步清标志；仅释放不置位 | 复位优先，沿后更新中断 | 要求清除时让复位覆盖采样沿；使能和事件在目标沿有效 | E-FLAG |

### 编码、状态与复位

| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |
| --- | --- | --- | --- | --- | --- |
| STATE-PENDING | 中断有效 | 采样到获准事件 | 复位或无新事件的有效确认 | 同步清零 | E-FLAG |

## 附录：文档控制与追溯

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| OPEN-RUN | 未执行动态或形式化检查 | 不可声称硬件验证通过 | 实现检查并保留回归、覆盖和证明报告 | Open |

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 使用模板版本 | v14.0.0 |
| DUT / 顶层模块 | EventLatch |
| Elaborated RTL 顶层 | EventLatch |
| 文档状态 | Draft |
| RTL/source 基线 | 教学输入 EventLatch.sv |
| 适用配置 | DefaultConfig |
| RTL 生成状态 | provided |
| RTL 证据 | `outputs/evidence/manifest.json`；12 个端口 |
| 设计图数 | 1 |
| 生成日期 | 2026-12-01 |

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| DUT 边界 | 单一事件源和字节接口 | E-PORT |
| 相关模块源码 | 无 | DUT 无子模块 |
| 未覆盖验证 | 动态、形式化与覆盖率 | OPEN-RUN |
| 特性门控 | 已启用事件捕获 | PARAM-EVENT |

### 证据与版本变更

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| E-PORT | RTL | `outputs/evidence/EventLatch.sv:1-14` | DefaultConfig | 参数默认值及端口 |
| E-BUS | RTL | `outputs/evidence/EventLatch.preprocessed.sv:15-17` | DefaultConfig | 就绪条件和读译码 |
| E-FLAG | RTL | `outputs/evidence/EventLatch.preprocessed.sv:18-25` | DefaultConfig | 采样沿、写译码和更新优先级 |

| 版本变更 ID | 变更类型 | 本次变更 | 影响范围 | 依据 |
| --- | --- | --- | --- | --- |
| CHANGE-INIT | Initial | 建立默认配置的接口与字段契约 | 全文 | E-PORT、E-BUS、E-FLAG |

````

`EventLatch_verification_plan_zh.md`：

````markdown

# EventLatch 验证计划

> 模板结构版本：v14.0.0

适用范围、接口、行为、开放项和证据索引见同一基线的[设计文档](EventLatch_design_document_zh.md)。

## 验证策略与 Testplan

### 验证策略

用一位参考值按采样沿预测中断。P0 区分「访问完成」与「成功清除」，并检查复位与事件竞争；P1 比较仅改变写数据的两次访问。持续等待时不采完成覆盖。

### 验证架构与采样点

| 组件 | 责任 | 输入 / 输出 | 采样点或工件 |
| --- | --- | --- | --- |
| 主机和事件驱动 | 控制等待、方向及竞争 | request、permit、event、timing | 在采样沿前驱动 |
| 监视器与参考值 | 比较读值和中断 | response、interrupt | 沿前记握手与读值，沿后比中断 |

### 功能分组

`<FG-API>`

- FC-BUS：等待不提交，读写按字段定义生效。

`<FG-CORE>`

- FC-FLAG：复位、置位与确认的优先级。

### Testplan

| 优先级 | FC | CK | Style | 关联行为 | 检查机制 | 激励 / 前置条件 | 可观察结果 | Coverage / 场景 | 关闭标准 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P0 | FC-BUS | CK-ACCESS | Seq | P-ACCESS | 握手监视器 | 先等待，再完成确认写及状态读 | 等待不提交，读取得到沿前值 | COV-ACCESS / CASE-NORMAL | 每次提交及读值均匹配 |
| P0 | FC-FLAG | CK-PRIORITY | Seq | P-PENDING | 逐沿参考值 | 置位、禁止新捕获、确认、同沿事件或复位 | 沿后待处理位符合优先级 | COV-PRIORITY / CASE-NORMAL、CASE-RECOVERY | 每种优先关系的结果匹配 |
| P1 | FC-BUS | CK-WRITE | Seq | P-ACCESS、P-PENDING | 成对比较 | 置位后分别写零、写一 | 前者保持，后者清除 | COV-WRITE / CASE-BOUNDARY | 两次均握手且结果不同 |

### Coverage Summary

| Coverage ID | 目标行为 | 观察事件 | 重要取值 / 分箱 | 依赖 / 交叉 | 非法 / 忽略条件 | 有效性保护 | 关闭标准 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| COV-ACCESS | 等待与提交 | 等待沿或握手沿 | 等待、写完成、读完成 | 方向 × 许可 | 复位不算完成 | CK-ACCESS 匹配 | 三类均命中 | Planned |
| COV-PRIORITY | 标志更新 | 采样沿后 | 保持、清除、置位胜清除、复位胜置位 | 事件 × 使能 × 确认 | 不将等待记成确认 | CK-PRIORITY 匹配 | 各优先关系出现 | Planned |
| COV-WRITE | 写值的效果 | ACK 写完成沿 | 写零、写一 | 初始标志为一 | 排除复位和新事件 | CK-WRITE 匹配 | 两值均命中 | Planned |

## 形式化属性契约

### 契约边界与执行条件

| 项目 | 约束或定义 | 依据 / 状态 |
| --- | --- | --- |
| 时钟与复位 | 上升沿更新，从一次有效复位沿开始比较 | E-FLAG |
| X 态与未知值 | 驱动已知值，不以未知沿推断事务 | 环境前提 |
| 公平性与等待界限 | 许可可以一直为零，不假定请求最终完成 | E-BUS |
| Harness 边界 | 只在逻辑接口上观察 | 未实现 |

### 属性实现状态

| CK | 类型 | 契约 | 当前实现 | 属性状态 | 签核状态 |
| --- | --- | --- | --- | --- | --- |
| CK-ACCESS | Assert | 无握手不提交 | 未实现 | Planned | OPEN |
| CK-PRIORITY | Assert | 复位、置位和清除按优先级更新 | 未实现 | Planned | OPEN |
| CK-WRITE | Assert | 单独改变确认位得到不同结果 | 未实现 | Planned | OPEN |

### Assume

主机等待时保持同一个请求；不约束中断输出，不假定仲裁必定放行。

### Assert

CK-ACCESS 比较沿前组合响应；CK-PRIORITY 和 CK-WRITE 比较沿后中断。不能用确认写握手直接推出中断清零。

### Cover

目标是观察有效等待、两种确认写值及置位与确认冲突；覆盖条件见 COV-ACCESS、COV-WRITE、COV-PRIORITY，尚未执行。

## 签核状态

| 项目 | 状态 | 依据 |
| --- | --- | --- |
| I/O mapping | Pass | 信号说明对应全部声明 |
| Testplan | Review | 检查与场景列于附录 A |
| Formal / assertion | Unrun | OPEN-RUN |
| Regression / coverage | Unrun | OPEN-RUN |
| 当前文档状态 | Draft | 仅覆盖所列教学基线 |

## 附录 A：CK 追溯矩阵

### 功能组与 FC

| FC | 所属 FG | 验证目标 | 关联行为 | Testplan 行 |
| --- | --- | --- | --- | --- |
| FC-BUS | FG-API | 提交边沿与确认数据 | P-ACCESS、P-PENDING | 1,3 |
| FC-FLAG | FG-CORE | 标志竞争 | P-PENDING | 2 |

### CK 追溯

| CK | FC | 检查目标 | Style | 属性状态 | Test Case | Coverage | 签核状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CK-ACCESS | FC-BUS | 握手与读值 | Seq | Planned | CASE-NORMAL | COV-ACCESS | OPEN |
| CK-PRIORITY | FC-FLAG | 更新优先级 | Seq | Planned | CASE-NORMAL、CASE-RECOVERY | COV-PRIORITY | OPEN |
| CK-WRITE | FC-BUS | 写零对比写一 | Seq | Planned | CASE-BOUNDARY | COV-WRITE | OPEN |

## 附录 B：场景视角 Test Case

### CASE-NORMAL：捕获、读取并确认事件

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 主机、仲裁方、事件源 | 当前构建，已采样复位且随后释放 | 一次事件，先读后写 | 可读到待处理；有效确认后中断清零 | FC-BUS、FC-FLAG / CK-ACCESS、CK-PRIORITY |

| 步骤 | 软件 / 上游动作 | 等待或观察条件 | 预期结果 |
| --- | --- | --- | --- |
| 1 | 使能并产生一次事件 | 一个上升沿后撤下事件和使能 | 中断置位，撤使能后仍高 |
| 2 | 读 STATUS | 在获准的请求沿采样 | pending 为一；读后仍待处理 |
| 3 | 写 ACK.clear 为一；先不给许可，再放行 | 等待时保持请求，观察首个握手沿 | 等待期间中断高，完成沿后清零 |
| 4 | 再读 STATUS | 下个读握手沿 | pending 为零 |

**验收标准**：P-ACCESS、P-PENDING 的读值与沿后结果均匹配，分别记录 COV-ACCESS 和 COV-PRIORITY。

### CASE-BOUNDARY：确认写零不是清除

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 主机与事件源 | 两次都从中断高、无新事件开始 | 对同一 ACK 字段完成写零或写一 | 写零后保持高，写一后清零 | FC-BUS / CK-WRITE |

**验收标准**：只改变写值，其余条件保持一致；各在写握手后的读访问中采样 STATUS，按 P-PENDING 比较并记录 COV-WRITE。

### CASE-RECOVERY：确认与事件竞争及复位

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 主机与事件源 | 中断已高，捕获使能 | 确认写与新事件同沿；下一沿保持事件并施加复位 | 第一次写完成但中断仍高；复位沿不接受且沿后中断低 | FC-FLAG / CK-PRIORITY |

**验收标准**：先在非复位沿确认握手，再比较两次沿后中断，不把第二沿计为总线完成。按 P-PENDING 检查 COV-PRIORITY。
````
