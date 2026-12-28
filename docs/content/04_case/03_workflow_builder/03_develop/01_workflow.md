
# 母工作流执行架构与阶段二次开发

本篇说明如何修改当前 Workflow Builder 母工作流的阶段结构与端到端调用链。Workflow Builder 按照“需求提取 → 中心设计 → 分组件生成 → 集成验收”的链路生成业务工作流，其中中心设计放在 `wfgen/`，最终公开产物放在 `workflow/`。了解这些阶段的产出，是为了在改动母配置、阶段 Checker 和生成调用顺序时有据可依。

## 二次开发目标

常见的改动包括增删或合并母阶段、调整阶段输入输出、修改中心 workflow spec、接入新生成器、调整评估阻塞策略、优化上下文读取，或修复增量终止条件。无论哪类改动，都建议从母配置顺着 UCTool、core 一直梳理到生成文件与 Checker，确保影响范围闭合。

## 母工作流修改入口

- 主构建阶段：根 `config.yaml` 与 `guide_doc/stages/`。
- 增量阶段：根 `inc.yaml`、增量 GuideDoc 和 `tools/workflow_evaluation_control/`。
- 评估阶段：`eval_tools.yaml`、`eval_checkers.yaml`、`eval_flow.yaml`、`eval_env.yaml`、`eval_run.yaml`。
- 构建执行：`tools/workflow_builder/core.py` 及其 `uc_tools.py` 包装。
- 启动编排：根 Makefile。

改动阶段前，建议先把旧阶段的 reference、output、工具和 Checker 画出来再设计新结构。如果只在 YAML 里插一个 stage，却忘了同步更新计划标记、GuideDoc、变量、Checker 和回归测试，流程虽然能跑起来，往往会在后续阶段反复卡住。

## 构建数据流

```text
input/guide.md + input/test_input/
  -> wfgen/ 下的需求清单、输入示例清单和实现计划
  -> wfgen/workflow_build.yaml
  -> workflow/ 工具、Checker、GuideDoc、配置、文档和环境设施
  -> make check / make check_example
```

`requirements_manifest.yaml` 保存规范化的需求清单；`workflow_build.yaml` 是中心构建设计，提前声明阶段、文件、工具、Checker、GuideDoc 和运行规范；实现计划用来在阶段之间传递上下文，后续阶段只在自己的标记区追加问题记录与处理结果，不覆写前序决策。

## 阶段执行

根 `config.yaml` 定义母工作流阶段，并在顶层 `ex_tools` 注册工具。每个阶段声明任务描述、参考文件、输出文件和 `checker`。Agent 通过 `RoleInfo` 获取当前任务，读取参考文件并生成或更新产物，然后调用 `Check` 检查、调用 `Complete` 请求完成。Checker 拒绝时，根据返回的证据修改产物再重新检查。

`reference_files` 只列到达该阶段时可读的具体文件，来源可以是固定交付物、运行输入的文件规范，或严格前序阶段的 `output_files`。`output_files` 同样只列具体文件；目录型输入在 `runtime_contract.required_input` 中声明，不直接写进阶段文件引用。

## 评估数据流

静态评估拆分为 tools、checkers、flow、env 四个责任域。每个评估 Agent 读取紧凑执行指南、当前报告索引、用户资源和目标源码，然后通过结构化存储追加 checks/findings。`aggregate_summary()` 汇总各分项最新 run 的状态和开放 findings；控制台单独读取审批状态。

`eval_run` 属于开销较高的运行评估，与静态评估分开触发。静态审查只做源码与配置检查，不顺带启动完整子工作流；运行评估每次只跑 default 或 inc 中的一种模式。

## 增量数据流

```text
current approvals (findings or user suggestions)
  -> start-inc-run 分配 run id
  -> 读取目标摘要和相关源码
  -> tmp/inc_runs/<id>/batches/<batch_id>/attempts/<attempt_id>/candidate/
  -> 校验候选与授权，备份旧版本并部署，写入 eval/applied_changes.json
  -> 对正式文件运行静态审计、make check 和相关测试
  -> eval/incremental_report.json
  -> 重新评估
```

增量流程会追踪“批准条目 → 修改文件 → 检查证据”的对应关系。部署后若批准范围内的检查失败，就为该批次新建 attempt，修复后重新部署复检；如果失败超出批准范围或被外部依赖阻断，则保留失败或阻塞报告。详见[评估与增量控制](05_evaluation_and_incremental_control.md)。

