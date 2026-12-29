
# Extensions · 扩展规范

[DVSpec 规范总览](../../../../README.md) · [模型字段](../Model/README.md) · [追溯关系](../Traceability/README.md)

扩展用于补充特定领域、项目或工具才需要的资料。判断一项内容是否适合作为扩展，可以先拿掉这份资料：**如果读者因此不知道模块应如何工作、怎样判错或怎样计数，就应先把这些规则写回设计描述或验证计划。** 可以选择不用扩展；选用后，附加材料仍须遵守本册的约束。

## 1. 哪些内容需要扩展

带源码、图册或评审记录的交付，见[交付字段速查](delivery.md)。是否附带这些材料由项目决定，附带后编号和字段含义不能由生成工具自行改写。

| 需求 | 处理方式 |
| --- | --- |
| 增加寄存器表、跨时钟域协议等模块专题 | 属于[设计描述](../Design/README.md)。可选章节仍是设计文档的一部分 |
| 增加错误路径、测试场景或覆盖要求 | 用现有行为和[验证计划](../Verification/README.md)中的场景、检查、分档表达，不需要新标签类型 |
| 引入知识库，记录通用建议是否适用 | 知识库是扩展。评审结论使用模型已定义的可选 [`reviews`](../Model/README.md#yaml-candidate-review) 字段，采纳后引用已有验证关联 |
| 交换额外的工具配置、执行结果或领域专用表格 | 作为附加材料单独交付，按[追溯关系](../Traceability/README.md)引用模型中的已有对象，不在 YAML 模型中添加未知字段 |

## 2. 附加材料的约束

1. 说明扩展名称、版本、用途、适用条件和维护方。若还要供程序读取，附字段定义、示例和校验规则。
2. 明确对应的模型和基线，按[对象标识](../Model/README.md#yaml-reference)关联。扩展自身的标识只在其声明的范围内有效，不能覆盖核心定义。
3. 不得改变必填项、已有枚举、关联唯一键、判错条件或覆盖统计口径。影响这些语义的改动必须先修订相应分册，涉及交换格式的改动还须明确格式版本。
4. 缺少附加材料时，接收方应标明哪些扩展未核实。若项目约定必须检查该扩展，不能声称该项已通过。核心模型中的未知字段仍应报错。

<a id="catalog"></a>

## 3. 示例：知识库候选评审

随本分册提供的知识库按[场景与风险](verification_knowledge.json)、[行为与适用条件](verification_behaviors.json)、[行为与场景的配对](verification_bindings.json)组织。先找操作，再筛选具备前提的配对，不把所有行为与场景两两组合。[独立评审示例](knowledge_review.json)记录候选如何对应到验证目标，不是另一个验证模型。

知识库给出的是待核实的建议，不是设计依据。使用它时，提供本次采用的行为与场景配对表，或可唯一定位该表的版本。没有引入候选时可省略 `reviews`，但仍须按[行为与场景评审](../Model/README.md#yaml-scenario-review)检查本模块的必查组合。

下表是[寄存器示例](../Model/example/GenericBlock_model.yaml#L307)采用的配对表，适用对象是 `data_out`。`pair` 中的两个名字来自表里的通用建议，不是本模块的 `BEH` 和 `SCN` 标签。

独立评审示例的 `features` 是知识库盘点范围：每项用 `topics` 和 `required_scenarios` 选取候选，`decisions` 按配对名记 `applicable`（布尔值）、`basis` 和可选 `plan`（单个目标关联引用）。它没有指定某个被比较的端口，不能直接替代交付模型中按对象记录的 `reviews[].plans[]`。

| `pair` | 本模块中如何判断 | 采纳后引用的检查 |
| --- | --- | --- |
| `register_load.back_to_back` | 相邻两个上升沿都能写入，分别检查两次新值 | `BEH-LOAD.input` |
| `register_hold.unselected_change` | 未使能时改变输入，输出仍应保持 | `BEH-HOLD.previous` |
| `reset_value.simultaneous` | 同拍请求复位与写入，复位优先 | `BEH-CLEAR.zero` |
| `register_load.after_reset` | 解除复位后的首个上升沿即可写入 | `BEH-LOAD.input` |

评审按 `(subject, pair)` 唯一定位。采纳时逐项引用已有验证关联，区分直接比较、间接推断与仅作条件；排除时说明依据；无法确定时引用 `OPEN`。即使两条建议复用同一项检查，也不能据此合并场景或声称已执行。完整字段见 [`reviews` 与 `plans`](../Model/README.md#yaml-candidate-review)。
