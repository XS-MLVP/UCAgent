
# RTL2Spec 接口、工具与 Checker

**下游应用通常只需从 `rtl2spec` 导入以下三个函数。** 只读验证计划、反查引用或核对两版交付物时，直接用 [DVSpec 接口](../../DVSpec/docs/api.md)，不需要原始工程。

| Python 接口 | 何时调用、需要什么 | 结果与副作用 |
| --- | --- | --- |
| [`generate_documents()`](#generate) | 首次生成：启动 YAML、RTL 工程、可选初始规格。复用：启动 YAML 和已有正式目录。 | 返回文档目录的绝对 `Path`。`run` 启动文档任务；`reuse` 只检查并导出。 |
| [`revise_documents()`](#revision) | 任意阶段发现问题：提交旧包、[DVSpec 修订请求](../../DVSpec/docs/api.md#revision)、原始输入和反馈证据。 | 启动独立任务，返回待审结果、差异和受影响的 TP。默认不发布，显式批准后才写入新目录。 |
| [`publish_revision()`](#publish) | 已复核待审结果：提交同一旧包、请求、完整待审结果、新目录和复核意见。 | 重新核验后发布新版和 `revision.yaml`，返回 `delivery.status=published`。不重跑 Agent，不覆盖旧包。 |

| 其他入口 | 名称 | 用途 |
| --- | --- | --- |
| [命令行](#launch) | `rtl2spec`、[`rtl2spec fmagent`](#fmagent) | 创建配置、生成或复用文档；管理 FM-Agent 环境。 |
| [UCAgent 工作流](#workflows) | `--application`、Web Launch | 选择通用 RTL、香山及其 FM-Agent 变体，或给其他应用加载工具与 Checker。 |
| [UCAgent / MCP 工具](#command) | `RTL2SpecCommand` | 在当前任务里执行一个 `action`，如采证、渲染或验收。不启动整套流程。 |
| [阶段 Checker](#checkers) | `RTL2SpecModelChecker`、`RTL2SpecGenericArtifactsChecker`、`RTL2SpecArtifactsChecker` | 有源码与采证记录时，检查模型、计划和索引，或检查到指定阶段。 |
| [专用阶段 Checker](#workflow-checkers) | `RTL2SpecInitialSpecChecker`、`RTL2SpecFMAgentPrepareChecker`、`RTL2SpecFMAgentExportChecker`、`RTL2SpecFMAgentAnalysisChecker` | 确认初始规格盘点，或准备、导出、分析 FM-Agent 资料。会写入任务文件。 |
| [可选 Skill](#skills) | `interface-transactions`、`behavior-to-checks`、`evidence-figures` | 辅助分析事务、设计检查和绘图。 |
| [Python 工作区检查](#validation) | `run_model()`、`validate()` | 在已有任务目录复查模型及验收结果，不启动 Agent。 |
| [Python 交付](#delivery)与[分步修订](#manual-revision) | `delivery_files()`、`DocumentRevision` | 核对和复制正式文档，或自行安排修订、复核与发布。 |
| [维护命令与分步函数](#maintenance) | `rtl2spec.runtime`、`rtl2spec.model_workflow`、`rtl2spec.repository` 等 | 调试单步操作，维护采证工作区，检查仓库资源。 |

安装见 [README](../README.md#安装)，完整案例见[首次生成](integration.md#generate)和[提交修订](integration.md#revise)。RTL2Spec 不执行硬件验证，也不控制调用方在哪个阶段恢复。

<a id="launch"></a>

## 1. 生成或复用整套文档

### 命令行

在已安装命令的环境使用 `rtl2spec`，或用 `python -m rtl2spec.launch` 加相同参数。先选一个模板，再按 [输入示例](../README.md#示例一通用-rtlexample-genericblock)准备项目、核对配置和后端，最后启动。

| 调用示例 | 用途与结果 |
| --- | --- |
| `rtl2spec --help` | 查看启动选项。 |
| `rtl2spec --init generic --config rtl2spec.yaml` | 创建通用 RTL 任务模板。 |
| `rtl2spec --init xiangshan --config xs.yaml` | 创建香山源码任务模板。 |
| `rtl2spec --init xiangshan-fmagent-analysis --config analysis.yaml` | 创建香山层次化采证与 FM-Agent 分析模板。 |
| `rtl2spec --config rtl2spec.yaml` | 按文件运行或复用；开启导出时，成功后打印 `RTL2Spec documents:` 及目录。 |

`--init` 只创建文件，不覆盖已有配置。省略 `--config` 时用当前目录的 `rtl2spec.yaml`。`rtl2spec.workspace` 和 `rtl2spec.source` 相对 YAML 所在目录解析，`rtl2spec.output` 相对实际任务目录，默认 `outputs`。`module` 是顶层模块名，`workflow` 见[工作流表](#workflows)。其余字段见[启动配置](reference.md#启动配置)。

<a id="generate"></a>

### Python：生成或复用文档

直接在 UCAgent 源码环境中调用时，先用 `load_plugin` 定位插件；已能直接导入两个包时可省略加载步骤。**同步调用要用返回的绝对路径**，新任务可能位于编号目录。

```python
from pathlib import Path
from ucagent.core.plugins import load_plugin

load_plugin("dvspec")
load_plugin("rtl2spec")
from rtl2spec import generate_documents
from dvspec.package import load_package

directory = generate_documents(Path("rtl2spec.yaml"))
base = load_package(directory, "GenericBlock", "Generic")
print(directory, base.sha256, len(base.model.testpoints))
```

`rtl2spec.generate_documents(config_file: str | Path, *, specifications: list[str | Path | dict] | None = None) -> Path` 接受启动 YAML 的路径。可选 `specifications` 传工作区相对路径或 `{path, kind}` 记录的列表，与 YAML 的 `rtl2spec.specifications` 二选一，仅用于 `run`。用途、编码和不可读输入处理见[初始规格](reference.md#initial-specifications)。以下组合中，`run` 和 `export_docs: true` 为默认值。

| `rtl2spec.mode` | `export_docs` | Python 成功返回 | CLI 行为 |
| --- | --- | --- | --- |
| `run` | `true` | `<workspace>/<DUT>_Doc/` | 等待本次文档任务通过验收，导出并打印目录 |
| `run` | `false` | `<实际任务目录>/<output>/` | 进入 UCAgent 交互流程，不做轻量导出 |
| `reuse` | `true` | `<workspace>/<DUT>_Doc/` | 检查并导出 `source`，不启动 Agent，不复查当前 RTL |

例如把已有正式文档交给另一个工作区，保存下列配置为 `reuse.yaml`，执行 `rtl2spec --config reuse.yaml` 或 `generate_documents("reuse.yaml")`。`source` 必须直接包含四个核心文件，不能传 ZIP 或单份 Markdown。`reuse` 不接受 `export_docs: false`。

```yaml
rtl2spec:
  workspace: ./handoff
  module: GenericBlock
  workflow: generic-design-document
  mode: reuse
  source: ./saved/GenericBlock_Doc
  export_docs: true
```

调用失败不要读取旧目录。CLI 检查退出码；Python 处理 `OSError`、`ValueError`、配置解析错误及任务异常，尤其是 `subprocess.CalledProcessError`。仅凭目录存在不能判断本次任务完成。

| `rtl2spec.launch` 启动辅助接口 | 用途与结果 |
| --- | --- |
| `read_settings(config_file: Path)` | 返回 `(原始配置字典, LaunchSettings)`，检查启动字段，不启动任务。不要把完整配置写入日志。 |
| `settings.workspace_path(config_file)` | 对 `LaunchSettings` 解析工作区绝对路径。 |
| `build_command(config_file: Path)` | 构造 `run` 任务的 UCAgent 参数列表，不执行、不导出。指定初始规格时会创建任务并写入快照。 |
| `generation_command(config_file: Path, *, prepare: bool, specifications=None)` | 返回 `(任务目录, 应用:工作流, 参数列表)`。`prepare=True` 或选了初始规格时可预先分配任务，不运行命令。 |

<a id="workflows"></a>

## 2. 选择 UCAgent 工作流

`ucagent --list-apps` 查看可用应用；`ucagent --validate-plugin dvspec` 和 `ucagent --validate-plugin rtl2spec` 分别检查依赖插件与应用。Python 可用 `rtl2spec.plugin.get_plugin()` 查看描述符中的 `workflows`、`checkers` 和 `tool_factories`。

| `--application` 取值 | 启动 YAML 的 `rtl2spec.workflow` | 输入与区别 |
| --- | --- | --- |
| `rtl2spec:generic-design-document` | `generic-design-document` | `inputs/<DUT>/` 下的 Verilog/SystemVerilog；`fmagent.enabled: false` |
| `rtl2spec:generic-design-document-fmagent` | `generic-design-document` | 相同输入，采证前准备 FM-Agent 规格；`fmagent.enabled: true` |
| `rtl2spec:xiangshan-design-document` | `xiangshan-design-document` | `third_party/XiangShan/` 的完整工程与配置类；`fmagent.enabled: false` |
| `rtl2spec:xiangshan-design-document-fmagent` | `xiangshan-design-document` | 采证前准备香山规格；`fmagent.enabled: true`，单独选择裸应用 `rtl2spec` 时默认使用 |
| `rtl2spec:xiangshan-fmagent-analysis` | `xiangshan-fmagent-analysis` | 先层次化采证，再做模块分析。要求启用 FM-Agent 且 `submodule: .`；不导出 `specs/` |

- **通过启动器**：`workflow` 只接受表中间列的三个名称。普通任务由 `fmagent.enabled` 选择变体，默认开启。`fmagent.mode: reuse` 只复用 FM-Agent 材料，与整包复用不同。
- **直接选择应用**：例如 `ucagent ./task GenericBlock --application rtl2spec:generic-design-document --source ./generic-spec-workspace --output outputs`。`--source` 指向已准备好 `inputs/GenericBlock/` 的输入根目录。直接启动不执行启动器的轻量导出。显式配置的 `fmagent.enabled` 必须与所选工作流一致。
- **其他应用只借用工具或 Checker**：在唯一显式的 `--application 应用ID:工作流名` 之外追加 `--application rtl2spec`。这不会执行第二个工作流。需要整套文档时另开独立任务，不要向已有验证输出目录采证。
- **Web Launch**：只开放两个通用工作流。选择主 RTL 和实际依赖，按需附带 `rtl2spec.json`、参考资料和独立的运行配置。上传资料不会触发[初始规格盘点](reference.md#initial-specifications)，需要独立盘点时用启动器或 Python 接口。香山流程需要保留原工程及 Git 信息。

<a id="skills"></a>

### 工作流附带的可选 Skill

这些是供 Agent 阅读的操作指南，不是工具名或验收条件。关闭 Skill 时仍可按工作流和 `guide_doc` 完成任务。

| 任务中的 Skill ID | 适用阶段与用途 |
| --- | --- |
| [`ext/rtl2spec/interface-transactions`](../src/rtl2spec/skills/interface-transactions/SKILL.md) | 采证：识别接口两端，区分请求、接受与结果消费的时刻。 |
| [`ext/rtl2spec/behavior-to-checks`](../src/rtl2spec/skills/behavior-to-checks/SKILL.md) | 建模：从设计行为提取判据，选择采样时刻和覆盖条件。 |
| [`ext/rtl2spec/evidence-figures`](../src/rtl2spec/skills/evidence-figures/SKILL.md) | 写设计正文：按证据选择边界图、数据通路图或时序图。 |

<a id="command"></a>

## 3. UCAgent / MCP 工具 `RTL2SpecCommand`

`RTL2SpecCommand` 是 RTL2Spec 唯一注册的工具。下表的名称都是它的 `action` 参数，不能作为独立工具调用。查标准用 DVSpec 的 [`ReadDVSpec`](../../DVSpec/docs/api.md#reader)；`Check`、`Complete` 是 UCAgent 的阶段操作。

任务需[加载 `rtl2spec`](#workflows)，使用工具白名单时放行 `RTL2SpecCommand`。框架通过 `rtl2spec.tools.create_tools(context)` 将工具绑定到当前任务。工作区、输出目录 `{OUT}` 和写权限不能用工具参数改写。每次提交一组 JSON，例如在干净的输出目录上预检通用 RTL：

```json
{"action": "generic_preflight", "module": "GenericBlock", "config": "Generic"}
```

`action`、`module` 必填。`config` 默认 `DefaultConfig`，香山填配置类名，通用任务请显式传实际标签。`module` 和 `config` 必须以英文字母或下划线开头，后续只允许英文字母、数字和下划线。按实际输入选择一列，只在对应操作中添加专用参数。两列共用 `knowledge`；`fill_ports` 和 `port_rules_file` 只在香山 FM-Agent 分析工作流中开放。

| 香山 `action` | 通用 `action` | 何时调用、额外参数和结果 |
| --- | --- | --- |
| `preflight` | `generic_preflight` | 在空输出目录诊断输入和环境；采证已含预检，不必重复。 |
| `evidence` | `generic_evidence` | 首次采证，要求空输出目录。生成或捕获 RTL，写入 `evidence/` 下的清单、端口和预处理视图。香山使用 `SYNTHESIS`，通用输入按编译配置记录源码映射。 |
| `related_sources` | `generic_related_sources` | 采证后登记已查阅的相关源码。香山传 `related_modules`，通用传 `related_files`；每次传需要保留的完整清单。 |
| `ports` | `generic_ports` | 从已验证证据生成 `evidence/ports.md` 草稿。`TODO` 表示分组、说明或时钟域待补。验收以设计附录和 `ports.csv` 为准，草稿不进专家包。 |
| `knowledge` | `knowledge` | 省略 `knowledge_id` 查目录；传一个主题、行为或场景 ID（最长 80 字符）查候选，不写模型。 |
| `instantiate` | `generic_instantiate` | 采证后必传 `operation`，把知识库规则映射到 DUT 端口，返回写作与检查建议，不写文档。 |
| `model_init` | `generic_model_init` | 模型缺失时创建 `<DUT>_model.yaml` 骨架。返回采证范围、提取状态及从赋值中识别的候选，仍需[填写模型](../src/rtl2spec/guide_doc/verification_model.md)。 |
| `model_render` | `generic_model_render` | 校验已填模型，生成计划和索引，返回 `views`、计数和 `planning`。不写正式设计正文，不覆盖手改视图。 |
| `scaffold` | `generic_scaffold` | 核对证据，补齐设计与质量报告草稿。返回新建和保留的路径，不覆盖已有编辑。 |
| `fill_ports` | 不提供 | 仅香山 FM-Agent **分析**工作流。按 `port_rules_file` 写端口明细；缺省读 `{OUT}/port_mapping.json`，自定义路径相对工作区。 |
| `metadata` | `generic_metadata` | 编辑后更新设计导航、事实和证据摘要，生成本地 SVG 并折叠图源。 |
| `validate` | `generic_validate` | 诊断草稿，对应 `phase=draft`。检查字段、端口、追溯、源码位置、签核声明、图注及图示依据。 |
| `review` | `generic_review` | 生成或更新 `semantic_review.json` 中的源码复核问题，需按证据逐项回答。模型变化时全部重审；局部改稿时按行为保留未受影响的答案。 |
| `lint` | `generic_lint` | 诊断复核结果，对应 `phase=review`。在草稿检查基础上核对复核答案、源码位置和摘要。 |
| `finalize` | `generic_finalize` | 执行最终验收，更新质量报告，写 `validation.json` 和 `<DUT>_ExpertReview.zip`。不发布修订版。 |

**生成和检查是两件事。** 例如 `generic_review` 生成问题，`generic_lint` 检查已填答案；`generic_finalize` 写验收记录，`phase=final` 复查已有记录。`action` 不接受 `check`、`revise` 或 `publish_revision`。正常操作顺序见[工作流参考](reference.md#插件工具)。

**按编号访问的 CSR**：不需要新增调用。`model_init`（通用流程用 `generic_` 前缀）识别到候选时返回 `extraction.csr`，含证据 `path`、前十个 `selectors`、候选组合数 `candidates` 和读回位段线索数 `field_hints`。新骨架预填候选，已有文件不会重写。按[建模指南](../src/rtl2spec/guide_doc/verification_model.md#盘点按编号访问的-csr)填写。`model_render` 和模型检查从当前证据重新计算，漏项、虚构编号、位段缺口或无计划且无理由的字段会阻止交付。`metadata` 同步设计附录。

自动识别针对香山 `CSR`、`NewCSR` 等寄存器组，以及通用 RTL 中如 `csr_addr` 的 12 位输入或内部信号。按展开后的整信号常量比较和普通 case 收集候选，沿直接端口连接去重。香山额外保存译码与读回的合并视图，不依赖 FM-Agent。命名不匹配、动态译码、隐式别名和间接访问可能超出识别范围，不能把候选数作为硬件寄存器总数。

### 专用参数示例

`related_modules` 为 1–64 个不重复的 Scala 类、对象或 trait 名。`related_files` 为 1–64 个不重复的 POSIX 路径，相对 `inputs/<DUT>/`，不含 `..`，不重复登记顶层 RTL。两者不能混用。例如已实际阅读 `inputs/GenericBlock/helper.sv` 时：

```json
{"action": "generic_related_sources", "module": "GenericBlock", "config": "Generic", "related_files": ["helper.sv"]}
```

调用 `instantiate` 时，`operation.kind` 可为 `enabled_register` 或 `ready_valid_sink`。`ports` 把角色映射到互不重复的真实端口；两者都有 `clock`、`reset`、`data`、`result`，前者另需 `enable`，后者另需 `valid`、`ready`、`commit`。`source` 选 `rtl`、`spec`、`conflict` 或 `unknown`，`basis` 为 1–500 字符的依据，`scenarios` 按适用场景选填 `allowed`、`forbidden` 或 `unknown`。例如对照 [GenericBlock 操作定义](../examples/GenericBlock/operation.json)：

```json
{
  "action": "generic_instantiate", "module": "GenericBlock", "config": "Generic",
  "operation": {
    "kind": "enabled_register", "source": "rtl",
    "ports": {"clock": "clock", "reset": "reset", "enable": "enable", "data": "data_in", "result": "data_out"},
    "basis": "GenericBlock.sv:11-16：同步复位优先，非复位沿按 enable 写入。",
    "scenarios": {"back_to_back": "allowed"}
  }
}
```

### 返回值

先看 `ok`。失败时读取 `error_code`、`error`、`next_action` 和可用的 `artifact`。`knowledge`、实例化和建模操作直接返回结构化字段；不要假设都有 `stdout`。子进程操作返回 `returncode`、`elapsed_seconds`、`stdout` 和 `stderr`，各流只保留末尾 12000 字节；截断时查原文件。建模结果还要检查 `extraction.status`，`failed` 不代表零候选。详见[运行字段](reference.md#runtime-fields)。

<a id="validation"></a>

## 4. 检查模型与完整采证工作区

### Python 检查

`root` 是实际任务根目录的绝对 `Path`，不是 `<DUT>_Doc/`。通用任务传 `generic=True`；普通香山保持默认；只有香山 FM-Agent 分析任务传 `analysis=True`。

```python
from pathlib import Path
from rtl2spec.model_workflow import run_model
from rtl2spec.validation import validate

root = Path("revision-work").resolve()
result = run_model(root, "GenericBlock", "Generic", "outputs", generic=True, action="check")
if not result["ok"]:
    raise ValueError(result["error"])
result = validate(root, "GenericBlock", "Generic", phase="final", generic=True)
if not result["ok"]:
    raise ValueError(f'{result["artifact"]}: {result["error"]}; {result["next_action"]}')
print(result["warnings"])
```

| 接口 | 用法与返回值 |
| --- | --- |
| `rtl2spec.model_workflow.run_model(root, module, config, output_dir, *, generic, action, analysis=False, preview=False)` | `init` 补缺失的模型骨架；`validate` 核对模型和证据；`render` 写计划及索引；`check` 只读核对模型和视图。返回含 `ok` 的字典。`preview=True` 只用于隔离预览，不用于正式交付。 |
| `rtl2spec.validation.validate(root, module, config, phase="final", *, generic=False, output_dir="outputs", check_acceptance_record=True, export_figures=False, analysis=False)` | 按阶段复算，返回 `ok`、`phase`、`warnings` 和相应检查结果。失败含诊断和 `error_count`。接收方保留验收记录检查，`export_figures` 与本次验收设置一致。 |

`phase` 从早到晚为 `evidence`（输入和证据）、`draft`（加模型、文档、图和质量报告）、`review`（加源码复核）、`final`（加验收记录和专家包）。Python `validate()` 默认复查 `final`，工具 `action=validate` 只查 `draft`。文档通过不等于硬件正确；计划缺口和候选状态见[检查结果说明](integration.md#checks)。

<a id="checkers"></a>

### 阶段 Checker：检查已有工作区

**只有 `<DUT>_Doc/` 时，请选 [DVSpec Checker](../../DVSpec/docs/api.md#checkers)。** 以下三种需要原始输入和本次采证目录。先加载 `rtl2spec`，再将 `checker` 写入目标阶段。`name` 是自定检查名，`clss` 是注册名，`args` 是参数。`Check` / `Complete` 会核对当前文件；阶段完成时还会记录耗时。只做离线复查可直接用上面的 Python 函数。

| `checker[].clss` | 什么时候用 | `args` 与对应 Python 检查 |
| --- | --- | --- |
| `RTL2SpecModelChecker` | 已生成 YAML、验证计划和索引，尚未写完设计正文。核对采证、来源、候选、模型引用和两份生成视图。 | 必填 `module`、`config`、`output_dir`、`kind`（`generic` 或 `xiangshan`）；`analysis` 默认 `false`。对应 `run_model(action="check")`，不传 `phase`。 |
| `RTL2SpecGenericArtifactsChecker` | 通用 RTL，按阶段检查输入、证据和文档。 | 必填 `module`；`config` 默认 `DefaultConfig`，请显式传实际标签；`output_dir` 默认 `outputs`，`phase` 默认 `final`。对应 `validate(generic=True)`。 |
| `RTL2SpecArtifactsChecker` | 香山工程，按阶段核对源码基线、生成的 RTL、证据和文档。 | 同上，`config` 用配置类名。普通香山用 `evidence_schema=2`（默认），层次化分析用 `4`。对应 `validate(generic=False)`，层次化分析另传 `analysis=True`。 |

例如，通用 RTL 已完成 `generic_finalize`，要在阶段结束前确认验收记录仍然有效：

```yaml
checker:
  - name: check_documents
    clss: RTL2SpecGenericArtifactsChecker
    args: {module: GenericBlock, config: Generic, output_dir: outputs, phase: final}
```

模型检查成功时可读 `views`、`planning` 和 `extraction`，失败码为 `RTL2SPEC_MODEL_INVALID`。修订任务由 `revise_documents()` 设置 `revision_sha256`（默认不设），进入建模阶段时先写入提案初稿；若模型摘要不符，返回 `RTL2SPEC_REVISION_MISMATCH`。普通任务不要设置该参数。

两种产物检查返回 `phase`、`warnings` 和相应阶段的检查结果。失败码为 `SPEC_ARTIFACT_INVALID`。按 `artifact` 定位文件，根据 `error` 和 `next_action` 修复后再检查。`error_count` 是问题总数，`observed` 最多列出 12 项。

<a id="workflow-checkers"></a>

### 专用阶段 Checker：盘点输入、准备或导出资料

以下四种由启动器或指定工作流安排，**不要作为只读检查插入下游阶段**。选择[初始规格](reference.md#initial-specifications)时先盘点原文。之后，普通 `-fmagent` 工作流先准备规格、采证后导出；`xiangshan-fmagent-analysis` 则先采证再分析，不执行规格导出。

| `checker[].clss` | 参数与执行时机 | 检查、写入与返回值 |
| --- | --- | --- |
| `RTL2SpecInitialSpecChecker` | 启动器提供必填的 `index_sha256`，在首阶段执行。 | 核对 `spec-review/intent.yaml` 与输入快照、来源位置。返回 `sources`、`skipped` 和前五个跳过路径 `examples`。仅 `Complete` 写入或核对 `spec-review/accepted.json`。不要求原文有固定格式、完整需求或可用判据。 |
| `RTL2SpecFMAgentPrepareChecker` | 必填 `module`、`kind`（`generic` 或 `xiangshan`），`output_dir=outputs`。进入准备阶段时执行。 | 运行或复用规格提取，迁移原生材料并登记参考文件。返回 `fmagent_state`、`fmagent_spec_count`。 |
| `RTL2SpecFMAgentExportChecker` | `args: {}`。准备、采证成功后，进入建模阶段时执行。 | 原样复制到 `{OUT}/specs/`，返回 `spec_count`、`output`。允许零份或空白规格，不评价内容。 |
| `RTL2SpecFMAgentAnalysisChecker` | 必填 `module`，`config=DefaultConfig`、`output_dir=outputs`。香山层次化采证后进入分析阶段时执行。 | 运行或复用分析，登记参考文件。返回 `fmagent_state`、`fmagent_analysis_count`、`fmagent_constraints_count`、`fmagent_domain_context_count`。 |

盘点失败（`RTL2SPEC_SPEC_INVENTORY`）时修正生成的盘点记录，不改原稿。原始输入变化要新建任务。

FM-Agent 的准备、导出和分析各只执行一次，反复 `Check` 不会重跑。诊断前缀 `FMAGENT_PREPARATION_`、`FMAGENT_EXPORT_`、`FMAGENT_ANALYSIS_` 分别指向这三步，后缀 `FAILED` 表示失败，`INCOMPLETE` 表示尚未完成。准备或分析失败可能在进入阶段时直接中止任务。保留已有文件，按[规格准备](reference.md#可选自动规格准备)或[模块分析](reference.md#香山-fm-agent-分析)说明处理。

<a id="delivery"></a>

## 5. 检查并导出已有文档

`rtl2spec.delivery.delivery_files(source, module, config=None, *, include_specs=True) -> Delivery` 读取正式目录，校验四份核心文件、行为编号及插图；若有验收或修订记录，还会核对相关摘要。它不会重新执行源码验收。香山 FM-Agent 分析包传 `include_specs=False`。

```python
from pathlib import Path
from rtl2spec.delivery import delivery_files

delivery = delivery_files(Path("saved/GenericBlock_Doc"), "GenericBlock", "Generic")
print(delivery.package.sha256, delivery.config, delivery.asset_hashes())
delivery.copy_to(Path("handoff/GenericBlock_Doc"))
```

`delivery.files` 是相对 `Path` 到文件字节的映射，`delivery.package` 是 DVSpec 的 `Package`，`delivery.config` 是实际配置标签。`asset_hashes()` 返回随包插图摘要。`copy_to(destination)` 先检查冲突再复制，返回 `None`；同名同内容保留，内容不同则拒绝覆盖。选择与来源、任务输出互不包含的目录。附件和命名规则见[轻量文档包导出](reference.md#轻量文档包导出)。

<a id="revision"></a>

## 6. 按反馈修订并发布新版

下游在任何阶段都可以提交有依据的修改，不必先跑测试。用 [DVSpec 请求格式](../../DVSpec/docs/api.md#revision)说明改什么、为什么改，调用 RTL2Spec 执行修订。**高层调用和分步操作二选一**，不需要先手工采证再启动高层任务。

### 高层接口

`revise_documents(*, source, request, workspace, destination=None, config_file=None, module=None, design=None, approve=None) -> dict` 同步启动独立任务，重新采证、修订正文、生成验证计划和索引、完成源码复核及文档验收。模型只允许包含请求指定的修改。以下示例从文件读取请求，直接构造请求见[修订示例](integration.md#revise)。

```python
from pathlib import Path
from dvspec.model_yaml import load_yaml_record
from dvspec.revision import Revision
from rtl2spec import revise_documents, publish_revision

source = Path("saved/GenericBlock_Doc").resolve()
request = Revision.model_validate(load_yaml_record(Path("request.yaml").read_text(encoding="utf-8")))
candidate = revise_documents(source=source, request=request, workspace="revision-work")
print(candidate["delivery"], candidate["impact"], candidate["affected_testpoints"])
```

| 参数 | 输入与约束 |
| --- | --- |
| `source`、`module` | 只读正式文档目录，不是 RTL 路径。默认从唯一的 `*_model.yaml` 识别模块；有多份时指定准确的 `module`。 |
| `request` | DVSpec `Revision` 对象，旧包摘要及非空反馈证据须匹配。只改正文时 `changes=[]`。 |
| `workspace` | 现有的独立管理目录，含同一基线的 `inputs/<DUT>/` 或 `third_party/XiangShan/` 及请求中相对该目录的证据文件。不要传已运行的单个任务目录。 |
| `config_file` | 可选启动 YAML，须为同模块、同来源类型和配置标签的 `run` 配置。旧包引用初始规格时，必须用它按原顺序提供原资料。可指定后端、FM-Agent、输出子目录和图册选项；管理目录以 `workspace` 为准，发布不走 `export_docs`。省略时按旧包选择通用 RTL 或普通香山流程，使用 UCAgent 默认后端、`outputs`，不启用 FM-Agent 或图册。 |
| `design` | 可选的完整 Markdown 正文字符串，作为改稿起点，不是文件路径。省略时从旧版正文开始。 |
| `destination` | 新版目录，父目录须存在，不能覆盖已有目录或放入原包、任务输出内。**仅传路径不代表批准发布。** 所有路径参数均接受 `str` 或 `Path`。 |
| `approve` | 可选回调，传入时必须同时指定 `destination`。回调收到候选结果的副本；复核后返回 `(reviewer, conclusion)` 立即重新核验并发布，返回 `None` 则保持待审。 |

<a id="publish"></a>

### 发布已复核的待审版

不传 `approve` 时返回 `delivery.status=ready_for_review`。复核人确认差异后，调用 `publish_revision(*, source, request, review, destination, reviewer, conclusion) -> dict`，使用同一原版、请求、完整待审结果和真实的复核人及单行结论，不再启动 Agent：

```python
published = publish_revision(source=source, request=request, review=candidate,
                             destination="GenericBlock-v2", reviewer=reviewer, conclusion=conclusion)
print(published["delivery"]["status"], published["delivery"]["directory"])
```

只有 `published` 表示新版可交付。任务未完成、证据或候选版变化、验收失败时抛出异常，不会覆盖旧版。待审结果可以保存为 JSON，延后发布时保留原目录和证据，只接受可信的本机结果。两种高层调用都返回 `task`，包含实际编号目录 `workspace`、反馈根目录 `feedback_root`、相对输出目录 `output_dir` 和 `generic`、`analysis`、`export_figures` 三个校验开关。`task` 和 `delivery` 都不写入 `revision.yaml`。详见[返回字段及影响示例](integration.md#result)。

<a id="manual-revision"></a>

### 分步接口

已有独立采证工作区且需要自行安排各阶段时，改用 `DocumentRevision`。沿用上例的 `source` 和 `request`，不执行 `revise_documents()`。这里 `revision-work/` 是已按同一基线完成采证的实际任务目录，不是管理目录。没有名为 `revise` 的工具操作。详见[分步示例](integration.md#manual-revision)。

```python
from rtl2spec.revisions import DocumentRevision

revision = DocumentRevision(source=source, module="GenericBlock", request=request,
                            workspace=Path("revision-work").resolve(), generic=True)
draft = revision.prepare()
print(draft.sha256)
```

| `rtl2spec.revisions` 接口 | 输入、结果与限制 |
| --- | --- |
| `DocumentRevision(source, module, request, workspace, output_dir="outputs", generic=False, analysis=False, export_figures=False, feedback_root=None)` | `source` 是旧版正式目录，`workspace` 是修订任务根目录，均为 `Path`。反馈证据路径相对 `workspace`，必须是非空普通文件且摘要匹配。输出不能与旧版重叠。三个开关与 `validate()` 一致。分步调用不传 `feedback_root`；高层接口用它核对管理目录的证据与任务副本。 |
| `revision.prepare(*, design=None)` | 应用整批修改，写入四份草稿，返回 DVSpec `Package`，不复制旧验收、插图或质量报告。只改验证安排可省略 `design`；设计规则改变或只改正文时传入**完整 Markdown 字符串**，不是路径或补丁。 |
| `revision.review()` | 本次最终验收通过后只读复查，返回字典，`delivery.status=ready_for_review`。它不会生成源码复核题，也不会发布。 |
| `revision.publish(destination, *, review_sha256, reviewer, conclusion)` | 用本次复核摘要、真实复核人及单行结论重新核对，发布到全新的 `Path` 目录并写 `revision.yaml`；父目录须存在。返回字典，`delivery.status=published`。 |

**准备草稿后不能直接发布。** 在同一修订工作区用 `generic_scaffold` 补骨架，填质量报告、核对图文，运行 `generic_metadata`、`generic_review`，逐项完成源码复核后运行 `generic_finalize`。香山去掉 `generic_` 前缀。只有验收成功后才执行：

```python
review = revision.review()
print(review["impact"]["scope"], review["affected_testpoints"], review["review_sha256"])
```

复核人确认差异后，再使用确认过的摘要发布。以下 `reviewer` 与 `conclusion` 由复核人提供，不要自动填入通过结论。

```python
from dvspec.package import load_package
from dvspec.revision import validate_revision

release = Path("GenericBlock-v2").resolve()
published = revision.publish(release, review_sha256=review["review_sha256"],
                             reviewer=reviewer, conclusion=conclusion)
original = load_package(revision.source, revision.module, "Generic", expected_sha256=request.base_sha256)
current = load_package(release, revision.module, "Generic", expected_sha256=published["package_sha256"])
record = validate_revision(original, current, release)
print(record.impact.scope, record.affected_testpoints)
```

`delivery.directory` 是本机目录，`package_sha256` 固定新包，`validation_sha256` 固定验收记录，`review_sha256` 固定本次复核。`impact.scope` 为 `targeted` 时按目标定位，为 `all` 时检查两版全部 TP。证据过期、摘要不符或目标目录已存在都会阻止发布。详见[返回字段及影响示例](integration.md#result)。

<a id="fmagent"></a>

## 7. FM-Agent 环境管理

这些命令管理运行环境，不生成 DUT 文档。可将 `rtl2spec fmagent` 换成 `python -m rtl2spec.fmagent`。`fetch`、`install` 会请求确认，非交互方式需明确传 `-y` 或 `--yes`。

| 调用示例 | 用途和可选参数 |
| --- | --- |
| `rtl2spec fmagent fetch --fmagent-root ./FM-Agent` | 获取或复用源码。可用 `--repo`、`--branch` 选择来源。 |
| `rtl2spec fmagent install --fmagent-root ./FM-Agent` | 运行原生安装脚本，使用源码目录下的 `.venv`。可加 `--with-dsh`、`--with-erlang`、`--with-chisel`。 |
| `rtl2spec fmagent bind --fmagent-root ./FM-Agent --fmagent-python ./FM-Agent/.venv/bin/python` | 保存本地源码与解释器路径，不安装依赖。 |
| `rtl2spec fmagent status` | 显示实际路径和本地检查结果；可指定 `--fmagent-root`、`--fmagent-python`。退出码 0 就绪、1 未就绪、2 参数或配置错误。 |

从应用源码目录执行 `bash scripts/install.sh --help` 查看组合安装入口。它默认安装本地插件，再获取、安装和绑定 FM-Agent；可用 `--skip-fetch`、`--skip-install`、`--skip-bind` 跳过相应步骤。规格准备会把项目的 `fm_agent/` 和已有 `.codegraph/` 迁至 `{OUT}-fmagent/`，不会自动搬回。使用前查阅[路径与副作用](reference.md#fm-agent-管理)。

<a id="maintenance"></a>

## 8. 开发者分步调用

### 命令行维护

下面是三个独立入口。第一条在**实际任务目录**中执行；第二条显式指定已有工作区；第三条必须在 **RTL2Spec 应用源码根目录**中执行，不检查 DUT。要求 Python 能直接导入插件。以退出码判断命令成败，不要假设所有命令都返回 JSON。

```bash
python -P -m rtl2spec.runtime generic_preflight --module GenericBlock --config Generic --output outputs
python -m rtl2spec.model_workflow check ./revision-work generic GenericBlock Generic --output outputs
python -m rtl2spec.repository
```

| 入口 | 参数和操作范围 |
| --- | --- |
| `python -P -m rtl2spec.runtime ACTION --module DUT` | 见[操作表](#command)的预检、采证、相关源码、端口、草稿、元数据、校验、复核及验收操作；不含知识库、实例化和模型操作。`--config` 是配置标签，不是启动 YAML。`--related-module` / `--related-file` 可重复，`fill_ports` 可用 `--port-rules-file`，最终验收可用 `--export-figures`。 |
| `python -P -m rtl2spec.runtime cache-check --module DUT --config DefaultConfig --rtl PATH` | 仅开发诊断：用实际 `split/<DUT>.sv` 的工作区相对路径核对香山编译缓存、来源及回执，不能当作 `RTL2SpecCommand` 操作。 |
| `python -m rtl2spec.model_workflow ACTION WORKSPACE KIND MODULE CONFIG` | `ACTION` 选 `init`、`validate`、`render`、`check`；`KIND` 选 `generic` 或 `xiangshan`。`--output` 默认 `outputs`，可选 `--analysis`、`--preview`，语义见 `run_model()`。输出 JSON。 |
| `python -m rtl2spec.repository` | 在应用源码环境检查 Markdown 链接、模板和必需资源，退出码 0 表示通过。 |

### 已有工作区的 Python 分步接口

以下函数用于需要自己编排单步操作的开发者。表中模块均以 `rtl2spec.` 开头，`root` 为实际任务根目录 `Path`。示例按通用 RTL 或普通香山给出；`output_dir` 未传时默认为 `"outputs"`。有写入的接口不能替代只读检查。

| 模块 | 调用示例 | 作用 |
| --- | --- | --- |
| `generic_evidence` | `generic_input_preflight(root, module)`、`generate_generic(root, module, config)` | 前者返回输入、编译和端口信息；后者将通用 RTL 证据写到空输出目录。 |
| `runtime` | `preflight_environment(root, module)`、`generate(root, module, config)` | 前者仅构造香山预检子进程的环境变量，不执行预检，也不要打印返回值。单独预检用工具 `preflight`；后者生成并捕获 RTL 证据。 |
| `generic_evidence` / `runtime` | `record_generic_related_sources(root, module, config, related_files)`、`record_related_sources(root, module, config, related_modules)` | 根据输入类型更新证据清单中的相关源文件。 |
| `generic_evidence` / `evidence` | `validate_generic_evidence(root, module, config)`、`validate_evidence(root, module, config, expected_schema=2)` | 重新校验证据，返回 `(manifest, ports)`；香山分析使用 `expected_schema=4`。 |
| `knowledge_mapping` | `instantiate(root, module, config, "outputs", generic=True, analysis=False, operation=operation)` | `operation` 同工具参数，返回候选字典。 |
| `documents` | `generate_port_scaffold(root, module, config, generic=True)`、`scaffold_documents(root, module, config, generic=True)` | 前者写端口草稿并返回路径；后者补齐设计与报告并返回结果字典。 |
| `documents` | `fill_port_table(root, module, config, port_rules_file=None)`、`update_metadata(root, module, config)` | 香山分析按映射写端口表；后者同步导航、插图与绑定，通用任务另传 `generic=True`。 |
| `review` | `prepare_review(root, module, config, generic=True)` | 准备源码复核问题。香山分析的 `analysis` 参数为分析设置对象，不是布尔值。 |
| `review` | `finalize(root, module, config, generic=True, export_figures=False)` | 实际执行最终验收并发布验收记录与专家包，返回检查结果；香山分析使用 `generic=False, analysis=True`。 |
| `review` | `validate_acceptance(root, module, config, "outputs")` | 检查已有验收记录与产物摘要，通过返回 `None`，不匹配抛异常。完整复查用 `validate()`。 |

阶段顺序与验收条件见[工作流参考](reference.md#工作流与验收)。一次函数调用成功不表示整个工作流已经完成。