## 控制台

控制台由 `tools/workflow_evaluation_control/review_server.py` 启动本地 HTTP 服务。页面读取结构化 JSON、构建设计 YAML/Markdown、工作流文件树和 UCAgent 状态。所有写入请求都要过服务端校验，浏览器端不能直接写原始文件。

## 扩展原则

考虑新增阶段前，先看能否并入现有核心阶段。过多的 spec、清单和核验步骤会白白吃掉上下文，对业务产出帮助有限。先把工具、Checker、GuideDoc、config 和用户文档做扎实；只有新阶段确实能消除歧义或带来可验证的确定性检查时再拆分。

## 构建设计加载与基础校验

源码位置：`tools/workflow_builder/core.py`，符号 `load_yaml_config()`、`get_nested()` 和 `validate_build_config()`。

```python
def validate_build_config(data: dict[str, Any]) -> None:
    for key, expected_type in REQUIRED_FIELDS.items():
        value = get_nested(data, key)
        if not isinstance(value, expected_type):
            raise WorkflowBuildError("BUILD-CFG-003", ...)
    if "tmp" not in data["directories"]["public"]:
        raise WorkflowBuildError("BUILD-CFG-007", ...)
    validate_workflow_spec_contract(data)
```

加载函数只接收 YAML mapping，避免后续代码在 list 或标量上抛出一堆莫名其妙的属性错误。`get_nested()` 按点路径读取字段，出错时能直接定位到 `workflow.name` 或 `runtime_contract`。`validate_build_config()` 先检查外层结构，再检查语义约束，最后进入中心 workflow spec 校验。`REQUIRED_FIELDS` 里只放 Builder 运行真正依赖的字段。

根级 `tmp` 约束用来统一临时文件位置：所有组件共用一个受控的临时目录，防止 `.workflow/temp` 死灰复燃。这类跨组件约束放在最早的中心校验里直接拦截，比在文档里反复提醒可靠得多。

## 中心 workflow spec 校验

`validate_workflow_spec_contract()` 要求 Checker 和阶段在构建前规划完整。它会先收集所有结构错误并一次报全，再校验名称、源码入口、fixture、测试和阶段引用。一次报出同类结构缺项，能省去 Agent 每次只修一个字段、反复重试的轮次。

核心校验包含四件事：
- 为 Checker 名称、文件、类和 fixture 建立唯一集合；
- 确认每个 stage 引用的 Checker 都能在中心定义里找到；
- 确认 reference/output 都是具体文件且不存在对未来阶段产物的引用；
- 确认阶段注册参数可追溯到对应定义。

如果给 Checker 新增了字段，除了这里要加校验，还得同步更新 checker generator、schema、最小示例和控制台结构视图。

这一步主要验证设计自洽、能顺利生成，不需要在这里跑通整个业务——例如“章节一致性 Checker 是否真正覆盖了用户需求”，还是要靠 fixture 和后续评估来判断。

## 物化主调用链代码分析

源码位置：`tools/workflow_builder/core.py`，符号 `build_workflow()`。下面省略了报告初始化和错误处理：

```python
data = load_yaml_config(config_path)
validate_build_config(data)
root = check_path_safety(data, base_dir)
create_directories(root, data, report)
for group_name in ("public", "internal"):
    for item in data["files"][group_name]:
        rel_path = item["path"]
        if rel_path == ".workflow/build_report.md":
            continue
        content = render_file_by_template(rel_path, item.get("template", "empty"), data, report)
        write_file(root, rel_path, content, overwrite, report)
ensure_runtime_example(root, data, overwrite, report)
generate_internal_checkers(root, overwrite, report)
generate_planned_business_checkers(root, data, overwrite, report)
write_file(root, ".workflow/build_report.md", generate_build_report(report), True, report)
```

这段调用顺序不能打乱：路径安全检查排在所有写入之前，防止文件写了一半才发现 root 越界；目录先于文件创建；公开与内部文件共用同一套模板分派和 `write_file()`，保证 overwrite 策略、报告记录和路径边界行为一致。业务 Checker 放在基础骨架和 config 之后生成，因为 checker generator 需要写源码、fixture，还可能读取注册结构。

