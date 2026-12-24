
# Workflow Builder 母工作流二次开发总述

本组文档面向需要对 `examples/workflow_builder/` 母工作流进行二次开发的工程师，重点说明如何修改母流程阶段、生成器、评估控制、增量部署、控制台和交付规范。文中提到的生成工作流、业务 Tool、业务 Checker 和 GuideDoc 都是母工作流代码的输出产物，用来说明某次母代码修改会影响哪些生成结果。

## 二次开发目标

阅读本组文档后，你可以根据需求或缺陷定位到母工作流中的修改入口，理清模块接口与调用关系，保持数据规范一致，并补齐确定性回归测试后再用独立业务验证生成效果。生成失败可能源自用户需求、母阶段描述、GuideDoc、生成器、Checker、UCAgent 运行时或外部服务；先定位责任模块再改母代码，避免通过修改 UCAgent 核心或手工修补单次子产物来绕过问题。

日常启动步骤请参考 Usage 文档。本文聚焦二次开发直接关心的工程细节：阶段由哪个 YAML 定义、工具由哪个 UCTool 暴露、核心函数如何落盘、哪些 schema 与回归测试需要同步更新，以及如何让修复覆盖后续所有新生成的业务工作流。

## 阅读顺序

1. [工作流程简介](01_workflow.md)：理解构建、评估、增量和控制台的数据流。
2. [Tool 简介](02_tools.md)：理解工具注册、调用、返回结构和写入边界。
3. [Checker 简介](03_checkers.md)：理解阶段验收、参数注入和证据语义。
4. [指导文档简介](04_guide_docs.md)：理解 GuideDoc 模板、阶段 FAQ 和最小示例。
5. [评估与增量控制](05_evaluation_and_incremental_control.md)：理解审批、候选、部署和版本历史。
6. [测试与回归](06_testing.md)：确定修改后需要运行哪些确定性检查。
7. [工作流产物二次开发指南](07_generated_workflow_development.md)：理解生成子工作流的组件、所有权、扩展顺序与回流母生成器的判断标准。

## 母工作流修改入口

二次开发通常有四类修改入口：调整流程行为改 `config.yaml`、`inc.yaml`、`eval_*.yaml` 及其 `guide_doc/`；扩展产物生成能力改 `tools/workflow_builder/` 和四个 generator；调整评估、审批、部署或 UI 改 `tools/workflow_evaluation_control/`；调整运行与环境入口改根 Makefile 与 setup。先确定入口再读对应源码，不要直接去改某个历史 `workspace_x/workflow/`。

## 主要源码区域

| 区域 | 责任 |
| --- | --- |
| `tools/workflow_builder/` | 读取构建设计、创建骨架、环境设施、配置和内联 Checker |
| `tools/workflow_tool_generator/` | 按 tool spec 生成并注册工具 |
| `tools/workflow_checker_generator/` | 生成 Checker 源码、fixture 和注册信息 |
| `tools/workflow_config_generator/` | 生成主配置和增量配置，注入阶段规范 |
| `tools/workflow_guidedoc_generator/` | 生成并注册 GuideDoc |
| `tools/workflow_evaluation_control/` | 结构化报告、审批、增量 run、部署历史和控制台 |
| `guide_doc/` | 母工作流各阶段执行规则、FAQ 和评估规则 |
| `regression/` | 不依赖模型的协议、边界和回归测试 |

## 开发边界

- 将修改收敛在 `examples/workflow_builder/` 内的母工作流中，不要改动 UCAgent 核心来绕过生成器问题。
- 不要把具体业务的文件名写进通用 GuideDoc，除非作为明确标注的示例。
- 新增工具或 Checker 时，同步更新 spec、注册信息、测试、配置和生成文档。
- `reference_files` 与 `output_files` 只列具体文件，不列目录；引用文件在该阶段执行前需要已存在。
- 临时脚本、外层评估中间证据和增量候选放在工作区 `tmp/`；正式评估报告放进 `eval/`；用户维护的专业知识放在 `res/`。生成工作流的固定测试夹具和测试日志按其自身目录规范存放。
- 长文档采用索引和按需读取策略，避免每轮让 Agent 全文读取所有资料。

## 修改前的问题陈述

动工前建议写清可观察症状、最小复现命令、失败阶段、Checker 报错、相关产物和预期行为。遇到性能问题时，顺便记录阶段开始时间、实际工具调用、产物时间戳是否变化以及是否触发上下文压缩，便于区分真实计算、模型等待和空转。

