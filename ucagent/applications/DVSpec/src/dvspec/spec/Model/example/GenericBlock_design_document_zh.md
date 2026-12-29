**GenericBlock 设计文档** · [配置：Generic](GenericBlock_model.yaml#L3) · [配套验证计划](GenericBlock_verification_plan_zh.md)

<a id="overview"></a>

# 概览

假设流水线的下一级暂停了两拍，上一级却已经送来了新数据。怎样才能让下一级继续读到原来的值？GenericBlock 是一个可以暂停更新的寄存器。本配置下，它能保存一个 32 位的数据字。只要不复位，关闭写使能就能保留原值，不受输入变化的影响。

> 本文根据[当前 RTL 实现](GenericBlock_model.yaml#L61)推导，尚未用独立规格确认。

## 术语与缩写

| 术语 | 在本模块中的含义 |
| --- | --- |
| 上升沿（Rising edge） | 时钟从 0 变为 1 的瞬间。相邻两个上升沿之间称为一拍。 |
| 写使能（Write enable） | 决定寄存器是否接收新数据的控制信号。 |

# 功能说明

<a id="FEAT-REG"></a>

## 数据寄存器

### 功能和特性描述

每个上升沿，寄存器先判断是否复位，再看是否允许写入。即使两个请求同时到达，也只执行清零。

### 接口和数据流

复位解除后，假设上游把 A 放到 [data\_in](GenericBlock_model.yaml#L51) 并拉高 [enable](GenericBlock_model.yaml#L46)。上升沿后，下游从 [data\_out](GenericBlock_model.yaml#L56) 读到 A。下一拍，上游把输入换成 B，同时拉低使能，下游读到的仍是 A。寄存器不会暂存 B；要在恢复时写入 B，上游必须在再次允许写入的上升沿提供 B。

<a id="FEAT-RESET"></a>

## 数据寄存器 / 同步复位

### 功能和特性描述

复位能清除已有数据，也能阻止同拍的写入。

<a id="BEH-CLEAR"></a>[reset=1，enable 任意](GenericBlock_model.yaml#L109)：输出清零，忽略写入。本次上升沿后清零。

### 接口和数据流

上游让 [reset](GenericBlock_model.yaml#L41) 在上升沿有效。此时 [data\_in](GenericBlock_model.yaml#L51) 不参与更新，下游在沿后读到零。

<a id="FEAT-UPDATE"></a>

## 数据寄存器 / 写入与保持

### 功能和特性描述

复位无效时，写使能决定是接收新数据还是保留原值。

| 触发条件 | 模块动作 | 生效时机 |
| --- | --- | --- |
| <a id="BEH-LOAD"></a>[reset=0，enable=1](GenericBlock_model.yaml#L80) | 保存本拍输入的新值 | 本次上升沿后更新，可连续写入 |
| <a id="BEH-HOLD"></a>[reset=0，enable=0](GenericBlock_model.yaml#L95) | 保持原值 | 直到下一次写入或复位 |

### 接口和数据流

上游在上升沿前稳定 [enable](GenericBlock_model.yaml#L46) 和 [data\_in](GenericBlock_model.yaml#L51)，下游在寄存器更新稳定后读取 [data\_out](GenericBlock_model.yaml#L56)。

# 接口描述、时钟与复位

<a id="clock-reset"></a>

上电后不要依赖输出初值。要从零开始，请让 [reset](GenericBlock_model.yaml#L41) 保持高电平，至少经过一个 [clock](GenericBlock_model.yaml#L36) 上升沿。解除复位后的第一个上升沿即可写入，不必额外等待一拍。

| 接口分组 | 接入方法 |
| --- | --- |
| <a id="connections-e697b6e5ba8fe68ea7e588b6"></a>时序控制 | 把 [clock](GenericBlock_model.yaml#L36) 接到数据通路的时钟，[reset](GenericBlock_model.yaml#L41) 接同步高有效复位。 |
| <a id="connections-e695b0e68daee9809ae8b7af"></a>数据通路 | 上游驱动 32 位 [data\_in](GenericBlock_model.yaml#L51) 和写使能 [enable](GenericBlock_model.yaml#L46)，下游读取 32 位 [data\_out](GenericBlock_model.yaml#L56)。模块无法自行感知下游暂停，需由外部控制逻辑关闭写使能。 |

点击触发条件或信号名可查看对应的 YAML 记录。

[全部行为](GenericBlock_model.yaml#L79) · [端口与位宽](GenericBlock_model.yaml#L35) · [时钟与复位](GenericBlock_model.yaml#L34) · [设计依据](GenericBlock_model.yaml#L61) · [双向索引](GenericBlock_trace.md)


<!-- GenericBlock_model.yaml sha256:e06b28f1ef692f6170e301c14edfabef817a47ad8e2289ce07a8428d2046178a -->
<!-- dvspec-generated:68bebdcb167234c20341f299237914e26171a9f3b11a97a703409f869fdd7629 -->