`render_file_by_template()` 是固定交付物的统一模板入口。新增模板时要明确未知模板的处理方式：目前未知模板会生成空文件并附带 warning，但对于核心业务产物，光靠 warning 拦不住空壳过关，后续 acceptance 仍需将其拦截。另外，不要在不同分支里用同一个路径生成不同含义的文件，否则路径规则会把模板错误掩盖掉。

## 配置生成与阶段注入

源码位置：`tools/workflow_config_generator/core.py`，符号 `validate_config_spec()`、`_inject_planned_stage_contracts()` 和 `generate_config()`。

配置生成器在渲染前会检查 placeholder、作用域泄漏、父工作流路径泄漏、正文详细度以及 reference/output 文件规范。`_planned_stages()` 按阶段名索引中心 workflow spec，`_inject_planned_stage_contracts()` 再把 Checker、参考文件和输出约束注入 config spec，让 config 始终以中心设计为准，不需要人工维护第二份阶段定义。

生成 YAML 后，`_validate_generated_config()` 会再次检查最终产物，而不是默认“spec 对了输出就一定对”。改模板覆盖或 placeholder 语法时，生成前静态分析和生成后校验都要顾及。常见翻车点包括未定义变量、双花括号残留、循环替换、父工作区绝对路径泄漏、把目录写进 file list，以及引用了当前阶段尚未生成的文件。

## 评估状态机代码分析

源码位置：`tools/workflow_evaluation_control/core.py`，符号 `evaluation_stage_decision()`。该逻辑供 `EvaluationControl` 使用，目前五个评估 YAML 均未注册该工具——现有五个评估入口各自只有单个阶段，报告和验收直接由对应 YAML 定义。

```python
if is_report:
    decision = "run"
elif stage_name in state.get("skipped_stages", []):
    decision = "skip"
elif state.get("status") in {"blocked", "terminated", "completed"}:
    decision = "skip"
else:
    decision = "run"
```

把报告阶段设为始终运行，是为了保证前面就算被阻塞了，也能把失败原因和建议落盘，避免无声退出。显式跳过优先于普通运行；`blocked` 和 `terminated` 会拦住高开销后续动作；`completed` 防止重复执行。`evaluation_control_action()` 在每次状态切换时追加事件，方便事后追溯为什么跳过。

改动状态机时要注意避免两个极端：阻塞后继续跑完所有耗时阶段，或者失败后连报告阶段也一起跳过。评估状态机和增量部署状态机各自独立，不要把评估里的 pending/blocked 语义套用到已经替换正式文件的增量流程上。

## 增量部署调用链

源码位置：`tools/workflow_evaluation_control/incremental.py`，符号 `deploy_incremental_changes()`。

部署前，deployer 会依次校验工作流根、change id、当前 run/batch/attempt、审批新鲜度、映射字段、候选路径、目标路径和审批覆盖。同一批次映射的目标路径去重后各自唯一；对同一文件的多处改动会先合并到同一个候选文件里。

```python
backup = _archive_target(workspace, history_root, target_root, target)
_atomic_copy(source, target)
...
_rollback_targets(workspace, target_root, archived)
```

随后部署器运行 projected semantic audit，备份每个目标的旧版本，用同目录临时文件原子替换目标文件，并写入 `applied_changes.json`；中途失败则按逆序回滚。`_atomic_copy()` 底层走 `os.replace()`，不要求旧文件本身有写权限，只要目标目录允许创建和替换即可——这也是只读的 config/Makefile 仍能受控部署的原因。备份记录包含原文件是否存在、路径、哈希和时间戳，因此既能恢复已有文件，也能清理掉本轮新建的文件。

## 文件生产者与消费者矩阵

| 文件 | 生产者 | 主要消费者 | 允许更新时机 |
| --- | --- | --- | --- |
| `requirements_manifest.yaml` | 首阶段需求提取 | 计划、构建设计、控制台 | 需求决策变化时追加同步 |
| `workflow_implementation_plan.md` | 所有构建阶段 | 后续阶段、开发者 | 每阶段只写自己的标记区 |
| `workflow_build.yaml` | 设计阶段 | Builder、各生成器、控制台 | 生成工作流前完成中心闭合 |
| `config.yaml` | config generator | UCAgent 默认业务流程 | 构建或批准增量时 |
| `eval/*.json` | 结构化存储 | 控制台、聚合、增量 | 通过受控 CRUD |
| `eval/applied_changes.json` | deployer、版本管理 API | 验收、版本管理 | 部署、恢复或受控历史操作时 |

