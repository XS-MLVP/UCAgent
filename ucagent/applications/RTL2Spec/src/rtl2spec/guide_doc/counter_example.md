

# 8 位总线访问 16 位倒计数器：完整示例

低字节读锁存高字节，高字节写提交装载值。以下依次给出教学 RTL、同一配置的完整设计文档和独立验证计划；不要把示例协议、字节顺序或公式套到其他 DUT。

```verilog
module ByteCounter (
  input logic clk_i,
  input logic rst_i,
  input logic valid_i,
  input logic wr_i,
  input logic [1:0] addr_i,
  input logic [7:0] wdata_i,
  output logic [7:0] rdata_o,
  output logic expired_o
);
  logic [15:0] count;
  logic [7:0] staged, snapshot;
  logic running;
  always_comb begin
    rdata_o = 0;
    if (!rst_i && valid_i && !wr_i) begin
      case (addr_i)
        2'd0: rdata_o = count[7:0];
        2'd1: rdata_o = snapshot;
        default: rdata_o = 0;
      endcase
    end
  end
  always_ff @(posedge clk_i) begin
    if (rst_i) begin
      staged <= 0; snapshot <= 0; count <= 0; running <= 0; expired_o <= 0;
    end else begin
      expired_o <= 0;
      if (valid_i && !wr_i && addr_i == 0) snapshot <= count[15:8];
      if (valid_i && wr_i && addr_i == 0) staged <= wdata_i;
      if (valid_i && wr_i && addr_i == 1) begin
        count <= {wdata_i, staged}; running <= 1;
      end else if (running) begin
        if (count == 0) begin
          expired_o <= 1; running <= 0;
        end else count <= count - 1'b1;
      end
    end
  end
endmodule
```

`ByteCounter_design_document_zh.md`：

````markdown

# ByteCounter 设计文档

> 模板结构版本：v13.0.0

配套文档：[验证计划](ByteCounter_verification_plan_zh.md)。

## 产品概述

**模块职责**：通过单字节接口装载和读取一个 16 位单次倒计数器。

**输入与生产者**：软件主机提供字节请求和数据，集成方提供时钟与复位。

**输出与消费者**：主机采样读数据；事件消费者观察到期脉冲。

**关键概念**：低字节写只暂存，高字节写才提交整值；高字节读返回快照，不是当前计数值的高八位。

**关键延迟与容量**：每沿至多一个字节访问，只保留最近一次暂存低字节和一个读快照。装入 N 后，若不打断，第 N+1 个后续上升沿产生到期脉冲。

**开放项**：OPEN-RUN 记录未执行的回归及形式化检查。

### 职责与边界

只响应当前有效请求，不仲裁主机，也不替软件保护跨两个访问的操作序列。示例总线是自定义字节接口；具体 RTL 的地址和顺序不能推广到其他模块。

## 功能说明

### 事务模型

主机在上升沿前给出方向、偏移和数据。非复位的有效请求在该沿完成，没有等待响应。读值取沿前值；快照、暂存和装载在沿后可见。复位沿清除暂存与快照，打断正在运行的计数。

### 数据与控制通路

#### 逻辑接口与事务约束

| 逻辑接口 | 接口用途 | 生产者 / 消费者 | 方向 | 事务阶段 | 有效与背压约束 |
| --- | --- | --- | --- | --- | --- |
| timing | 提供计数时钟和同步复位 | 集成方 / DUT | 输入 | 采样 | 上升沿，高有效复位 |
| request | 发起字节访问以装载或读取计数器 | 主机 / DUT | 输入 | 发起 | 有效请求在非复位沿完成，无背压 |
| readback | 返回所选字节的读值 | DUT / 主机 | 输出 | 读取 | 读请求沿采样 |
| expiry | 通知消费者本次倒计数已到期 | DUT / 消费者 | 输出 | 到期 | 沿后寄存脉冲 |

### 关键资源与冲突

