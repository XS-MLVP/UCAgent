
# Stage 21: clean_release_candidate

## 阶段目标

在保留持久交付物和测试夹具的前提下，把已验证的候选整理成可打包的发布树。

## 前置输入与边界

必须逐项使用 `ReadTextFile` 读取配置声明的 reference_files；目录输入应先用 `PathList` 获取真实文件，再逐个读取。不得用搜索结果、自然语言总结或候选产物代替引用证据。

- `{WFGEN_DIR}/requirements_manifest.yaml`
- `{TEST_WORKFLOW_ROOT}/.install/README.md`

## 详细执行步骤

1. 先用 `WorkflowCommandRunner(workflow_root='{TEST_WORKFLOW_ROOT}', command='make check')` 取得检查结果，并核对 Stage 20 已通过的需求覆盖和 `release_ready`。
2. 确认子工作流已停止，再用同一工具执行 `make clean`。核对并移除候选内仍存在的运行历史、缓存、临时部署、`.workflow/logs/` 日志、本机环境配置和业务输出。保留交付源码、spec、示例和测试夹具，含夹具内合法的日志。候选根级 `tmp/` 必须为空，保留 `output/` 及其中由验收规则明确要求的占位文件。
3. 调用 `WorkflowArtifactInspector(workflow_root='{TEST_WORKFLOW_ROOT}', action='release_tree')`，按 `.workflow/acceptance_rules.yaml` 核对必需文件、必需目录和运行残留。如重新执行了会产生日志或输出的检查，重新清理，再做这项只读检查。
4. 用清理前的检查结果和清理后的树检查结果追加本阶段规划，再调用 `Check`，记录 journal 后 `Complete`。

## 关键文件的最小可通过版本

按 `guide_doc/stages/README.md` 的「阶段记录示例」记录 `make check` 的退出码、覆盖检查证据，以及 `release_tree` 的 `missing_required_files`、`missing_required_directories`、`runtime_artifacts`。这三份列表均应为空。

## 常见示例

一次正常执行会先读取本指导、全部业务 reference 和 `wfgen/workflow_implementation_plan.md`，完成 `clean_release_candidate` 的真实工作，读取 Checker 或测试输出确认结论，然后调用 `WorkflowPlanAppender` 追加本阶段的决策、产物、问题和后续约束。只有规划追加成功且配置中的 Checker 全部通过，才调用 `SetCurrentStageJournal` 和 `Complete`。

## Checker 与通过条件

- 本阶段没有独立业务 Checker 时，仍由持续规划 Checker、输出文件检查和后续阶段交叉验证约束。

## 常见问题

| 现象 | 常见根因 | 诊断与正确处理 |
|---|---|---|
| Complete 提示 reference 未读取 | 只做了搜索或读取了替代路径 | 按配置逐项调用 ReadTextFile；目录先 PathList 后逐文件读取 |
| Checker 连续失败 | 产物只满足文件存在，没有满足字段或证据契约 | 阅读完整 Checker 返回值和本阶段最小版本，修正生成逻辑后重跑；不得删除 Checker |
| 发布树重新出现日志、`.workflow/local/environment.yaml` 或 `output/tool_tests/` | 清理后又执行了产生文件的检查 | 保留检查摘要，清理新增的运行产物，再用 `release_tree` 核对候选；保留测试夹具 |
| release_tree 报必需文件缺失或固定 output 文件被当成运行产物 | 使用了手工清单，未以 acceptance 为准 | 必需公开路径只从 `.workflow/acceptance_rules.yaml` 读取；`output/README.md`、`.gitkeep`、`.keep` 只有被 acceptance 明确声明时才允许，其他 output 文件仍必须清理 |
| 规划检查失败 | 覆盖了旧内容、阶段顺序错误或记录过短 | 保留原文件，使用 WorkflowPlanAppender 追加当前唯一阶段记录 |
| 为了通过而修改候选结果 | 把工作流缺陷误当成一次性产物问题 | 修正生成规范、工具或 Checker，并保留失败证据；禁止代替工作流手工伪造结果 |

## FAQ 维护规则

维护者在一次运行结束并确认根因后，才可修改本文件。新增条目必须包含可观察现象、原始 Checker 信息、可复现条件、根因、正确修改位置、回归方法和适用版本；不要记录仅对某次 workspace 有效的临时路径或手工补丁。