当两边内容对不上时，可以用这张表定位该改哪一头。比如工具源码和 workflow build spec 不一致，只手工改注册后的 config 往往治标不治本；先确认中心设计是否需要变动，再决定重新生成还是通过增量报告记录偏差。

## 扩展阶段的决策方法

一个新阶段值得拆出来，通常要满足下面至少一条：
- 产出独立、可验证、且会被后续阶段直接使用的产物；
- 具有不同的写入权限边界；
- 需要隔离高开销或高风险操作。

仅仅因为任务描述长，并不构成拆阶段的理由，拆分前还要算上新增 reference、Checker、GuideDoc 和每轮上下文读取的开销。

相反，批量生成工具和运行测试往往适合放在同一个阶段里完成：先逐个生成工具，再统一更新注册并跑综合检查。把每个工具都拆成“生成 → 读回 → 检查 → 再读回”四步，只会成倍增加模型往返，却不会带来更多确定性保证。

## 失败路径与部分写入分析

构建主链在中心配置加载、路径检查、目录创建、模板渲染、文件写入、Checker 生成或示例复制任意一步都可能抛异常。排查时需要看两点：每层异常是否带出了责任域错误码，以及失败时 report 是否真实记录了已经写出的文件。目前 Builder 还没有把所有文件写入做成跨文件的原子事务，中途失败可能留下部分已创建文件，重跑依赖 overwrite 和各生成器的幂等恢复。

因此，新增生成步骤不能假设工作流根总是空目录，需要检查已有目标、采用稳妥的覆盖策略，尽量不破坏用户已改动的文件。对于需要整体一致的共享文件（例如 config 注册），先在内存里组装并校验完整内容再原子写入，比边循环边追加、最后一项失败导致半残安全得多。

`WorkflowBuilder._run()` 返回文本摘要：已知 `WorkflowBuildError` 保留原始错误码和消息，其余异常统一包成 `WORKFLOW-BUILD-TOOL-001`；成功后才输出 `completed` 及创建、跳过和复制计数。排障时对照工作区里的实际文件和 `.workflow/build_report.md`（若已生成）来看，避免把中途失败的部分写入误判为完整交付。

## 运行契约与示例目标

`runtime_contract` 把构建设计与生成的 Makefile 串起来，定义输入输出规范、示例目标和必需输入路径。`build_workflow()` 创建初始示例；当构建阶段传入 `input_example_manifest_path` 时，`WorkflowBuilder` 工具按 `copy_tree` 清单把真实样例复制到 `input/example/`。`make check_example` 只检查必需路径和 JSON 输入是否齐备，不跑完整业务流程。

接入新输入类型时，按顺序更新 runtime contract、input example manifest，再由 Builder 复制真实样例，最后让 Makefile 和 Checker 读取同一份清单。示例目标最好放真实有效的最小业务输入，用空 JSON 凑数只会让结构检查虚过。

## 可观察性与阶段耗时

流程进度建议直接写进 report 或实现计划，不要只打印在 TUI 上。长阶段排障时，往往需要查当前处理到哪个 spec、最近写了什么文件、检查返回码是多少以及队列还剩几项。批量生成前先记下总数和已完成 id，触发上下文压缩后就能接着进度往下走，不必重新通读整个工作流。

做性能优化时不要删掉最终的综合检查，重点是砍掉重复的全量检查、减少无关文件读取，并对没有共享写入的任务做并行。优化效果建议用不同业务横向对比阶段失败次数、工具调用次数、上下文压缩次数以及最终产物质量。

## 主工作流 24 个阶段逐步说明

以下阶段顺序来自根 `config.yaml`。阶段 00 创建实现计划，之后每个阶段通过 `WorkflowPlanAppender` 追加一条记录；24 个阶段全部挂载了 `living_plan_update_check`。调整某个阶段时，同步核对 config、对应 `guide_doc/stages/`、实现计划标记、reference/output 和 Checker 参数。

### 第一组：需求与中心设计

