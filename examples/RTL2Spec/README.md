
# RTL2Spec 输出示例

本目录展示两种输入的交付效果：设计文档解释模块如何工作，独立的验证计划说明怎样检查这些行为。两者按行为编号相互对照，共用同一套源码、RTL 和端口证据。

想了解这些文档是怎么写出来的，可以对照[设计文档写作指南](../../ucagent/applications/RTL2Spec/src/rtl2spec/guide_doc/design_document_guide.md)和[验证计划写作指南](../../ucagent/applications/RTL2Spec/src/rtl2spec/guide_doc/verification_plan_guide.md)。两份指南使用同一个小模块，展示如何从一条设计行为追溯到对应的检查点和测试场景。

对照空白起点与成品：草稿阶段从[三份模板](../../ucagent/applications/RTL2Spec/src/rtl2spec/templates)创建缺失文件；尚未填写的骨架不算交付物。下列示例展示填写并验收后的结果，启用或关闭可选 Skill 不改变成品格式。

## 示例

- GenericBlock：对照[设计文档](GenericBlock/outputs/GenericBlock_design_document_zh.md)和[验证计划](GenericBlock/outputs/GenericBlock_verification_plan_zh.md)，查看通用 RTL 的寄存器更新行为及对应检查点。
- 香山昆明湖 V3 CtrlBlock：对照[设计文档](XiangShan_CtrlBlock/outputs/CtrlBlock_design_document_zh.md)和[验证计划](XiangShan_CtrlBlock/outputs/CtrlBlock_verification_plan_zh.md)，也可从[模块导读与专家评审入口](XiangShan_CtrlBlock/README.md)开始阅读。

两组文档均按模板 `v9.0.0` 使用原构建的 RTL 证据重新验收，结果均无警告；这不是一次新的硬件构建、仿真或形式化运行。GenericBlock 的 `logs/` 保留原运行日志，不计入本次文档验收。

## 示例维护

每次修改 RTL2Spec 的工作流、生成指南、接口定义、文档模板、证据格式或验收规则时，都要检查本目录中的相关输出示例并同步更新受影响的工作流示例。共享文档契约变化时，检查 GenericBlock 和 XiangShan CtrlBlock 两份示例；单一工作流的变化至少更新对应示例。

更新示例时，使用修改后的 RTL2Spec 完成生成和源码复核，并重新执行最终验收。只有当 `validation.json` 显示最终检查通过、没有警告，且文档、语义复核记录和证据均对应当前输入与机制版本时，才替换已跟踪的输出。不要手工改写验收记录、摘要或校验和来伪装重新生成。
