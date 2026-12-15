
# RTL2Spec 输出示例

从香山 CtrlBlock 示例看正式交付，从 GenericBlock 示例学习如何运行 RTL2Spec。设计文档解释模块如何工作，独立的验证计划说明怎样检查行为。两者按行为编号相互对照，共用一套源码、RTL 和端口证据。

想了解这些文档是怎么写出来的，可以对照[设计文档写作指南](../../ucagent/applications/RTL2Spec/src/rtl2spec/guide_doc/design_document_guide.md)和[验证计划写作指南](../../ucagent/applications/RTL2Spec/src/rtl2spec/guide_doc/verification_plan_guide.md)。两份指南使用同一个小模块，展示如何从一条设计行为追溯到对应的检查点和测试场景。

对照空白起点与成品：草稿阶段从[三份模板](../../ucagent/applications/RTL2Spec/src/rtl2spec/templates)创建缺失文件；尚未填写的骨架不算交付物。下列示例展示填写并验收后的结果，启用或关闭可选 Skill 不改变成品格式。

## 示例

| 示例与本次输入 | 从图看行为 | 交付文档 | 评审材料 |
| --- | --- | --- | --- |
| GenericBlock · [SystemVerilog](GenericBlock/inputs/GenericBlock/GenericBlock.sv) · [参数配置](GenericBlock/inputs/GenericBlock/rtl2spec.json) | [寄存器逐沿时序](GenericBlock/figures/FIG-REGISTER-EDGES.svg)用一位数据演示写入、禁止写入时保持、同步复位优先。验证计划据此比较全部 32 位。 | [设计文档](GenericBlock/outputs/GenericBlock_design_document_zh.md) · [验证计划](GenericBlock/outputs/GenericBlock_verification_plan_zh.md) · [质量报告](GenericBlock/outputs/GenericBlock_document_quality_review.md) | [图册与图源](GenericBlock/figures/README.md) · [打包记录](GenericBlock/outputs/expert_review.json) |
| 香山昆明湖 V3 CtrlBlock · [Chisel 源码](XiangShan_CtrlBlock/third_party/XiangShan/src/main/scala/xiangshan/backend/CtrlBlock.scala) · [构建基线](XiangShan_CtrlBlock/outputs/evidence/manifest.json) | [模块导读](XiangShan_CtrlBlock/reference/CtrlBlock_模块导读.md)从接口边界进入派发通路，再按拍追踪一次 ROB 异常冲刷。 | [设计文档](XiangShan_CtrlBlock/outputs/CtrlBlock_design_document_zh.md) · [验证计划](XiangShan_CtrlBlock/outputs/CtrlBlock_verification_plan_zh.md) · [质量报告](XiangShan_CtrlBlock/outputs/CtrlBlock_document_quality_review.md) | [图册与图源](XiangShan_CtrlBlock/figures/README.md) · [打包记录](XiangShan_CtrlBlock/outputs/expert_review.json) |

## 本次生成与复现

两个示例均从空输出目录开始，依次完成采证、文档编写、源码复核和最终验收。复现时可沿用[应用启动说明](../../ucagent/applications/RTL2Spec/README.md)，在启动 YAML 的 `runtime_options` 下设置 `rtl2spec_export_figures: true`，并选用下列输入。

- GenericBlock 使用 `generic-design-document`。将上表中的两个输入文件放在工作区 `inputs/GenericBlock/` 下，保留 `WIDTH=32` 参数覆盖。工作流重新预处理 RTL，按此配置导出 5 个端口。离线评审时可从包内的[采证清单](GenericBlock/outputs/evidence/manifest.json)核对编译单元与参数，复现时使用上表链接的原始参数文件。[阶段记录](GenericBlock/outputs/logs/stages.jsonl)记录四个阶段。
- CtrlBlock 使用 `xiangshan-design-document`。将香山源码固定到 `aa6b52033add528a504bdb2c2b726100d89f070a` 并初始化子模块，将 `rtl2spec.module` 设为 `CtrlBlock`、`template_overwrite.XS_CONFIG` 设为 `DefaultConfig`。保留原单核展开的 2,870 个端口证据，用当前流程重新验收 Databook 表格和派发对照图。详见[评审入口](XiangShan_CtrlBlock/README.md)。

复现仓库示例时显式设 `fmagent.enabled: false`：两份交付没有使用 FM-Agent 原生规格；新任务的默认值仍是开启。CtrlBlock 使用 `v14.0.0` 香山规格模板，GenericBlock 只示范启动和阅读成品。图示来自源码推导，仿真与形式化均为 `Unrun`。详见 [GenericBlock 验收记录](GenericBlock/outputs/validation.json)和 [CtrlBlock 验收记录](XiangShan_CtrlBlock/outputs/validation.json)。

需要把材料发给专家时，完成上述工作流后，从任务工作区取出 `outputs/<模块名>_ExpertReview.zip`。同目录的 `expert_review.json` 记录本次压缩包的 SHA-256。

## 示例维护

每次修改 RTL2Spec 的工作流、生成指南、接口定义、文档模板、证据格式或验收规则时，都要检查本目录中的相关输出示例并同步更新受影响的工作流示例。共享文档契约变化时，检查 GenericBlock 和 XiangShan CtrlBlock 两份示例；单一工作流的变化至少更新对应示例。

使用修改后的 RTL2Spec 完成生成和源码复核，确认 `validation.json` 的最终检查通过且无文档告警。校验专家包内的文件摘要，把 `figures/` 原样提取到对应示例目录。提交文档、证据、阶段记录、打包记录和图册，压缩包保存在本地。更新 CtrlBlock 示例的 `SHA256SUMS` 时只列入 Git 跟踪的示例文件，清单自身除外。
