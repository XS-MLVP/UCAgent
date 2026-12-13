
# Stage 20: verify_final_requirement_coverage

## 阶段目标

执行最终需求覆盖检查并标记 release_ready。本文件是维护者根据历史运行经验维护的静态指导，不由运行中的 Agent 修改。执行阶段时必须先读取本文件，再处理业务产物。

## 前置输入与边界

必须逐项使用 `ReadTextFile` 读取配置声明的 reference_files；目录输入应先用 `PathList` 获取真实文件，再逐个读取。不得用搜索结果、自然语言总结或候选产物代替引用证据。

- `{WFGEN_DIR}/requirements_manifest.yaml`
- `{TEST_WORKFLOW_ROOT}/config.yaml`

## 详细执行步骤

1. 读取 requirements_manifest、确定性 checker 汇总和各测试命令的 PASS/FAIL 摘要，确认 smoke_ready、feature_complete 已为 true。不得全文读取全部 fixture、工具源码或历史日志；只有失败项才读取对应失败片段，并按组件小批次修复。
2. 按清单核对完整交付，在候选目录通过 `WorkflowCommandRunner` 运行 `make check`，记录真实证据。引用的阶段须存在于清单指明的配置文件的根级 `stage`，其他组件和交付物也须一致。
3. 预检通过后设置 `milestones.release_ready: true`，用 `WorkflowPlanAppender` 追加规划，再调用 `Check`。`final_requirement_coverage` 要求三个里程碑均为 `true`；其失败时按报告修复，未通过 `Check` 不视为可迁移。通过后写 journal 并 `Complete`。完整运行验收由外层 `eval_run.yaml` 负责。

## 关键文件的最小可通过版本

本阶段最小通过版本必须同时提供真实产物、结构化验证证据和持续规划记录。不能只创建空文件或写“已完成”：

沿用 `guide_doc/stages/00_extract_requirements_and_plan.md` 的完整清单；此时通过的 `milestones` 为：

```yaml
milestones:
  smoke_ready: true
  feature_complete: true
  release_ready: true
```

## 常见示例

一次正常执行会先读取本指导、全部业务 reference 和 `wfgen/workflow_implementation_plan.md`，完成 `verify_final_requirement_coverage` 的真实工作，读取 Checker 或测试输出确认结论，然后调用 `WorkflowPlanAppender` 追加本阶段的决策、产物、问题和后续约束。只有规划追加成功且配置中的 Checker 全部通过，才调用 `SetCurrentStageJournal` 和 `Complete`。

## Checker 与通过条件

- `final_requirement_coverage`：必须读取真实 artifact 并满足配置及本指导规定的结构化契约。

## 常见问题

| 现象 | 常见根因 | 诊断与正确处理 |
|---|---|---|
| Complete 提示 reference 未读取 | 只做了搜索或读取了替代路径 | 按配置逐项调用 ReadTextFile；目录先 PathList 后逐文件读取 |
| Checker 连续失败 | 产物只满足文件存在，没有满足字段或证据契约 | 阅读完整 Checker 返回值和本阶段最小版本，修正生成逻辑后重跑；不得删除 Checker |
| 规划检查失败 | 覆盖了旧内容、阶段顺序错误或记录过短 | 保留原文件，使用 WorkflowPlanAppender 追加当前唯一阶段记录 |
| 为了通过而修改候选结果 | 把工作流缺陷误当成一次性产物问题 | 修正生成规范、工具或 Checker，并保留失败证据；禁止代替工作流手工伪造结果 |

## FAQ 维护规则

维护者在一次运行结束并确认根因后，才可修改本文件。新增条目必须包含可观察现象、原始 Checker 信息、可复现条件、根因、正确修改位置、回归方法和适用版本；不要记录仅对某次 workspace 有效的临时路径或手工补丁。
