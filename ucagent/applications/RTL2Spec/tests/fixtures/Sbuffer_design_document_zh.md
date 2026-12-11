
# Sbuffer 设计文档

> 模板结构版本：v9.0.0

配套文档：[验证计划](Sbuffer_verification_plan_zh.md)。

## 文档摘要


**模块职责**

Sbuffer 将输入数据组合转发到结果端口，不包含状态、握手或恢复事务。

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

DUT 只负责组合转发；输入和输出均为逻辑数据接口，边界外的复位、时钟和验证环境不参与该路径。P-FORWARD、E-RTL-01。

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
    subgraph DUT[Sbuffer]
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

## 开放项

| ID | 缺口或问题 | 影响 | 关闭动作与所需证据 | 状态 |
| --- | --- | --- | --- | --- |
| `OPEN-FORMAL-01` | 未运行形式化工具 | Formal / assertion | 编译并运行属性，保存工件 | Open |

## 附录 A：I/O 定义与接口约束


| IO-ID | 正文逻辑接口 | 源字段 / 端口分组 | 定义位置 | 方向 / 位宽 | 配置状态 | 精确 RTL I/O | 协议 / 对端 | 证据 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `IO-CLOCK` | `control.clock` | 控制 | `outputs/evidence/Sbuffer.sv:3` | `I/1` | Generated | `clock` | 未使用，无采样边沿要求 | `E-RTL-01` |
| `IO-RESET` | `control.reset` | 控制 | `outputs/evidence/Sbuffer.sv:4` | `I/1` | Generated | `reset` | 未使用，无有效极性要求 | `E-RTL-01` |
| `IO-INPUT-01` | `input.data` | 数据 | `outputs/evidence/Sbuffer.sv:5` | `I/8` | Generated | `io_data` | 连续输入，无握手 | `E-RTL-01` |
| `IO-OUTPUT-01` | `output.data` | 数据 | `outputs/evidence/Sbuffer.sv:6` | `O/8` | Generated | `io_result` | 连续输出，无背压 | `E-RTL-01` |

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
| 使用模板版本 | v9.0.0 |
| DUT / 顶层模块 | `Sbuffer` |
| Elaborated RTL 顶层 | `Sbuffer` |
| 文档状态 | Draft |
| RTL/source 基线 | `fixture-commit` |
| 适用配置 | `DefaultConfig` |
| RTL 生成状态 | `success` |
| RTL 证据 | `outputs/evidence/manifest.json；4 ports` |
| Mermaid 图形源码 | `1` |
| 生成日期 | `2026-09-23` |

| 范围或条件 | 裁定 | 理由 / 证据 |
| --- | --- | --- |
| DUT 边界 | `Sbuffer 组合路径` | `无内部状态` |
| 相关模块源码 | `无` | `无相关源码` |
| 未覆盖验证 | `形式化和覆盖率` | `N/A` |
| 特性门控 | `not applicable` | `无内部状态` |
| 软件寄存器映射 | None | 无软件访问接口，E-RTL-01 |

### 证据与版本变更


| Evidence ID | 类型 | 来源位置 | Commit / 配置 | 支持内容 |
| --- | --- | --- | --- | --- |
| `E-RTL-01` | RTL/ports | `outputs/evidence/Sbuffer.sv:1-8` | `fixture/DefaultConfig` | `组合转发` |

| 版本变更 ID | 变更类型 | 本次变更 | 影响范围 | 依据 |
| --- | --- | --- | --- | --- |
| `CHANGE-01` | Initial | `初始文档` | `全部章节` | `E-RTL-01 / OPEN-FORMAL-01` |