| 资源 | 类型 / 容量 | 写入 / 产生 | 读取 / 消费 | 冲突 / 优先级 | 观测点 |
| --- | --- | --- | --- | --- | --- |
| 高字节快照 | 1 字节 | 低字节读 | 高字节读 | 后一次低读替换前一次快照 | readback |
| 装载暂存 | 1 字节 | 低字节写 | 高字节写提交 | 后写覆盖，不因提交而清除 | 后续计数读值 |
| 计数值 | 16 位 | 高字节写 | 读或到期 | 复位优先，其次装载，再计数 | readback、expiry |

### 时序与状态

以装入 N=1 为例，时刻均相对同一上升沿；总线保持空闲也会计数。

| 上升沿 | 动作 | 沿后计数值 | 沿后到期输出 |
| --- | --- | --- | --- |
| 0 | 高写完成，提交 1 | 1 | 低 |
| 1 | 不再装载 | 0 | 低 |
| 2 | 采样到运行中的零 | 0 | 高 |
| 3 | 保持空闲 | 0 | 低 |

```wavedrom
{"signal":[{"name":"沿后到期输出","wave":"0.10"}]}
```

FIG-EXPIRY｜装入 1 后哪一拍报告到期？｜条件：T0 上升沿提交 1，之后持续空闲且不复位，各列取沿后值｜结论：T1 递减到零，T2 才报告到期；这是 RTL 推导而非实测波形｜依据：P-EXPIRE, E-TICK

### P-BYTES：读快照和写提交

**激励条件**：非复位时按寄存器说明的读写视图发起字节访问。

**处理过程**：低读返回沿前低字节并同时捕获沿前高字节；高读只读快照，不刷新。低写只暂存，高写将本次高字节与最近暂存低字节一起装入。

**输出与状态结果**：低读后，只要中间没有复位或另一次低读，高读与先前的低字节就能拼回同一时刻的完整值，即使期间发生借位。低写不改变本轮倒计数的正常进程。未映射读返回零，未映射写不装载。

**时延与顺序**：每个字节访问占一个采样沿；新的整值在高写沿后可见。

**边界与恢复**：先高读会得到旧快照（复位后为零）；先高写会使用旧暂存（复位后为零）。连续高读不会消耗快照，下一次低读才替换它，复位沿则将其清零。

**配置裁剪**：接口与计数宽度固定，没有运行时选择的端序或自动拼接模式。

**证据**：E-PORT、E-READ、E-LOAD、E-TICK。

### P-EXPIRE：从提交到到期

**激励条件**：高写装入无符号值 N，以该次提交沿为第 0 沿。

**处理过程**：运行中每个后续上升沿，非零则减一，采到零才发出到期并停止。再次提交重新计时。

**输出与状态结果**：无复位或再次提交时，expiry 在第 N+1 个后续上升沿后变高，持续一个时钟周期，不重复触发。

**时延与顺序**：单位是计数时钟周期，不是字节访问次数；N=0 在下一沿到期，N=1 在第二个后续沿到期。

**边界与恢复**：同一动作按沿前历史判定。下表是输出保证，不要求观察内部控制状态。

| 可观察历史 | 本沿动作 | 到期结果 |
| --- | --- | --- |
| 装入零后的下一沿 | 空闲或仅低写 | 必然发出脉冲 |
| 同一历史 | 再次高写 | 不可能为旧值发出脉冲，计时起点重置 |
| 同一历史 | 复位 | 不可能发出脉冲；旧计时取消 |

**配置裁剪**：本实例单时钟，无外部许可或暂停条件；不能把公式推广到停钟的系统时间。

**证据**：E-LOAD、E-TICK。

## 参数说明

### 当前实例配置

| 参数 ID | 参数 / 派生常量 | 配置值 | 约束或裁剪 | 证据 |
| --- | --- | --- | --- | --- |
| PARAM-WIDTH | 总线 / 计数位宽 | 8 / 16 | 固定，整值跨两次访问 | E-PORT |

## 信号说明

### 分组信号与端口索引

