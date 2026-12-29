# 生成工作流产物二次开发指南

本篇面向两类开发者：一类需要在 Workflow Builder 生成子工作流之后继续增强某个具体业务；另一类需要判断手头的改动是否应该回流到 Workflow Builder 母工作流。文中“产物根”指业务构建工作区下的 `workflow/`，“母根”指 `examples/workflow_builder/`。

生成出来的工作流可以独立运行、检查和迁移，也支持按需扩展。改动时请保持输入输出规范、Tool/Checker 注册、GuideDoc 指导、Make 目标以及评估/增量能力之间的联动。如果只改某一个 Python 文件却忘了同步 spec、测试和文档，当前手工运行也许能过，但后续增量维护会失去依据。

## 二次开发目标

产物二次开发旨在为已经生成的特定业务增减或调整能力，同时保住可运行、可检查、可评估、可回滚和可迁移这五项基本特性。常见工作包括：新增业务 Tool、给已有 Tool 增加格式或算法、增删阶段或调整阶段输入输出、补充能验证新需求的 Checker、扩充业务知识库、GuideDoc 或用户文档，以及配置外部系统依赖。

需要避开的几种做法：通过修改 UCAgent 核心来绕过业务 config 错误；为了过 Checker 而手工伪造报告；直接覆写结构化的 `eval/*.json`；把临时脚本散落在 `wfgen/`、产物根或源码目录里；以及把单个业务的特殊逻辑直接塞进母生成器。

## 母工作流修改入口

如果同一类问题在多个无关业务里反复出现，或者根因出在 Workflow Builder 的通用模板、schema、路径规则、生成状态、评估控制或阶段指导，就应该回到母根修改。对应入口包括 `tools/workflow_builder/core.py`、`tools/workflow_tool_generator/core.py`、`tools/workflow_checker_generator/core.py`、`tools/workflow_config_generator/core.py`、`tools/workflow_guidedoc_generator/core.py`、`tools/workflow_evaluation_control/` 与 `guide_doc/`。

相反，如果改动只服务于单个业务的算法、字段、专业知识、文体、页面视觉规则、音频策略或专用外部工具，就留在产物根里。想让未来同类业务也能复用时，先把通用能力抽象进母 workflow spec 能描述的模板或规格；等协议和算法在多个业务中趋于稳定后，再沉淀为母模板。

## 产物根的组件和数据所有权

不同业务可以按需增设目录，但标准产物通常划分为以下几个责任区。动手前先读一遍产物 README 和 `docs/02输入输出.md`——子工作流往往还会把 `input/<TARGET>/` 细分为需求、源数据、专业知识和可选资源。

| 产物组件 | 所有权与作用 | 修改时的主要联动 |
| --- | --- | --- |
| `config.yaml` | 主运行阶段、任务、reference/output、Tool、Checker 和 GuideDoc 注册 | 保留 `applications: []`，避免加载默认单测工作流；核对阶段顺序、引用路径、参数签名和运行检查。 |
| `config/inc.yaml` 或同等增量配置 | 业务内容的续写/更新流程，不同于 Workflow Builder 外层的 `inc.yaml` | 业务状态、版本、输入规范、Checker 和用户文档。 |
| `tools/` | 业务 Python Tool、共享运行库和 `tools/mcp_adapters.py` | tool spec、`config.yaml` 的 `tools.GeneratedTools`、Makefile 的 `--ex-tools`、fixture/tests、requirements、GuideDoc 和 `docs/04开发者文档-tools.md`。 |
| `checkers/` | 业务不变量、输出完整性和阶段验收 | checker spec、配置中的 `stage[].checker`、args、fixture/tests、GuideDoc 和 `docs/05开发者文档-checkers.md`。 |
| `.workflow/` | 生成器 spec、fixture、生成状态和确定性测试支撑，属于可维护元数据 | 修改真实源码时同步中心 spec 和 state 策略，避免下次 generator 运行误覆盖或跳过。 |
| `guide_doc/` | 子 Agent 的阶段操作指导、业务约束和失败恢复 | `template_overwrite.guide_docs`、Tool/Checker 真实签名、输入输出与业务知识索引。 |
| `docs/` | 人类用户和后续开发者文档 | README 目录、快速启动、输入输出、阶段检查、Tool/Checker 真实源码分析。 |
| `knowledge_base/` 或业务知识目录 | 工作流交付的通用业务知识，可由 Agent 按索引读取 | 索引、来源/许可、版本、GuideDoc 读取策略和相关 Checker；避免把全库塞进每个阶段。 |
| `Makefile`、`setup.py`、`ucagent_setup.sh`、`requirements.txt` | 运行入口、跨系统配置、受控环境更新和依赖安装 | 环境 schema、变量优先级、Make help/check/test/migration、非 Python 安装注释和 eval_env。 |
| `input/<TARGET>/` | 业务用户每次运行提供的数据、需求与可选专业知识 | `TARGET` 不能为空，只允许 ASCII 字母、数字和下划线；样例为 `input/example/`，Tool 不反向修改用户输入。 |
| `output/` | 业务运行结果和结构化中间产物 | output 规范、原子写入、哈希/可解析验证、Checker 和清理策略。 |
| `tmp/` | 产物内的临时脚本、调试和缓存目录 | 固定 fixture 放 `.workflow/*_tests/cases/`；外层增量候选与归档位于构建工作区的 `tmp/`。 |

