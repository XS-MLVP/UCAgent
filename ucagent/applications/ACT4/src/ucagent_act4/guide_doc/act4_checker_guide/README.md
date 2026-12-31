
# ACT4 生成验收指南

按当前阶段的 `reference_files` 阅读验收要求。`Check` 用来定位问题、执行该阶段明确提供的操作或推进审查批次；验收完成后用 `Complete` 进入下一阶段。
完整资产示例和共同操作见 `guide_doc/act4_generation_guide.md`。

## 共同验收

| 验收 | 检查内容 | 操作指南 |
| --- | --- | --- |
| 来源策略 | 九类来源选择、独立设计前置、导入基线与最终策略表 | [Run inputs](act4_generation_run_checker.md) |
| 专家审核包 | 最终报告、已验收补丁、改后源码和关键验证收据 | [Expert review ZIP](act4_review_package_checker.md) |
| 原生输入 | 固定计划、规范、公开规则与原文绑定 | [Generation inputs](act4_generation_inputs_checker.md) |
| 缺项补全 | 从规范规划并实现缺失资产、免费模型/适配器及环境，验证真实结果 | [Generation completion](act4_generation_completion_checker.md) |
| 九类资产 | 按范围复用、生成、修复或报告；变更归属、类别验证、依赖补丁和最终 checklist | [Asset checklist](act4_asset_checklist_checker.md) |
| 原生资产 | 计划、规则/参数、CTP、coverage 与必要生成源码 | [Native assets](act4_native_assets_checker.md) |
| 原生运行 | 贡献集隔离重生成、hooks、CTP、编译、运行及所选 Sail 配置的覆盖率证据 | [Native validation](act4_native_validation_checker.md) |
| 变异测试 | 相同指令故障下对比原版与各独立 PR 的自检结果 | [Mutation testing](act4_mutation_checker.md) |
| 文件清单 | 贡献集合、基线、文件分类和保护边界 | [File manifest](act4_file_manifest_checker.md) |
| 最终报告 | 可导航索引、真实结果和贡献补丁 | [Final report](act4_final_report_checker.md) |

## 特权流程附加验收

| 验收 | 检查内容 | 操作指南 |
| --- | --- | --- |
| 静态资产关系 | coverage、规则、generator 和派生计划的关系 | [Asset consistency](act4_asset_checker.md) |
| 能力审计 | 控制入口、模型能力、受影响的 target/profile | [Switch capability](act4_switch_capability_checker.md) |
| AI 审查 | 阶段结论、证据、限制与阻塞项 | [AI review](act4_ai_review_checker.md) |
| 生成测试 | ELF、签名、模型运行、VM scope、可达性 | [Test assets](act4_test_asset_checker.md) |

## 结果解释

先完成输入准备和基线，再实现原生资产；原生隔离验证在贡献清单完成后运行，最终阶段
复核当前收据与报告。不要手写运行收据、只修改日志或编辑派生文件来使 Check 通过。

静态结构通过不等于语义正确、动态覆盖或真实 DUT 已通过；所选 native configs 通过也不
等于完整上游 CI。缺工具和未测范围必须保留为限制，AI 自审不替代维护者审批和贡献者签署。