| IO-ID | 正文逻辑接口 | 源字段 / 端口分组 | 定义位置 | 方向 / 位宽 | 配置状态 | 精确 RTL I/O | 协议 / 对端 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| IO-CLK | timing | 时钟 | `outputs/evidence/ByteCounter.sv:2` | I/1 | Generated | clk_i | 上升沿 | E-PORT |
| IO-RST | timing | 复位 | `outputs/evidence/ByteCounter.sv:3` | I/1 | Generated | rst_i | 高有效 | E-PORT |
| IO-VALID | request | 有效 | `outputs/evidence/ByteCounter.sv:4` | I/1 | Generated | valid_i | 主机 | E-PORT |
| IO-WR | request | 方向 | `outputs/evidence/ByteCounter.sv:5` | I/1 | Generated | wr_i | 高为写 | E-PORT |
| IO-ADDR | request | 字节地址 | `outputs/evidence/ByteCounter.sv:6` | I/2 | Generated | addr_i | 主机 | E-PORT |
| IO-WDATA | request | 写数据 | `outputs/evidence/ByteCounter.sv:7` | I/8 | Generated | wdata_i | 主机 | E-PORT |
| IO-RDATA | readback | 读数据 | `outputs/evidence/ByteCounter.sv:8` | O/8 | Generated | rdata_o | 主机沿前采样 | E-PORT |
| IO-EXP | expiry | 到期 | `outputs/evidence/ByteCounter.sv:9` | O/1 | Generated | expired_o | 消费者观察 | E-PORT |

request 在 timing 上升沿采样；复位高时读口立即返回零，复位沿清除计数、暂存、快照和输出。集成方确保复位覆盖采样沿，不需要凭空加入第二个时钟域。

## 寄存器说明

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| 软件寄存器映射 | Present | 两个字节地址均按方向选择用途，E-READ、E-LOAD |

### 地址映射

| 字节偏移 | 寄存器 | 位宽 | 方向 | 地址端口 | 同址别名目标 | 存在条件 | 译码证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0x00 | COUNT_LO | 8 | R | addr_i | - | 固定 | E-RLO |
| 0x00 | LOAD_LO | 8 | W | addr_i | - | 固定 | E-WLO |
| 0x01 | COUNT_HI | 8 | R | addr_i | - | 固定 | E-RHI |
| 0x01 | LOAD_HI | 8 | W | addr_i | - | 固定 | E-WHI |

### 字段与访问效果

| 寄存器 | 位段 | 字段 | 访问 | 复位值 | 读返回 / 副作用 | 写生效条件 / 效果 | 行为及证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| COUNT_LO | 7:0 | low | RO | 0 | 读实时低字节，同时锁存高字节 | 同址写选择 LOAD_LO | P-BYTES；E-READ、E-LOAD |
| COUNT_HI | 7:0 | high | RO | 0 | 返回快照，不消耗 | 同址写选择 LOAD_HI | P-BYTES；E-READ、E-LOAD |
| LOAD_LO | 7:0 | low | WO | 0 | 同址读选择 COUNT_LO | 有效写只更新暂存 | P-BYTES；E-WLO、E-LOAD |
| LOAD_HI | 7:0 | high | WO | 无存储 | 同址读选择 COUNT_HI | 有效写与暂存一起提交 | P-BYTES、P-EXPIRE；E-WHI、E-TICK |

这里只给软件可寻址的字节视图，不给内部 16 位计数另造地址。

## 使用流程

### 初始化到首次结果

先写 LOAD_LO 暂存低字节，再写 LOAD_HI 提交整值。读回时先读 COUNT_LO 锁存快照，再读 COUNT_HI；颠倒顺序不能保证读到同一次快照（P-BYTES、E-READ）。

## 验证说明

分次读写、同址读写不同义、计数到期及复位；不涵盖软件多主机互斥。

检查点、覆盖目标和执行状态见[验证计划](ByteCounter_verification_plan_zh.md)。

## 集成注意事项

两个字节的访问必须由主机保持顺序；不要把一个字节握手当作整值提交，也不要假设多个主机之间互斥（P-BYTES、E-LOAD、E-READ）。

### 编码、状态与复位

| 状态/编码 ID | 名称或编码 | 进入条件 | 退出条件 | reset 值 / 复位行为 | 证据 |
| --- | --- | --- | --- | --- | --- |

