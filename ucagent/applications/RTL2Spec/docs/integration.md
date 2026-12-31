
# RTL2Spec · 应用接入与修订接口

本页按接入步骤给出示例。按接口名查参数、返回值和用法，请看[接口参考](api.md)。

读取模型时按 [DVSpec 关联字段](../../DVSpec/src/dvspec/spec/Model/README.md#yaml-binding)逐项解析 `checked_ports` 和 `prerequisites`，不要把默认端口清单当成各场景实际判据。`reviews[].plans[]` 可以引用多项关联，按 `role` 区分直接比较、间接观察与仅作条件。随包报告和证据字段查 [DVSpec 交付字段速查](../../DVSpec/src/dvspec/spec/Extensions/delivery.md)，运行返回值查[工具参考](reference.md#runtime-fields)。

**生成或修订文档用 RTL2Spec；读取模型、查询关联、检查两版差异用 DVSpec。** 两者都不负责生成测试、迁移验证结果或恢复调用方的工作流。

| 当前手上有什么 | 需要什么 | 入口 |
| --- | --- | --- |
| RTL 或香山工程 | 首次生成并验收 | [命令行或 `generate_documents()`](#generate)，`mode: run` |
| 已有 RTL2Spec 产物 | 换目录交付，不重跑 | [复用](#reuse)，`mode: reuse` |
| 已交付的文档包 | 直接查 TP、判据或分档 | [读取文档包](#consume)，无需启动 RTL2Spec |
| 旧包、原始输入和反馈证据 | 交给 Agent 修订 | [`revise_documents()`](#revise) → [检查返回值](#result) |
| 已复核的待审结果 | 重新核验并发布，不再启动 Agent | [`publish_revision()`](api.md#publish) → [用 DVSpec 接收新版](../../DVSpec/docs/integration.md#accept) |
| 需要自己组织采证和复核步骤 | 分步修改并验收 | [`DocumentRevision`](#manual-revision) |
| 完整采证工作区 | 复查模型或验收结果 | [Python 校验](#checks)或[阶段 Checker](api.md#checkers) |
| 运行中的 UCAgent 任务 | 执行一次采证、渲染或复核等操作 | [工具 `RTL2SpecCommand` 的操作表](api.md#command) |

按 [README](../README.md#安装) 准备环境。选定一种调用方式后，按顺序使用对应的 Python 片段。在源码环境中先让 UCAgent 定位两个插件。只使用 DVSpec 时，参见[标准与接口入口](../README.md#从验证应用调用)。

```python
from pathlib import Path
from ucagent.core.plugins import load_plugin

load_plugin("dvspec")
load_plugin("rtl2spec")
from dvspec.package import load_package
from rtl2spec import generate_documents
```

<a id="generate"></a>

## 从验证应用调用

`rtl2spec.generate_documents()` 同步调用。先按 [GenericBlock 示例](../README.md#示例一通用-rtlexample-genericblock) 准备 `rtl2spec.yaml` 和输入。启动文件的路径相对调用者当前目录；文件内的 `workspace`、`source` 相对 YAML 所在目录。使用独立的 RTL2Spec 工作区，不要指向正在执行验证的任务目录。

```python
directory = generate_documents("rtl2spec.yaml")
print(directory)
```

如果调用方掌握一份人写的草稿，可以改用下面的调用。路径相对 `rtl2spec.workspace`，不是调用者当前目录。已在 YAML 配置 [`rtl2spec.specifications`](reference.md#initial-specifications) 时，仍用上面的调用，不要传两次。

```python
directory = generate_documents("rtl2spec.yaml", specifications=["specs/草稿.md"])
model = load_package(directory, "GenericBlock", "Generic").model
for name, issue in model.issues.items():
    print(name, issue.kind, issue.question, issue.sources)
```

| [启动配置](reference.md#启动配置) | Python 成功时返回的绝对路径 | 命令行 `rtl2spec --config rtl2spec.yaml` |
| --- | --- | --- |
| `run` + `export_docs: true`（默认） | `<workspace>/<DUT>_Doc/` | 等待本次任务完成，导出并打印目录 |
| `run` + `export_docs: false` | `<实际任务目录>/<output>/` | 进入 UCAgent 交互流程，不执行平铺导出 |
| `reuse` + `export_docs: true` | `<workspace>/<DUT>_Doc/` | 核对并导出，无需启动 Agent |

`run` 要求本次 DUT 文档任务已完成，并核对最终验收记录和交付文件。新任务可能分配独立的编号目录，不要拼接 `<workspace>/outputs` 猜测原件位置。非 Python 程序建议保持导出开启，仅在命令退出码为 0 后读取导出目录。**不要根据目录是否存在判断成功**，目录可能来自上次运行。

<a id="reuse"></a>

### 只导出已有文档

例如，已有 `./saved/GenericBlock_Doc/`，把以下配置保存为 `reuse.yaml`，执行 `rtl2spec --config reuse.yaml`，或改用 `directory = generate_documents("reuse.yaml")`。两种方式任选其一。

```yaml
rtl2spec:
  workspace: ./handoff
  module: GenericBlock
  workflow: generic-design-document
  mode: reuse
  source: ./saved/GenericBlock_Doc
  export_docs: true
```

结果在 `./handoff/GenericBlock_Doc/`。`source` 指向直接包含四个核心文件的目录，不是 ZIP、单份 Markdown 或整个任务根目录。`reuse` 不重新采证，也不验证本地 RTL 是否更新。源目录、目标目录和输出目录须遵守[导出与冲突规则](reference.md#轻量文档包导出)。`fmagent.mode: reuse` 只复用 FM-Agent 材料，不等于复用整套文档。

<a id="consume"></a>

### 接收文档并读取计划

直接使用已有目录时跳过生成步骤，改用 `directory = Path("saved/GenericBlock_Doc")`。读取不会改写文档。

```python
base = load_package(directory, "GenericBlock", "Generic")
print(base.sha256, base.model.baseline, base.model.parameters)

for target, binding in base.model.obligations():
    print(target, binding.scenario, binding.check, binding.bins)
```

保存 `base.sha256` 和只读旧包。已知可信版本时给 `load_package()` 传 `expected_sha256=`。包摘要固定四个核心文件，不能代替对 `parameters`、`generation_status`、`baseline`、`rtl_sha256`、依赖文件和编译选项的核对。一个 Binding 是验证要求，不是已执行的用例。

<a id="revise"></a>

## 把验证反馈写回文档

下游在任意阶段都可以提交修订，不必先跑测试。证据可以是对照 RTL 和规格的审查记录，也可以是反例。先确认错的是文档：若实现违反独立规格，保留正确判据；依据不足时登记 `OPEN`。

**下游通常只需构造 `Revision`，然后调用 `revise_documents()`。** RTL2Spec 会另建编号任务，按请求修改 YAML，从真实输入重新采证，让 Agent 核对反馈、修改设计正文、重新生成计划与索引、逐项复核源码并验收。旧包不会被覆盖。模型必须与请求预演结果逐字节一致；如果需要额外修改，重新提交请求。

### 构造修订请求

假设验证人员在编写断言前发现，`TP-RESET` 没说明何时观察复位结果。沿用前面的 `base` 和 `directory`，从实际 DUT 模型确认检查名、目标和依据。准备独立的 `revision-work/`，放入同一基线的 `inputs/GenericBlock/` 和实际反馈 `feedback/reset.txt`。香山任务改为准备 `third_party/XiangShan/`。高层接口不要求下游预先采证或填写质量报告。

```python
from hashlib import sha256
from dvspec.revision import Revision, query

workspace = Path("revision-work").resolve()
evidence = "feedback/reset.txt"
print(query(base, ["behaviors", "BEH-CLEAR", "checks", "zero"]))
goal = ["testpoints", "TP-RESET", "goal"]
request = Revision(
    base_sha256=base.sha256,
    producer="verification-team",
    observation="复位和写使能同拍有效时，沿前数据与沿后结果不同。",
    reason="复核 SRC-RESET 后确认是同步清零，目标应说明观察时刻。",
    evidence=[dict(path=evidence, sha256=sha256((workspace / evidence).read_bytes()).hexdigest())],
    changes=[dict(op="replace", path=goal, value=query(base, goal) + "；在上升沿更新稳定后观察输出")],
)
```

`evidence[].path` 相对 `workspace`，须为非空普通文件，路径不能穿过符号链接。只改正文时传 `changes=[]`，在 `observation` 和 `reason` 中说明错误和依据。需要指定改稿起点时，可以给高层接口传完整的 `design` 文本；不传时从原版正文开始。

### 方式一：先看候选版，再决定是否发布

```python
from rtl2spec import revise_documents, publish_revision

candidate = revise_documents(source=directory, request=request, workspace=workspace)
print(candidate["delivery"]["status"], candidate["delivery"]["directory"])
print(candidate["impact"]["scope"], candidate["affected_testpoints"])
```

首次调用需要可运行的 UCAgent 后端。默认按旧模型识别通用 RTL 或香山，运行不带 FM-Agent 的工作流。要沿用指定后端、非默认输出目录或 FM-Agent 设置，传 `config_file="rtl2spec.yaml"`，选择原模块对应的 `run` 配置。`workspace` 以函数参数为准。详见[接口参数](api.md#revision)。

旧模型有 `initial-spec/` 来源时，使用 `revise_documents()`，在 `config_file` 的 `rtl2spec.specifications` 中按原顺序和用途列出原资料，并在本次 `workspace` 提供文件。修订任务带入原模型的来源记录，重新核对快照和引用，不沿用旧验收。需要换规格或增删可读资料时，重新生成基线，不要把新要求当作对旧文档的勘误。

`ready_for_review` 表示文档验收通过，尚未发布。保存本次返回的完整字典和相关目录。复核人检查新旧差异后，若同意发布，提供真实的 `reviewer` 和 `conclusion`：

```python
published = publish_revision(
    source=directory, request=request, review=candidate,
    destination=Path("GenericBlock-v2"), reviewer=reviewer, conclusion=conclusion,
)
```

此调用不再启动 Agent，重新核对旧版、证据、验收和影响范围。结果过期时会拒绝发布。不批准则不调用。不要将收到的任意外部字典当成本机待审记录。

### 方式二：在一次调用中完成复核与发布

如果调用方已有审批流程，可以用 `approve` 回调接收候选版。下面以交互确认为例，与方式一二选一，不要对同一请求重复启动修订任务。

```python
from rtl2spec import revise_documents

def confirm(candidate):
    print(candidate["delivery"]["directory"], candidate["impact"])
    if input("已核对修订差异并同意发布？[yes/no] ") != "yes":
        return None
    return input("复核人："), input("复核结论：")

result = revise_documents(source=directory, request=request, workspace=workspace,
                          destination=Path("GenericBlock-v2"), approve=confirm)
if result["delivery"]["status"] == "published":
    print(result["delivery"]["directory"], result["affected_testpoints"])
```

只有收到 `published` 后才使用新版，建议再用 DVSpec 的 `validate_revision()` 核对两版。回调返回 `None` 时仍是待审状态；调用失败则保留原版，不继续使用未发布的草稿。

<a id="manual-revision"></a>

## 需要自己分步执行时

已有独立采证工作区、需要自己组织每一步时，改用 `DocumentRevision`，不重复运行高层接口。没有名为 `revise` 的 `RTL2SpecCommand` 操作。工具的 `review` 准备源码复核问题，Python 的 `review()` 核对已验收的候选版本。

```text
旧版文档包 + 反馈证据 + DVSpec Revision
    │
    ├─ prepare()           → 独立工作区中的四份草稿
    ├─ 修订工作区          → 补齐质量报告、更新图文、复核源码、最终验收
    ├─ review()            → 候选版本、影响报告、review_sha256
    ├─ 复核人确认差异
    └─ publish()           → 新目录、revision.yaml、交付信息
                              └─ 接收方用原版和新版重放核对
```

| 构造参数 | 要求 |
| --- | --- |
| `source: Path`、`module: str` | 只读的正式 RTL2Spec 文档目录及精确模块名。保留原版正文插图；DVSpec 示例中的设计预览不能替代正式设计 |
| `request: Revision` | DVSpec 请求对象。旧包摘要、提交者、观察、原因、非空证据列表、修改操作均必填 |
| `workspace: Path`、`output_dir: str` | 修订任务的实际工作区及其相对输出子目录（默认 `outputs`）。输出和原版不能重叠或互相包含 |
| `generic: bool`、`analysis: bool` | 默认均为 `False`，对应普通香山流程。通用 RTL 设 `generic=True`；香山 FM-Agent 分析设 `analysis=True`。启用 FM-Agent 规格准备不等于分析模式 |
| `export_figures: bool` | 默认 `False`，应与本次验收使用的 `runtime_options.rtl2spec_export_figures` 一致 |

### 第一步：在独立工作区采证

沿用[原版、证据和请求](#revise)。分步方式下，`revision-work/` 本身就是实际任务目录。先在其中用相同输入、配置和输出相对路径完成 `generic_evidence`，按需登记相关源文件。此时不要先生成模型或设计稿。

在 UCAgent 中按[工具参数](reference.md#插件工具)执行。若由开发者在独立工作区操作，且当前 Python 环境已能直接导入两个插件，可在另一个终端进入 `revision-work/`，用以下命令完成同一步骤。两种方式选一种，不重复采证。下列命令中的 `--config` 是模块配置标签，不是启动 YAML。

```bash
python -P -m rtl2spec.runtime generic_evidence --module GenericBlock --config Generic
```

### 第二步：在副本上生成草稿

```python
from rtl2spec.revisions import DocumentRevision

revision = DocumentRevision(source=directory, module="GenericBlock", request=request,
                            workspace=workspace, generic=True)
draft = revision.prepare()
print(draft.sha256, query(draft, goal))
```

`prepare(*, design=None) -> Package` 应用整批修改、同步设计导航和绑定、重建计划和索引。它只写四个核心文件，不复制旧验收、质量报告或插图，也不覆盖已有的不同内容。草稿摘要可能在更新元数据后改变，不用它接收最终版。

- **只改验证安排**：如上例改 `goal`，复核原设计仍适用后调用 `prepare()`。
- **修改设计规则**：同时提交模型修改和 `prepare(design=修订后的完整正文)`。`design` 是 Markdown 字符串，不是文件路径或局部补丁。新增、删除行为时一并修订正文的 `BEH-*` 标题。
- **只改正文**：用 `changes=[]` 并传完整新正文。若两者都没变，拒绝空修订。

### 第三步：完成源码复核，再取得发布凭据

在同一个修订工作区执行以下 [RTL2SpecCommand 操作](reference.md#插件工具)，香山任务去掉 `generic_` 前缀。每步确认 `ok` 后再继续。独立操作通用 RTL 时，可将上条命令中的 `generic_evidence` 替换为对应操作名，逐步执行并检查退出码；步骤之间仍需实际填写报告和复核记录。

1. 用 `generic_scaffold` 补缺失的骨架，核对端口、正文和图源，按[质量报告指南](../src/rtl2spec/guide_doc/quality_review_guide.md)填写报告。
2. 用 `generic_metadata` 刷新导航、插图和文档标记。不要直接改生成的计划或索引。
3. 运行 `generic_review`，按[源码复核指南](../src/rtl2spec/guide_doc/source_review_guide.md)逐项填写 `semantic_review.json`，再运行 `generic_finalize` 完成验收。需要额外改模型时重新拟定整批修订，不能在发布时夹带请求之外的改动。

```python
review = revision.review()
print(review["impact"]["objects"], review["impact"]["bindings"])
print(review["impact"]["scope"], review["affected_testpoints"])
```

`review() -> dict` 只读，要求 `validation.json` 已存在且最终检查仍通过。它不会代替上面的步骤。复核人看过差异和受影响的目标后，才可使用本次 `review_sha256`。

### 第四步：发布并核对新版本

`publish(destination, *, review_sha256, reviewer, conclusion) -> dict` 重新核验，写到全新的 `Path` 目录。父目录须存在，不能在原版或修订输出目录内发布。`reviewer` 和 `conclusion` 是复核人及其实际确认的单行结论，不能把示例结论当作固定值。

```python
from dvspec.revision import validate_revision

record = revision.publish(
    Path("GenericBlock-revised"), review_sha256=review["review_sha256"],
    reviewer=reviewer, conclusion=conclusion,
)
release = Path(record["delivery"]["directory"])
current = load_package(release, "GenericBlock", "Generic", expected_sha256=record["package_sha256"])
checked = validate_revision(base, current, release)
if checked.request != request or checked.review_sha256 != review["review_sha256"]:
    raise ValueError("交付的修订与本次请求或复核版本不一致")
print(checked.impact.scope, checked.impact.fallback_reasons, checked.affected_testpoints)
print(query(base, goal), query(current, goal))
```

<a id="result"></a>

## 如何读修订结果

`revise_documents()` 和 `publish_revision()` 返回字典，与分步调用 `review()` 和 `publish()` 的结果共用以下字段。`delivery.status=ready_for_review` 指向待确认的工作副本；只有 `published` 才表示已发布。若证据缺失、复核过期或目标目录已存在，调用抛出异常，不返回成功结果，也不覆盖原版。

| 返回字段 | 用途 |
| --- | --- |
| `delivery` | `directory` 是本机绝对路径，`module`、`config` 标明交付对象，`file_sha256` 列出四个核心文件名及各自摘要。此项仅在调用时返回，不把本机路径写进文档包 |
| `task` | 仅高层接口返回。`workspace` 是实际编号任务目录，`feedback_root` 是原始反馈所在的管理目录。`output_dir`、`generic`、`analysis`、`export_figures` 可用于复查任务。延后发布时保留这些本机信息，不写入交付包 |
| `request.base_sha256` / `package_sha256` | 核对反馈所依据的旧版和实际收到的新版。`request.changes` 保留原始修改操作 |
| `affected_testpoints` / `impact` | 完整 TP 清单及其原因。`objects` 列出对象增删改，`bindings` 给出变化前后的关联；`changed_files` 用于定位文件，不代表验证语义改变 |
| `review_sha256` / `validation_sha256` / `assets` | 分别标识本次复核、文档验收记录和附件。发布后另有 `reviewer` 和 `conclusion`，不表示 DUT 已通过验证 |

例如，只改 `TP-RESET.goal` 且设计正文未变时，返回值中与复核范围有关的部分如下。四个文件的摘要都会变化，因为三份 Markdown 都绑定了新版 YAML，但只需复核一个目标：

```yaml
affected_testpoints: [TP-RESET]
impact:
  scope: targeted
  fallback_reasons: []
  changed_files:
    - GenericBlock_design_document_zh.md
    - GenericBlock_model.yaml
    - GenericBlock_trace.md
    - GenericBlock_verification_plan_zh.md
  global_fields: []
  objects:
    - kind: testpoints
      id: TP-RESET
      change: modified
      testpoints: [TP-RESET]
  bindings: []
```

若只改手写正文，`objects` 和 `bindings` 都可以为空，但 `scope: all`、`fallback_reasons: [design_body]` 表示无法从模型定位影响，清单会包含两版的全部 TP。正文除绑定尾标外按文本比较，换行或排版变化也可能扩大范围。新版目录含四个核心文件、正文插图和 `revision.yaml`；完整证据和验收记录仍在各自工作区。测试结果和覆盖命中不随修订迁移。

`validate_revision()` 返回 DVSpec 的 `RevisionRecord` 对象，用属性访问，不含 `delivery` 或 `task`。下游决定是否切换版本或重做工作，RTL2Spec 不修改下游的阶段状态。

<a id="checks"></a>

## 根据手上的材料选择检查接口

**仅有轻量包**时使用 [DVSpec 检查接口](../../DVSpec/docs/api.md#checkers)，不需要 RTL2Spec 工作区。`DVSpecModelChecker` 检查模型，`DVSpecPackageChecker` 检查四个核心文件，`DVSpecRevisionChecker` 需要原版目录、新版目录和新版中的 `revision.yaml`。

**有原始源码和完整任务目录**时，用 `rtl2spec.validation.validate()` 重新核对当前证据。以下示例检查分步调用的实际任务目录，而不是 `release`。高层调用时改用 `Path(candidate["task"]["workspace"])` 和该任务返回的校验选项：

```python
from rtl2spec.validation import validate

result = validate(workspace, "GenericBlock", "Generic", "final",
                  generic=True, output_dir="outputs")
if not result["ok"]:
    raise ValueError(f'{result["artifact"]}: {result["error"]}; {result["next_action"]}')
print(result["warnings"])
```

`workspace` 是实际任务目录的绝对 `Path`。`generic`、`analysis`、`export_figures`、`output_dir` 与修订参数含义相同。`phase` 按需要选取，默认 `final`。接收方不要关闭验收记录检查。返回字典含 `ok`、`phase`、`warnings`；失败还含 `error_code`、`artifact`、`error`、`next_action`、`error_count` 和部分问题 `observed`。

| `phase` | 检查至哪一步 |
| --- | --- |
| `evidence` | 当前输入、采证记录、端口与来源 |
| `draft` | 再核对模型、文档、索引、插图和质量报告草稿 |
| `review` | 再核对逐项源码复核记录 |
| `final` | 再核对最终验收记录及专家评审包；不会替代 `finalize` 生成缺失文件 |

`ok` 只说明当前阶段的文档检查通过。下游判断是否具备验证条件时，按字段读取结果，不解析 `warnings` 的措辞：

| 成功结果 | 可作出的判断 |
| --- | --- |
| `draft` 起的 `extraction` | `assignment_count` 是识别的赋值数。`status` 为 `matched`（有候选）、`no_match`（分析成功但未匹配）、`partial`（查看 `first_skipped`）或 `failed`（查看 `reason`，数量未知，不能按零处理）。候选不是已证实的行为 |
| `extraction.csr`（识别到编号时） | `candidates` 为选择信号与编号的组合数，`views` 为访问视图数，`excluded` 为排除的比较数，`fields` 为字段总数，`unchecked_fields` 为有理由排除的字段数。同号可按模式分视图；排除不算覆盖，检查不证明权限或副作用正确 |
| `draft` 起的 `planning` | DVSpec 对模型的盘点。`checked_outputs` 只数明确列入判据的输出或双向端口。`implementation_only` 标出没有独立规格或标准依据的行为；`unspecified_prerequisites` 标出实施前提待确认的目标 |
| `draft` 起可选的 `specification_review` | 查 `files` 确认有多少输入可读，查 `sources` 区分规格、标准和背景，查 `issues` 跟进分歧。详细问题仍以模型为准，计数为零不等于符合规格。 |
| `draft` 起的 `unchecked_families` | 从采证端口按数字下标和方向、位宽归组，列出有遗漏嫌疑的重复通道，优先展示只比较了部分通道的组。这不意味着每条通道都必须有相同判据 |
| `review` 起的 `source_review` | `asserted` 和 `no_deterministic_fact` 按行为计数；`open_count` 按仍开放的复核项计数，同一问题可能影响多项 |

`finalize` 将结果写入 `validation.json` 的 `checks`，`final` 会按当前文件复算。`semantic_proof`、`simulation`、`formal`、`coverage` 在验收记录顶层均为 `Unrun`。例如，文档通过且所有输出都列入了判据，仍可能缺少复位时序的独立依据，或需要内部探针才能执行某个目标。示例清单有长度限制，完整判据和前提查模型。

在已加载 `rtl2spec` 且拥有完整采证工作区的 UCAgent 阶段中，也可以把同样的检查写入阶段配置：

```yaml
checker:
  - name: check_documents
    clss: RTL2SpecGenericArtifactsChecker
    args:
      module: GenericBlock
      config: Generic
      output_dir: outputs
      phase: final
```

普通香山任务改用 `RTL2SpecArtifactsChecker` 并填实际配置类名；香山 FM-Agent 分析工作流另设 `evidence_schema: 4`。只想在设计正文写好之前核对模型、计划和索引，用 [`RTL2SpecModelChecker`](api.md#checkers)，不传 `phase`。[初始规格和 FM-Agent 的专用 Checker](api.md#workflow-checkers) 会确认或生成材料，不用于下游离线复查。

## 调用失败时

| 现象 | 下一步 |
| --- | --- |
| `generate_documents()` 或 `revise_documents()` 抛出 `subprocess.CalledProcessError` | 查本次任务完成状态和日志。不要读取之前的导出目录冒充成功结果 |
| 目录缺失、权限不足或文件冲突 | 核对配置文件基准路径、实际任务目录、输出目录和发布目标。修正路径或选择新的空目录，不覆盖旧版本 |
| `stale package` 或证据缺失、为空、摘要不符 | 重新读取实际使用的原版，复查原始证据，再判断原提案是否仍有效。不要只替换摘要 |
| `Missing final acceptance`、`Stale review` 或修订输入被替换 | 不发布。高层调用先核实原版和证据，再用 `revise_documents()` 生成新候选；分步调用补齐复核和最终验收后重新 `review()` |
| 修订记录或影响范围不一致 | 保留两版和诊断，核实是否拿错父版本或交付文件被改写，不接收该版本 |

Python 文件和数据错误通常以 `OSError`、`ValueError` 报告；启动配置还可能有 YAML 解析错误或任务准备错误。异常与工具返回的 `ok: false` 都应终止本次交付，不能假定已经切换到新版。
