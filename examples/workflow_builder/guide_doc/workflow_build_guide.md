
# 工作流构建指南

## 目的

本系统将构建、增量维护和运行时评估分离开来。主工作流构建并静态验证生成的工作流；独立评估工作流运行生成的 default/inc 子流程，产出证据和变更请求。

## 输入

Builder 从外层工作区读取 `input/guide.md` 和 `input/test_input/`。使用 `make` 启动时，源输入从工作区同级的 `input/` 复制到工作区。中间规格写入 `wfgen/`，子工作流写入同级的 `workflow/`。收到需求后先读取 `input/guide.md`，再按 `guide_doc/stages/00_extract_requirements_and_plan.md` 枚举和核对示例输入。

`runtime_contract.required_input` 是 `input/<TARGET>/` 结构的唯一事实源。每项使用
`path`、`type: file|directory` 和可选 `example_content`，只描述用户必须提供的材料。
`wfgen/workflow_build_schema.yaml` 是 `design_workflow_build_config` 阶段的结构参考，保留必需根级字段并根据需求清单展开列表。

需求提取时必须保留输入语义：原始内容、原始数据和可用资源只是工作流的输入材料。分析结论、结构规划、设计参数、资源选择和中间产物属于工作流职责，不能反向加入用户输入模板。

## 运行方式

运行完整非交互工作流：

```bash
make run_cli
```

静态评估候选的工具、Checker、流程和环境：

```bash
make run_eval
```

对生成的 workflow 逐一运行默认或增量模式的评估，选择 `make run_eval_runtime_default` 或 `make run_eval_runtime_inc`。

只针对显式批准的问题或建议做增量修复：

```bash
make run_inc
```

在共享 tmux 会话中运行：

```bash
make session
tmux attach -t ucagent_workflow_builder -r
```

运行确定性组件回归测试：

```bash
make regression
```

## 阶段职责

主工作流有 24 个阶段，按配置数组下标从 Stage 00 到 Stage 23。Stage 00 冻结需求清单、输入示例契约和实现计划；Stage 01 把业务 Checker 的规划、源码、fixture 和正反测试写入 `workflow_build.yaml`；Stage 02 构建并验证这些 Checker。每个阶段都须读取对应的 `guide_doc/stages/<两位下标>_<stage_name>.md`。

`wfgen/workflow_implementation_plan.md` 是贯穿 24 个阶段的单一持续规划。Stage 0 创建
完整架构基线并用 `WorkflowPlanAppender` 追加首条执行记录；其余阶段必须先读取已有
规划，再追加本阶段的决策、产物、验证证据、问题处理和后续约束。追加工具会记录前序
内容 SHA256，`WorkflowLivingPlanChecker` 检查阶段顺序、必需栏目、正文长度和哈希链，
禁止用普通文本写入覆盖此前规划。

### 里程碑 1：需求提取与工程模板

| 阶段 | 名称 | 职责 |
|------|------|------|
| 00 | extract_requirements_and_plan | 创建需求清单、输入示例清单和详细实现计划 |
| 01 | design_workflow_build_config | 根据冻结计划创建并验证 `workflow_build.yaml` |
| 02 | build_initial_template | 调用 `WorkflowBuilder` 生成工程骨架 |

### 里程碑 2：Smoke 基线

| 阶段 | 名称 | 职责 |
|------|------|------|
| 03 | verify_tool_generation_loop | 生成 `run_command_tool` 并验证工具测试设施 |
| 04 | design_smoke_business_tool_spec | 从 manifest 选择代表性工具，设计 spec |
| 05 | implement_smoke_business_tool | 调用生成器并实现 smoke 工具 |
| 06 | strengthen_smoke_business_tool_tests | 增强测试并重新验证 |
| 07 | initialize_smoke_workflow | 完善 Makefile/config，验证子工作流能启动 |
| 08 | verify_generated_tools_through_mcp | 真实 MCP 调用验证工具 |
| 09 | freeze_smoke_baseline | 标记 `smoke_ready=true` |

