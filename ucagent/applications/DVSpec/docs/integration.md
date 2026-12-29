
# DVSpec · 接口与接入指南

本页按接入步骤给出示例。按接口名查参数、返回值和用法，请看[接口参考](api.md)。

`ReadDVSpec(document="Model")` 查模型字段；`ReadDVSpec(document="delivery")` 查[附录标签、采证及验收字段](../src/dvspec/spec/Extensions/delivery.md)。两者均可按 `next_start` 续读。

**已有文档包，想读验证计划或检查它是否完整，只需要 DVSpec。** 要从 RTL 生成文档、核对源码或发布修订版，再使用 RTL2Spec 等文档工具。不论使用哪种工具，字段和标签都以 [DVSpec 规范](../README.md) 为准。

| 要做的事 | 入口 | 结果 |
| --- | --- | --- |
| [检查文档并读出验证关联](#read-package) | `load_package()` → `model.obligations()` | 同一版本的模型、正文和摘要；逐项取得 TP、场景、检查和分档 |
| [查单个对象、反向追溯](#queries) | `query()`、`targets_by_ref()` | 字段原值、引用它的目标 |
| [拟定并预演修订](#propose) | `Revision` → `apply_revision()` → `impact()` | 新 YAML 文本和初步影响范围，不改原文件 |
| [验收一份修订](#accept) | `validate_revision()` | 经新旧两版核对的修订记录与影响报告 |
| [在工作流中设检查条件](#checks) | [模型、文档包和修订 Checker](api.md#checkers) | 按已有文件选择检查范围，读取诊断和影响清单 |
| [让 Agent 查规范](#reader) | `ReadDVSpec` | 分页返回规范、模板或示例，不访问 DUT 工作区 |
| [编写模型或生成视图](#author) | `draft_model()`、`render_views()` | 草稿数据或 Markdown 文本，不写磁盘 |

<a id="read-package"></a>

## 读取文档包并遍历计划

以下 Python 示例可按顺序运行，不用启动 Agent。使用带有 DVSpec 的 UCAgent 源码环境时，先定位插件：

```python
from ucagent.core.plugins import load_plugin

load_plugin("dvspec")
```

不用 UCAgent 时，使用 Python 3.11+、PyYAML、Pydantic 2 和 markdown-it-py，在仓库根目录执行 `export PYTHONPATH="$PWD/ucagent/applications/DVSpec/src${PYTHONPATH:+:$PYTHONPATH}"`，跳过上面的加载步骤。独立使用只需公共库和规范资源，不导入插件工具或 Checker。

```python
from dvspec import SPEC
from dvspec.package import load_package
from dvspec.revision import query

folder = SPEC / "Model/example"
base = load_package(folder, "GenericBlock", "Generic")
for target, binding in base.model.obligations():
    if target == "TP-RESET":
        print(binding.scenario, binding.check, binding.bins)
```

输出对应[寄存器复位目标](../src/dvspec/spec/Model/example/GenericBlock_verification_plan_zh.md#TP-RESET)的三项关联，不是三条已执行的用例：

```text
SCN-RESET BEH-CLEAR.zero ['CROSS-CMD.reset']
SCN-BOTH BEH-CLEAR.zero ['CROSS-CMD.both']
SCN-PAIR BEH-LOAD.input ['CP-SEQUENCE.first']
```

接入真实项目时，把 `folder` 换成包含四个核心文件的 `Path`。`load_package(directory, module, config=None, *, expected_sha256=None)` 返回 `Package`。`module` 是顶层模块名，建议显式传入预期 `config`。已知可信版本时传入 `expected_sha256`，不匹配就拒绝读取。文件缺失、格式或一致性错误应停止处理并检查 `OSError` 或 `ValueError`，不能退回旧缓存。

| `Package` 字段 | 用途 |
| --- | --- |
| `model` | 已校验的 `VerificationModel`。从中读取 `module`、`config`、`parameters`、`baseline`、`generation_status`、`rtl_sha256` 和各类对象 |
| `raw` / `design` | 原始 YAML 文本 / 设计文档全文；读取不改写文件 |
| `sha256` / `file_sha256` | 整包摘要 / 四个文件名到各自摘要的映射。整包摘要不含附件、修订记录或 RTL 原件 |

<a id="queries"></a>

## 从检查方法反查验证目标

```python
check = query(base, ["behaviors", "BEH-CLEAR", "checks", "zero"])
print(check["sample"], check["compare"])
print(base.model.targets_by_ref()["BEH-CLEAR.zero"])
print(base.model.bins()["CROSS-CMD.both"].combinations)
```

`query(package, path)` 按 YAML 映射键逐层查找，返回独立副本；缺键或用列表下标会抛出 `ValueError`。这里查定义要拆开 `BEH-CLEAR` 和 `zero`，查引用则用全名 `BEH-CLEAR.zero`，返回 `('TP-RESET',)`。

- `model.targets_by_ref()` 按行为、场景、检查、分档或关联中的覆盖未决问题反查 TP，也计入交叉组合中的普通分档。它不是对全部标签的通用索引。
- `model.obligations()` 遍历 `(target, binding)`。`binding.identity(target)` 返回 `(TP, SCN, BEH.CHK)`，缺省场景为 `None`。查看所属功能用 `model.behaviors[binding.behavior_id].feature`，再查 `model.feature_paths()`。
- `model.bins()` 合并普通分档与交叉分档定义。`binding.bins` 仅是本次关联引用的标识列表，可以为空；不能用它推算命中次数。

<a id="propose"></a>

## 预演修改，不写文件

沿用示例的 `folder` 和 `base`。本例用随附 RTL 作为可复查的依据，证据路径相对 `folder`，无需运行测试。

```python
from hashlib import sha256
from dvspec.model_yaml import dump_model, load_yaml_record
from dvspec.revision import Revision, apply_revision, impact
from dvspec.verification_model import parse_model

evidence = "inputs/GenericBlock/GenericBlock.sv"
goal_path = ["testpoints", "TP-RESET", "goal"]
request = Revision(
    base_sha256=base.sha256,
    producer="design-review",
    observation="目标未说明复位结果的观察时刻。",
    reason="对照同步复位分支，补充沿后采样要求。",
    evidence=[{"path": evidence, "sha256": sha256((folder / evidence).read_bytes()).hexdigest()}],
    changes=[{"op": "replace", "path": goal_path,
              "value": query(base, goal_path) + "；在上升沿更新稳定后观察输出"}],
)
text = dump_model(request.model_dump(exclude_unset=True))
received = Revision.model_validate(load_yaml_record(text))
raw = apply_revision(base, received)
print(impact(base.model, parse_model(raw)))
```

结果为 `['TP-RESET']`。`text` 是可交给发布方的请求，`raw` 是预演得到的模型，不是新文档包。跨进程传递时保留 `exclude_unset=True`，否则 `remove` 可能被误写成带 `value: null` 的操作。

| 操作 | `path` 指向 | `value` |
| --- | --- | --- |
| `add` | 已有父映射下不存在的键 | 必填，例如添加 `implementation_hint` |
| `replace` | 已有键 | 必填且须不同；改关联时替换该 TP 的整个 `bindings` |
| `remove` | 已有键 | 不得提供；同时处理引用，否则整批失败 |

`apply_revision()` 比对旧包摘要、操作路径和修改后的完整模型，失败抛出 `ValueError`，不读取证据文件，不签核。`impact()` 只比较模型；**只改手写正文时**用 `changes=[]`，此处得到 `[]` 不表示没有影响。应把修订后的正文另交发布方，后者负责核实证据、同步文档并重新验收。设计基线或配置改变时重新生成，不能借修订切换 DUT。详见[修订请求](../src/dvspec/spec/Traceability/README.md#revision)。

<a id="accept"></a>

## 核对发布方返回的修订

收到新版目录、对应的原版目录和可信的新版包摘要后，按以下方式接收。两份目录必须是同一模块和配置；`base` 应当是提交请求时使用的版本。

```python
from pathlib import Path
from dvspec.revision import validate_revision

def accept_revision(base, directory: Path, expected_sha256: str):
    current = load_package(directory, base.model.module, base.model.config,
                           expected_sha256=expected_sha256)
    record = validate_revision(base, current, directory)
    print(record.impact.scope, record.impact.fallback_reasons)
    print(record.affected_testpoints)
    return current, record
```

`validate_revision()` 还会读取新版 `revision.yaml`，重放操作、核对附件并重算影响。`record.request` 是原始请求；有多个并行请求时，应比对其内容与自己提交的请求。`record.impact.objects` 列定义变化，`record.impact.bindings` 列关联的前后值；完整范围以 `record.affected_testpoints` 为准，包含已删除的 TP。见[影响报告字段](../src/dvspec/spec/Traceability/README.md#revision-impact)。

只有两份四文件快照时，可用 `dvspec.revision.revision_impact(base, current)` 比较差异，但无法确认发布记录。只有新版时只能检查文档包，不能重放修订。

<a id="reader"></a>

## 在 UCAgent 中查阅规范

`dvspec` 是普通插件，应用任务默认选择它。以下示例要求当前环境可发现该插件；源码仓库自带插件目录。它不提供工作流，不替换默认应用，不向工作区复制文件，也不生成或签核测试结果。

```bash
ucagent --plugin-help dvspec
ucagent --validate-plugin dvspec
```

在开放 `ReadDVSpec` 的任务中，向该工具提交如下参数即可查模型分册。名称区分大小写，不能传任意路径。

```json
{"document": "Model", "start": 1, "count": 20}
```

从 `content` 读取正文，把 `next_start` 作为下一次的 `start`，直到返回 `null`。超出末行时按 `next_action` 调整。可查资料和完整参数见 [`ReadDVSpec` 文档名对照表](api.md#reader)。示例不属于当前 DUT 的证据。

显式插件列表会替换默认列表，须保留 `dvspec`。设置 `plugin.selectors: []` 会关闭查阅工具与短名 Checker，纯框架模式也不会自动启用它。使用工具白名单时还需允许 `ReadDVSpec`。这些设置不影响 Python 直接调用公共库。

<a id="checks"></a>

## 按需选择检查范围

三种检查均只读。`directory` 是工作区内的目录，`module` 指定 DUT。建议同时指定 `config`。它们不需要启动生成流程，不会改写文件或执行验证。

| 输入 | UCAgent Checker | 独立 Python 接口 | 可以确认 |
| --- | --- | --- | --- |
| 一份模型 | `DVSpecModelChecker` | `dvspec.package.validate_model(raw, module, config)` | YAML、身份、引用、绑定与覆盖约束是否合法 |
| 一套文档 | `DVSpecPackageChecker` | `dvspec.package.load_package(directory, module, config)` | 模型有效，设计正文的模型标记与跳转目标有效，计划和索引能从同一份 YAML 重现 |
| 两版文档及 `revision.yaml` | `DVSpecRevisionChecker` | `dvspec.revision.validate_revision(base, current, directory)` | 两版均有效，变更可重放，复核摘要、附件和重验范围匹配。`base`、`current` 由 `load_package` 取得，`directory` 指向新版 |

模型和文档包检查成功时都返回 `planning`。只使用 Python 库时，传入已解析的模型即可得到相同的盘点结果：

```python
from dvspec.planning import plan_audit

planning = plan_audit(base.model, limit=8)
print(planning["checked_outputs"], planning["in_scope_outputs"])
print(planning["unchecked_by_behavior"], planning["unspecified_prerequisites"])
for target, binding in base.model.obligations():
    print(target, binding.scenario, binding.check,
          base.model.effective_checked_ports(binding),
          base.model.effective_prerequisites(target, binding))
```

- `related_ports` 统计与行为相关的端口，`issue_only_ports` 是只关联未决问题的端口。`in_scope_outputs` 不含明确排除的端口。`checked_outputs` 对各项关联的有效比较对象去重，不把输入、触发信号或仅出现在描述中的信号算作已比较。上例的两个方法分别返回实际端口列表、实施前提对象或 `None`；不要只读 CHK 或 TP 的默认值。
- `unchecked_by_group` 按接口组列出没有任何判据直接比较的输出；`unchecked_by_behavior` 只看当前行为。某个输出在写入时被比较，仍可能在复位时漏查。也可能它只是该行为的采样条件，需要结合 `observe` 和 `compare` 判断。
- `unspecified_prerequisites`、`internal_observation`、`integration` 和 `environment_required` 分别统计实施前提待确认、需要内部观测、需要联调和明确要求环境的目标。后几类可重叠。没有声明不等于没有要求。
- `status: partial` 提示有待核对的输出、缺少实施前提、无判据行为或未决问题；`accounted` 只表示未发现这几类缺口。`implementation_only` 单列没有独立规格或标准依据的行为。`count` 为总数，`examples` 最多显示 `limit` 项，默认 8。任何状态都不代表覆盖率或测试结果。

例如交付前已有新旧两份目录，把下面的 `checker` 放到已启用 `dvspec` 的目标阶段中。`directory` 和 `base_directory` 均相对当前任务工作区，指向目录而非 YAML 文件。阶段使用 `Check` / `Complete` 触发检查，不把 Checker 名称当作工具调用。

```yaml
checker:
  - name: check_revision
    clss: DVSpecRevisionChecker
    args:
      module: GenericBlock
      config: Generic
      base_directory: inputs/original
      directory: inputs/revised
```

只检查新版时改用 `DVSpecPackageChecker` 并去掉 `base_directory`。两种检查都可传 `expected_sha256` 固定新版的文档包摘要。仅有 YAML 时用 `DVSpecModelChecker`，不传包摘要。参数、返回字段和失败码见 [Checker 对照表](api.md#checkers)。

`DVSpecRevisionChecker` 会重算[影响报告](../src/dvspec/spec/Traceability/README.md#revision-impact)。如果 `affected_count` 大于 `affected_testpoints` 列表长度，说明结果只展示部分目标。自动处理时使用 `validate_revision()` 返回的完整记录。

离线检查不读取项目原文或外部验证日志，不判断自然语言是否准确，也不证明发布者身份。需要确认实现和预期时，请在具备原始证据的项目中复核。不要用自报的摘要代替可信的版本来源。

<a id="author"></a>

## 为其他文档工具生成视图

从零建模时，`dvspec.verification_model.draft_model()` 接受关键字参数 `module`、`config`、`parameters`、`generation_status`、`baseline`、`rtl_sha256`、`rtl_path`、`port_shapes`（端口名到形状的映射）。返回待补全的字典，按[模型字段](../src/dvspec/spec/Model/README.md#yaml-reference)填写后，再用 `dump_model()` 写成 YAML 文本。`load_yaml_record()` 只负责读 YAML；`parse_model(raw)` 才检查完整模型和引用，`validate_model(raw, module, config)` 还校验模块和配置。

沿用上例，用同一份 YAML 同时生成预览、计划和索引，再在内存中核对四份文件：

```python
from dvspec.model_views import model_files, render_views
from dvspec.package import validate_package

model_name, design_name, plan_name, trace_name = model_files(base.model.module)
views = render_views(base.model, base.raw)
payload = {model_name: base.raw.encode(), **{name: body.encode() for name, body in views.items()}}
preview = validate_package(payload, "GenericBlock", "Generic")
print(preview.sha256)
```

`validate_package(files, module, config=None, *, expected_sha256=None)` 接收文件名到原始字节的映射，返回与 `load_package()` 相同的 `Package` 类型。不要用重新排版的 YAML 搭配旧视图。

正式设计由人或工具另行撰写时，使用 `dvspec.model_views` 的 `design_scaffold(module, config)` 起草，保留指向模型和索引的链接以及必要锚点。用 `render_views(model, raw, preview=False)` 只生成计划和索引。复核正文后用 `seal_document(body, module, raw)` 绑定模型；再次编辑前用 `dvspec.package.authored_body(design)` 去掉绑定尾标。绑定不代表文字已经过源码复核。

需要[通用知识库](../src/dvspec/spec/Extensions/README.md#catalog)时，`dvspec.knowledge.lookup(None)` 列出目录，`lookup("back_to_back")` 返回连续操作的候选行为、场景和配对。候选需结合 DUT 逐项判断，不是已确定的验证要求。

在可直接导入 `dvspec` 的环境中，进入 `DVSpec/src/dvspec/spec/` 后，可以用以下两条命令分别查询场景、对照[独立评审示例](../src/dvspec/spec/Extensions/knowledge_review.json)检查计划关联：

```bash
python -m dvspec.knowledge --scenario back_to_back --json
python -m dvspec.knowledge --review Extensions/knowledge_review.json --plan Model/example/GenericBlock_model.yaml
```

`--plan` 必须配合 `--review` 使用。评审检查完整候选集，不能同时传筛选条件。检查结果反映是否已评审和关联，不代表实际验证覆盖率。

## 离线分发规范

只需阅读规范时，保留 `DVSpec/README.md`、`DVSpec/docs/integration.md`、`DVSpec/docs/api.md` 和 `DVSpec/src/dvspec/spec/` 的相对位置一起分发。文档、模板和示例可以离线查阅，无需安装 UCAgent。这个文档包不含 Python 实现。
