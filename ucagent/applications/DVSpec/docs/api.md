
# DVSpec 接口、工具与 Checker

**拿到 DUT 文档目录，用 `load_package()`；想知道某个字段的含义，用 `ReadDVSpec`。** 前者读取并核对项目文件，后者只查随插件提供的规范、模板和示例。DVSpec 没有生成工作流，不分析 RTL，也不发布修订版。

| 调用方式 | 入口 | 用途 |
| --- | --- | --- |
| Python · [接收文档](#package) | `load_package()`、`validate_package()`、`validate_model()` | 分别校验目录、内存中的四个文件、单份 YAML。 |
| Python · [读取计划](#plan) | `model.obligations()`、`query()`、`model.targets_by_ref()`、`plan_audit()` | 遍历验证要求，查询定义、反查 TP，找出计划缺口。 |
| Python · [提出修订](#revision) | `Revision`、`apply_revision()`、`impact()` | 描述修改、在内存中预演，估算受影响的 TP。 |
| Python · [接收修订](#accept) | `revision_impact()`、`validate_revision()` | 比较两版文档，或重放 `revision.yaml` 核验发布结果。 |
| Python · [编写模型与文档](#author) | `draft_model()`、`parse_model()`、`render_views()`、`seal_document()` | 起草模型、生成计划和索引、绑定手写设计。 |
| UCAgent / MCP 工具 | [`ReadDVSpec`](#reader) | 按文档名和行号查阅内置资料。 |
| UCAgent 阶段 Checker | [`DVSpecModelChecker`](#checkers)、[`DVSpecPackageChecker`](#checkers)、[`DVSpecRevisionChecker`](#checkers) | 将模型、文档包或修订检查设为阶段通过条件。 |
| 命令行 · [插件](#reader) | `ucagent --plugin-help dvspec`、`ucagent --validate-plugin dvspec` | 找到本地规范或确认插件可加载，不检查 DUT 文件。 |
| 命令行 / Python · [知识库](#knowledge) | `python -m dvspec.knowledge`、`lookup()`、`select_catalog()`、`review_features()` | 查行为和场景候选，核对评审结论与计划引用。 |

Python 函数从各节列出的 `dvspec` 子模块导入。按步骤接入见[完整示例](integration.md#read-package)；标签与字段见[模型规范](../src/dvspec/spec/Model/README.md#yaml-reference)，附件及验收字段见[交付字段速查](../src/dvspec/spec/Extensions/delivery.md)。

<a id="reader"></a>

## 1. 插件与查阅工具

`dvspec` 是普通插件，应用任务默认选择它。显式列出插件时保留 `--plugin dvspec`，使用工具白名单时放行 `ReadDVSpec`。这是 DVSpec 唯一注册的工具。

在 UCAgent 或已开放该工具的 MCP 客户端中调用 `ReadDVSpec`，参数示例：

```json
{"document": "Model", "start": 1, "count": 20}
```

| `document` 可选值（区分大小写） | 读取内容 |
| --- | --- |
| `handbook`（默认） | 总览与标签术语 |
| `Design`、`Verification`、`Model`、`Traceability`、`Extensions` | 设计、验证、模型、追溯、扩展分册 |
| `delivery`、`schema` | 交付字段说明、模型结构定义 |
| `design_template`、`plan_template` | 设计文档、验证计划模板 |
| `example_model`、`example_design`、`example_plan`、`example_trace`、`example_rtl` | GenericBlock 的模型、设计、计划、索引和 RTL |

`start` 从 1 开始，默认 1；`count` 为 1–100，默认 40。成功返回 `document`、`path`、`start`、`end`、`total`、`content` 和 `next_start`。把 `next_start` 传给下次的 `start`，直到它为 `null`。起始行超出文档时返回 `error` 和 `next_action`，不使用 `ok` 判断。工具不能传任意文件路径，也不读取当前 DUT。

Python 在可发现该插件的 UCAgent 环境中先执行：

```python
from ucagent.core.plugins import load_plugin

load_plugin("dvspec")
```

同一工具也可以在 Python 中试读。下面读取模型分册的前两页：

```python
from dvspec.reader import ReadDVSpec

reader = ReadDVSpec()
page = reader.invoke({"document": "Model", "count": 20})
print(page["content"])
if page["next_start"] is not None:
    print(reader.invoke({"document": "Model", "start": page["next_start"], "count": 20})["content"])
```

需要检查插件注册时，`dvspec.plugin.get_plugin()` 返回描述符，`dvspec.plugin.cli_help()` 返回资料路径说明。框架用 `dvspec.plugin.create_tools(context)` 创建工具列表。

独立使用公共库时，按[环境说明](integration.md#read-package)把 `DVSpec/src` 加入导入路径，跳过插件加载。`from dvspec import SPEC` 可取得规范目录。`ROOT`、`README`、`INTEGRATION`、`API`、`SPEC`、`DESIGN_TEMPLATE`、`PLAN_TEMPLATE` 均为 `pathlib.Path`，依次指向插件根目录、总览、接入指南、本页、规范目录、设计模板和计划模板。

<a id="package"></a>

## 2. 读取与校验文档包

以下 Python 示例共用随插件提供的 [GenericBlock 示例包](../src/dvspec/spec/Model/example/GenericBlock_model.yaml)。读真实项目时替换模块名、配置名和 `folder`。目录中应直接包含 `<DUT>_model.yaml`、`<DUT>_design_document_zh.md`、`<DUT>_verification_plan_zh.md`、`<DUT>_trace.md`。

```python
from dvspec import SPEC
from dvspec.package import load_package

folder = SPEC / "Model/example"
base = load_package(folder, "GenericBlock", "Generic")
model = base.model
print(model.module, model.config, base.sha256)
```

| `dvspec.package` 调用方式 | 适用场景与返回值 |
| --- | --- |
| `load_package(directory, module, config=None, *, expected_sha256=None)` | 从目录只读加载四个文件，核对模型、设计绑定、计划与索引的一致性，返回 `Package`。已知可信版本时用 `expected_sha256` 固定整包摘要。 |
| `validate_package(files, module, config=None, *, expected_sha256=None)` | 已在内存中收到文件时使用。`files` 为文件名到原始 `bytes` 的字典，返回同样的 `Package`。 |
| `validate_model(raw, module, config=None)` | 只有 YAML 文本时检查模型及指定的模块、配置，返回 `VerificationModel`，不检查其他文件。 |
| `read_file(directory, name)` | 读取单个已知文件名，返回 `bytes`，拒绝目录本身或文件为软链接。不要传入不受信任的路径。 |
| `authored_body(text)` | 从手写设计文档中去掉末尾的模型绑定，返回可编辑正文；重新绑定见[生成视图](#author)。 |

`Package.model` 是模型对象，`raw` 是原始 YAML 文本，`design` 是设计全文，`file_sha256` 是四个文件的摘要字典，`sha256` 是整包摘要。不要重排 YAML 后复用旧视图。遇到 `OSError` 或 `ValueError` 应停止消费，不能退回旧缓存。

整包摘要不包含 RTL、修订记录或附件。接入前还要核对 `model.parameters`、`generation_status`、`baseline`、`rtl_sha256` 与本次任务是否一致。示例包是模型预览，不是已完成源码验收的项目。

<a id="plan"></a>

## 3. 查询验证计划、反查目标和查漏

例如，定位复位目标下的每项验证要求，再查某个检查方法的定义和所有使用者：

```python
from dvspec.revision import query
from dvspec.planning import plan_audit

for target, binding in model.obligations():
    if target == "TP-RESET":
        print(binding.identity(target), model.effective_checked_ports(binding), binding.bins)

check = query(base, ["behaviors", "BEH-CLEAR", "checks", "zero"])
print(check["sample"], check["compare"])
print(model.targets_by_ref()["BEH-CLEAR.zero"])
print(plan_audit(model)["unchecked_outputs"])
```

示例中 `BEH-CLEAR.zero` 属于 `TP-RESET`，在 `SCN-RESET` 和 `SCN-BOTH` 下分别使用。**查定义**时传逐级映射键，**查引用**时传完整标识。一个 Binding 是一项要求，不是一次测试。

| 调用方式 | 结果与使用规则 |
| --- | --- |
| `query(package, path)` | 按映射键列表查询 YAML，返回独立副本；`[]` 返回整个记录。缺键或用列表下标会报错。 |
| `model.obligations()` | 逐项产生 `(target, binding)`；`target` 为 TP 标识。 |
| `binding.identity(target)` | 返回唯一键 `(TP, SCN 或 None, BEH.CHK)`。`binding.behavior_id` 取 BEH，`binding.bins` 和 `binding.coverage_issues` 分别给出分档及未决问题。 |
| `model.effective_checked_ports(binding)` | 取本关联实际比较的端口；未指定时继承检查方法的 `checked_ports`。 |
| `model.effective_prerequisites(target, binding)` | 优先取关联的前置条件，否则取 TP 的条件；均未声明则返回 `None`，不能据此假设无约束。 |
| `model.feature_paths()` | 返回功能标识到层级路径的字典。用 `model.behaviors[binding.behavior_id].feature` 找到所属功能。 |
| `model.targets_by_ref()` | 返回引用标识到 TP 元组的字典。可反查行为、检查、场景、分档及关联中的覆盖未决问题，也计入交叉组合中的普通分档；不是任意标签索引。 |
| `model.bins()` | 返回普通和交叉分档的统一字典，如 `model.bins()["CROSS-CMD.both"].combinations`。 |
| `cross.axes(model.coverpoints)` | 对 `model.crosses` 中的交叉项，按参与 CP 顺序列出各轴 `policy=cover` 的分档全名。 |
| `binding.references(target)` | 逐项产生 `(TP, SCN, BEH.CHK, BIN, ISSUE)`。分档与问题分别展开，不做笛卡尔积；都没有时末两项为 `None`。 |
| `model.plan_index()`、`link.matches(index)` | 前者汇总上述五元组为集合；后者检查一条 `PlanReference` 或 `PlanLink` 的全部引用是否匹配，例如 `link.matches(model.plan_index())`。 |
| `model.accounted_sources()` | 返回已由行为、未决问题或范围排除说明交代的来源标识集合。对 `model.sources` 中的 `source`，用 `source.covers(line)` 查行号，用 `source.normative` 判断是否为规格或标准。 |
| `plan_audit(model, *, limit=8)` | 返回计划检查报告，含未比较输出、缺少前置条件的 TP、仅有实现依据的行为等。`limit` 为正整数，只限制示例数。`partial` 表示仍有缺口，`accounted` 不等于验证通过或覆盖率达标。 |

<a id="revision"></a>

## 4. 修订请求、差异和验收

`dvspec.revision` 的接口只处理数据，不会替调用者改写文件、复核源代码或发布文档。下例给 `TP-RESET` 补充采样时刻，无须先执行测试。

```python
from hashlib import sha256
from dvspec.revision import Revision, apply_revision, impact, query
from dvspec.verification_model import parse_model

evidence = "inputs/GenericBlock/GenericBlock.sv"
path = ["testpoints", "TP-RESET", "goal"]
request = Revision(
    base_sha256=base.sha256, producer="design-review",
    observation="复位目标未写清观察时刻。", reason="同步复位在上升沿更新。",
    evidence=[{"path": evidence, "sha256": sha256((folder / evidence).read_bytes()).hexdigest()}],
    changes=[{"op": "replace", "path": path, "value": query(base, path) + "；在沿后稳定时观察输出"}],
)
proposed = apply_revision(base, request)
print(impact(model, parse_model(proposed)))
```

输出 `['TP-RESET']`。这是**模型预演**；要确认实际影响须拿到发布后的新旧两包。

| `dvspec.revision` 调用方式 | 约束与结果 |
| --- | --- |
| `Evidence(path=..., sha256=...)` | 证据根目录下的相对路径和原文件摘要；禁止绝对路径和 `..`。 |
| `Change(op=..., path=..., value=...)` | `add` 新键，`replace` 替换已有值，`remove` 删已有键且不得传 `value`。列表整体替换；不能改模块、配置、版本或基线等身份字段。 |
| `Revision(base_sha256=..., producer=..., observation=..., reason=..., evidence=..., changes=...)` | 绑定原包摘要，说明报告者、现象、理由。至少一份证据，路径不重复；操作路径不得重叠。只改手写正文时传 `changes=[]`，另交完整正文。 |
| `Revision.model_validate(data)` | 从字典还原请求。跨进程传输用 `dump_model(request.model_dump(exclude_unset=True))`，接收时用 `load_yaml_record(text)` 还原字典，避免给删除操作补空值。 |
| `apply_revision(package, revision)` | 校验旧摘要、操作和修改后的模型，返回新 YAML 文本；不读取外部证据。失败抛出 `ValueError`。 |
| `impact(before, after)` | 输入两个模型，返回预计受影响的 TP 列表，不包含单独修改正文的影响。 |

<a id="accept"></a>

### 比较和验收已发布的修订

只想比较两份文档用 `revision_impact()`。要判断新版能否替代旧版，传入可信的原包 `base`、已加载的新包 `current` 和新版目录，调用 `validate_revision()`。**仅比较差异不能证明新版按请求修改。**

| `dvspec.revision` 调用方式 | 约束与结果 |
| --- | --- |
| `revision_impact(base, current)` | 输入同一模块的两个 `Package`，返回 `RevisionImpact`，包含 `changed_files`、`global_fields`、`objects`、`bindings`、`scope` 和 `fallback_reasons`。 |
| `report.targets(base.model, current.model)` | 返回受影响 TP，含已删除的目标。`scope=targeted` 按引用定位；`scope=all` 取两版 TP 并集。 |
| `review.checksum()` | `RevisionReview` 对待审请求、包、验收、影响和附件信息生成摘要，不是签名。 |
| `RevisionRecord.parse_for(raw, current)` | 用 `revision.yaml` 文本和新版 `Package` 核对记录格式、评审摘要与新版摘要；不重放旧版。 |
| `validate_revision(base, current, directory)` | 接收新版时优先使用。传旧包、新包和新版目录，重放修订，核对影响、目标和声明的附件，返回 `RevisionRecord`。通过后读取 `record.affected_testpoints` 和 `record.impact`。 |

完整接收示例见[核对发布方返回的修订](integration.md#accept)，扩大复核范围的条件见[影响报告](../src/dvspec/spec/Traceability/README.md#revision-impact)。

<a id="checkers"></a>

## 5. UCAgent 阶段 Checker

按手头的文件选择一个 Checker。三者都只读，不需要 RTL 或生成工作区，也不核实正文是否符合硬件实现。要在脚本里做同样的检查，直接使用对应的 Python 接口。

| `checker[].clss` | 输入与检查范围 | 对应 Python 接口 |
| --- | --- | --- |
| `DVSpecModelChecker` | 只有 `<DUT>_model.yaml`：核对模块、配置、字段、引用及验证约束。不检查 Markdown。 | [`validate_model()`](#package) |
| `DVSpecPackageChecker` | 收到一套文档：检查四个核心文件，核对设计绑定和跳转目标，重建计划与索引并比对。 | [`load_package()`](#package) |
| `DVSpecRevisionChecker` | 接收修订：检查原包和新包，重放新版 `revision.yaml`，核对复核摘要、声明的附件和受影响 TP。 | 两次 `load_package()` 加 [`validate_revision()`](#accept) |

把下面的 `checker` 放在已加载 `dvspec` 的目标阶段内。`name` 是本阶段自定的检查名，`clss` 必须使用表中注册名。框架在 `Check` / `Complete` 时执行检查，不向 MCP 发送类名。

```yaml
checker:
  - name: verify_documents
    clss: DVSpecPackageChecker
    args: {module: GenericBlock, config: Generic, directory: inputs/GenericBlock_Doc}
```

`args` 共用必填的 `module`（DUT 名）和 `directory`（待检目录），建议传 `config` 固定配置。两个目录参数都相对当前工作区，不能填文件名。

| 检查对象 | 额外 `args` | 成功结果 | 失败 `error_code` |
| --- | --- | --- | --- |
| 模型 | 无 | `module`、`config`、`testpoints`、`planning` | `DVSPEC_MODEL_INVALID` |
| 文档包 | 可选 `expected_sha256`，固定四文件整包摘要 | `module`、`config`、`sha256`、`planning` | `DVSPEC_PACKAGE_INVALID` |
| 修订 | 必填 `base_directory` 指向原包；`directory` 和可选 `expected_sha256` 均针对**新版** | `base_sha256`、`sha256`、`scope`、`fallback_reasons`、`changed_files`、`changed_objects`、`changed_bindings`、`affected_count`、`affected_testpoints`、`artifact` | `DVSPEC_REVISION_INVALID` |

模型或文档包检查通过后，仍要查看 `planning` 的缺口。修订结果中的 `changed_objects`、`changed_bindings` 是数量，`affected_testpoints` 最多显示 20 项；完整清单从 `validate_revision()` 返回的记录取得。失败时按 `artifact` 定位文件，结合 `error` 和 `next_action` 修复。见[两版目录的配置示例](integration.md#checks)。

<a id="author"></a>

## 6. 编写模型与生成视图

以下接口返回内存对象或文本，不写文件。**手写设计和自动预览是两种模式**：默认生成预览；保留手写设计时传 `preview=False`，再单独审阅和绑定正文。

| 模块 | 调用方式 | 用途与结果 |
| --- | --- | --- |
| `dvspec.model_yaml` | `load_yaml_record(raw, *, key_lines=None)` | 严格读取 YAML 映射，返回字典。可传空字典收集键路径与行号；不检查模型语义。 |
| `dvspec.model_yaml` | `dump_model(data)` | 将字典序列化成 YAML 字符串。 |
| `dvspec.verification_model` | `draft_model(*, module, config, parameters, generation_status, baseline, rtl_sha256, rtl_path, port_shapes)` | 以模块、配置、参数、生成状态、基线、RTL 摘要和路径、端口形状字典创建待补全的模型字典，不是合格交付物。 |
| `dvspec.verification_model` | `parse_model(raw, *, source_aliases=None)` | 检查版本、字段、引用和约束，返回 `VerificationModel`。可传来源路径别名映射用于核对来源位置。 |
| `dvspec.verification_model` | `MODEL_VERSION`、`SourceId`、`Source` | 当前模型版本常量、来源标识类型和单个来源的记录类型。见[来源字段](../src/dvspec/spec/Model/README.md#yaml-source)。 |
| `dvspec.model_views` | `model_files(module)` | 依次返回模型、设计、计划、索引四个文件名。 |
| `dvspec.model_views` | `render_views(model, raw, *, preview=True)` | 用同一模型和原始 YAML 生成文件名到 Markdown 的字典。默认含设计预览、计划、索引；关闭预览只生成后两项。 |
| `dvspec.model_views` | `design_scaffold(module, config)` | 从模板起草手写设计；补齐正文与导航后再绑定。 |
| `dvspec.model_views` | `group_anchor(section, name)`、`review_anchor(review)` | 生成分组或候选评审的锚点 ID。例如设计中的接口组用 `group_anchor("connections", group)`，与索引保持一致。 |
| `dvspec.model_views` | `marker(key)`、`link(key, file="", label=None)` | 用已知 ID 生成 HTML 锚点或 Markdown 链接；`file` 留空时跳到本页。 |
| `dvspec.package` | `design_navigation(tokens)` | 传入 Markdown 解析结果，返回显式锚点计数、页内链接及行号、无效目标集合。跨文件引用还需 `validate_package()` 核对。 |
| `dvspec.model_views` | `seal_document(body, module, raw, *, generated=False)` | 把正文与 YAML 绑定，返回带尾标的文本；手写文档保持默认，自动视图由渲染器标记。 |
| `dvspec.model_views` | `is_generated(text)` | 判断是否带生成视图标记；不等同于包校验。 |

```python
from dvspec.model_views import model_files, render_views
from dvspec.package import validate_package

files = {model_files(model.module)[0]: base.raw.encode()}
files.update({name: text.encode() for name, text in render_views(model, base.raw).items()})
preview = validate_package(files, model.module, model.config)
print(preview.sha256)
```

<a id="knowledge"></a>

## 7. 知识库与适用性评审

| Python 调用方式 | 用途与结果 |
| --- | --- |
| `dvspec.knowledge.load_catalog()` | 加载完整的主题、行为、场景和配对字典。 |
| `dvspec.knowledge.lookup(None)`、`lookup("back_to_back")` | 不指定 ID 时读目录；指定一个主题、行为或场景 ID 时返回候选定义和配对。 |
| `dvspec.knowledge.select_catalog(catalog, selectors=(), *, layer=None, scenario=None, risk=None)` | 按主题或行为 ID 列表、层次、场景和风险筛选已有配对，不自动组合。 |
| `dvspec.knowledge_review.Inventory.model_validate(data)`、`plan_index(path, inventory)` | 将评审字典校验为 `Inventory`，再传模型 `Path` 和该对象，核对模块、配置并取得引用集合。 |
| `dvspec.knowledge_review.review_features(catalog, data, plan=None)` | `data` 为[评审清单](../src/dvspec/spec/Extensions/knowledge_review.json)解析出的字典；可传模型文件 `Path` 核对计划引用。返回 `plan_checked` 和逐项 `items`，含状态与原因。 |

命令行等价用法（先进入 `DVSpec/src/dvspec/spec/`，确保 `dvspec` 可导入）：

```bash
python -m dvspec.knowledge --help
python -m dvspec.knowledge --scenario back_to_back --json
python -m dvspec.knowledge --review Extensions/knowledge_review.json --plan Model/example/GenericBlock_model.yaml
```

不带参数列目录。可传多个位置参数 `ID`，用 `--layer`（`general`、`basic`、`domain`、`project`）、`--scenario`、`--risk` 筛选；`--layer general` 不接受主题或行为 ID。`--json` 输出结构化结果。`--review` 使用完整知识库，不能带筛选条件；`--plan` 只能与 `--review` 一起用。候选是否适用由评审者判断，关联匹配不等于用例已执行。
