
# 质量复核报告写作指南

交付 `{OUT}/{DUT}_document_quality_review.md`。生成计划与索引后用 scaffold（通用 RTL 用 generic_scaffold）取得报告骨架；审核结论不能从下面的示例复制。正式报告仅保留一个一级标题，以下六个二级区块按顺序各出现一次。每块填写实际发现或明确限制；表格需要非空数据行，不能仅保留表头、全空行、子标题、注释或代码示例。从设计文档核对行为与证据，对照模型与验证计划核对目标关联、检查方法、分档与未决问题；事实数量以当前行为和 semantic_review.json 为准，不复制示例数字。

## 输入基线

从本次 manifest 读取模块、配置、源码基线和生成状态。只列实际读取的 captured RTL 和相关源码；通用 RTL 流程还应列出 preprocessed RTL、source_map 及实际编译配置。

## 源码复核发现

有核内定位图时，对照实例和接线说明标记所指的范围及版本差异。核对各组件的能力边界和接口对端，再逐个列出“接口和数据流”下的 `BEH-*` 与源码对照后的结论，指向 `E-*` 或 `OPEN-*`。回答适用的问题：地址译码与字段读写副作用是否吻合？完成事件是否核到实际输出、采样边沿及寄存延迟？结论属于当前构建配置还是运行时条件？写出具体结果、修正或证据缺口；没有相应接口时说明依据，不造外设行为。

分次访问、定时或模式竞争适用时，记录快照/提交沿、一个复算值以及可能结果的边界。区分已核到的地址常量、仍需核对的读写语义和未解的 `OPEN-DECODE-*`，不把地址表通过写成功能证明。

## 结构化事实统计

从设计文档统计 `BEH-*`；源码复核结束后按 `semantic_review.json` 分别统计 `asserted` 和 `no_deterministic_fact`，再核对后者关联的 `Open` 或 `Deferred` 项。草稿阶段还没有复核记录时，明确写「待源码复核」，不要把未统计写成零。

## OPEN 与限制

列出未关闭的 `OPEN-*`、`partial` 生成影响、配置假设和本次不能推出的结论。关闭的 OPEN 只放在变更记录或历史说明中。

## 未执行验证

逐项记录仿真、综合、回归、断言编译、formal 和 coverage 是否执行。未执行项目保持 `Unrun` 或 `Open`，不能把结构检查写成执行通过。

## 验收范围

本报告的 Pass 只覆盖当前文档结构、源码证据、端口映射、语义复核记录和交付工件的一致性；它不表示 RTL 已通过仿真、综合、回归或形式化证明。

## 完整参考例

下面的完整 Markdown 工件展示六个固定区块的顺序和最小有效内容。实际报告应替换模块、配置、基线、事实数量和具体复核发现。

````markdown

# RTL2Spec 质量复核报告

## 输入基线

模块为 `ExampleBlock`，配置为 `DefaultConfig`，RTL/source 基线为 `fixture-source-baseline`，生成状态为 `provided`。本次通用 RTL 复核读取 `outputs/evidence/ExampleBlock.sv`、`outputs/evidence/ExampleBlock.preprocessed.sv`、`outputs/evidence/source_map.json` 和已登记的相关源码；XiangShan 复核只列出实际存在的 captured RTL 与相关源码。

## 源码复核发现

`BEH-FORWARD`：`E-RTL-01` 的连续赋值把当前输入直接接到输出，组合稳定后即可观察，没有独立完成脉冲或寄存延迟。该模块没有软件地址译码、构建参数或运行时门控，因此不涉及字段副作用或禁用分支。

## 结构化事实统计

| 统计项 | 数量 | 说明 |
| --- | ---: | --- |
| BEH-* 总数 | 1 | 当前设计文档中的行为数 |
| asserted | 1 | 已由 assignment facts 与 E-* 范围核对的行为 |
| no_deterministic_fact | 0 | 没有需要人工保留的复杂事实 |
| 关联 OPEN-* | 1 | `OPEN-FORMAL-01` 仍为 Open |

## OPEN 与限制

`OPEN-FORMAL-01` 表示本次没有执行形式化验证。当前结论只覆盖已捕获的 RTL、源码引用、端口映射和结构化复核记录，不扩展到仿真、综合或 formal 结果。

## 未执行验证

本次未执行仿真、综合、回归、断言编译、formal 和 coverage；这些项目保持 `Unrun` 或 `Open`。

## 验收范围

本报告的 Pass 仅覆盖文档结构、源码证据、端口映射、语义复核记录和交付工件的一致性，不表示 RTL 已通过动态验证或形式化证明。

````
