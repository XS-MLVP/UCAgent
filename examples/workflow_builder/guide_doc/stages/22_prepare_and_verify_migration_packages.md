
# Stage 22: prepare_and_verify_migration_packages

## 阶段目标

从已经清洁的候选生成全量和部分迁移包，验证包清单与实际目录一致。

## 前置输入与边界

必须逐项使用 `ReadTextFile` 读取配置声明的 reference_files；目录输入应先用 `PathList` 获取真实文件，再逐个读取。不得用搜索结果、自然语言总结或候选产物代替引用证据。

- `{WFGEN_DIR}/requirements_manifest.yaml`
- `{TEST_WORKFLOW_ROOT}/install.py`
- `{TEST_WORKFLOW_ROOT}/.install/README.md`

## 详细执行步骤

1. 确认 `requirements_manifest.milestones.release_ready: true`，并确认发布树检查通过。用 `WorkflowCommandRunner(workflow_root='{TEST_WORKFLOW_ROOT}', command='make package')` 准备两个包，然后用同一工具执行 `make check_package`。
2. 调用 `WorkflowArtifactInspector(workflow_root='{TEST_WORKFLOW_ROOT}', action='migration_manifest')`，核对 `full` 和 `partial` 声明与实际文件、目录一致。用 `.workflow/acceptance_rules.yaml` 核对两种模式应保留的公开路径。`full` 保留工具、Checker 及相关 spec、测试；`partial` 排除 `tools/`、`checkers/` 及 `.workflow/` 下的 `tool_specs`、`tool_tests`、`checker_specs`、`checker_tests`、`checkers`。
3. 核对两种包都没有运行历史、缓存、运行日志、本机配置或嵌套迁移包；保留验收规则要求的目录、示例及所属模式的测试夹具。若预检失败，在本阶段修正后重新打包并检查。
4. 按 `guide_doc/stages/23_verify_migrated_release.md` 的部署路径与清理规则，在源候选外短暂部署两个包；本阶段只做文件级检查，不启动 UCAgent。记录包数量与边界结果，追加规划后调用 `Check`，再记录 journal 并 `Complete`。

## 临时诊断文件生命周期（强制）

仅当现有检查无法给出所需证据时，在 `{TEST_WORKFLOW_ROOT}/tmp/` 放一次性批处理；部署目录不能位于源候选内。结束后移除本阶段创建的脚本、命令输出和部署副本。打包及 `Check` 前均用 `PathList(path='{TEST_WORKFLOW_ROOT}/tmp', depth=-1)` 核对候选的 `tmp/` 为空；规划或 journal 保留结果摘要。

## 关键文件的最小可通过版本

`make package` 写出 `.install/manifest.json` 和 `.install/packages/{full,partial}/`，每个包都有自己的 `install.py`。清单中的 `packages.full`、`packages.partial` 是文件列表，`package_directories.full`、`package_directories.partial` 是目录列表。直接核对生成物和 `migration_manifest` 结果。

## 常见示例

一次正常执行会先读取本指导、全部业务 reference 和 `wfgen/workflow_implementation_plan.md`，完成 `prepare_and_verify_migration_packages` 的真实工作，读取 Checker 或测试输出确认结论，然后调用 `WorkflowPlanAppender` 追加本阶段的决策、产物、问题和后续约束。只有规划追加成功且配置中的 Checker 全部通过，才调用 `SetCurrentStageJournal` 和 `Complete`。

## Checker 与通过条件

- `generated_migration_package_check` 核对候选运行契约、两个包的公开文件、模式边界与洁净度；本阶段的 Checker 不执行临时部署。

## 常见问题

| 现象 | 常见根因 | 诊断与正确处理 |
|---|---|---|
| Complete 提示 reference 未读取 | 只做了搜索或读取了替代路径 | 按配置逐项调用 ReadTextFile；目录先 PathList 后逐文件读取 |
| Checker 连续失败 | 产物只满足文件存在，没有满足字段或证据契约 | 阅读完整 Checker 返回值和本阶段最小版本，修正生成逻辑后重跑；不得删除 Checker |
| `WorkflowCommandRunner` 拒绝直接执行 `install.py` | 打包未使用批准的 Make 入口 | 分别执行 `make package`、`make check_package`；随后用 `migration_manifest` 核对实际包树 |
| acceptance 要求的文件未进入包，或 checker 硬编码清单与 acceptance 冲突 | install.py、临时脚本和 checker 各自维护必需文件列表 | `.workflow/acceptance_rules.yaml` 是 full/partial 必需公开路径的唯一来源；partial 仅按固定模式策略排除工具、Checker 及内部 spec/test，不能任意省略其他 acceptance 文件；在本阶段立即完成边界预检 |
| 检查报候选 `tmp/` 非空 | 本阶段诊断材料未清理 | 移除本阶段临时文件及副本，用 `PathList(path='{TEST_WORKFLOW_ROOT}/tmp', depth=-1)` 确认为空后重查 |
| Checker 将 `input/example` 或工具/Checker 测试夹具中的 `logs/` 文件报告为 dirty | 共享洁净度规则把夹具内部的 `logs` 目录误当成运行时日志 | 确认路径位于明确的示例或测试夹具前缀下；这类源夹具应保留。维护者应修正共享 delivery contract 的豁免规则并增加回归用例，不要删除用户输入示例或测试样本来迎合 Checker |
| 规划检查失败 | 覆盖了旧内容、阶段顺序错误或记录过短 | 保留原文件，使用 WorkflowPlanAppender 追加当前唯一阶段记录 |
| 为了通过而修改候选结果 | 把工作流缺陷误当成一次性产物问题 | 修正生成规范、工具或 Checker，并保留失败证据；禁止代替工作流手工伪造结果 |

## FAQ 维护规则

维护者在一次运行结束并确认根因后，才可修改本文件。新增条目必须包含可观察现象、原始 Checker 信息、可复现条件、根因、正确修改位置、回归方法和适用版本；不要记录仅对某次 workspace 有效的临时路径或手工补丁。
