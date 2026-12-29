
# GenericBlock 验证计划

配置：Generic，WIDTH=32 · [设计](GenericBlock_design_document_zh.md) · [验证计划](GenericBlock_verification_plan_zh.md) · [双向索引](GenericBlock_trace.md) · [机器记录](GenericBlock_model.yaml)

以下是验证计划，不是运行结果。正确性检查判断响应是否符合预期。并列的分档各自统计、分别达标，不要求同时命中。命中分档不代表检查通过。

[按功能查漏](#features) · [按目标查看检查与分档](#targets)

<a id="features"></a>

## 按功能查看：行为 × 场景

L1 表示顶层功能，L2 表示下一级，依次类推。只列已评审的组合。未列出表示未评审，不等于不适用。点击目标查看检查与分档，点击评审理由查看原始判断。

<a id="FEAT-REG"></a>

### 数据寄存器

[L1:FEAT-REG](GenericBlock_trace.md#FEAT-REG) · [设计说明](GenericBlock_design_document_zh.md#FEAT-REG)

子功能：[同步复位](#FEAT-RESET)、[写入与保持](#FEAT-UPDATE)

<a id="FEAT-RESET"></a>

### 数据寄存器 / 同步复位

[L2:FEAT-RESET](GenericBlock_trace.md#FEAT-RESET) · [设计说明](GenericBlock_design_document_zh.md#FEAT-RESET)

| 预期行为 | 场景 | 适用性与理由 | 目标与检查 |
| --- | --- | --- | --- |
| [输出清零，忽略写入](GenericBlock_trace.md#BEH-CLEAR) | [单独复位](#SCN-RESET) | 必查，已规划：[先验证单独复位能清掉非零旧值。](GenericBlock_model.yaml#L147) | [TP-RESET](#TP-RESET)（仿真）· [BEH-CLEAR.zero](#BEH-CLEAR.zero) |
| [输出清零，忽略写入](GenericBlock_trace.md#BEH-CLEAR) | [同时请求复位和写入](#SCN-BOTH) | 必查，已规划：[只测单独复位不能证明复位优先于写入。](GenericBlock_model.yaml#L151) | [TP-RESET](#TP-RESET)（仿真）· [BEH-CLEAR.zero](#BEH-CLEAR.zero) |

<a id="FEAT-UPDATE"></a>

### 数据寄存器 / 写入与保持

[L2:FEAT-UPDATE](GenericBlock_trace.md#FEAT-UPDATE) · [设计说明](GenericBlock_design_document_zh.md#FEAT-UPDATE)

| 预期行为 | 场景 | 适用性与理由 | 目标与检查 |
| --- | --- | --- | --- |
| [保存本拍输入的新值](GenericBlock_trace.md#BEH-LOAD) | [复位后连续写入两次](#SCN-PAIR) | 必查，已规划：[既要看解除复位的第一拍，也要看紧接着的第二拍。](GenericBlock_model.yaml#L155) | [TP-UPDATE](#TP-UPDATE)（仿真）· [BEH-LOAD.input](#BEH-LOAD.input)；[TP-RESET](#TP-RESET)（仿真）· [BEH-LOAD.input](#BEH-LOAD.input) |
| [保存本拍输入的新值](GenericBlock_trace.md#BEH-LOAD) | [同时请求复位和写入](#SCN-BOTH) | 不适用：[冲突沿由复位接管，应检查清零，不能要求装入新值。](GenericBlock_model.yaml#L163) | — |
| [保持原值](GenericBlock_trace.md#BEH-HOLD) | [禁止写入时改变输入](#SCN-HOLD) | 必查，已规划：[禁止写入时故意改变输入，才能发现误写。](GenericBlock_model.yaml#L159) | [TP-UPDATE](#TP-UPDATE)（仿真）· [BEH-HOLD.previous](#BEH-HOLD.previous) |

<a id="targets"></a>

## 验证目标

<a id="TP-UPDATE"></a>

### 连续写入时每拍都更新，禁止写入后不再变化

[TP-UPDATE](GenericBlock_trace.md#TP-UPDATE) · P1 · 仿真

[实施前提](GenericBlock_model.yaml#L283)：单模块，仅顶层接口。

| 功能 | 场景 | 预期行为 | 正确性检查 | 覆盖分档（命中条件） | 关联 |
| --- | --- | --- | --- | --- | --- |
| [数据寄存器 / 写入与保持](#FEAT-UPDATE) | [复位后连续写入两次](#SCN-PAIR) | [保存本拍输入的新值](GenericBlock_design_document_zh.md#BEH-LOAD) | [BEH-LOAD.input](#BEH-LOAD.input) | [正常写入](#CROSS-CMD.write)、[写入低半区数据](#CP-DATA.low)、[写入高半区数据](#CP-DATA.high)、[连续两拍写入不同数据](#CP-SEQUENCE.pair) | [原文](GenericBlock_model.yaml#L286) |
| [数据寄存器 / 写入与保持](#FEAT-UPDATE) | [禁止写入时改变输入](#SCN-HOLD) | [保持原值](GenericBlock_design_document_zh.md#BEH-HOLD) | [BEH-HOLD.previous](#BEH-HOLD.previous) | [保持](#CROSS-CMD.idle) | [原文](GenericBlock_model.yaml#L289) |

<a id="TP-RESET"></a>

### 复位压过写入，解除后第一拍即可写入

[TP-RESET](GenericBlock_trace.md#TP-RESET) · P0 · 仿真

[实施前提](GenericBlock_model.yaml#L295)：单模块，仅顶层接口。

| 功能 | 场景 | 预期行为 | 正确性检查 | 覆盖分档（命中条件） | 关联 |
| --- | --- | --- | --- | --- | --- |
| [数据寄存器 / 同步复位](#FEAT-RESET) | [单独复位](#SCN-RESET) | [输出清零，忽略写入](GenericBlock_design_document_zh.md#BEH-CLEAR) | [BEH-CLEAR.zero](#BEH-CLEAR.zero) | [单独复位](#CROSS-CMD.reset) | [原文](GenericBlock_model.yaml#L298) |
| [数据寄存器 / 同步复位](#FEAT-RESET) | [同时请求复位和写入](#SCN-BOTH) | [输出清零，忽略写入](GenericBlock_design_document_zh.md#BEH-CLEAR) | [BEH-CLEAR.zero](#BEH-CLEAR.zero) | [复位与写入同时请求](#CROSS-CMD.both) | [原文](GenericBlock_model.yaml#L301) |
| [数据寄存器 / 写入与保持](#FEAT-UPDATE) | [复位后连续写入两次](#SCN-PAIR) | [保存本拍输入的新值](GenericBlock_design_document_zh.md#BEH-LOAD) | [BEH-LOAD.input](#BEH-LOAD.input) | [解除复位后立即写入](#CP-SEQUENCE.first) | [原文](GenericBlock_model.yaml#L304) |

## 场景与步骤

<a id="SCN-PAIR"></a>

### 复位后连续写入两次 · SCN-PAIR

前提：每一步均在上升沿前稳定输入并保持到采样结束。

1. 先置 reset=1、enable=0，经过一个上升沿。
2. 紧接着解除复位，置 enable=1，写入 0x12345678。
3. 下一拍保持使能为高，不插入空拍，改写 0xA5A5A5A5。

- [TP-UPDATE](#TP-UPDATE) · [BEH-LOAD.input](#BEH-LOAD.input)：[保存本拍输入的新值](GenericBlock_design_document_zh.md#BEH-LOAD)；统计：[正常写入](#CROSS-CMD.write)、[写入低半区数据](#CP-DATA.low)、[写入高半区数据](#CP-DATA.high)、[连续两拍写入不同数据](#CP-SEQUENCE.pair)。
- [TP-RESET](#TP-RESET) · [BEH-LOAD.input](#BEH-LOAD.input)：[保存本拍输入的新值](GenericBlock_design_document_zh.md#BEH-LOAD)；统计：[解除复位后立即写入](#CP-SEQUENCE.first)。

[记录](GenericBlock_trace.md#SCN-PAIR)

<a id="SCN-HOLD"></a>

### 禁止写入时改变输入 · SCN-HOLD

前提：已在非复位状态写入 0x12345678。

1. 下一上升沿前置 reset=0、enable=0，改送 0xA5A5A5A5，保持一拍。

- [TP-UPDATE](#TP-UPDATE) · [BEH-HOLD.previous](#BEH-HOLD.previous)：[保持原值](GenericBlock_design_document_zh.md#BEH-HOLD)；统计：[保持](#CROSS-CMD.idle)。

[记录](GenericBlock_trace.md#SCN-HOLD)

<a id="SCN-RESET"></a>

### 单独复位 · SCN-RESET

前提：已写入非零值 0x12345678。

1. 在上升沿前置 reset=1、enable=0，保持一拍。

- [TP-RESET](#TP-RESET) · [BEH-CLEAR.zero](#BEH-CLEAR.zero)：[输出清零，忽略写入](GenericBlock_design_document_zh.md#BEH-CLEAR)；统计：[单独复位](#CROSS-CMD.reset)。

[记录](GenericBlock_trace.md#SCN-RESET)

<a id="SCN-BOTH"></a>

### 同时请求复位和写入 · SCN-BOTH

前提：已写入 0x12345678，确保保持旧值与清零可以区分。

1. 在同一上升沿前置 reset=1、enable=1，输入不同的非零值 0xA5A5A5A5，保持一拍。

- [TP-RESET](#TP-RESET) · [BEH-CLEAR.zero](#BEH-CLEAR.zero)：[输出清零，忽略写入](GenericBlock_design_document_zh.md#BEH-CLEAR)；统计：[复位与写入同时请求](#CROSS-CMD.both)。

[记录](GenericBlock_trace.md#SCN-BOTH)

## 正确性检查

### 保存本拍输入的新值

依据：[BEH-LOAD](GenericBlock_design_document_zh.md#BEH-LOAD) · reset=0，enable=1 · 本次上升沿后更新，可连续写入 · [SRC-WRITE](GenericBlock_trace.md#SRC-WRITE)

<a id="BEH-LOAD.input"></a>[BEH-LOAD.input](GenericBlock_trace.md#BEH-LOAD.input) · [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE)、[TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET)

采样：每个 reset=0 且 enable=1 的上升沿完成寄存器更新后。观察：data\_out。判据：逐位比较本沿采到的 data\_in；连续写入必须逐拍检查，遇未知位也报错。

[默认比较的顶层端口（1）](GenericBlock_model.yaml#L92)

实现建议（未执行）：在沿前保存期望字，沿后等寄存器更新稳定再比较。

### 保持原值

依据：[BEH-HOLD](GenericBlock_design_document_zh.md#BEH-HOLD) · reset=0，enable=0 · 直到下一次写入或复位 · [SRC-WRITE](GenericBlock_trace.md#SRC-WRITE)

<a id="BEH-HOLD.previous"></a>[BEH-HOLD.previous](GenericBlock_trace.md#BEH-HOLD.previous) · [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE)

采样：reset=0 且 enable=0 的上升沿更新后。观察：data\_out。判据：与已知的沿前保存值逐位比较，不与当前输入比较。

[默认比较的顶层端口（1）](GenericBlock_model.yaml#L107)

### 输出清零，忽略写入

依据：[BEH-CLEAR](GenericBlock_design_document_zh.md#BEH-CLEAR) · reset=1，enable 任意 · 本次上升沿后清零 · [SRC-RESET](GenericBlock_trace.md#SRC-RESET)

<a id="BEH-CLEAR.zero"></a>[BEH-CLEAR.zero](GenericBlock_trace.md#BEH-CLEAR.zero) · [TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET)

采样：每个 reset=1 的上升沿完成寄存器更新后。观察：data\_out。判据：32 位必须全部为已知零，不因 enable 为高而跳过。

[默认比较的顶层端口（1）](GenericBlock_model.yaml#L121)

## 功能覆盖点与分档

<a id="CP-RESET"></a>

### CP-RESET · 2 个普通分档

统计理由：分别记录复位有效和无效的采样沿，区分复位期间和正常工作的请求。

统计对象：reset。采样时机：每个 clock 上升沿。依据：[SRC-RESET](GenericBlock_trace.md#SRC-RESET)。

| 覆盖分档 | 分档类型 | 命中条件 | 计划要求 | 目标 |
| --- | --- | --- | --- | --- |
| <a id="CP-RESET.released"></a>[未复位](GenericBlock_trace.md#CP-RESET.released) | 精确值（Value） | 0 | 至少 1 次 | [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE) |
| <a id="CP-RESET.asserted"></a>[复位](GenericBlock_trace.md#CP-RESET.asserted) | 精确值（Value） | 1 | 至少 1 次 | [TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET) |

参与交叉：[CROSS-CMD](GenericBlock_verification_plan_zh.md#CROSS-CMD)

[记录](GenericBlock_trace.md#CP-RESET)

<a id="CP-ENABLE"></a>

### CP-ENABLE · 2 个普通分档

统计理由：区分有无写请求。复位时也要采样，否则会漏掉被复位压过的写请求。

统计对象：enable。采样时机：每个 clock 上升沿。依据：[SRC-WRITE](GenericBlock_trace.md#SRC-WRITE)。

| 覆盖分档 | 分档类型 | 命中条件 | 计划要求 | 目标 |
| --- | --- | --- | --- | --- |
| <a id="CP-ENABLE.disabled"></a>[禁止写入](GenericBlock_trace.md#CP-ENABLE.disabled) | 精确值（Value） | 0 | 至少 1 次 | [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE)、[TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET) |
| <a id="CP-ENABLE.enabled"></a>[请求写入](GenericBlock_trace.md#CP-ENABLE.enabled) | 精确值（Value） | 1 | 至少 1 次 | [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE)、[TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET) |

参与交叉：[CROSS-CMD](GenericBlock_verification_plan_zh.md#CROSS-CMD)

[记录](GenericBlock_trace.md#CP-ENABLE)

<a id="CP-DATA"></a>

### CP-DATA · 2 个普通分档

统计理由：只统计有效写入。按最高位分两档，防止只写小数值而漏测最高位为 1 的情况。

统计对象：无符号的 data\_in。采样时机：每个 clock 上升沿。仅在以下条件同时成立时采样：reset=0 且 enable=1。依据：[SRC-WRITE](GenericBlock_trace.md#SRC-WRITE)、[BEH-LOAD](GenericBlock_trace.md#BEH-LOAD)。

| 覆盖分档 | 分档类型 | 命中条件 | 计划要求 | 目标 |
| --- | --- | --- | --- | --- |
| <a id="CP-DATA.low"></a>[写入低半区数据](GenericBlock_trace.md#CP-DATA.low) | 范围（Range） | 0 至 2147483647（含两端） | 至少 1 次 | [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE) |
| <a id="CP-DATA.high"></a>[写入高半区数据](GenericBlock_trace.md#CP-DATA.high) | 范围（Range） | 2147483648 至 4294967295（含两端） | 至少 1 次 | [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE) |

[记录](GenericBlock_trace.md#CP-DATA)

<a id="CP-SEQUENCE"></a>

### CP-SEQUENCE · 2 个普通分档

统计理由：单拍写入不能说明相邻两拍都写过，需分别确认连续写入和复位解除后立即写入。

统计对象：按 reset、enable 顺序拼接的两位命令。采样时机：每个 clock 上升沿。依据：[BEH-LOAD](GenericBlock_trace.md#BEH-LOAD)。

时序分档（Transition Bin）在同一场景内连续采样，采样条件不成立时中断序列。

| 时序分档 | 步骤类型 | 状态转移 | 附加约束 | 计划要求 | 目标 |
| --- | --- | --- | --- | --- | --- |
| <a id="CP-SEQUENCE.pair"></a>[连续两拍写入不同数据](GenericBlock_trace.md#CP-SEQUENCE.pair) | Value → Value | "01" → "01" | 两次 data\_in 不同 | 至少 1 次 | [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE) |
| <a id="CP-SEQUENCE.first"></a>[解除复位后立即写入](GenericBlock_trace.md#CP-SEQUENCE.first) | Set → Value | {"10", "11"} → "01" | — | 至少 1 次（补充依据：[SRC-RESET](GenericBlock_trace.md#SRC-RESET)） | [TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET) |

[记录](GenericBlock_trace.md#CP-SEQUENCE)

## 交叉覆盖

交叉覆盖（CROSS）指定一起统计的覆盖点。交叉分档（Cross Bin）指定哪些组合算命中。各点必须在同一次采样中命中对应分档，不能跨次拼接。

<a id="CROSS-CMD"></a>

### CROSS-CMD · 4 个交叉分档

统计理由：分别测过复位和写请求，仍可能从未发生冲突。按同一拍的两个输入区分四种组合。

采样时机：每个 clock 上升沿。依据：[BEH-CLEAR](GenericBlock_trace.md#BEH-CLEAR)、[BEH-LOAD](GenericBlock_trace.md#BEH-LOAD)、[BEH-HOLD](GenericBlock_trace.md#BEH-HOLD)。

完整交叉：[CP-RESET](#CP-RESET) × [CP-ENABLE](#CP-ENABLE)。已列出 4/4 个组合（含忽略和非法），不是实测覆盖率。

| reset ＼ enable | [禁止写入](#CP-ENABLE.disabled) | [请求写入](#CP-ENABLE.enabled) |
| --- | --- | --- |
| [未复位](#CP-RESET.released) | <a id="CROSS-CMD.idle"></a>[保持](GenericBlock_trace.md#CROSS-CMD.idle) · 至少 1 次 · [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE) | <a id="CROSS-CMD.write"></a>[正常写入](GenericBlock_trace.md#CROSS-CMD.write) · 至少 1 次 · [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE) |
| [复位](#CP-RESET.asserted) | <a id="CROSS-CMD.reset"></a>[单独复位](GenericBlock_trace.md#CROSS-CMD.reset) · 至少 1 次 · [TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET) | <a id="CROSS-CMD.both"></a>[复位与写入同时请求](GenericBlock_trace.md#CROSS-CMD.both) · 至少 1 次 · [TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET) |

[记录](GenericBlock_trace.md#CROSS-CMD)

<a id="reviews"></a>

## 附录：候选评审

| 对象 | 评审依据 | 处理方式 |
| --- | --- | --- |
| <a id="review-646174615f6f7574-register_load.back_to_back"></a>[data\_out](GenericBlock_model.yaml#L308) | 写入条件不依赖上一拍，需检查相邻两拍是否都更新。（[SRC-WRITE](GenericBlock_trace.md#SRC-WRITE)） | 适用：直接比较 · [TP-UPDATE](#TP-UPDATE) · [复位后连续写入两次](#SCN-PAIR) · [BEH-LOAD.input](#BEH-LOAD.input) · [连续两拍写入不同数据](#CP-SEQUENCE.pair) |
| <a id="review-646174615f6f7574-register_hold.unselected_change"></a>[data\_out](GenericBlock_model.yaml#L319) | 不复位且禁止写入时没有其他赋值，改变输入可以检验保持。（[SRC-WRITE](GenericBlock_trace.md#SRC-WRITE)） | 适用：直接比较 · [TP-UPDATE](#TP-UPDATE) · [禁止写入时改变输入](#SCN-HOLD) · [BEH-HOLD.previous](#BEH-HOLD.previous) · [保持](#CROSS-CMD.idle) |
| <a id="review-646174615f6f7574-reset_value.simultaneous"></a>[data\_out](GenericBlock_model.yaml#L330) | 实现先判断 reset。两个请求同拍时，应区分清零、保持和误写。（[SRC-RESET](GenericBlock_trace.md#SRC-RESET)） | 适用：直接比较 · [TP-RESET](#TP-RESET) · [同时请求复位和写入](#SCN-BOTH) · [BEH-CLEAR.zero](#BEH-CLEAR.zero) · [复位与写入同时请求](#CROSS-CMD.both) |
| <a id="review-646174615f6f7574-register_load.after_reset"></a>[data\_out](GenericBlock_model.yaml#L341) | 实现没有额外等待条件，解除复位后的首个上升沿就能写入。（[SRC-RESET](GenericBlock_trace.md#SRC-RESET)、[SRC-WRITE](GenericBlock_trace.md#SRC-WRITE)） | 适用：直接比较 · [TP-RESET](#TP-RESET) · [复位后连续写入两次](#SCN-PAIR) · [BEH-LOAD.input](#BEH-LOAD.input) · [解除复位后立即写入](#CP-SEQUENCE.first) |


<!-- GenericBlock_model.yaml sha256:e06b28f1ef692f6170e301c14edfabef817a47ad8e2289ce07a8428d2046178a -->
<!-- dvspec-generated:ebee253ec159bf4b4a813d93c61e54f110eb7b06853e154c7f0aa1ba455e6097 -->