## 完成定义

完成开发修改后，请核对实现与文档是否一致、跑通相关回归测试、确认生成器产物满足新规范，并在生成工作流根目录运行 `make check`。做独立业务验证时，应让子工作流自主跑出业务运行结果。

## 从命令到源码的入口地图

根 Makefile 的 `run`、`run_eval_*` 和 `run_inc` 都在业务构建工作区中启动 UCAgent，分别加载 Workflow Builder 根目录的 `config.yaml`、评估配置和 `inc.yaml`。这些 YAML 将 `applications` 设为空列表 `applications: []`，通过 `ex_tools` 注册本例工具。Makefile 负责准备工作区、复制公共输入、设置 `PYTHONPATH` 并传递 TUI/loop 参数；主 `run` 还会启动历史权限守护。母工作流默认用 `OUT=wfgen` 保存中间规格快照，避免把包含历史目录的工作区根直接当作快照来源。构建、评估和增量入口都在工作区根下使用初次构建创建的 `workflow/`。

关键入口可以按下表定位：

| 用户动作 | Make 入口 | Python 入口 | 主要持久化结果 |
| --- | --- | --- | --- |
| 生成业务工作流 | `run` | `workflow_builder.core.build_workflow` 及各 UCTool | `wfgen/`、`workflow/` |
| 生成业务 Tool | 构建阶段内部调用 | `workflow_tool_generator.core.generate_tools_from_specs` | `workflow/tools/`、工具注册 |
| 生成业务 Checker | 构建阶段内部调用 | `workflow_checker_generator.core.generate_checkers_from_specs` | Checker、fixture、stage 注册 |
| 生成配置 | 构建阶段内部调用 | `workflow_config_generator.core.generate_config` | `workflow/config.yaml`、`workflow/config/inc.yaml` |
| 生成 GuideDoc | 构建阶段内部调用 | `workflow_guidedoc_generator.core.generate_guidedocs` | `workflow/guide_doc/`、注册 |
| 写评估报告 | `run_eval_*` | `StructuredJsonStore`、`json_store.mutate_document` | `eval/*.json` |
| 增量部署 | `run_inc` | `incremental.deploy_incremental_changes` | `workflow/`、`eval/applied_changes.json`、`tmp/inc_runs/<run_id>/history/` |
| 控制台 | `eval-ui` | `review_server.serve` | 通过 API 更新审批、建议和结构化设计 |

生成产物出错时，同样沿这张表向上排查：产物文件由哪个模板或 spec 生成、spec 由哪个母阶段写出、哪个 Checker 原本该更早拦截。只改最后生成文件里的某一行虽可能让当前工作区过关，但下一次生成新业务时问题仍会复现。

## 核心数据对象代码分析

源码位置：`tools/workflow_builder/core.py`，符号 `WorkflowBuildError` 与 `BuildReport`。

```python
class WorkflowBuildError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message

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

这两个类型界定了生成器的错误和结果返回方式。`WorkflowBuildError` 用稳定错误码区分“配置无法解析”“路径越界”“Checker 生成失败”等情况，`WorkflowBuilder` 工具会把错误码和消息作为文本返回。新增校验规则时，请选用与责任域一致的错误码前缀，并让一个错误码对应一类明确的修复动作。

`BuildReport` 记录单次生成操作的变更清单，而不是最终业务报告。`created_files` 与 `skipped_files` 用来判断 overwrite 策略是否按预期生效，`warnings` 记录不阻断构建但需要排查的问题。新增生成步骤时，要在文件写入成功后把实际写入路径追加到 report，否则即使 UCTool 返回成功，Agent 和回归测试也无法确认实际生成了哪些文件；同时注意不要在写入前预先登记成功。

## 环境配置调用分析

Workflow Builder 根目录的 `setup.py` 只生成 `.workflow_builder/local.mk`。Makefile 会在默认变量定义之前可选加载它，使保存的值成为本机默认值，而命令行传入的 `make WS=...` 仍保持最高优先级。这套配置管的是“如何启动母工作流”，包含 UCAgent 源码、虚拟环境、默认工作区、MCP/控制台端口以及可选代理。

生成业务工作流里的 `workflow/setup.py` 来自 `tools/workflow_builder/core.py` 中的 `WORKFLOW_ENVIRONMENT_SETUP` 模板。它读取业务工作流自身的 `config/environment.schema.yaml`，保存到 `.workflow/local/environment.yaml`，并更新生成产物 Makefile 与 `ucagent_setup.sh` 的受控区块。两者名字相同，但状态目录、schema 和修改目标完全独立。文档、测试和报错信息里请加上“Workflow Builder 根 setup”或“生成工作流 setup”加以区分。

修改环境配置时主要关注三类风险：Make 的变量优先级是否被破坏、敏感值是否被写入可提交文件、配置失败时是否残留半截受控区块。改动后建议覆盖首次写入、重复执行、dry-run、非法输入、命令行覆盖和原子替换这几类测试。

源码位置：根 `Makefile`，本地配置加载入口。

```make
WORKFLOW_BUILDER_DIR := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
LOCAL_CONFIG ?= $(WORKFLOW_BUILDER_DIR)/.workflow_builder/local.mk
-include $(LOCAL_CONFIG)

