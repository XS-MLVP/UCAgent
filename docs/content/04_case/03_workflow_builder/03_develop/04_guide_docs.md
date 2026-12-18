# 母工作流 GuideDoc 与文档生成二次开发

本篇面向维护母工作流 `guide_doc/` 和 `tools/workflow_guidedoc_generator/` 的开发者，说明如何设计并修改阶段指导规范、公共 FAQ、用户文档生成与注册逻辑。

## 二次开发目标

典型工作包括新增母阶段 GuideDoc、调整语义章节规范、新增用户文档类型、修正正文有效长度算法、控制参考文档读取量、更新通用 FAQ 或调整 `guide_docs` 注册方式。修改完成后，应确认母 Agent 能读到正确的阶段指导，同时面向人类的用户文档不会被误注入各执行阶段。

## 母工作流修改入口

- 根 `guide_doc/`：母流程实际加载的公共指导和阶段指导。
- 根 `config.yaml`、评估/增量 YAML：GuideDoc 注册与阶段引用。
- `tools/workflow_guidedoc_generator/contract.py`：稳定的章节 ID 与操作说明标记。
- `tools/workflow_guidedoc_generator/core.py`：spec 校验、渲染、写入与注册。
- `tools/workflow_builder/core.py`：固定用户文档模板。
- `regression/`：GuideDoc、交付文档和详细度回归。

## 目录和生成方式

母工作流的公共指导放在根 `guide_doc/`，分阶段文档放在 `guide_doc/stages/`，常见问题也放在公共目录中供各阶段按需引用。业务 GuideDoc 的生成器实现在 `tools/workflow_guidedoc_generator/`，注册信息写入业务配置。

## 一个阶段文档应包含什么

- 阶段目标以及本阶段不处理的事项。
- 需要读取的具体参考文件及读取顺序。
- 工具名称、参数来源、输出格式和失败处理。
- 本阶段生成或更新的具体文件。
- Checker 名称、参数和各项检查的通过含义。
- 最小可通过版本，使用稳定占位符而非某个具体业务文件名。
- 一个贴近真实场景的常见示例。
- 常见失败、排查方法与修复顺序。
- 本阶段在实现计划中追加记录的格式。

最小示例只用来消除 YAML、JSON、Markdown 标记或注册格式上的歧义。只要存在正文长度要求，就在示例紧下方注明“该片段仅展示结构，正式内容应满足详细度要求”，避免 Agent 照抄简略版交差。

## FAQ 的定位

阶段 FAQ 沉淀的是跨业务验证过的稳定经验，随 Workflow Builder 保存在公共 `guide_doc/`，不会在每次业务运行后自动改写。只有确认问题具有普遍性，且成因与修复方法经过验证，才值得补充进 FAQ。

每条 FAQ 建议写清症状、真实原因、常见误区、正确处理和适用阶段。业务专有文件名只放在“示例”中，不能写进通用强制要求——比如某次业务曾生成过 `diag_checker.py`，不能因此要求所有后续工作流都创建这个文件。

## 读取成本控制

每个阶段直接引用简短聚焦的本阶段文档，不要把几百行的公共规范全量塞进每个 config 阶段。Agent 先读目录、摘要和最小示例，遇到具体问题再去查对应 FAQ 或开发文档。评估和增量阶段同样按预算读取，先建立可导航的索引视图，避免一上来全文扫描所有 docs。

## 修改方法

1. 先确认问题确实来自指导缺失，而非 Checker 实现有误。
2. 更新公共源文档和对应阶段引用。
3. 若格式规范有变化，同步更新最小示例、schema 和 Checker。
4. 排查文本中是否混入特定业务文件名、未来阶段文件或前后矛盾的步骤。
5. 运行 GuideDoc 生成回归与配置引用检查。

## 文档质量检查

与其在提示词里反复写“必须详细”，不如把字段名、数据流、工具参数、判定条件和失败恢复写实。合格的阶段描述应让一个首次接手的 Agent 也能直接照着执行，不用猜测文件名、模板名或输出路径。

## GuideDoc spec 与文档类型

GuideDoc 生成器同时处理阶段操作指导和最终用户文档，两类文档的规范各不相同：
- 阶段 GuideDoc 关注 `purpose`、`inputs`、`outputs`、`usage`、`execution`、`checks` 和 `failure_recovery`；
- 用户文档关注有效正文长度、启动命令、输入输出说明和开发维护信息。