无公开状态编码；到期是一个输出脉冲，不是供软件读取的状态寄存器。见 E-TICK。

## 附录：文档控制与追溯

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| OPEN-RUN | 未执行硬件签核 | 属性与覆盖未关闭 | 取得回归、覆盖及证明工件 | Open |

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 使用模板版本 | v13.0.0 |
| DUT / 顶层模块 | ByteCounter |
| Elaborated RTL 顶层 | ByteCounter |
| 文档状态 | Draft |
| RTL/source 基线 | 教学输入 ByteCounter.sv |
| 适用配置 | DefaultConfig |
| RTL 生成状态 | provided |
| RTL 证据 | `outputs/evidence/manifest.json`；8 个端口 |
| 设计图数 | 1 |
| 生成日期 | 2026-12-01 |

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| DUT 边界 | 单时钟字节接口 | E-PORT |
| 相关模块源码 | 无 | 无子模块 |
| 未覆盖验证 | 动态和形式化 | OPEN-RUN |
| 特性门控 | 无可覆盖参数 | E-PORT |

### 证据与版本变更

| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| E-PORT | RTL | `outputs/evidence/ByteCounter.sv:1-13` | DefaultConfig | 接口与资源宽度 |
| E-READ | RTL | `outputs/evidence/ByteCounter.preprocessed.sv:14-23` | DefaultConfig | 组合读 |
| E-RLO | RTL | `outputs/evidence/ByteCounter.preprocessed.sv:18` | DefaultConfig | 低读译码 |
| E-RHI | RTL | `outputs/evidence/ByteCounter.preprocessed.sv:19` | DefaultConfig | 高读译码 |
| E-LOAD | RTL | `outputs/evidence/ByteCounter.preprocessed.sv:24-32` | DefaultConfig | 复位、快照、暂存与提交 |
| E-WLO | RTL | `outputs/evidence/ByteCounter.preprocessed.sv:30` | DefaultConfig | 低写译码 |
| E-WHI | RTL | `outputs/evidence/ByteCounter.preprocessed.sv:31` | DefaultConfig | 高写译码 |
| E-TICK | RTL | `outputs/evidence/ByteCounter.preprocessed.sv:28-37` | DefaultConfig | 重载、递减与到期 |

| 版本变更 ID | 变更类型 | 本次变更 | 影响范围 | 依据 |
| --- | --- | --- | --- | --- |
| CHANGE-INIT | Initial | 字节访问与计数说明 | 全文 | E-READ、E-TICK |

````

`ByteCounter_verification_plan_zh.md`：

````markdown

# ByteCounter 验证计划

> 模板结构版本：v13.0.0

适用范围、接口、行为、开放项和证据索引见同一基线的[设计文档](ByteCounter_design_document_zh.md)。

## 验证策略与 Testplan

### 验证策略

用逐沿参考值预测脉冲；特意在字节借位处切开两次读。以 N=0 和 N=1 区分达到零和报告到期。

### 验证架构与采样点

| 组件 | 责任 | 输入 / 输出 | 采样点或工件 |
| --- | --- | --- | --- |
| 主机驱动 | 选择访问顺序和数据 | request | 上升沿前 |
| 检查器 | 记住已提交值和低读时刻 | readback、expiry | 沿前读值、沿后脉冲 |

### 功能分组

`<FG-CORE>`

- FC-BYTES：分次访问一致性。
- FC-TIME：提交、重载和到期边界。

### Testplan

| 优先级 | FC | CK | Style | 关联行为 | 检查机制 | 激励 / 前置条件 | 可观察结果 | Coverage / 场景 | 关闭标准 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| P0 | FC-BYTES | CK-SNAPSHOT | Seq | P-BYTES | 记分板 | 低读后等待借位再高读 | 拼回低读时的原值 | COV-SPLIT / CASE-NORMAL | 跨借位仍一致 |
| P0 | FC-TIME | CK-TICK | Seq | P-EXPIRE、P-BYTES | 周期比较 | 分次装入 0 或 1，或到期沿重新提交 | 脉冲不早发也不误发 | COV-TICK / CASE-BOUNDARY | 各分箱的精确沿匹配 |

