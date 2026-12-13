
# 完整使用总述

本目录描述 Workflow Builder 从准备业务需求到交付、评估和长期增量维护的完整方法。QuickStart 适合第一次照着执行，本目录则解释每个目录和状态文件为什么存在、谁可以修改、失败后如何恢复。

## 使用生命周期

1. 用户创建业务根目录和 `input/`，编写需求及样例。
2. Workflow Builder 将公共 `wfgen/`、`guide_doc/` 和业务输入复制到构建工作区。
3. 主工作流生成设计文件和 `workflow/` 产物，执行静态检查、单元测试和 MCP 工具验证。
4. 用户检查生成工作流的环境、文档、示例和 `make check`。
5. 评估工作流独立产生 findings，用户在控制台审批或提出建议。
6. 增量工作流按 run id 建立候选、部署修复、保存旧版本并回归。
7. 用户重新运行相关评估，确认问题是否已解决，再决定是否继续修复。

## 文档导航

- [输入契约](01_input_contract.md)：构建需求、样例和专业知识。
- [输出与工作区结构](02_outputs_and_workspace.md)：设计、产物、报告、临时文件和历史。
- [工作流构建完整使用](03_build_workflow.md)：监督与干预、续跑和验收。
- [评估与审批完整使用](04_evaluation_and_approval.md)：报告、严重程度和审批。
- [增量修复与版本管理](05_incremental_updates.md)：候选、部署、恢复和闭环。
- [提示词使用方法](06_prompt_usage.md)：如何先加载协作协议，再使用短指令。
- [提示词](07_agent_prompts.md)：可直接交给协作 Agent 阅读的完整协议。

## 两层工作流

`examples/workflow_builder/config.yaml` 定义构建流程；构建工作区中的 `workflow/config.yaml` 定义生成的业务工作流。两个 Makefile 的 `run` 目标含义不同：

```bash
# 构建业务工作流（TUI）
cd ~/work/UCAgent/examples/workflow_builder
make WS="$HOME/work/ucagent_tasks/docx/workspace" run

# 执行已生成工作流的 example 目标（非 TUI 自动循环）
cd ~/work/ucagent_tasks/docx/workspace/workflow
make run TARGET=example
```

多数路径错误、TUI 行为差异和错误历史恢复都来自混淆这两个层级。

## 权限和责任

- 用户拥有 `input/`、`res/`、审批和建议。
- 构建 Agent 可写 `wfgen/`、`workflow/` 和 `tmp/` 中当前任务允许区域。
- 静态评估不编辑 `workflow/` 中的源文件，通过结构化工具写 `eval/`；确定性测试可能产生测试文件或日志。运行评估会在生成工作流中执行业务目标。
- 增量 Agent 只处理批准范围，通过候选和部署器修改 `workflow/`。
- 控制台通过后端 API 编辑结构化字段，不能任意写文件。

任何“为了让检查通过而绕开责任边界”的行为都属于失败，即使最终命令返回 0。

## 生命周期状态与退出条件

构建验收核对中心设计、公开产物和检查结果；评估结束时要查看带证据的分项报告；增量是否通过取决于最终报告中批准项映射、正式回归和部署历史。TUI 显示“阶段完成”并不等于业务验收通过，还可能有未解决或阻塞的问题。

用户主动停止时应保留当前工作区、实现计划和报告。再次启动前先决定续用历史还是全新运行，不要同时清 `.ucagent`、`wfgen/` 和 `eval/`。这些目录代表不同状态：历史可以重建执行上下文，设计是业务决策，评估是长期审计。

## 常用命令矩阵

| 目标 | 交互形态 | 自动 loop | 是否修改 `workflow/` |
| --- | --- | --- | --- |
| `run` | TUI | 是 | 构建时写入 |
| `run_cli` | CLI | 是 | 构建时写入 |
| `run_eval` 和各静态评估目标 | TUI | 是 | 不编辑源文件，检查可产生测试输出 |
| `run_eval_runtime_default`、`run_eval_runtime_inc` | TUI | 是 | 业务运行可写入状态和输出 |
| `run_inc` | TUI | 是 | 通过部署器修改 |
| `eval-ui` | 浏览器 | 不适用 | 恢复历史版本时修改文件；构建设计编辑写入 `wfgen/` |

## 配置优先级

按 GNU Make 的默认行为，优先级从高到低为：命令行赋值、本地 `.workflow_builder/local.mk` 中的赋值、导出的环境变量、Makefile 中用 `?=` 定义的默认值。使用 `make configure-show` 查看配置脚本读取到的值，使用 `make -n WS=... run` 查看 Makefile 实际展开的命令。同一个 Builder 可以管理多个工作区。

长期项目应为每次构建记录业务根、输入 revision、开始结束时间和产物 revision；评估使用 report run id；增量使用 inc run/change id。关键修改通过结构化记录追踪，终端截图只作辅助证据。
