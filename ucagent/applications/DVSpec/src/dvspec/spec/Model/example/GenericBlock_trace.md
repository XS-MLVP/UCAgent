
# GenericBlock 双向索引

配置：Generic，WIDTH=32 · [设计](GenericBlock_design_document_zh.md) · [验证计划](GenericBlock_verification_plan_zh.md) · [双向索引](GenericBlock_trace.md) · [机器记录](GenericBlock_model.yaml)

按 ID 查找。左侧跳到 YAML 定义行，右侧跳到对应文档。从[来源与引用](#sources)可查直接引用原文的覆盖项，也可沿预期行为反查相关覆盖项。

| 机器记录 | 设计说明与依据 | 验证计划 |
| --- | --- | --- |
| <a id="overview"></a>[overview](GenericBlock_model.yaml#L9) | [概览](GenericBlock_design_document_zh.md#overview) | — |
| <a id="FEAT-REG"></a>[FEAT-REG](GenericBlock_model.yaml#L14) | [数据寄存器](GenericBlock_design_document_zh.md#FEAT-REG) | [行为与场景](GenericBlock_verification_plan_zh.md#FEAT-REG) |
| <a id="FEAT-RESET"></a>[FEAT-RESET](GenericBlock_model.yaml#L19) | [数据寄存器 / 同步复位](GenericBlock_design_document_zh.md#FEAT-RESET) | [行为与场景](GenericBlock_verification_plan_zh.md#FEAT-RESET) |
| <a id="FEAT-UPDATE"></a>[FEAT-UPDATE](GenericBlock_model.yaml#L25) | [数据寄存器 / 写入与保持](GenericBlock_design_document_zh.md#FEAT-UPDATE) | [行为与场景](GenericBlock_verification_plan_zh.md#FEAT-UPDATE) |
| <a id="connections-e697b6e5ba8fe68ea7e588b6"></a>[时序控制](GenericBlock_model.yaml#L32) | [时序控制](GenericBlock_design_document_zh.md#connections-e697b6e5ba8fe68ea7e588b6) | — |
| <a id="connections-e695b0e68daee9809ae8b7af"></a>[数据通路](GenericBlock_model.yaml#L33) | [数据通路](GenericBlock_design_document_zh.md#connections-e695b0e68daee9809ae8b7af) | — |
| <a id="BEH-LOAD"></a>[BEH-LOAD](GenericBlock_model.yaml#L80) | [数据寄存器 / 写入与保持](GenericBlock_design_document_zh.md#BEH-LOAD) · [SRC-WRITE](#SRC-WRITE) | [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE)、[TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET) · 相关覆盖：[CP-DATA](GenericBlock_verification_plan_zh.md#CP-DATA)、[CP-SEQUENCE](GenericBlock_verification_plan_zh.md#CP-SEQUENCE)、[CROSS-CMD](GenericBlock_verification_plan_zh.md#CROSS-CMD) |
| <a id="BEH-HOLD"></a>[BEH-HOLD](GenericBlock_model.yaml#L95) | [数据寄存器 / 写入与保持](GenericBlock_design_document_zh.md#BEH-HOLD) · [SRC-WRITE](#SRC-WRITE) | [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE) · 相关覆盖：[CROSS-CMD](GenericBlock_verification_plan_zh.md#CROSS-CMD) |
| <a id="BEH-CLEAR"></a>[BEH-CLEAR](GenericBlock_model.yaml#L109) | [数据寄存器 / 同步复位](GenericBlock_design_document_zh.md#BEH-CLEAR) · [SRC-RESET](#SRC-RESET) | [TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET) · 相关覆盖：[CROSS-CMD](GenericBlock_verification_plan_zh.md#CROSS-CMD) |
| <a id="clock-reset"></a>[clock-reset](GenericBlock_model.yaml#L34) | [时钟与复位](GenericBlock_design_document_zh.md#clock-reset) | — |
| <a id="port-636c6f636b"></a>[clock](GenericBlock_model.yaml#L36) | [时序控制](GenericBlock_design_document_zh.md#connections-e697b6e5ba8fe68ea7e588b6) | — |
| <a id="port-7265736574"></a>[reset](GenericBlock_model.yaml#L41) | [时序控制](GenericBlock_design_document_zh.md#connections-e697b6e5ba8fe68ea7e588b6) | — |
| <a id="port-656e61626c65"></a>[enable](GenericBlock_model.yaml#L46) | [数据通路](GenericBlock_design_document_zh.md#connections-e695b0e68daee9809ae8b7af) | — |
| <a id="port-646174615f696e"></a>[data\_in](GenericBlock_model.yaml#L51) | [数据通路](GenericBlock_design_document_zh.md#connections-e695b0e68daee9809ae8b7af) | — |
| <a id="port-646174615f6f7574"></a>[data\_out](GenericBlock_model.yaml#L56) | [数据通路](GenericBlock_design_document_zh.md#connections-e695b0e68daee9809ae8b7af) | — |
| <a id="TP-UPDATE"></a>[TP-UPDATE](GenericBlock_model.yaml#L279) | [BEH-LOAD](GenericBlock_design_document_zh.md#BEH-LOAD)、[BEH-HOLD](GenericBlock_design_document_zh.md#BEH-HOLD) | [TP-UPDATE](GenericBlock_verification_plan_zh.md#TP-UPDATE) |
| <a id="TP-RESET"></a>[TP-RESET](GenericBlock_model.yaml#L291) | [BEH-CLEAR](GenericBlock_design_document_zh.md#BEH-CLEAR)、[BEH-LOAD](GenericBlock_design_document_zh.md#BEH-LOAD) | [TP-RESET](GenericBlock_verification_plan_zh.md#TP-RESET) |
| <a id="SCN-PAIR"></a>[SCN-PAIR](GenericBlock_model.yaml#L124) | — | [SCN-PAIR](GenericBlock_verification_plan_zh.md#SCN-PAIR) |
| <a id="SCN-HOLD"></a>[SCN-HOLD](GenericBlock_model.yaml#L131) | — | [SCN-HOLD](GenericBlock_verification_plan_zh.md#SCN-HOLD) |
| <a id="SCN-RESET"></a>[SCN-RESET](GenericBlock_model.yaml#L135) | — | [SCN-RESET](GenericBlock_verification_plan_zh.md#SCN-RESET) |
| <a id="SCN-BOTH"></a>[SCN-BOTH](GenericBlock_model.yaml#L139) | — | [SCN-BOTH](GenericBlock_verification_plan_zh.md#SCN-BOTH) |
| <a id="BEH-LOAD.input"></a>[BEH-LOAD.input](GenericBlock_model.yaml#L89) | [BEH-LOAD](GenericBlock_design_document_zh.md#BEH-LOAD) | [BEH-LOAD.input](GenericBlock_verification_plan_zh.md#BEH-LOAD.input) |
| <a id="BEH-HOLD.previous"></a>[BEH-HOLD.previous](GenericBlock_model.yaml#L104) | [BEH-HOLD](GenericBlock_design_document_zh.md#BEH-HOLD) | [BEH-HOLD.previous](GenericBlock_verification_plan_zh.md#BEH-HOLD.previous) |
| <a id="BEH-CLEAR.zero"></a>[BEH-CLEAR.zero](GenericBlock_model.yaml#L118) | [BEH-CLEAR](GenericBlock_design_document_zh.md#BEH-CLEAR) | [BEH-CLEAR.zero](GenericBlock_verification_plan_zh.md#BEH-CLEAR.zero) |
| <a id="CP-RESET"></a>[CP-RESET](GenericBlock_model.yaml#L165) | [SRC-RESET](#SRC-RESET) | [CP-RESET](GenericBlock_verification_plan_zh.md#CP-RESET)、[CROSS-CMD](GenericBlock_verification_plan_zh.md#CROSS-CMD) |
| <a id="CP-RESET.released"></a>[CP-RESET.released](GenericBlock_model.yaml#L171) | [CP-RESET](#CP-RESET) | [CP-RESET.released](GenericBlock_verification_plan_zh.md#CP-RESET.released) |
| <a id="CP-RESET.asserted"></a>[CP-RESET.asserted](GenericBlock_model.yaml#L177) | [CP-RESET](#CP-RESET) | [CP-RESET.asserted](GenericBlock_verification_plan_zh.md#CP-RESET.asserted) |
| <a id="CP-ENABLE"></a>[CP-ENABLE](GenericBlock_model.yaml#L183) | [SRC-WRITE](#SRC-WRITE) | [CP-ENABLE](GenericBlock_verification_plan_zh.md#CP-ENABLE)、[CROSS-CMD](GenericBlock_verification_plan_zh.md#CROSS-CMD) |
| <a id="CP-ENABLE.disabled"></a>[CP-ENABLE.disabled](GenericBlock_model.yaml#L189) | [CP-ENABLE](#CP-ENABLE) | [CP-ENABLE.disabled](GenericBlock_verification_plan_zh.md#CP-ENABLE.disabled) |
| <a id="CP-ENABLE.enabled"></a>[CP-ENABLE.enabled](GenericBlock_model.yaml#L195) | [CP-ENABLE](#CP-ENABLE) | [CP-ENABLE.enabled](GenericBlock_verification_plan_zh.md#CP-ENABLE.enabled) |
| <a id="CP-DATA"></a>[CP-DATA](GenericBlock_model.yaml#L201) | [SRC-WRITE](#SRC-WRITE)、[BEH-LOAD](#BEH-LOAD) | [CP-DATA](GenericBlock_verification_plan_zh.md#CP-DATA) |
| <a id="CP-DATA.low"></a>[CP-DATA.low](GenericBlock_model.yaml#L209) | [CP-DATA](#CP-DATA) | [CP-DATA.low](GenericBlock_verification_plan_zh.md#CP-DATA.low) |
| <a id="CP-DATA.high"></a>[CP-DATA.high](GenericBlock_model.yaml#L216) | [CP-DATA](#CP-DATA) | [CP-DATA.high](GenericBlock_verification_plan_zh.md#CP-DATA.high) |
| <a id="CP-SEQUENCE"></a>[CP-SEQUENCE](GenericBlock_model.yaml#L223) | [BEH-LOAD](#BEH-LOAD) | [CP-SEQUENCE](GenericBlock_verification_plan_zh.md#CP-SEQUENCE) |
| <a id="CP-SEQUENCE.pair"></a>[CP-SEQUENCE.pair](GenericBlock_model.yaml#L229) | [CP-SEQUENCE](#CP-SEQUENCE) | [CP-SEQUENCE.pair](GenericBlock_verification_plan_zh.md#CP-SEQUENCE.pair) |
| <a id="CP-SEQUENCE.first"></a>[CP-SEQUENCE.first](GenericBlock_model.yaml#L240) | [CP-SEQUENCE](#CP-SEQUENCE)、[SRC-RESET](#SRC-RESET) | [CP-SEQUENCE.first](GenericBlock_verification_plan_zh.md#CP-SEQUENCE.first) |
| <a id="CROSS-CMD"></a>[CROSS-CMD](GenericBlock_model.yaml#L252) | [BEH-CLEAR](#BEH-CLEAR)、[BEH-LOAD](#BEH-LOAD)、[BEH-HOLD](#BEH-HOLD) | [CROSS-CMD](GenericBlock_verification_plan_zh.md#CROSS-CMD) |
| <a id="CROSS-CMD.idle"></a>[CROSS-CMD.idle](GenericBlock_model.yaml#L258) | [CROSS-CMD](#CROSS-CMD) | [CROSS-CMD.idle](GenericBlock_verification_plan_zh.md#CROSS-CMD.idle) |
| <a id="CROSS-CMD.write"></a>[CROSS-CMD.write](GenericBlock_model.yaml#L263) | [CROSS-CMD](#CROSS-CMD) | [CROSS-CMD.write](GenericBlock_verification_plan_zh.md#CROSS-CMD.write) |
| <a id="CROSS-CMD.reset"></a>[CROSS-CMD.reset](GenericBlock_model.yaml#L268) | [CROSS-CMD](#CROSS-CMD) | [CROSS-CMD.reset](GenericBlock_verification_plan_zh.md#CROSS-CMD.reset) |
| <a id="CROSS-CMD.both"></a>[CROSS-CMD.both](GenericBlock_model.yaml#L273) | [CROSS-CMD](#CROSS-CMD) | [CROSS-CMD.both](GenericBlock_verification_plan_zh.md#CROSS-CMD.both) |
| <a id="reviews"></a>[reviews](GenericBlock_model.yaml#L307) | — | [候选评审](GenericBlock_verification_plan_zh.md#reviews) |

<a id="sources"></a>

## 来源与引用

| 来源 | 文件与行号 | 原文要点 | 功能与预期行为 | 覆盖项、问题、评审与排除 |
| --- | --- | --- | --- | --- |
| <a id="SRC-RESET"></a>[SRC-RESET](GenericBlock_model.yaml#L62) · 实现 | inputs/GenericBlock/GenericBlock.sv：5–7、11–14 | 上升沿先判断 reset 并清零，只有 else 分支才检查 enable。 | [FEAT-RESET](#FEAT-RESET) → [BEH-CLEAR](#BEH-CLEAR) | [CP-RESET](GenericBlock_verification_plan_zh.md#CP-RESET)、[CP-SEQUENCE.first](GenericBlock_verification_plan_zh.md#CP-SEQUENCE.first)、[reset\_value.simultaneous](GenericBlock_verification_plan_zh.md#review-646174615f6f7574-reset_value.simultaneous)、[register\_load.after\_reset](GenericBlock_verification_plan_zh.md#review-646174615f6f7574-register_load.after_reset) |
| <a id="SRC-WRITE"></a>[SRC-WRITE](GenericBlock_model.yaml#L70) · 实现 | inputs/GenericBlock/GenericBlock.sv：8–9、11–16 | 输入输出等宽。写入分支对整字赋值，两个条件都不成立时没有其他赋值。 | [FEAT-UPDATE](#FEAT-UPDATE) → [BEH-LOAD](#BEH-LOAD)、[FEAT-UPDATE](#FEAT-UPDATE) → [BEH-HOLD](#BEH-HOLD) | [CP-ENABLE](GenericBlock_verification_plan_zh.md#CP-ENABLE)、[CP-DATA](GenericBlock_verification_plan_zh.md#CP-DATA)、[register\_load.back\_to\_back](GenericBlock_verification_plan_zh.md#review-646174615f6f7574-register_load.back_to_back)、[register\_hold.unselected\_change](GenericBlock_verification_plan_zh.md#review-646174615f6f7574-register_hold.unselected_change)、[register\_load.after\_reset](GenericBlock_verification_plan_zh.md#review-646174615f6f7574-register_load.after_reset) |

<!-- GenericBlock_model.yaml sha256:e06b28f1ef692f6170e301c14edfabef817a47ad8e2289ce07a8428d2046178a -->
<!-- dvspec-generated:9cc1178120fad9d39a3547c47ee1a862caca22b556442217786d5bfe6fe15c2b -->