| 步骤 | 主要目的 | 关键产物与检查 | 二次开发注意事项 |
| --- | --- | --- | --- |
| `00 extract_requirements_and_plan` | 把用户 `guide.md` 和样例输入转为规范化需求、输入示例 manifest 与完整实现计划。这里决定后续工具、Checker、文档、环境和迁移目标，计划详细度要求高于用户原文。 | 输出 `requirements_manifest.yaml`、`input_example_manifest.yaml`、`workflow_implementation_plan.md`；由 requirements、input example、implementation plan 和 living plan Checker 共同检查。 | 新增需求字段时同步 manifest schema、最小示例、首阶段 GuideDoc、Checker 和控制台解析。不要把后阶段才能确认的实现细节提前写成用户需求。 |
| `01 design_workflow_build_config` | 形成唯一中心 `workflow_build.yaml`，把目录、公开/内部文件、runtime contract、工具、业务 Checker、GuideDoc、环境和 acceptance 组织为可生成的设计。 | 输出中心 build config 和本阶段计划记录；`WorkflowBuildConfigChecker` 与初始需求覆盖检查验证结构和需求映射。 | 修改中心 schema 影响面较大，需要同步 Builder、四类 generator、设计编辑器和 delivery contract。reference 只写当前已存在的具体文件。 |

阶段 00 的重点是立住后续阶段不再随意推翻的唯一事实来源。如果需要新增知识库、许可证或配置类型，先在这里把交付规范定清楚。阶段 01 再把需求拆成生成器能读懂的字段；加顶层字段前先看看现有的 `workflow_spec`、`runtime_contract` 或 `acceptance` 能不能直接表达，避免 spec 越堆越臃肿。

### 第二组：初始骨架与 Tool 冒烟闭环

| 步骤 | 主要目的 | 关键工具与检查 | 二次开发注意事项 |
| --- | --- | --- | --- |
| `02 build_initial_template` | 使用 `WorkflowBuilder` 一次创建工作流骨架、环境设施、内部 Checker、中心业务 Checker spec/fixture 和最小公开文件。 | `WorkflowBuildOutputChecker` 检查 21 类初始输出，requirement coverage 防止骨架漏掉用户必需交付物。 | 修改 Builder 模板分派、固定目录或环境文件时更新本阶段 output 清单和构建回归。不要把本该由骨架固定生成的文件推到后阶段再补。 |
| `03 verify_tool_generation_loop` | 用 `run_command_tool` 验证内置 Tool 的生成、注册、测试和 generation state，先打通循环再生成业务 Tool。 | 使用 `WorkflowToolGenerator`；`WorkflowToolGenerationChecker` 检查 spec、源码、注册和测试闭环。 | 新增 Tool 模板或覆盖策略先在这里用小 fixture 验证。共享注册和 generation state 串行更新。 |
| `04 design_smoke_business_tool_spec` | 从用户业务工具中选择最小但有代表性的 smoke Tool，设计真实参数、输出、错误和测试 spec。 | 输出 smoke tool spec 和计划记录；`WorkflowGeneratedToolChecker` 此时重点验证 spec 质量。 | 选择的 Tool 尽量覆盖关键库或输入格式，但别太复杂以免卡住整条母流程。修改选择规则时同步更新 smoke baseline 语义。 |
| `05 implement_smoke_business_tool` | 通过 `WorkflowToolGenerator` 生成并注册骨架，再在已生成文件中补齐业务实现。 | `WorkflowGeneratedToolChecker` 检查源码、注册、`basic_test` 和 Make 检查。 | 先生成再补齐源码；新增 renderer 时核对生成后的文件与实际调用。 |
| `06 strengthen_smoke_business_tool_tests` | 增加第二个边界夹具和 `edge_case_test`，保留原 `basic_test`。 | 更新 spec、夹具和 generation state；`workflow_generated_tool_strengthened_check` 检查两个测试和夹具。 | 重新生成用 `create_only` 保留已实现源码；扩展测试不要改写已冻结的用例。 |
| `07 initialize_smoke_workflow` | 把最小工作流配置、setup、Makefile 和运行目标整合起来，运行环境预检并建立可启动 smoke workflow。 | 使用 `WorkflowEnvironmentPreflight`、必要 Tool 生成和 `ChildWorkflowSupervisor`；minimal init 与 environment setup Checker 验证。 | 这里衔接生成与运行环境。新增 Make 目标、环境变量或代理策略要同步改 Builder 模板、schema、GuideDoc 和环境回归。 |
| `08 verify_generated_tools_through_mcp` | 从 UCAgent 实际 MCP/adapter 边界调用生成 Tool。 | 先运行 `make test_mcp` 和 `make check`，写入 `wfgen/mcp_baseline_evidence.yaml` 并追加规划，再调用 `Check`。 | `WorkflowMCPToolIntegrationChecker` 会复测 MCP；修改 adapter、`--ex-tools` 或 MCP 参数后留存新的调用证据。 |
| `09 freeze_smoke_baseline` | 将已经通过的最小工具、配置、测试和环境作为后续生成的基线。 | 更新 `wfgen/requirements_manifest.yaml` 和计划；`smoke_manifest_check` 核对基线。 | 只登记已经验证通过的内容，别把还没验证的业务工具提前塞进基线。 |