新增文档类型时，先区分受众是 Agent 还是人类读者，再设计对应的章节规范，避免拿同一套标题模板机械套用所有文档。

spec 中需要明确 `title`、`output`、`document_type` 以及各章节的 `id`、`heading`、`content`。其中 `id` 表达章节语义，`heading` 可以本地化；阶段引用声明在工作流配置里，不写在文档 spec 内。

## 语义章节契约代码分析

源码位置：`tools/workflow_guidedoc_generator/contract.py`，符号 `REQUIRED_SECTION_IDS`、`LEGACY_HEADING_IDS` 和 `section_id()`。

```python
REQUIRED_SECTION_IDS = (
    "purpose", "inputs", "outputs", "usage",
    "execution", "checks", "failure_recovery",
)

def section_id(section):
    value = section.get("id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    heading = section.get("heading")
    return LEGACY_HEADING_IDS.get(heading, "") if isinstance(heading, str) else ""
```

显式 `id` 优先匹配，因此调整展示用的 `heading` 不会破坏校验；针对早期未写 `id` 的章节，代码保留了固定标题映射表，新 spec 建议一律写显式 `id`。增加新的必需章节时，同步修改 schema、示例、生成器和 Checker 回归。

`guide_doc` 默认开启 `operation_contract`。`REQUIRED_OPERATION_MARKERS` 会检查 `inputs`、`outputs`、`usage` 中的路径和命令标记，如 `input/<TARGET>/`、`input/example`、`output/`、`make check_example` 和 `make run`。关闭该选项只跳过这几个标记检查，七个必需章节依然要齐全；实际指导里仍应交代命令结果和失败恢复方式。

## spec 验证代码分析

源码位置：`tools/workflow_guidedoc_generator/core.py`，符号 `validate_guidedoc_specs()`。

验证器按以下步骤工作：
1. 用 `_safe()` 限制 spec 路径范围并读取 YAML mapping；
2. 核对 `output` 的目标目录前缀与扩展名是否符合 `document_type`；
3. 对 `guide_doc` 检查必需章节、重复章节和空内容；
4. 对指定 `user_doc` 额外检查标记文本与有效正文长度——`_effective_prose_length()` 会剥离围栏代码块，统计中英文和数字字符；
5. 在写入前再用 `_safe()` 解析实际输出路径。

这个校验顺序能保证不安全路径在读写前被拦住、非法结构不会继续拼成 Markdown、字数统计只衡量真实说明文字而不是 YAML 序列化文本或代码块。如果后续新增“源码分析”文档校验，应检查真实源码路径、代码围栏和分析章节，而不是靠代码块凑字数。

验证函数返回检查后的 spec 列表供生成阶段使用；生成器另读取原始 spec 字节计算来源哈希，字段渲染仍以校验后的对象为准。

## 文档生成与注册代码分析

源码位置：`tools/workflow_guidedoc_generator/core.py`，符号 `generate_guidedocs()`。

以下为省略实现细节的伪代码，完整实现见上述源码。

```text
specs = validate_guidedoc_specs(workflow_root, spec_paths)
for spec_path, spec in zip(spec_paths, specs):
    render title, GENERATED-FROM, SPEC-SHA256, and sections
    output = _safe(root, spec["output"])
    _write_text(root, output, rendered_markdown)
if update_config: append guide_doc outputs to config.yaml runtime_options.guide_docs
```

生成器会在文件头写入 `GENERATED-FROM` 与 `SPEC-SHA256`，方便 Checker 核对来源与产物。当 `update_config=True` 时，只把 `guide_doc` 的工作流相对路径追加到主 `config.yaml` 的 `runtime_options.guide_docs`，`user_doc` 不参与注册；阶段引用仍需单独核对配置。

批量生成采用“先全量校验 spec → 顺序写盘 → 更新配置”的流程。`_write_text()` 直接写文件，没有跨文件事务，若中途在路径解析、写入或注册环节失败，磁盘上可能留有部分文件，修完问题后核对已有文件再重新生成即可。

## 生成 GuideDoc 的操作说明示例

以下示例包含生成器所需的七个章节和默认操作标记；正式交付还应满足对应阶段的内容和详细度检查。