### 里程碑 3：补齐全部业务组件

| 阶段 | 名称 | 职责 |
|------|------|------|
| 10 | design_complete_runtime_configs | 设计 main/inc 与可选 eval 配置的详细 task |
| 11 | generate_complete_runtime_configs | 从 workflow_spec 注入契约并生成 `config.yaml`、`config/inc.yaml` 和按需的 `eval.yaml` |
| 12 | design_all_business_tool_specs | 为全部业务工具设计 specs |
| 13 | generate_all_business_tools | 批量生成工具 |
| 14 | run_full_tool_test_suite | 全量 static/direct/MCP 测试 |
| 15 | design_all_document_specs | 为 GuideDoc 与用户文档设计 specs |
| 16 | generate_all_documentation_and_dependencies | 生成 guide_doc、用户 docs 和 requirements.txt |
| 17 | generate_all_reusable_templates | 生成模板文件 |
| 18 | complete_readme_and_makefile | 完善 README、用户 docs 和 Makefile |

### 里程碑 4：最终验证

| 阶段 | 名称 | 职责 |
|------|------|------|
| 19 | mark_feature_complete | 更新 `feature_complete=true` |
| 20 | verify_final_requirement_coverage | 最终需求覆盖检查，`release_ready=true` |

### 里程碑 5：清理与迁移

| 阶段 | 名称 | 职责 |
|------|------|------|
| 21 | clean_release_candidate | 清理运行产物 |
| 22 | prepare_and_verify_migration_packages | 准备 full/partial 迁移包 |
| 23 | verify_migrated_release | 部署验证迁移包 |

独立评估拆分为 `eval_tools.yaml`、`eval_checkers.yaml`、`eval_flow.yaml`、
`eval_env.yaml` 和 `eval_run.yaml`。前四类只进行源码、配置、文档和白名单
确定性命令审查，禁止启动子工作流；`eval_run.yaml` 是唯一允许运行生成
工作流的评估，而且 default 与 inc 必须分开请求。全部结果按 run 追加到
工作区根目录 `eval/*.json`，用户专业知识位于只读 `res/*.json`，临时文件
和案例只能进入 `tmp/`。

独立 `inc.yaml` 有四个阶段：认知、计划、部署、验证。只处理 `eval/approvals.json` 中显式批准的问题或建议；候选、部署证据和检查回执遵循 `guide_doc/incremental_execution.md`。部署后对正式 `workflow/` 执行静态审计和完整 `make check`；通过后由对应评估复核修复结论。

运行评估用 `ChildWorkflowSupervisor` 启动请求指定的子流程，并保留 `run_id` 和外层 `tmp/eval_runs/` 中的证据。按 `guide_doc/evaluation_execution.md` 的「运行评估」监控并关闭该次运行。

## 运行时契约

每个生成的工作流必须遵循统一的运行时布局：

- `TARGET=<name>` 选择一个处理目标
- `input/<TARGET>/` 包含该目标的所有运行时输入
- `docs/01快速启动.md` 必须存在，基于 `input/example/` 给出可直接复制运行的命令
- `input/example/` 必须逐项包含 `runtime_contract.required_input` 声明的文件和目录，
  文件内容应能直接运行，不能是空 JSON 或占位文本
- `output/<TARGET>/` 包含该目标的业务结果；运行配置的 `write_dirs` 必须为 `["{OUT}/{DUT}"]`
- `make check_input TARGET=example` 在启动前核对示例输入；换用实际目标时替换 `example`
- `make run TARGET=<name>` 运行选定目标，无默认值

UCAgent 变量使用单层花括号（如 `{DUT}`、`{OUT}`），禁止双层花括号（`{{DUT}}`）。

## 需求清单

Stage 00 创建 `wfgen/requirements_manifest.yaml`，完整的字段和参考示例见 `guide_doc/stages/00_extract_requirements_and_plan.md` 的「关键文件的最小可通过版本」。清单必须覆盖完整目标工作流。

