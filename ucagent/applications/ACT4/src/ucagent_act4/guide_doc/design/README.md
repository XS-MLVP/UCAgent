
# ACT4 资产设计指南与示例

这些只读指南用于设计，不是 ACT4 的汇编 writer，也不是已验证资产。按当前阶段的引用选择阅读，不要修改本目录。
表驱动路线在 `{OUT}/intermediate/{DUT}/reports/design_review.md` 填写本目标的设计记录；场景路线沿用已有映射和审查文件，不需要这份报告。

| 设计指南或示例 | 使用阶段 | 产物/用途 |
| --- | --- | --- |
| [Native asset design](native_asset_design_example.md) | 表驱动生成、review 修复、香山补缺 | 复用规则、激励、可观察结果和验证边界的设计问题，不新增重复报告 |
| [Coverpoints](privileged_coverpoints.md) | 01、02 | 请求边界、人类 testplan、SV 观察模型、coverage intent、mapping 交接 |
| [VM resources](privileged_vm_resource.md) | 03，04/05 复核 | profile、consumer、地址翻译、局部 blocker、实验隔离 |
| [Generator](privileged_test_generator.md) | 04，05 复核 | 冻结 API、注册参数、chunk、CSR/trap 与 VM 序列 |
| [Validation and handoff](privileged_validation_handoff.md) | 05-07 | 首选模型、attempt/fallback、证据配对、审查、manifest、最终报告 |

变量约定：`{OUT}` 是工作流输出根，`{DUT}` 是大小写敏感 suite；
`riscv-arch-test/` 是工作区中的 ACT4 副本。示例中路径相对运行 workspace，文档链接相对
当前 Markdown。占位文本、演示 target 和示例 XLEN 都要由实际证据替换。

共用设计约定见 `guide_doc/act4_asset_authoring_guide.md`。特权阶段需要更多细节时，
先读[工作流指南](../act4_privileged_suite_workflow_guide.md)和
[checker 总览](../act4_checker_guide/README.md)。指南展示当前配置所要求的接口；
具体命令、宏、registry/helper 类型仍须以本轮冻结 ACT4 源码为准。
每阶段必需检查名从配置读取。不要把示例结论、命令或空清单作为已执行证据提交。

特权阶段按 `guide_doc/act4_privileged_suite_workflow_guide.md section 4.2`，复用 stage journal 维护计划、逐项进度、实际证据和
方案调整。先读当前所需资料再细化计划，在执行中更新；本目录不另设计划模板文件，
也不增加 checker 或审批。最终报告从 journal 汇总计划与实际结果，便于复盘。

首次 ACT4 写入前冻结 baseline；仅迭代本次新建 suite 资产。新依赖先更新 switch audit，
再生成/构建。stage 01-07 的 AI review 累积在同一文件，已完成阶段保持历史原样。