```yaml
title: 准备示例输入
output: guide_doc/stages/prepare.md
document_type: guide_doc
sections:
  - id: purpose
    heading: 目的
    content: 核对用户提供的原始输入，确认工作流可开始执行。
  - id: inputs
    heading: 输入
    content: 读取 input/<TARGET>/ 下运行契约要求的文件；input/example 是随包示例。
  - id: outputs
    heading: 输出
    content: 输入预检不生成业务结果；运行结果写入 output/。
  - id: usage
    heading: 使用方法
    content: 在工作流根运行 make check_example 核验 input/example，再执行 make run TARGET=example。其他目标用 input/<TARGET>/，结果在 output/。
  - id: execution
    heading: 执行步骤
    content: 按 README 完成本机配置，核对必需路径和 JSON，再运行示例。
  - id: checks
    heading: 检查
    content: make check_example 返回零，说明必需输入齐备且 JSON 可解析。
  - id: failure_recovery
    heading: 失败恢复
    content: 依据报错补齐确切文件或修正 JSON；通过示例检查后再执行工作流。
```

实际 GuideDoc 应列出当前业务的具体文件、工具参数和 Checker 判定，再用阶段 Checker 验证内容与注册。

## FAQ 的维护链路

阶段失败并拿到证据后，先把现场记录进实现计划当前阶段的“问题与处理”。流程收尾后再做归类：属于某个业务专有约束的，留在业务计划或业务 GuideDoc 里；属于生成器缺陷的，修源码并补回归；只有确认属于跨业务稳定误区，才沉淀到公共 FAQ。

一条有用的 FAQ 应包含症状、影响、确认步骤、根因、正确修复和错误做法。比如遇到“Checker 报未读取 `.//workflow/x`”，根因是路径未规范化，正确做法是修正路径规范化逻辑，而不是在文档里教后续 Agent 去模仿 `.//` 这种怪异写法。更新 FAQ 后顺手确认哪些阶段需要引用它，避免所有阶段默认加载全部 FAQ。

## 阅读预算与上下文设计

GuideDoc 用来降低 Agent 的决策成本。每个阶段直接引用短而完整的本阶段文档，共享的长规范通过索引和规则 ID 按需查阅；评估和增量流程先读目录、manifest 摘要和目标对象索引，再顺着 finding 去读对应源码。

任务描述里写“完整了解整个流程”往往会触发 Agent 全文扫描 tools、checkers、docs 和报告，压缩上下文后又重头再读一遍。更稳妥的写法是明确首轮最多读哪些索引、需要输出什么样的认知摘要，以及处理具体对象时允许展开哪些直接依赖。

## 二次开发案例：为母工作流增加阶段指导

假设要给业务工作流增加“素材许可证审查”阶段：先在中心 workflow spec 中声明输入（具体素材清单文件）、输出（许可证报告）、Tool（许可证元数据解析器）和 Checker（许可状态检查）。阶段 GuideDoc 则写清来源白名单、未知许可证处理、网络失败恢复以及报告证据格式；若新增的是母工作流阶段，则在母 `config.yaml` 中绑定 `guide_doc/stages/` 下的对应文件。

这几步要同步到位：只写 GuideDoc 不配阶段和 Checker，文档根本不会被触发；只加 config 阶段不配 GuideDoc，Agent 只能盲猜工具参数；而把整个 `docs/` 目录塞进参考文件，则会迅速撑爆阶段上下文。完整改动应同时覆盖 spec、工具、Checker、GuideDoc 注册、最小 fixture 和回归测试。

## 扩展点与测试

新增章节语义时，测试显式 id、旧 heading 映射、缺失章节、重复章节和未知 id。调整长度算法时，覆盖代码块、表格、链接及中英文正文。修改注册逻辑时，验证用户文档不会注入 Agent 配置、GuideDoc 可读、路径不逃逸且重复生成幂等。

最终业务验收除了看 checker return code，还要抽读生成的文档本身——结构合法但步骤和工具实际签名对不上，同样会影响子工作流运行。

## 横切 GuideDoc 完整索引

下表文件均位于母工作流 `guide_doc/`，属于母 Agent 的执行指导。修改前先在 YAML 中查清引用范围，避免无意把一篇长文档注入所有阶段。