### Coverage Summary

| Coverage ID | 目标行为 | 观察事件 | 重要取值 / 分箱 | 依赖 / 交叉 | 非法 / 忽略条件 | 有效性保护 | 关闭标准 | 状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| COV-SPLIT | 跨借位快照 | 高读完成 | 发生借位 | 低读在前 | 忽略中间有复位或另一低读 | CK-SNAPSHOT 匹配 | 快照与实时值不同时命中 | Planned |
| COV-TICK | 到期或被重载 | 预测的到期沿 | N=0、N=1、重载打断 | 装载值 × 提交 | 忽略复位 | CK-TICK 匹配 | 三种结果均观察 | Planned |

## 形式化属性契约

### 契约边界与执行条件

| 项目 | 约束或定义 | 依据 / 状态 |
| --- | --- | --- |
| 时钟与复位 | 从有效复位沿开始，使用同一采样时钟 | E-LOAD |
| 环境 | 沿处输入已知稳定；允许任意空闲间隔 | request 接口 |

### 属性实现状态

| CK | 类型 | 契约 | 当前实现 | 属性状态 | 签核状态 |
| --- | --- | --- | --- | --- | --- |
| CK-SNAPSHOT | Assert | 低读确定高字节快照 | 未实现 | Planned | OPEN |
| CK-TICK | Assert | 只在预测沿输出一个脉冲 | 未实现 | Planned | OPEN |

### Assume

主机在采样沿提供有效方向和数据。只在未再次低读或复位的区间检查同一快照。

### Assert

CK-SNAPSHOT 以低读沿的整值为基准；CK-TICK 从高写沿而非低写沿开始计时。

### Cover

覆盖低读后发生借位、最小装载值、到期沿重新提交；尚无执行工件。

## 签核状态

| 项目 | 状态 | 依据 |
| --- | --- | --- |
| I/O mapping | Pass | 信号说明 |
| Testplan | Review | 附录 A |
| Formal / assertion | Unrun | OPEN-RUN |
| Regression / coverage | Unrun | OPEN-RUN |
| 当前文档状态 | Draft | 教学输入 |

## 附录 A：CK 追溯矩阵

### 功能组与 FC

| FC | 所属 FG | 验证目标 | 关联行为 | Testplan 行 |
| --- | --- | --- | --- | --- |
| FC-BYTES | FG-CORE | 快照一致性 | P-BYTES | 1 |
| FC-TIME | FG-CORE | 提交和计时 | P-EXPIRE、P-BYTES | 2 |

### CK 追溯

| CK | FC | 检查目标 | Style | 属性状态 | Test Case | Coverage | 签核状态 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CK-SNAPSHOT | FC-BYTES | 读回低读时的整值 | Seq | Planned | CASE-NORMAL | COV-SPLIT | OPEN |
| CK-TICK | FC-TIME | 准确到期沿 | Seq | Planned | CASE-BOUNDARY | COV-TICK | OPEN |

## 附录 B：场景视角 Test Case

### CASE-NORMAL：跨借位读取

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 主机 | 已复位且释放 | 依次写低 0、高 1，随后低读、高读 | 拼回 0x0100，而非新旧字节混合的 0x0000 | FC-BYTES / CK-SNAPSHOT |

高写沿装入 0x0100；紧接的低读沿返回 0x00 并锁存 0x01，同沿后计数变成 0x00ff。下一沿高读仍须得到 0x01。按 P-BYTES 验收，在真实发生借位时计 COV-SPLIT。

### CASE-BOUNDARY：到期沿与重载竞争

| 参与者 | 前置条件 | 输入 | 预期输出 | 关联 FC / CK |
| --- | --- | --- | --- | --- |
| 主机、事件消费者 | 已复位 | 分别装入 0、1；再次装入 0 后在下一沿高写 | 首两次在第 1、2 后续沿产生脉冲；第三次旧脉冲被重载抑制 | FC-TIME / CK-TICK |

每次以上一次高写为起点，比较沿后 expiry；脉冲不能延长到下一沿。按 P-EXPIRE 验收 COV-TICK。
````