## Builder 生成边界的代码分析

母工作流的 `tools/workflow_builder/core.py` 用 `BuildReport` 记录生成过程，并通过安全路径函数约束输出目标。产物二次开发不需要把这些母类抄进子工作流，但需要明白生成状态为什么区分 `created`、`skipped` 和 `warnings`：

```python
@dataclass
class BuildReport:
    workflow_name: str = ""
    version: str = ""
    root_path: str = ""
    build_config_path: str = ""
    created_dirs: list[str] = field(default_factory=list)
    created_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
```

Builder 依据 `root.overwrite` 判断是否跳过已有文件，Tool 生成器则依据 `existing_policy` 保护源码（见[生成状态与覆盖策略](02_tools.md#生成状态与覆盖策略)）。修改 spec 后，先对照当前源码与生成状态并备份旧版，再决定直接改源码还是走受控增量部署；注意不要误删 `.workflow/`，否则会丢掉 spec、fixture 和生成基线。

## Tool 产物的扩展步骤

动手改工具前，先在 `.workflow/tool_specs/` 查清接口和用例。业务代码写在 `entry.file` 里，而母工作流里的 `WorkflowToolGenerator` 的 `from_spec` 只负责生成骨架。修改已有工具时同步更新 spec、实现和测试（若走外层增量流程则在受控候选中改动）；新增工具则先按 spec 生成骨架，再补齐业务逻辑与注册。

Tool 尽量返回结构化结果，避免后续阶段去解析终端文本：

```python
return {
    "ok": True,
    "data": {"artifact": "output/result.json", "records": record_count},
    "errors": [],
    "warnings": warnings,
    "meta": {"tool": self.__class__.__name__, "schema_version": 1},
}
```

增删参数时，同步更新 Python 方法、`inputs`、动态 MCP 参数、config 注册、GuideDoc 调用示例和正反 fixture；增删输出时，同步输出 schema、下游引用、Checker 和文档。引入第三方 Python 库同步写进 `requirements.txt`；引入 Verilator、FFmpeg、LibreOffice 等非 Python 工具时，在 `requirements.txt` 中用注释写明适用平台的安装命令、版本验证方式以及缺失时的降级行为。

Tool 的写入路径限制在明确的 `output/state/tmp` 根目录内，先 `resolve()` 再验归属。涉及网络抓素材时，把域名白名单、协议、响应大小、MIME、重定向、许可记录和缓存全部落成可检查的规范，不要实现成一个来者不拒的任意 URL 下载器。

## Checker 产物的扩展步骤

新增 Checker 应聚焦可验证的具体条件，例如“输出 JSON 可解析、所有必需记录带有稳定 ID、且错误总数与摘要一致”。在 `do_check()` 的 docstring 中写明检查对象和通过条件，确保 `stage[].checker` 里的 `clss` 和 `args` 与实际入口和签名匹配；文件参数统一传工作区相对路径。

检查方法建议返回 `(passed, evidence)`，并在 evidence 中给出错误码、目标路径、失败字段/规则和少量上下文，方便区分文件缺失、不可解析、结构错误、业务语义错误以及 Checker 自身异常。每条规则至少配一个正向 fixture 和一个只破坏该规则的负向 fixture，防止无条件 `return True` 的空壳过关。

改完 Checker 别忘了核对所在阶段的产物时序：后三个阶段才会生成的文件，当前阶段 Checker 不能拿它当必填输入。比较路径前先做规范化，避免 `.//workflow/a` 与 `workflow/a` 因字面差异误判。`reference` 和 `output` 依然只列具体文件；只有 Checker 构造函数明确支持目录遍历时才可传入目录参数，这不会改变阶段本身的文件列表要求。

## config 与阶段的扩展步骤

新增 stage 前，先列清输入文件、输出文件、调用工具、通过 Checker、指导文档和失败恢复步骤。任务描述的说明文字用中文，类名、字段、命令和文件路径保留原文。如果一个新阶段只是“再认识一遍”“再写一份 spec”或“再查一次”，并没有产出新状态、新产物或独立验收证据，往往并入已有阶段更合适。

阶段引用需要做闭环检查：
- `reference` 文件来自用户输入或严格前序阶段的显式输出；
- `output` 是具体文件，不用目录代表未知结果；
- Tool 和 Checker 注册类可正常 import，且 `args` 一致；
- GuideDoc 文件存在，且只注入当前必需的文档；
- 所有 `{NAME}` 占位符都有明确定义、默认值或启动参数来源。

修改 config 后，至少跑通 YAML 解析、未知占位符、引用可达性、目录文件规范、Tool/Checker import 和 Make dry-run。随后挑一份最小业务输入实际跑一遍相关阶段，别等完整流程跑了几十分钟才发现第一个 reference 就不存在。

## GuideDoc、docs 与知识库的扩展步骤

三类面向不同读者的文档各司其职：
- GuideDoc 面向执行子工作流的 Agent，写清阶段目标、具体输入输出、工具参数、检查条件、最小可通过结构、常见完整示例和失败恢复；
- 用户 docs 面向人类使用者，介绍快速启动、输入输出、各阶段含义和 Checker 作用；
- 开发者 docs 为每个 Tool 和 Checker 引用真实业务源码，说明参数、核心算法、写入边界、错误处理、注册与测试。

知识库用来放子工作流本身依赖的通用专业知识，用户每次额外补充的项目资料仍放到输入或约定的 resources 目录。知识库需带索引，标清主题、适用范围、来源、许可、版本和关联文件，让 Agent 先查索引再按当前任务读取对应条目，避免在每个阶段开头重读全库而在上下文压缩后陷入空转。

## 环境、Makefile 与 setup 的扩展步骤

在生成工作流根目录运行 `make configure` 和 `make configure-check`。`setup.py` 会读取 `config/environment.schema.yaml`，通过 `--config` 或 `--set` 接收本机值，把非敏感项写入 `.workflow/local/environment.yaml`，并更新 Makefile 与 `ucagent_setup.sh` 的受控区块。生成的 Make 变量采用 `?=`，允许命令行或外层环境变量覆盖；外层的 `.workflow_builder/local.mk` 只服务于母流程，不作用于子工作流。

接入新的外部命令时，同步更新 environment schema、setup 提示与校验、requirements 注释、Make 变量/目标、Tool 白名单、Checker 安装探测、QuickStart 以及 eval_env。外部命令统一用参数数组调用，设好 cwd、timeout 和输出上限，不把用户输入拼进 shell。同一个业务要并行生成多个互不重叠的独立产物时，可对不相交的写集并行；config、注册表、共享 state 和汇总报告仍由串行步骤统一提交。

## 评估与增量交付的兼容

产物二次开发后，先在产物根执行 `make check` 和 `make check_example`（`make test_tools` 已包含在 `make check` 中，也可单独拿来排障）；需要验真 MCP 调用时运行 `make test_mcp`。

当产物仍位于构建工作区根的 `workflow/` 下时，可以从外层母根带相同的 `WS` 运行 `make run_eval_tools`、`make run_eval_checkers`、`make run_eval_flow` 或 `make run_eval_env`。需要走增量修复时，先批准 finding 或 suggestion，再跑 `make run_inc`——候选由 `IncrementalChangeDeployer` 按批准范围部署，最终检查在正式 `workflow/` 上执行。

如果人工直接改过正式产物，记得检查 generation state、spec、回归和历史哈希是否还能对上，不要篡改旧哈希来掩盖差异。部署备份保存在外层 `tmp/inc_runs/<run_id>/history/`，恢复备份保存在 `tmp/inc_runs/<restore_id>/history/`；长期源码版本控制仍建议用 Git 等独立工具。

## 一次产物二次开发的完整顺序

1. 激活 UCAgent 虚拟环境并进入生成的 `workflow/` 根目录。首次在本机使用时先跑 `make configure` 确认路径；`make configure-check` 通过后跑一遍 `make check` 留存基线，再通读 README、输入输出文档、目标阶段 GuideDoc 和相关 Tool/Checker 开发文档。
2. 写清需求 id、当前行为、预期行为、输入输出、不变量、波及组件、最小正反样例和验收命令。
3. 判断改动只属于当前产物，还是暴露了母模板/生成器的通用缺陷；如果两边都要动，先修母机制并补回归，再通过增量流程修复历史产物。
4. 按“中心 spec/manifest → Tool、Checker、config、GuideDoc、docs 和 requirements”的顺序修改；临时测试数据放 `tmp/`，正式 fixture 放规范指定的测试目录。
5. 按“语法 → 单元/fixture → Tool direct/MCP → Checker 正反 → config 闭包 → 文档 → `make check`”逐层验证；哪一层失败先修哪一层，避免在状态未变时反复重跑同一条耗时命令。
6. 运行对应评估并审查报告，高风险项确保有具体证据；若走增量部署，核对每个 approval 都有 change mapping、旧版备份、新哈希和正式回归结果。
7. 更新产物的版本、变更说明和迁移包，并在新的临时根目录跑通配置与检查，确认不依赖开发机上的绝对路径。

## 失败、回滚与回归策略

语法、直接调用、Checker 反例和引用检查失败都要留下具体证据。部署后正式 `make check` 若在批准范围内失败，从当前正式文件起新 attempt 修复后重部署；如果超出批准范围或受外部依赖阻断，记录失败/阻塞状态和命令回执即可，该终止分支不会自动回滚旧版，需要显式恢复时见[评估与增量控制](05_evaluation_and_incremental_control.md#恢复与删除历史)。

产物级回归建议至少覆盖：全部 Python 源码编译；YAML/JSON 解析与 schema 校验；每个 Tool 的正常、边界、失败、路径和重复运行；每个 Checker 的 import、args、正例和单错负例；阶段引用闭包；GuideDoc 与真实签名一致性；Make dry-run/check；setup 首次、重复、非法值和命令行覆盖；迁移到新根后的最小运行。外部依赖未安装时明确标出 skip/unavailable，避免伪装成通过。

## 完成定义

生成工作流的一次二次开发，在同时满足下面条件后算交付完成：
- 用户需求有稳定 id 和追踪映射；
- spec、源码、config、GuideDoc 和 docs 保持一致；
- Tool 既能直接调用，也能通过 UCAgent 实际调通；
- Checker 的正反证据有效；
- `make check` 对正式产物返回 0；
- 旧版可恢复；
- 评估中没有未处理的阻断问题；
- 迁移到新目录不依赖原机器绝对路径。

如果这次改动解决了一个通用的母机制缺陷，别忘了在 Workflow Builder 母根补上确定性回归，并同步更新对应的 `guide_doc/` 和本组开发者文档，让修复覆盖所有后续新生成的业务工作流。

## 继续阅读

需要回到母工作流修改具体组件时，从[工作流程简介](01_workflow.md)定位阶段，再按需阅读 [Tool 简介](02_tools.md)、[Checker 简介](03_checkers.md)、[指导文档简介](04_guide_docs.md)、[评估与增量控制](05_evaluation_and_incremental_control.md) 和[测试与回归](06_testing.md)。