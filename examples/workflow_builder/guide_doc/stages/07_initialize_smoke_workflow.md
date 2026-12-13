
# Stage 07: initialize_smoke_workflow

## 阶段目标

初始化 smoke workflow 并尝试启动 UCAgent。本文件是维护者根据历史运行经验维护的静态指导，不由运行中的 Agent 修改。执行阶段时必须先读取本文件，再处理业务产物。

## 前置输入与边界

必须逐项使用 `ReadTextFile` 读取配置声明的 reference_files；目录输入应先用 `PathList` 获取真实文件，再逐个读取。不得用搜索结果、自然语言总结或候选产物代替引用证据。

- `{TEST_WORKFLOW_ROOT}/Makefile`
- `{TEST_WORKFLOW_ROOT}/config.yaml`
- `{TEST_WORKFLOW_ROOT}/README.md`
- `{TEST_WORKFLOW_ROOT}/docs/01快速启动.md`
- `{TEST_WORKFLOW_ROOT}/guide_doc/overview.md`

## 详细执行步骤

1. 第1步：使用 ReadTextFile 读取 {TEST_WORKFLOW_ROOT}/Makefile、{TEST_WORKFLOW_ROOT}/config.yaml、{TEST_WORKFLOW_ROOT}/README.md、{TEST_WORKFLOW_ROOT}/docs/01快速启动.md、{TEST_WORKFLOW_ROOT}/guide_doc/overview.md。
2. 确认候选含 `setup.py`、`config/environment.schema.yaml`、`ucagent_setup.sh` 和 Makefile。环境设置由 `setup.py` 根据 schema 更新；非敏感本机值存入 `.workflow/local/environment.yaml`。调用 `WorkflowEnvironmentPreflight(workflow_root='{TEST_WORKFLOW_ROOT}', include_tmux=true)` 核对 Python、UCAgent 路径和进程、tmux 代理环境。
3. 第3步：修改 {TEST_WORKFLOW_ROOT}/Makefile，保留 configure/configure-check/check/check_config/check_inc_config/check_layout/check_docs/clean， 并新增真正可用的 run、session、tmux 目标；禁止删除或手工改写 setup.py 管理的受控区块。
4. 第3.1步：Makefile 必须提供 check_target、prepare_input 和 prepare_runtime。prepare_input 只校验 runtime_contract.required_input；prepare_runtime 在 output/.runtime_targets/<TARGET>/ 创建 UCAgent 所需的隐藏 __init__.py；该隐藏路径只能供运行时包初始化使用，禁止作为 UCAgent 的 workspace 或 DUT 参数。Makefile 必须定义 WORKFLOW_WORKSPACE ?= $(CURDIR)，并让 run/run_inc/run_tui/smoke 使用 $(UCAGENT) $(WORKFLOW_WORKSPACE) $(TARGET) 启动 UCAgent。不得写成 $(UCAGENT) ./ $(TARGET)，不得建立根目录 TARGET 软链接，不得要求用户输入包含 data/__init__.py 或 Python/DUT 包。run、run_inc 和 run_tui 必须依赖 prepare_runtime。
5. 第4步：修改 {TEST_WORKFLOW_ROOT}/config.yaml，保留 workflow/paths/model/checkers/guide_docs 等骨架元数据与 common.agent.loop_settings 执行配置，并补充 UCAgent 可运行的 mission、template、stage、write_dirs、un_write_dirs、tools.GeneratedTools。 tools 顶层必须是 mapping，但 tools.GeneratedTools 必须是由 name/spec/file/enabled 记录组成的 list，禁止改成以工具名为键的 mapping；该列表由 WorkflowToolGenerator(update_config=true) 维护。 un_write_dirs 必须设为空列表 []。生成的工作流不得设置任何写保护目录（子工作流被强制停止时权限无法恢复， 会导致后续 make check/smoke/package 全部失败）；写保护由最终用户自行配置。注意 tools 必须是 mapping，不能是 list；工具注册放在 tools.GeneratedTools。
6. 第5步：确认 Makefile 的 run 目标会先 source ./ucagent_setup.sh，再执行 ucagent_env 和 proxy_on，然后通过 $(UCAGENT) $(WORKFLOW_WORKSPACE) $(TARGET) 启动 UCAgent，且 --output 指向 output。run/run_inc/run_tui/smoke 必须从 tools.mcp_adapters.ADAPTER_CLASS_NAMES 动态生成 --ex-tools 参数，确保 config.tools.GeneratedTools 在真实运行 Agent 中可见；不得只在 make test_mcp 中注册工具。
7. 通过 `WorkflowCommandRunner` 分别执行 `make check` 和 `make check_example`，确认示例输入与基础检查通过。启动验证由下一步的 `ChildWorkflowSupervisor` 执行；不在外层调用子工作流的运行目标。
8. 第7步：调用 ChildWorkflowSupervisor(action='start', workflow_root='{TEST_WORKFLOW_ROOT}', target='example', make_target='run_tui', auto_loop=true) 启动生成工作流，记录 run_id、observe_command 和 terminal_log。注意 target 是运行时输入目录名，必须是 example；禁止把 make 目标 check_example 当作 target。
9. 启动后使用 `ChildWorkflowSupervisor` 的 `status` 或 `capture`，传入同一 `workflow_root` 和返回的 `run_id`。观察约 60 秒，确认子工作流能进入 smoke 阶段；子流程按当前任务读取 README 和概览。
10. 对本次 `run_id` 调用 `ChildWorkflowSupervisor(action='stop', workflow_root='{TEST_WORKFLOW_ROOT}', run_id=...)`，确认会话结束并核对权限。
11. 人工干预时，`Ctrl+C` 取消前台操作，`q` 或 `Ctrl+Q` 退出 TUI，`shutdown` 关闭实例。使用工具监督的流程仍应通过 `stop` 收尾。
12. 用 `WorkflowPlanAppender` 追加本阶段规划，再调用 `Check`。通过后用 `SetCurrentStageJournal` 记录初始化、检查、启动观察和收尾结果，最后 `Complete`。

