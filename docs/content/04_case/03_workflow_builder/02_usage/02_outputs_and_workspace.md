
# 输出与工作区结构

业务根目录下的 `workspace/` 同时保存设计、最终工作流、评估、增量历史和 UCAgent 状态。各目录用途不同，清理和版本管理策略也不同。

![工作区结构](../resource/build_workspace_structure.png)

## 主要目录

| 路径 | 内容 | 是否可手工修改 |
| --- | --- | --- |
| `input/` | 本次构建输入快照 | 通常不在运行中修改 |
| `wfgen/` | requirements、构建设计、示例 manifest、实现计划 | 由构建阶段写，控制台仅开放特定结构字段 |
| `guide_doc/` | Builder 阶段指导文档的工作区副本 | 不作为业务产物修改 |
| `workflow/` | 最终生成的独立业务工作流 | 构建或受控增量部署修改 |
| `eval/` | 分项评估、审批、增量和部署报告 | 通过结构化工具或控制台修改 |
| `res/` | 用户专业知识 | 用户维护 |
| `tmp/` | 临时文件、评估案例、增量候选和历史版本 | 可按规则清理 |
| `.ucagent/` | 当前 UCAgent 历史和运行状态 | 不应手工改写 |

## wfgen 关键文件

- `requirements_manifest.yaml`：规范化用户需求和交付物。
- `workflow_implementation_plan.md`：跨阶段设计、工具、Checker、文档及“问题与处理”。
- `input_example_manifest.yaml`：示例目标的文件映射和来源。
- `workflow_build.yaml`：中心 workflow spec、文件、工具、Checker、GuideDoc 和环境设计。

后续阶段会读取并在计划里只更新本阶段对应的标记区，保留前面写好的内容。核心设计一旦调整，要同步更新 manifest 和最终产物，别只改其中一个文件。

## workflow 交付物

典型产物包含 `config.yaml`、`config/inc.yaml`、`tools/`、`checkers/`、`guide_doc/`、`docs/`、`input/example/`、`setup.py`、`requirements.txt`、`ucagent_setup.sh` 和 `Makefile`。

![产物常见结构](../resource/generated_workflow_structure.png)

生成工作流包含 `output/` 目录。完整业务运行的结果默认写入 `output/<TARGET>/`；构建期间的工具或 MCP 验证不能代替完整业务运行的结果。

## eval 和 tmp

`eval/` 保存按 run 追加的分项报告以及审批和部署记录；`eval/summary.json` 聚合各分项最新的报告。评估 Agent 的工作产物默认放入 `tmp/eval_agent_outputs/`，评估 CLI 日志默认放入 `tmp/eval_logs/`。`tmp/inc_runs/` 和 `tmp/change_history/` 还包含恢复所需的历史文件，需保留。

`run_inc` 启动前会清除之前的 `tmp/ui_validation/`；它是浏览器验证使用的临时目录。

## 文件权限

Builder 的 `run` 会在运行和退出时恢复 `.ucagent/history/` 的用户写权限；增量入口则会在启动和退出时恢复 `workflow/` 的用户写权限。增量部署器会先备份旧内容，再原子替换正式文件。流程运行期间不要用其他编辑器去改这些文件。

## 公开与内部文件

生成工作流的公开文件面向最终用户，包括 README、docs、config、Makefile、setup、requirements、工具和业务 Checker。`.workflow/` 保存 spec、内部 Checker、单元测试及交付文件清单 `.workflow/acceptance_rules.yaml`。

`reference_files` 与 `output_files` 是每个阶段的输入输出约定，要列到具体文件名。reference 在阶段开始前就得存在，output 则由当前阶段创建或更新。展示目录结构请写在文档或 manifest 里，别把目录路径写进文件引用列表。

## 关键 JSON 所有权

| 文件 | 更新方 | 用户操作 |
| --- | --- | --- |
| `eval/{tools,checkers,flow,env,run}_report.json` | 评估结构化工具 | 阅读、审批 finding |
| `eval/user_suggestions.json` | CLI/控制台 | 新建；可在控制台撤回或删除 |
| `eval/approvals.json` | 审批 API | 批准、拒绝、暂缓 |
| `eval/incremental_report.json` | 增量工作流 | 阅读修复状态 |
| `eval/applied_changes.json` | 部署器 | 阅读和版本操作 |

手动编辑这些文件很容易破坏 revision、文件指纹和审计记录。先停止 Builder 和子任务。在 Builder 目录下执行 `make clean` 时，命令会用 `flock` 检查构建工作区是否被占用，拒绝通过符号链接清理工作区或 `tmp/`。清理会删掉构建工作区的 `.ucagent/`、生成的 `workflow/` 及其他临时目录，保留 `input/`、`wfgen/`、`eval/`、`res/`、`tmp/inc_runs/` 和 `tmp/change_history/`——它和生成工作流自带的 `make clean` 不是一回事。
