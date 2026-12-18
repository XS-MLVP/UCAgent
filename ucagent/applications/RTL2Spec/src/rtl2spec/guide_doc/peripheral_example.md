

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

**EventLatch 设计文档** · [配套验证计划](EventLatch_verification_plan_zh.md)

# 概览

外设可能只用一个时钟周期的脉冲报告事件。等 CPU 腾出时间来读，脉冲早已消失。EventLatch 在使能时采到脉冲，就会记住“有事件待处理”，用中断通知 CPU，让它取得总线许可后再读取和确认。这个标志只能说明发生过事件，不能告诉 CPU 发生了几次。

## 术语与缩写

| 中文术语 | 英文全称与缩写 | 在本模块中的含义 |
| --- | --- | --- |
| 中断请求 | Interrupt Request（IRQ） | 通知 CPU 至少发生过一次尚未确认的事件。 |
| 写一清除 | Write One to Clear（W1C） | 向确认位写 1 才请求清除，写 0 无效。 |

## 微架构与分工

事件采样和 CPU 访问并行进行。两条路径在更新待处理标志时汇合，仲裁等待不会阻塞事件捕获。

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

[图 1 事件通知与确认](#图示依据) 主机读取状态、写入确认，消费者通过中断得知有待处理事件。

## 接口概述

主机访问需要仲裁许可；事件源和中断消费者不参加仲裁。完整接线见[接口分组](#接口分组)。

| 接口名 | 接口类型 | 对接模块 | 功能简述 |
| --- | --- | --- | --- |
| request | 输入，字节请求 | 主机 | 读状态或写确认 |
| permit | 输入，许可 | 仲裁方 | 允许本拍访问 |
| response | 输出，就绪与数据 | 主机 | 指示请求能否完成并给出读值 |
| event | 输入，事件与使能 | 事件源 | 同沿有效时捕获事件 |
| interrupt | 输出，持续电平 | 中断消费者 | 通知存在未处理事件 |

# 功能说明

从事件到达，到主机读出状态并确认，需要两个单元配合。

- [事件锁存单元](#事件锁存单元)：保留事件，直到确认成功或复位。
- [总线访问单元](#总线访问单元)：在获准的上升沿读取状态或提交确认。

[查看各功能的源码依据](#行为依据)

## 总线访问单元

### 功能和特性描述

该单元把主机的字节访问转换为状态读取或中断确认。读取没有清除副作用，写入必须获准才能生效。

### 接口和数据流

主机用 valid 发起访问，仲裁方用 grant 给出许可。访问单元向主机返回 ready 和读数据；对内只有两条路径。

| 接口名 | 接口类型 | 对接模块 | 功能简述 |
| --- | --- | --- | --- |
| 状态读 | 内部输入 | 事件锁存单元 | 取上升沿前的标志值 |
| 确认写 | 内部输出 | 事件锁存单元 | 传递获准的写一清除请求 |

#### P-ACCESS：读取状态与提交确认

**发起访问**：主机置 valid 并给出方向、地址和写数据。非复位且 grant 有效时 ready 为高；否则保持同一请求等待。连续获准时每沿可访问一次。

**读回与提交**：在 valid 与 ready 同时有效的上升沿完成访问。读 STATUS 返回沿前的标志且不清除；写、未命中读或未握手时读数据为零。未命中写无效。

以下按 RTL 推导启用捕获且只有一次事件时的确认过程。

```rtl-events
{"events":[["复位释放后","事件源","使能并送入一次事件，沿后中断高"],["等待许可的每一沿","主机","保持有效，向偏移1写1，就绪低，中断保持"],["首次获准沿","主机","同一请求被接受，沿后中断低"],["下一获准沿","主机","读偏移0，采到零"]]}
```

[图 2 等待访问许可](#图示依据) 发出确认请求不会立即清除中断，写入获准后中断才变低。

实际等待时间取决于外部仲裁，见[待核时序](#补图需求)。

## 事件锁存单元

### 功能和特性描述

该单元只记录有无待处理事件，不累计事件次数。复位释放后，新事件和确认写可能同沿发生。

| 触发条件 | 模块动作 | 对端应对 |
| --- | --- | --- |
| 捕获事件，同时确认 | 保持置位 | 主机继续处理新事件 |
| 没有新捕获，确认有效 | 清除标志 | 主机读回确认 |
| 没有新捕获，也没有有效确认 | 保留原值 | 不把等待访问当成确认 |

### 接口和数据流

事件源通过 `event_i` 提交事件，`arm_i` 控制捕获。锁存单元把标志送回读通路，并通过 `irq_o` 通知消费者；确认来自总线访问单元。

#### P-PENDING：记录与确认事件

**捕获事件**：当前实例 HAS_EVENT=1。非复位上升沿同时采到 arm_i 和 event_i 为高时置位；arm_i 低只禁止新捕获，不清除已有标志。若构建时关闭 HAS_EVENT，则事件不能置位，字节访问仍可用。

**同拍仲裁**：复位优先，其次是新事件，最后是对 ACK 的有效写一。写已完成不等于中断已清除；同沿有获准事件时 irq_o 仍高。否则标志在确认沿后清零。详见[中断状态](#编码状态与复位)。

# 接口描述、时钟与复位

主机发出请求，仲裁方决定何时允许访问。事件源无需等待总线获准。

[按功能查接口](#接口分组) · [查精确端口与时钟域](#端口明细)

## 时钟与初始化

所有输入按 clk_i 上升沿采样。rst_i 高时组合就绪立即撤销，标志在复位沿清零。主机能发出请求和完成访问是两个不同的时点。

| 阶段 | 进入条件 | 可执行操作 |
| --- | --- | --- |
| 复位 | rst_i 高 | 保持复位覆盖采样沿，不计访问 |
| 可请求 | 已释放复位 | 主机可送请求；事件源可独立送事件 |
| 首次访问 | 首个 valid 与 ready 同时有效的上升沿 | 完成读写；若此前无新事件，读 STATUS 得零 |

# 内置寄存器

相对接口基址按字节寻址，每次访问一个字节。读 STATUS 只查询状态，写 ACK 才能确认事件。见[地址及字段](#寄存器明细)。

# 软件配置

确认中断需要一次写入和一次读回。不要用写完成代替清除成功。

1. 复位释放后，在有效且就绪的上升沿读 STATUS。若 pending 为零则结束；读取无清除副作用。
2. 处理完成后向 ACK 写入 0x01，保持请求直到就绪；写零不清除。
3. 再读 STATUS 确认。若与新事件竞争，继续处理仍挂起的中断。捕获使能来自事件源，不能通过 ACK 设置。

# 附录

[返回概览](#概览) · [返回功能说明](#功能说明) · [返回接线说明](#接口描述时钟与复位)

## 行为依据

[查看验证计划中的证据索引](EventLatch_verification_plan_zh.md#证据索引)

| 行为 | 依据编号 |
| --- | --- |
| P-ACCESS | E-BUS、E-FLAG |
| P-PENDING | E-FLAG、E-BUS、E-PORT |

## 图示依据

| 图号与图名 | 图 ID | 适用条件与范围 | 关联行为 | 证据编号 |
| --- | --- | --- | --- | --- |
| 图 1 事件通知与确认 | FIG-EVENT | 当前实例，访问须获许可 | P-ACCESS、P-PENDING | E-BUS、E-FLAG |
| 图 2 等待访问许可 | FIG-ACK | 启用捕获，首次事件后无新事件，等待长度由许可决定 | P-ACCESS、P-PENDING | E-BUS、E-FLAG |

## 接口分组

| 逻辑接口 | 接口用途 | 生产者 / 消费者 | 接入约束 |
| --- | --- | --- | --- |
| timing | 提供事件采样时钟和复位 | 集成方 / DUT | 上升沿采样，高有效复位 |
| request | 提交状态读取或中断确认请求 | 主机 / DUT | 等待期间保持有效、读写方向、地址与写数据 |
| permit | 许可主机本拍访问 | 仲裁方 / DUT | 实时许可，不保证最终到来 |
| response | 指示请求能否完成并返回读值 | DUT / 主机 | 仅在有效且就绪的沿消费读值 |
| event | 送入待捕获的外部事件及其使能 | 事件源 / DUT | 使能与事件同沿有效 |
| interrupt | 向消费者报告待处理事件 | DUT / 消费者 | 寄存电平，保持至复位或有效清除 |

## 编码、状态与复位

| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |
| --- | --- | --- | --- | --- | --- |
| STATE-PENDING | 中断有效 | 采样到获准事件 | 复位或无新事件的有效确认 | 同步清零 | E-FLAG |

## 寄存器明细

| 字节偏移 | 寄存器 | 位宽 | 方向 | 地址端口 | 同址别名目标 | 存在条件 | 译码证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0x00 | STATUS | 8 | R | addr_i | - | 始终译码 | E-BUS |
| 0x01 | ACK | 8 | W | addr_i | - | 始终译码 | E-FLAG |

**STATUS：查询事件**

| 寄存器 | 位段 | 字段 | 字段位宽 | 访问 | 默认值（复位值） | 读返回 / 副作用 | 写生效条件 / 效果 | 行为及证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| STATUS | 0 | pending | 1 | RO | 0 | 返回沿前中断，不清除 | 写入忽略 | P-ACCESS、P-PENDING；E-BUS、E-FLAG |
| STATUS | 7:1 | 保留 | 7 | RO | 0 | 读零 | 写入忽略 | P-ACCESS；E-BUS、E-FLAG |

**ACK：请求清除**

| 寄存器 | 位段 | 字段 | 字段位宽 | 访问 | 默认值（复位值） | 读返回 / 副作用 | 写生效条件 / 效果 | 行为及证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ACK | 0 | clear | 1 | WO | 无存储 | 读零，不清除 | 写完成且该位为一才请求清除；同拍新事件优先 | P-PENDING；E-BUS、E-FLAG |
| ACK | 7:1 | 保留 | 7 | WO | 无存储 | 读零 | 不参与清除条件 | P-ACCESS；E-BUS、E-FLAG |

## 补图需求

<details>
<summary>待复核：实际等待了几个周期？</summary>

| 待专家补图 | 关联开放项 | 无法可靠绘制的原因 | 缺少的输入 | 专家补齐动作与验收条件 |
| --- | --- | --- | --- | --- |
| 主机等待许可到首次确认的实测时序 | OPEN-RUN | 单模块给出接受条件，但不决定实际仲裁何时给许可 | 同一实例下请求、许可、就绪及中断的逐沿记录 | 专家标注等待和首次获准两处采样沿，核对确认写的标志结果并附重放激励 |

```rtl-sketch
参考草图（未核验，非实测）｜OPEN-RUN｜主机等待许可到首次确认的实测时序
已知：就绪受复位和许可控制 [E-BUS] ┄?→ 待核：这次运行的首次获准访问在哪一沿？
已知：确认写可能清除待处理标志 [E-FLAG] ┄?→ 待核：该沿有无新事件与清除竞争？
```

</details>

## 端口明细

| 精确 RTL I/O | 逻辑接口 | 说明 | 定义位置 | 方向 | 位宽 | 时钟域 |
| --- | --- | --- | --- | --- | --- | --- |
| `clk_i` | timing | 时钟，集成方时钟 | `outputs/evidence/EventLatch.sv:2` | I | 1 | clk_i |
| `rst_i` | timing | 复位，高有效 | `outputs/evidence/EventLatch.sv:3` | I | 1 | clk_i |
| `valid_i` | request | 有效，主机请求 | `outputs/evidence/EventLatch.sv:4` | I | 1 | clk_i |
| `write_i` | request | 方向，高为写 | `outputs/evidence/EventLatch.sv:6` | I | 1 | clk_i |
| `addr_i` | request | 地址，字节偏移 | `outputs/evidence/EventLatch.sv:7` | I | 2 | clk_i |
| `wdata_i` | request | 写数据，单字节 | `outputs/evidence/EventLatch.sv:8` | I | 8 | clk_i |
| `grant_i` | permit | 许可，仲裁方 | `outputs/evidence/EventLatch.sv:5` | I | 1 | clk_i |
| `arm_i` | event | 捕获使能，事件源 | `outputs/evidence/EventLatch.sv:9` | I | 1 | clk_i |
| `event_i` | event | 事件，事件源 | `outputs/evidence/EventLatch.sv:10` | I | 1 | clk_i |
| `ready_o` | response | 就绪，主机采样 | `outputs/evidence/EventLatch.sv:11` | O | 1 | clk_i |
| `rdata_o` | response | 读数据，主机采样 | `outputs/evidence/EventLatch.sv:12` | O | 8 | clk_i |
| `irq_o` | interrupt | 中断，消费者观察 | `outputs/evidence/EventLatch.sv:13` | O | 1 | clk_i |

| 逻辑接口 | 精确 RTL I/O | 信号属性 | 属性值 | 来源 | 核对依据或开放项 |
| --- | --- | --- | --- | --- | --- |
| response | `ready_o` | `registered` | `no` | RTL | E-BUS：许可和复位通过组合表达式直接控制就绪。 |
| interrupt | `irq_o` | `registered` | `yes` | RTL | E-FLAG：时序块直接更新中断输出。 |
| interrupt | `irq_o` | `synchronous_to` | `clk_i 上升沿` | RTL | E-FLAG：置位和清零均在该上升沿采样。 |

````

`EventLatch_verification_plan_zh.md`：

````markdown

# EventLatch 验证计划

> 模板结构版本：v21.0.0

接口与功能见[设计文档](EventLatch_design_document_zh.md)。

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
| I/O mapping | Pass | 端口明细对应全部声明 |
| Testplan | Review | 检查与场景列于附录 A |
| Formal / assertion | Unrun | OPEN-RUN |
| Regression / coverage | Unrun | OPEN-RUN |
| 当前文档状态 | Draft | 仅覆盖所列教学基线 |

## 设计依据与范围

### 适用性

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| 软件寄存器映射 | Present | 字节地址选择状态读与确认写，E-BUS、E-FLAG |
| 软件配置 | Present | 软件通过 ACK 控制清除，E-FLAG |
| 关键时序 | P-ACCESS | 获准沿决定访问与清除，E-BUS、E-FLAG |

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| OPEN-RUN | 未执行动态或形式化检查 | 不可声称硬件验证通过 | 实现检查并保留回归、覆盖和证明报告 | Open |

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 文档状态 | Draft |
| 适用配置 | DefaultConfig |
| 设计图数 | 2 |

### 证据索引

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| E-PORT | RTL | `outputs/evidence/EventLatch.sv:1-14` | DefaultConfig | 参数默认值及端口 |
| E-BUS | RTL | `outputs/evidence/EventLatch.preprocessed.sv:15-17` | DefaultConfig | 就绪条件和读译码 |
| E-FLAG | RTL | `outputs/evidence/EventLatch.preprocessed.sv:18-25` | DefaultConfig | 采样沿、写译码和更新优先级 |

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
