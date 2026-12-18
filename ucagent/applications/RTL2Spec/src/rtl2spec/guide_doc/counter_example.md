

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

**ByteCounter 设计文档** · [配套验证计划](ByteCounter_verification_plan_zh.md)

# 概览

倒计数器每次减一，到期时用一个时钟周期的脉冲通知下游。这里计数值有 16 位，CPU 一次却只能读写 8 位。如果读到一半计数值变了，拼出的数就可能是错的。ByteCounter 会在读取低字节时记下同一时刻的高字节。写入时要先写低字节，因为一写高字节，模块就会把它和暂存的低字节拼成新值并开始计数。

## 术语与缩写

| 中文术语 | 英文全称与缩写 | 在本模块中的含义 |
| --- | --- | --- |
| 快照 | Snapshot | 低字节读出时保存同一时刻的高字节，避免跨拍拼错。 |
| 装载 | Load | 把两次写入的字节合成初值并启动计时。 |

# 功能说明

软件先写低字节，再由高字节写启动计时。读通路独立于计时，读取时无需暂停计数。

- 分次访问：在 8 位接口上传递完整的 16 位值。
- 到期通知：从装载沿开始计时，到零后发出一次脉冲。

[查看各功能的源码依据](#行为依据)

## 可编程倒计时器

### 功能和特性描述

计时器在窄总线上提供完整的 16 位读写视图。低字节写不打断正在进行的计时；读取快照时计数仍可继续。

### 接口和数据流

主机在 `valid_i` 有效时通过 `wr_i` 选择字节读写，高字节写把装载值交给计数逻辑。到期后消费者从 `expired_o` 接收一个周期的通知，无需应答。

#### P-BYTES：读快照和写提交

**分次读写**：非复位时置 valid_i，wr_i 高为写、低为读。低写只暂存，高写将本次高字节与最近暂存低字节一起装入。低读返回沿前低字节并同时锁存沿前高字节；高读只读快照，不刷新。

**提交与锁存**：每个访问占一个上升沿，读值在沿前采样，新计数在高写沿后可见。两次读之间未复位且没有新的低读时，即使发生借位也能拼回原值。未映射读返回零，未映射写不装载。

#### P-EXPIRE：从提交到到期

1. 以高写提交无符号数 N 的上升沿为 T0。运行中每个后续上升沿，非零则减一，采到零才报告到期并停止。复位取消计时，再次提交则重新计时。
2. 若无复位或重载，第 N+1 个后续上升沿后 expired_o 拉高一拍。装入零在下一沿到期；下图按 RTL 推导装入 1 后的行为，每列对应一次上升沿，非实测波形。

```wavedrom
{"signal":[{"name":"沿前有效高写","wave":"10.."},{"name":"沿后计数值","wave":"==..","data":["0x0001","0x0000"]},{"name":"沿后到期输出","wave":"0.10"}]}
```

[图 1 装入 1 后的到期时序](#图示依据) 计数器在 T1 减到零，到 T2 才报告到期，脉冲持续一拍。

# 接口描述、时钟与复位

主机与消费者共用 clk_i。rst_i 高时组合读值为零，上升沿同步清零计数、暂存、快照和到期信号；释放后的首个有效沿即可访问。

[按功能查接口](#接口分组) · [查精确端口与时钟域](#端口明细)

# 内置寄存器

相对接口基址按字节寻址，每次访问一个字节。同一地址读计数值，写装载值。见[地址及字段](#寄存器明细)。

# 软件配置

1. 先写 LOAD_LO 暂存低字节，再写 LOAD_HI 提交整值。例如先写 0x34、再写 0x12，第二次写入沿装载 0x1234。
2. 读回时先读 COUNT_LO 锁存快照，再读 COUNT_HI；颠倒顺序不能保证读到同一次快照（P-BYTES、E-READ）。多主机需自行串行化两次访问。
3. 高写会重新启动倒计时。需要取消且不重启时只能由硬件复位。

# Corner Case

装入零后的下一沿，低写仍会产生旧计时的到期脉冲；高写则重启计时，不报告旧到期。复位优先于两者（E-TICK）。

# 附录

[返回概览](#概览) · [返回功能说明](#功能说明) · [返回接线说明](#接口描述时钟与复位)

## 行为依据

[查看验证计划中的证据索引](ByteCounter_verification_plan_zh.md#证据索引)

| 行为 | 依据编号 |
| --- | --- |
| P-BYTES | E-READ、E-LOAD、E-PORT、E-TICK |
| P-EXPIRE | E-LOAD、E-TICK |

## 图示依据

| 图号与图名 | 图 ID | 适用条件与范围 | 关联行为 | 证据编号 |
| --- | --- | --- | --- | --- |
| 图 1 装入 1 后的到期时序 | FIG-EXPIRY | 先低写 1，T0 高写 0，随后无访问或复位，每列为一次上升沿 | P-EXPIRE | E-TICK、E-LOAD |

## 接口分组

| 逻辑接口 | 接口用途 | 生产者 / 消费者 | 接入约束 |
| --- | --- | --- | --- |
| timing | 提供计数时钟和同步复位 | 集成方 / DUT | 上升沿，高有效复位 |
| request | 发起字节访问以装载或读取计数器 | 主机 / DUT | 有效请求在非复位沿完成，无背压 |
| readback | 返回所选字节的读值 | DUT / 主机 | 读请求沿采样 |
| expiry | 通知消费者本次倒计数已到期 | DUT / 消费者 | 沿后寄存脉冲 |

## 寄存器明细

| 字节偏移 | 寄存器 | 位宽 | 方向 | 地址端口 | 同址别名目标 | 存在条件 | 译码证据 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0x00 | COUNT_LO | 8 | R | addr_i | - | 固定 | E-RLO |
| 0x00 | LOAD_LO | 8 | W | addr_i | - | 固定 | E-WLO |
| 0x01 | COUNT_HI | 8 | R | addr_i | - | 固定 | E-RHI |
| 0x01 | LOAD_HI | 8 | W | addr_i | - | 固定 | E-WHI |

| 寄存器 | 位段 | 字段 | 字段位宽 | 访问 | 默认值（复位值） | 读返回 / 副作用 | 写生效条件 / 效果 | 行为及证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| COUNT_LO | 7:0 | low | 8 | RO | 0 | 读实时低字节，同时锁存高字节 | 同址写选择 LOAD_LO | P-BYTES；E-READ、E-LOAD |
| COUNT_HI | 7:0 | high | 8 | RO | 0 | 返回快照，不消耗 | 同址写选择 LOAD_HI | P-BYTES；E-READ、E-LOAD |
| LOAD_LO | 7:0 | low | 8 | WO | 0 | 同址读选择 COUNT_LO | 有效写只更新暂存 | P-BYTES；E-WLO、E-LOAD |
| LOAD_HI | 7:0 | high | 8 | WO | 无存储 | 同址读选择 COUNT_HI | 有效写与暂存一起提交 | P-BYTES、P-EXPIRE；E-WHI、E-TICK |

## 端口明细

| 精确 RTL I/O | 逻辑接口 | 说明 | 定义位置 | 方向 | 位宽 | 时钟域 |
| --- | --- | --- | --- | --- | --- | --- |
| clk_i | timing | 时钟，上升沿 | `outputs/evidence/ByteCounter.sv:2` | I | 1 | clk_i |
| rst_i | timing | 复位，高有效 | `outputs/evidence/ByteCounter.sv:3` | I | 1 | clk_i |
| valid_i | request | 有效，主机 | `outputs/evidence/ByteCounter.sv:4` | I | 1 | clk_i |
| wr_i | request | 方向，高为写 | `outputs/evidence/ByteCounter.sv:5` | I | 1 | clk_i |
| addr_i | request | 字节地址，主机 | `outputs/evidence/ByteCounter.sv:6` | I | 2 | clk_i |
| wdata_i | request | 写数据，主机 | `outputs/evidence/ByteCounter.sv:7` | I | 8 | clk_i |
| rdata_o | readback | 读数据，主机沿前采样 | `outputs/evidence/ByteCounter.sv:8` | O | 8 | clk_i |
| expired_o | expiry | 到期，消费者观察 | `outputs/evidence/ByteCounter.sv:9` | O | 1 | clk_i |

````

`ByteCounter_verification_plan_zh.md`：

````markdown

# ByteCounter 验证计划

> 模板结构版本：v21.0.0

接口与功能见[设计文档](ByteCounter_design_document_zh.md)。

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
| I/O mapping | Pass | 端口明细 |
| Testplan | Review | 附录 A |
| Formal / assertion | Unrun | OPEN-RUN |
| Regression / coverage | Unrun | OPEN-RUN |
| 当前文档状态 | Draft | 教学输入 |

## 设计依据与范围

### 适用性

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| 软件寄存器映射 | Present | 两个字节地址均按方向选择用途，E-READ、E-LOAD |
| 软件配置 | Present | 分次写入启动计时，E-LOAD |
| 关键时序 | P-EXPIRE | 到零与报告分属不同采样沿，E-TICK |

### 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| OPEN-RUN | 未执行硬件签核 | 属性与覆盖未关闭 | 取得回归、覆盖及证明工件 | Open |

### 范围与文档控制

| 项目 | 内容 |
| --- | --- |
| 文档状态 | Draft |
| 适用配置 | DefaultConfig |
| 设计图数 | 1 |

### 证据索引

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