| 文件 | 作用 | 二次开发联动 |
| --- | --- | --- |
| `workflow_build_guide.md` | 中心构建设计的总原则，说明需求到子工作流的转换责任 | requirements manifest、实施计划、Builder 骨架和 requirement coverage Checker。 |
| `workflow_build_yaml_guide.md` | `wfgen/workflow_build.yaml` 固定结构、最小可通过版本、常见示例与引用闭包 | config/checker/tool/guidedoc generator 对中心 spec 的读取和 `WorkflowBuildConfigChecker`。 |
| `tool_generation_guide.md` | tool spec、真实实现、生成状态、批量生成和测试策略 | `tools/workflow_tool_generator/`、Tool 生成 Checker、`eval_tools` 及子工作流 `docs/04`。 |
| `checker_generation_guide.md` | checker spec、docstring、正反 fixture、args 注册与误报防治 | `tools/workflow_checker_generator/`、Checker 生成 Checker、`eval_checkers` 及子工作流 `docs/05`。 |
| `config_generation_guide.md` | config/inc 阶段结构、具体文件 reference/output、字数要求和自审 | `tools/workflow_config_generator/`、runtime audit、`eval_flow` 和所有生成阶段规范。 |
| `guide_doc_generation_guide.md` | GuideDoc/user docs spec、section id、详细度、源码分析与注册边界 | `tools/workflow_guidedoc_generator/`、GuideDoc spec/generated/user docs Checker。 |
| `stage_check_guide.md` | 阶段结束前一次性检查、失败证据与修复次序 | 阶段 task 的 Check 命令和 living plan “问题与处理”；避免每生成一个文件就重跑整组检查。 |
| `makefile_architecture_guide.md` | 母 Makefile 变量优先级、run/eval/inc/UI 目标、loop/TUI/history 与工作区准备 | 根 Makefile、`setup.py`、QuickStart/Usage 命令和环境回归。 |
| `evaluation_contract.md` | 评估全家桶共享报告 schema、严重度、证据、写入与不修改被评对象的规范 | JSON store、评估 Checker、报告 UI 和 aggregate。 |
| `evaluation_execution.md` | 静态评估阅读预算、确定性命令、报告写入和防空转步骤 | EvaluationCommandRunner、StaticEvaluationAudit、全部 `eval_*.yaml`。 |
| `eval_tools.md` | 工具存在、UCTool 协议、注册、可调用性和用户需求覆盖的静态评估清单 | `eval_tools.yaml`、tool audit rule id、`eval/tools_report.json`。 |
| `eval_checkers.md` | Checker 存在、协议/docstring、args 注册、正反工作与业务充分性 | `eval_checkers.yaml`、checker audit rule id、`eval/checkers_report.json`。 |
| `eval_flow.md` | config/inc 语义、阶段衔接、引用可达、Checker 可实现性和 GuideDoc 合理性 | `eval_flow.yaml`、flow audit rule id、`eval/flow_report.json`。 |
| `eval_env.md` | Makefile、setup.py、`ucagent_setup.sh`、requirements、可移植性、权限和端口 | `eval_env.yaml`、environment audit rule id、`eval/env_report.json`。 |
| `eval_run.md` | 独立的完整业务运行评估，说明目标、超时、卡住证据和终止 | `eval_run.yaml`、`ChildWorkflowSupervisor`、`eval/run_report.json`。静态评估入口不启动完整子流程。 |
| `incremental_workflow_discovery.md` | inc 第一阶段的初步认知、索引优先和阅读预算 | `IncrementalContextInventory`、context report Checker；避免全文扫描导致连续压缩。 |
| `incremental_execution.md` | inc run/batch/attempt、候选复制、修改、检查、部署、回归和终止状态机 | `inc.yaml`、stager/deployer、incremental report、applied changes 和 history。 |
| `incremental_evaluation.md` | 批准新鲜度、修复范围、每条建议的验收证据与闭环 | approvals/suggestions、IncrementalApproval/Application/Regression Checker。 |

## 24 份阶段 GuideDoc 完整索引

`guide_doc/stages/README.md` 是阶段文档目录与共享结构说明。下列文件与主 `config.yaml` 的 24 个 stage 一一对应，文件名中的序号和 stage name 保持同步。

