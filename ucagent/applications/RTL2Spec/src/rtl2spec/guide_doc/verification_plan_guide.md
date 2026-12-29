
# 从模型核对验证计划

按 guide_doc/verification_model.md 的完整 DVSpec YAML 示例填写 `{OUT}/{DUT}_model.yaml`。在香山任务调用 `model_render`，通用任务调用 `generic_model_render`，得到 `{DUT}_verification_plan_zh.md` 和 `{DUT}_trace.md`。只改模型，不手填这两份文件。

## 从行为确定验证目标

如有初始规格，按 `guide_doc/initial_specifications.md` 从要求反查判据和场景。明确、适用的预期不因当前实现相反而改变；无法确认时用 OPEN 区分调查场景和可判定的测试。

1. 沿 `FEAT-*` 功能树逐项回查 `SRC-*`。每条 `BEH-*` 写清触发条件、预期结果和时序，区分请求被接受、结果可用和对端消费。只从 RTL 推导的预期仍需确认，不能用同一实现证明自身正确。
2. 将判错方法写入该行为的 `checks`。用端口和事务历史描述观察时刻，明确哪些结果必须拒绝。`SCN-*` 说明如何建立前提和触发，不替判据给出结论。
3. 为每项验证目标定义 `TP-*`，在 `bindings` 中引用 `BEH.CHK`、适用的场景和需要命中的分档。等待分档按有效等待条件采样，完成分档按真实接受事件采样。交叉分档只组合同一采样事件的观察量。区分规划、实际命中和正确性判定，不报告未执行的结果。

例如连续两次写入不同值，分别在两个接受沿之后比较输出。若只比较末值，第一笔丢失也可能通过。沿计划中的目标回查索引，确认能找到场景、每次写入的判据、连续接受分档和实现依据。无法确定的优先级或时限用 `OPEN-*` 记录影响和关闭条件，不能编造判据。

## 按操作复用知识库

DVSpec 知识库提供通用的行为与场景配对。先从本次 RTL 找到具体操作，再决定哪些建议适用；核实后的模块行为写在模型中，不把候选编号当作本模块的标签。

先从本模块找出一笔操作的发起者、接受条件、可观察结果、允许的间隔和取消条件。可调用 `RTL2SpecCommand(action='knowledge', module='{DUT}')` 查看目录，加 `knowledge_id='back_to_back'` 按场景反查，或传一个主题或行为 ID。核实 `applies_when`、`confirm`、`requires` 和引用的版本。用 `fault` 检查激励能否暴露错误，按 `stimulus`、`sample`、`coverage`、`check` 细化激励、采样、分档和判据。没有合适条目也要按本指南从原始资料独立规划。

多笔请求在途时可查 `transaction`。写清接收和完成的采样沿、按队首或标识匹配、同号复用和同拍撤销优先级。既核对每个返回的归属，也从接受开始逐笔追踪应完成而未完成的操作。说明等待计时和对端前提，无依据不设超时。

采证后可用以下参数调用 `RTL2SpecCommand`，一次只描述一个接口。替换为真实模块、配置、端口和依据；香山用 `instantiate`，通用 RTL 用 `generic_instantiate`。这是只读调用，不要求新增文件。

```json
{
  "action": "generic_instantiate", "module": "GenericBlock", "config": "Generic",
  "operation": {
    "kind": "enabled_register",
    "ports": {"clock": "clock", "reset": "reset", "enable": "enable", "data": "data_in", "result": "data_out"},
    "source": "rtl",
    "basis": "GenericBlock.sv:11-16：同步复位优先，非复位沿仅由 enable 控制整字写入；未见额外等待条件。",
    "scenarios": {"back_to_back": "allowed", "after_reset": "allowed", "unselected_change": "allowed"}
  }
}
```

两个模板都限定为上升沿、同步高有效清零、整字直接采入，输入 `clock`、`reset`、`data`，等宽输出 `result`。核实不存在额外写入、屏蔽、撤销或重试。不要为套用模板而省略条件。

| `kind` | 其余端口角色与条件 | 可评估的场景 |
| --- | --- | --- |
| `enabled_register` | 输入 `enable` 为 1 时写入，否则保持 | `back_to_back` 连写；`after_reset` 解除后首沿可写；`unselected_change` 禁写时改变输入 |
| `ready_valid_sink` | 输入 `valid` 与 DUT 输出 `ready` 同为 1 才接收；输出 `commit` 在该沿更新为二者的逻辑与，仅标记接收，不表示处理器提交 | `back_to_back` 连续接收；`wait_resume` 需单独分析阻塞与恢复 |

`basis` 写明资料位置及判断理由。`source` 填 `rtl`（实现推导，待确认）、`spec`（有可回查的独立要求）、`conflict`（冲突）或 `unknown`（缺证）。逐项判断 `scenarios`：`allowed` 允许、`forbidden` 禁止并说明依据、`unknown` 或省略表示待确认。连续两拍请求不等于连续两拍接受，不能驱动 DUT 的输出制造握手。

复读 `evidence` 对应行及上下文，单独核实 `basis`。将候选的 `case`、`check`、`sample` 分别用于场景、判据和采样定义；在 `reviews` 记录取舍及依据。未匹配不表示没有该功能。不要用知识库编号替代模型标签。

## 核对交付

每项关联按场景核对实际比较清单和实施前提：关联未单独指定时分别继承 CHK 和 TP，不能用另一场景的端口抵扣本场景缺口。再看每个候选的 `plans`，逐支核对 `role`，间接检查和仅作条件的 `via` 应说明真实观测路径或采样条件。

沿每个目标回查行为、来源和分档，再反向检查每个功能是否有目标或明确缺口。修改模型后重新生成计划与索引；下一阶段按 guide_doc/design_document_guide.md 编写图文设计，再按 guide_doc/source_review_guide.md 对照真实源码核实每项关联。