UCAGENT_HOME ?= $(abspath $(WORKFLOW_BUILDER_DIR)/../..)
WS ?= $(WORKFLOW_BUILDER_HOME)/workspace
```

这里先算出 Makefile 自身所在目录，而不依赖调用者的 cwd，因此从业务工作区执行 `make -f ...` 也能找到本地配置。`-include` 允许首次运行时文件尚不存在；配置文件中的普通赋值会覆盖后面的 `?=` 默认值，同时 GNU Make 会保持命令行变量的最高优先级。调整这段顺序会直接影响跨工作区启动，改完后需要用无配置、有配置和命令行覆盖三种 dry-run 场景验证。

## 数据所有权与写入边界

`input/` 存放用户原始需求，构建阶段读取其中内容并复制样例；`wfgen/` 保存中心设计，构建阶段按职责更新设计文件并追加实现计划记录；`workflow/` 是生成的业务工作流；`eval/` 通过结构化接口更新；`res/` 存放用户维护的专业知识；`tmp/` 保存临时案例、增量候选和历史版本。评估过程只读不改被评对象，增量部署则按批准范围更新 `workflow/`。

开发新工具前先划定读写边界。评估命令在 `workflow/` 内执行检查，把临时证据写到外层 `tmp/`，不改写正式交付文件；候选 stager 只将指定的正式文件复制到当前 attempt；deployer 校验批准来源和逐文件映射后，才替换正式文件。把这些步骤揉进同一个文件工具会破坏审批、审计和回滚链条。

## 一次缺陷的完整定位示例

假设生成的 `config.yaml` 在第一阶段引用了不存在的 `{INPUT}`，正确做法不是手工把它改成绝对路径，而是按链条往上定位：首先查看生成工作区的 `wfgen/workflow_build.yaml`，确认变量是否已在 runtime contract 或模板覆盖中声明；接着检查 `workflow_config_generator.core._find_unknown_runtime_placeholders()` 和 `_inject_planned_stage_contracts()` 是否遗漏了拦截；再确认母阶段 GuideDoc 是否要求生成后自审；最后给 config generator 补一个包含未定义占位符的负向 fixture。

这样修完之后，未来任何未知占位符都会在生成阶段直接报错并给出具体字段位置，当前工作区也能通过重跑相应阶段或走增量流程拿到新配置。验收时除了确保 YAML 可解析，还要跑通 config generator 回归、delivery contract、实际 `make check` 以及新业务构建。关键在于修复出错的机制和缺失的防线，而不仅是改掉某个历史工作区里的一行字符串。

## 契约变更评审

修改公开 spec 字段时，同步更新 schema、最小示例、生成器、控制台、Checker 和回归测试，让各方使用同一格式。可选字段给出明确默认值，非法输入报错时指出具体字段和修复方式。旧工作区的产物按新规范重新生成，或在批准范围内走增量更新。

评审时重点核对输入 schema、生成文件、配置注册、用户与开发文档、错误码、回归 fixture 和增量流程。改动行数少也可能牵连很广，比如调整 `reference_files` 的路径规则就会同时影响 config 生成、UCAgent 引用追踪、评估和控制台解析。

## 扩展点汇总

本系统优先通过中心 schema、模板 renderer、UCTool 包装、结构化存储 API 和控制台 editor schema 进行扩展。新增能力时尽量选最贴合职责的扩展点：业务渲染放进对应生成器，跨组件校验放进中心校验，人工审批走评估控制，避免把各类逻辑都堆进 `tools/workflow_builder/core.py` 或零散 shell 脚本。