| 阶段 GuideDoc | 本阶段指导的主要目的 |
| --- | --- |
| `stages/00_extract_requirements_and_plan.md` | 读取用户 guide 和样例，生成 requirements manifest、input manifest 与详细实施计划，明确 Tool/Checker/docs 细化到可执行的程度。 |
| `stages/01_design_workflow_build_config.md` | 把需求转为中心 `workflow_build.yaml`，提前规划 stage、Tool、Checker、reference、GuideDoc 和测试。 |
| `stages/02_build_initial_template.md` | 调用 Builder 生成可检查的初始骨架，不越界代替后续业务实现。 |
| `stages/03_verify_tool_generation_loop.md` | 证明 tool generator 本身能从 spec 安全生成、保留/替换并返回证据。 |
| `stages/04_design_smoke_business_tool_spec.md` | 从需求选一个有代表性的业务 Tool，写完整 spec、真实源码方案和正反测试。 |
| `stages/05_implement_smoke_business_tool.md` | 通过生成器生成烟雾 Tool，验证实际实现和注册，不由监督者手工补产物。 |
| `stages/06_strengthen_smoke_business_tool_tests.md` | 增加边界、失败、路径和重复运行 fixture，防止只靠单一正例过关。 |
| `stages/07_initialize_smoke_workflow.md` | 用初始 config/Make/GuideDoc 把烟雾 Tool 组成最小可运行子流程。 |
| `stages/08_verify_generated_tools_through_mcp.md` | 从 UCAgent/MCP 加载路径调用工具，证明不是只能直接 import。 |
| `stages/09_freeze_smoke_baseline.md` | 保存烟雾基线的 spec、测试和证据，作为后续批量生成的可比较标准。 |
| `stages/10_design_complete_runtime_configs.md` | 设计全量 config/inc 阶段规范，自审 reference/output 可达、占位符、Tool/Checker 闭包。 |
| `stages/11_generate_complete_runtime_configs.md` | 用 config generator 生成全量配置，运行语法、路径、注册和运行规范审计。 |
| `stages/12_design_all_business_tool_specs.md` | 为所有需求能力设计工具 spec，明确真实算法、依赖、输出和测试映射。 |
| `stages/13_generate_all_business_tools.md` | 按依赖逐个生成和注册工具；保留已实现的源码并补齐其余骨架。 |
| `stages/14_run_full_tool_test_suite.md` | 一次性运行语法、direct、MCP、正反 fixture 和需求覆盖，修复后再重跑。 |
| `stages/15_design_all_document_specs.md` | 规划 GuideDoc、README、01–05、requirements 等文档的类型、章节、详细度和源码分析证据。 |
| `stages/16_generate_all_documentation_and_dependencies.md` | 批量生成文档和依赖，最后集中运行一次文档组检查，避免逐文件反复检查。 |
| `stages/17_generate_all_reusable_templates.md` | 仅为真正可复用的业务模式生成模板与案例，不强迫所有业务建立无意义模板。 |
| `stages/18_complete_readme_and_makefile.md` | 完成子工作流 README、Make 目标、环境入口与用户命令的一致性。 |
| `stages/19_mark_feature_complete.md` | 将 manifest 能力标记与真实产物证据对齐，有实际证据才标“已完成”。 |
| `stages/20_verify_final_requirement_coverage.md` | 从用户原始需求反向检查工具、Checker、阶段、文档与环境是否真正覆盖。 |
| `stages/21_clean_release_candidate.md` | 清理非交付临时文件，确保临时数据只在 `tmp/`，不删除用户输入、报告和必需历史。 |
| `stages/22_prepare_and_verify_migration_packages.md` | 生成迁移清单/包，校验相对路径、依赖、环境说明和包完整性。 |
| `stages/23_verify_migrated_release.md` | 在新临时根解包、配置并运行检查，确认不依赖构建机绝对路径。 |

## 新增或修改 GuideDoc 的标准流程

1. 先定位改动属于横切规范、评估/增量规范还是主阶段操作指导，并查询当前 YAML 引用范围。
2. 用具体文件、字段、Tool 参数、Checker 判定和失败证据写步骤；描述性文字用中文，类名/字段/命令保留原文。
3. 附上最小可通过结构和一个常见完整示例，并在旁边注明“最小示例不满足正文详细度/字数”，避免 Agent 照抄简略示例。
4. 只把跨业务稳定的通用故障写入对应 FAQ，写清症状、根因、确认步骤、正确修复和错误做法，不在每次业务运行中自动修改母 FAQ。
5. 同步更新 stage task、`guide_docs` 注册、对应 Checker、生成文档规则和文档回归，再用新业务验证 Agent 能否独立执行。

## 继续阅读

评估和增量 GuideDoc 背后还有 JSON 状态、审批新鲜度、候选部署与回滚机制。请继续阅读[评估与增量控制](05_evaluation_and_incremental_control.md)，确保自然语言指导与底层状态机保持一致。