这一组按“先验证生成器 → 生成一个业务 Tool → 从真实边界调通”逐步推进。二次开发时不要把 03、05、08 揉成一个难以定位错误的大阶段，也不要给每个 Tool 复制整套 smoke 阶段——其余工具留给后面的批量阶段处理。

### 第三组：完整配置与全部业务 Tool

| 步骤 | 主要目的 | 关键工具与检查 | 二次开发注意事项 |
| --- | --- | --- | --- |
| `10 design_complete_runtime_configs` | 根据中心 spec 设计最终默认流程、增量流程及可选评估配置，明确所有变量、阶段、GuideDoc 和 Checker 注入。 | 输出 config specs 与计划记录；本阶段主要由 living plan 保证设计追加。 | 增加 config 类型时先更新 requirements 和 workflow build schema，不要恢复已废弃的 default/empty 配置。 |
| `11 generate_complete_runtime_configs` | 使用 `WorkflowConfigGenerator` 生成真实 YAML，并通过 `WorkflowArtifactInspector` 自审 placeholder、路径、reference 时序和注册。 | 输出 `config.yaml`、`config/inc.yaml` 等及审计；`WorkflowRuntimeConfigAuditChecker` 阻止未知变量和错误引用。 | 修改 placeholder 规则、阶段注入或 file contract 时，同步更新 config generator 的生成前和生成后校验。 |
| `12 design_all_business_tool_specs` | 按 `requirements_manifest.required_tools` 为所有业务 Tool 准备 spec 和测试，保留已冻结的 smoke 用例。 | 输出 `.workflow/tool_specs/<name>.yaml`、测试夹具和计划记录。 | 正向、边界和失败测试贴合工具的实际职责。依赖的持久输入夹具放在 `.workflow/tool_tests/cases/`。 |
| `13 generate_all_business_tools` | 按依赖顺序逐个用 `WorkflowToolGenerator` 生成并注册，再补齐骨架的业务实现。 | 输出工具源码、注册与 generation state。 | 使用 `create_only` 保留已实现的工具。共享 config/state 串行更新。 |
| `14 run_full_tool_test_suite` | 对所有工具运行 spec、静态 import、direct cases 和 MCP 集成，形成全量测试报告。 | 输出工具测试汇总；`full_mcp_tool_integration_check` 检查是否覆盖了全部工具而非只测 smoke Tool。 | 修改测试 runner 时保留单工具定位信息和总返回码。别每生成一个文件就跑一次全套测试。 |

阶段 10–11 把配置设计与 YAML 生成、自审拆开；阶段 12–14 同理，先备齐 Tool spec 队列，再逐个生成和实现，最后集中跑全量检查。哪怕新业务只有一个 Tool，也按这套阶段顺序验证即可，不必额外造空壳文件凑数。

### 第四组：文档、依赖和可复用模板

| 步骤 | 主要目的 | 关键工具与检查 | 二次开发注意事项 |
| --- | --- | --- | --- |
| `15 design_all_document_specs` | 规划全部 GuideDoc、用户 docs、开发者源码分析和依赖说明，建立文档 spec。 | 输出 GuideDoc spec 集；`WorkflowGuideDocSpecChecker` 验证章节、路径、长度和覆盖。 | 新增文档类型时更新 guidedoc schema、生成器和文档回归。FAQ 只沉淀跨业务验证过的经验。 |
| `16 generate_all_documentation_and_dependencies` | 使用 `WorkflowGuideDocGenerator` 生成 GuideDoc 和用户文档，同时完成 requirements/system dependency 声明。 | 输出 GuideDoc、docs、requirements；Generated GuideDoc、User Docs 和 Dependency Checker 分别检查。 | 用户文档与 Agent GuideDoc 分开注册。开发者文档基于最终真实源码分析，不要照抄计划模板。 |
| `17 generate_all_reusable_templates` | 按 `requirements_manifest.required_templates` 写用户可复制的输入模板；清单为空时在计划记录无需生成。 | 输出需求规定的模板文件和计划记录。 | 模板只展示用户提供的原始输入，不要把 Builder 内部渲染标识符或运行派生字段混成用户输入。 |

