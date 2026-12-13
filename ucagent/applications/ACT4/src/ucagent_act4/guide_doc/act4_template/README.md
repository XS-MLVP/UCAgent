
# ACT4 资产设计模板索引

这些 Markdown 是设计与填写模板，不是 ACT4 的汇编 writer template，也不是已验证资产。
选择 ACT4 工作流后，本目录随 `guide_doc/` 复制到工作区；按当前阶段要求将模板用于相应产物。

| 模板 | 使用阶段 | 产物/用途 |
| --- | --- | --- |
| [Native asset design](native_asset_design_template.md) | 表驱动生成、review 修复、香山补缺 | 复用规则、激励、可观察结果和验证边界的设计问题，不新增重复报告 |
| [Coverpoints](privileged_coverpoints_template.md) | coverage 和规范映射 | 请求边界、人类 testplan、SV 观察模型、coverage intent、mapping 交接 |
| [VM resources](privileged_vm_resource_template.md) | VM 资源决策；生成器和构建复核 | profile、consumer、地址翻译、局部 blocker、实验隔离 |
| [Generator](privileged_test_generator_template.md) | 生成器实现和构建 | 冻结 API、注册参数、chunk、CSR/trap 与 VM 序列 |
| [Validation and handoff](privileged_validation_handoff_template.md) | 构建、贡献准备、最终报告 | 首选模型、attempt/fallback、证据配对、审查、manifest、最终报告 |

变量约定：`{OUT}` 是工作区内的运行输出根（生成配置默认 `act4_assets`），`{DUT}` 是大小写敏感的 suite 标识，香山流程使用模块名；
`riscv-arch-test/` 是工作区中的 ACT4 副本。模板中路径相对运行 workspace，文档链接相对
当前 Markdown。占位文本、演示 target 和示例 XLEN 都要由实际证据替换。

共用设计约定见 `guide_doc/act4_asset_authoring_guide.md`。使用特权阶段模板时，
先读[工作流指南](../act4_privileged_suite_workflow_guide.md)和
[checker 总览](../act4_checker_guide/README.md)。模板展示当前配置所要求的接口；
具体命令、宏、registry/helper 类型仍须以本轮冻结 ACT4 源码为准。
每阶段必需检查名从配置读取。不要把模板中的示例结论、命令或空清单作为已执行证据提交。

所有阶段按 `guide_doc/act4_privileged_suite_workflow_guide.md section 4.2` 复用 stage journal，维护计划、逐项进度、实际证据和
方案调整。先读当前所需资料再细化计划，在执行中更新；本目录不另设计划模板文件，
也不增加 checker 或审批。最终报告从 journal 汇总计划与实际结果，便于复盘。

首次修改本轮 ACT 源资产前冻结 baseline；所选 suite 的已有资产可以复用和修复。新依赖先更新 switch audit，再生成或构建。七个资产与报告审查段的 AI review 累积在同一文件，已完成段保持原样。