## 关键文件的最小可通过版本

本阶段最小通过版本必须同时提供真实产物、结构化验证证据和持续规划记录。不能只创建空文件或写“已完成”：

保留 `setup.py`、环境 schema、`ucagent_setup.sh`、Makefile 和 smoke 配置。按 `guide_doc/stages/README.md` 的「阶段记录示例」记录 `run_id`、进入的阶段及停止结果。

## 常见示例

一次正常执行会先读取本指导、全部业务 reference 和 `wfgen/workflow_implementation_plan.md`，完成 `initialize_smoke_workflow` 的真实工作，读取 Checker 或测试输出确认结论，然后调用 `WorkflowPlanAppender` 追加本阶段的决策、产物、问题和后续约束。只有规划追加成功且配置中的 Checker 全部通过，才调用 `SetCurrentStageJournal` 和 `Complete`。

## Checker 与通过条件

- `workflow_minimal_init_check`：必须读取真实 artifact 并满足配置及本指导规定的结构化契约。
- `workflow_environment_setup_check`：必须读取真实 artifact 并满足配置及本指导规定的结构化契约。

## 常见问题

| 现象 | 常见根因 | 诊断与正确处理 |
|---|---|---|
| Complete 提示 reference 未读取 | 只做了搜索或读取了替代路径 | 按配置逐项调用 ReadTextFile；目录先 PathList 后逐文件读取 |
| Checker 连续失败 | 产物只满足文件存在，没有满足字段或证据契约 | 阅读完整 Checker 返回值和本阶段最小版本，修正生成逻辑后重跑；不得删除 Checker |
| 子工作流报告代理协议不受支持 | 进程或 tmux 全局环境继承了无效代理 | 调用 `WorkflowEnvironmentPreflight(workflow_root='{TEST_WORKFLOW_ROOT}', include_tmux=true)` 定位来源，修正生成工作流的环境入口后重新预检 |
| 环境预检只报告 UCAGENT_HOME/UCAGENT_VENV warning | 当前外层进程未显式导出变量，但生成工作流的 setup.py 仍可配置有效路径 | warning 不等于失败；以 `missing_workflow_files`、`proxy_issues` 和 `setup.py --check` 为准。不得把本机绝对路径硬编码进 acceptance 或迁移包 |
| 规划检查失败 | 覆盖了旧内容、阶段顺序错误或记录过短 | 保留原文件，使用 WorkflowPlanAppender 追加当前唯一阶段记录 |
| 为了通过而修改候选结果 | 把工作流缺陷误当成一次性产物问题 | 修正生成规范、工具或 Checker，并保留失败证据；禁止代替工作流手工伪造结果 |

## FAQ 维护规则

维护者在一次运行结束并确认根因后，才可修改本文件。新增条目必须包含可观察现象、原始 Checker 信息、可复现条件、根因、正确修改位置、回归方法和适用版本；不要记录仅对某次 workspace 有效的临时路径或手工补丁。