### 第五组：发布完整性与最终需求覆盖

| 步骤 | 主要目的 | 关键产物与检查 | 二次开发注意事项 |
| --- | --- | --- | --- |
| `18 complete_readme_and_makefile` | 汇总最终命令、输入输出、环境、测试和 tmux 目标，确保文档与 Makefile 反映实际交付。 | 更新 README、`docs/01快速启动.md`、Makefile 和计划，保留环境配置区块。 | 修改生成 Makefile target 时同步更新 README、QuickStart、环境 schema 和 acceptance。 |
| `19 mark_feature_complete` | 在组件齐全且确定性检查通过后标记功能完成。 | 更新 `requirements_manifest.yaml` 的 `milestones.feature_complete` 和计划；`release_ready` 仍为 `false`。 | 完成状态以实际文件和测试为准，新增交付类别及时加入覆盖检查。 |
| `20 verify_final_requirement_coverage` | 将最终 workflow 文件、工具、Checker、配置和文档重新映射回每条用户需求。 | 独立预检通过后设置 `milestones.release_ready: true`，再调用 `Check`；`WorkflowRequirementCoverageChecker` 的 `final` 模式检查三个里程碑。 | `Check` 通过后才进入迁移验收，完整业务运行另行评估。 |

### 第六组：清理、迁移与外部验证

| 步骤 | 主要目的 | 关键工具与检查 | 二次开发注意事项 |
| --- | --- | --- | --- |
| `21 clean_release_candidate` | 清理生成目录中的临时文件，保留公开交付物和固定夹具。 | 先运行 `make check`，清理后用只读 `WorkflowArtifactInspector(action='release_tree')` 核对 `acceptance_rules.yaml`，在计划记录结果。 | 若复跑检查产生新文件，清理后再核对发布树。保留外层报告、用户输入和增量历史。 |
| `22 prepare_and_verify_migration_packages` | 构建完整/部分迁移包及 manifest，验证包内路径、依赖和内容。 | 用 `WorkflowCommandRunner` 执行 `make package` 与 `make check_package`；`WorkflowMigrationPackageChecker` 验证生成包。 | 部分包不包含 Tool/Checker；完整包覆盖环境、文档、示例和安装器。 |
| `23 verify_migrated_release` | 在临时部署目录验证 full 和 partial 包；两种都执行 `make check_example`，full 还执行 `make check`。 | `final_migration_package_check` 启用部署测试，验证安装、路径与测试并记录交付路径。 | 验证时不依赖原工作区的绝对路径。包内容有问题则回到阶段 22 修复。 |

## 如何二次开发一个阶段

1. 在根 `config.yaml` 中确认阶段职责、位置和 `name`，并核对 Checker 的 `name` 与 `clss`。
2. 修改或新增对应 `guide_doc/stages/<index>_<name>.md`，给出工具、Checker 和最小格式。
3. 若阶段产生新的中心文件，更新 wfgen schema、设计编辑器和实现计划标记。
4. 在 `reference_files` 中只列阶段开始前存在的文件，在 `output_files` 中只列本阶段实际写入的文件。
5. 注册合适的 Checker；新 Checker 走 [Checker 简介](03_checkers.md) 描述的生成和回归路径。
6. 更新 living plan 规则，保证本阶段只追加自己的 block。
7. 增加配置/GuideDoc/阶段回归，并在一个全新业务工作区验证。

新增阶段后顺手检查前后阶段有没有重复读取文档，以及工作能否并入已有阶段。删除阶段时记得同步清理 Checker alias、GuideDoc、计划标记、reference 和回归测试，并在新工作区验证调整后的阶段顺序。

## 继续阅读

阶段通过 UCTool 执行确定性操作，请继续阅读 [Tool 简介](02_tools.md)，查看母工作流完整工具清单、注册上下文和修改联动。