填充 `required_stages` 时，每项必须使用
`{name: precise_stage_name, label: 显示名称, config: config/path.yaml}`，其中
`config` 必须逐字匹配 `required_configs` 中声明的实际路径。主、增量阶段分别绑定 `config.yaml` 和 `config/inc.yaml`；评估阶段按需绑定生成的 `eval.yaml`。

其中以下内容属于 Workflow Builder 固定交付契约，不能通过调低 `minimum_counts` 删除：

- `required_user_docs` 至少包含 `docs/README.md`、`docs/01快速启动.md`、
  `docs/02输入输出.md`、`docs/03步骤及检查.md`、`docs/04开发者文档-tools.md`
  和 `docs/05开发者文档-checkers.md`。
- `required_configs` 必须包含 `config.yaml` 和 `config/inc.yaml`；只有业务需要独立评估时才加入 `eval.yaml`，禁止生成 `config/default.yaml` 或 `config/empty.yaml`。
- `required_make_targets` 必须包含 help、configure、configure-check、check、check_config、check_inc_config、check_example、
  test_tools、test_checkers、test_mcp、plan、run、run_inc、clean 和 package。
- `required_deliverables` 必须包含环境配置、迁移、六份 docs、`config.yaml` 和 `config/inc.yaml`。
  `required_user_docs`、`required_configs`、`required_deliverables` 每项都使用
  `{path: relative/path}` mapping；“全部 Checker”“完整代码”等描述不是路径，禁止写入这些列表。
- `minimum_counts.user_docs/configs/make_targets/deliverables` 分别不得低于 6、2、15、17。

同一阶段必须创建 `wfgen/workflow_implementation_plan.md`。计划逐项解释目标工作流的
阶段、工具、Checker、GuideDoc、用户文档和依赖，并说明各自目的、输入输出、产物、
检查条件及失败处理。`WorkflowImplementationPlanChecker` 会将其中的名称与
requirements manifest 完整交叉校验；不得用后续生成的简略清单替代该文件。

## 环境配置

生成的工作流固定提供 `setup.py` 和 `make configure`，用于在移植后的机器上配置
Python、UCAgent、代理以及业务系统工具。建议首次运行：

```bash
make configure
make configure-check
```

非交互部署可使用 `python3 setup.py --non-interactive --set KEY=VALUE`。公开声明位于
`config/environment.schema.yaml`，本机非敏感值位于 `.workflow/local/environment.yaml`；
后者不会进入迁移包。Token、密码和带认证信息的代理地址只能通过运行时环境变量提供。

## 指导文档

更多详细规范请参阅：

- [工具生成规范](tool_generation_guide.md)
- [Checker 生成规范](checker_generation_guide.md)
- [配置文件生成规范](config_generation_guide.md)
- [workflow_build.yaml 生成规范](workflow_build_yaml_guide.md)
- [GuideDoc 生成规范](guide_doc_generation_guide.md)
- [阶段检查说明](stage_check_guide.md)

## 故障恢复

- 用 `ReadTextFile` 查看子工作流 `workflow/.workflow/logs/` 下的相关检查日志。外层 `.ucagent/` 由操作者管理。
- 若工具响应中断，先核对已经落盘的文件，再用更小批次继续；共享配置、注册表、实现计划和汇总测试结果串行更新。
- 若 `Complete` 报告外层历史快照权限错误，保留业务产物，请操作者通过 `make run` 重启。操作者用 `Ctrl+C` 取消前台操作，用 `q` 或 `Ctrl+Q` 退出 TUI，用 `shutdown` 关闭实例。
- 若 `WorkflowGuideDocGenerator` 报 `GUIDEDOC-GEN-SPEC-006`，按 `guide_doc/guide_doc_generation_guide.md` 的「操作契约标记」修正相应 spec 后重新生成。
