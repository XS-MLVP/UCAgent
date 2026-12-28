# 母工作流 Checker 生成子系统二次开发

本篇说明如何修改母工作流的 Checker 规划、生成、模板、fixture 和注册系统，让后续生成的业务工作流具备准确的验收能力。读者面向维护 `tools/workflow_checker_generator/`、Builder 中心 spec 和母阶段验收的开发者。

Checker 决定母阶段或生成业务阶段是否达到验收标准，这里要区分两类：
- 根 config 注册的母 Checker：检查 `wfgen/` 和构建进度；
- `workflow_build.yaml` 规划的业务 Checker：由生成器落盘到 `workflow/`。

两类都遵循 UCAgent Checker 协议，但修改入口和交付位置不同。

## 二次开发目标

常见工作包括新增通用 rule type、增强 AST/docstring 校验、改进自动 fixture、修复注册参数、加强路径规范化或完善 Checker direct runner。业务专属判定优先通过中心 spec 内联 source 表达，只有多个业务稳定复用同一规则时才放进公共模板。

## 母工作流修改入口

- `tools/workflow_checker_generator/core.py`：spec、源码、fixture、注册和报告。
- `tools/workflow_checker_generator/templates.py`：通用规则 renderer。
- `tools/workflow_builder/core.py`：从中心 workflow spec 直接生成业务 Checker。
- 根 `config.yaml` 和母 Checker 模块：母阶段自身验收。
- `guide_doc/stage_check_guide.md` 与阶段 GuideDoc：失败说明和修复方向。
- `regression/run_checker_description_regression.py` 及 delivery contract：协议回归。

## 真实生成链路

Checker 的中心规划位于 `workflow_build.yaml` 的 `workflow_spec`。Builder 据此生成源码和 fixture；配置生成器在写正式运行配置时再注入阶段注册。在 `examples/workflow_builder/` 下检索相关实现：

```bash
grep -RnE 'Checker|checker_spec|workflow_spec' tools/workflow_builder tools/workflow_checker_generator tools/workflow_evaluation_control regression
```

## docstring 和构造参数

UCAgent 在生成阶段信息时通过 `Checker.__str__()` 读取 `do_check()` 的 docstring；只写类上的 `description` 填补不了缺失的方法文档。`do_check()` 的 docstring 应写明检查对象、通过条件和失败含义，生成工作流的 checker spec 同时也需要填写独立、具体的 `description`。

配置注册里的参数名、必填性和默认值要与 Python 构造函数完全对齐：多传参数会在实例化时报错，漏掉必填参数会让阶段跑不起来。只有明确支持目录遍历的 Checker 才适合接收目录参数，工作流阶段的 `reference_files` 依然只列具体文件。

## 判定语义

Checker 需要清晰区分五种情况：

- 文件不存在或无法解析。
- 结构字段缺失或类型不对。
- 结构正确但业务语义未满足。
- 依赖条件尚未就绪，例如后续章节或可选输出还不存在。
- Checker 自身抛出了异常。

早期阶段不要把可选输入当成必填文件。版本或进度校验要贴合当前阶段的真实语义——例如“最新快照章节等于当前章节时版本保持一致”，避免用永远无法成立的全局等式制造误报。

## 关键业务代码分析要求

生成的 `docs/05开发者文档-checkers.md` 应对每个 Checker 给出真实源码与分析：

1. 类定义、构造函数和 `do_check()` 调用入口。
2. 输入路径、字段及规范化规则。
3. 主要条件分支和错误码对应关系。
4. 这些条件如何证明用户需求，而非只检查格式存在。
5. 正向 fixture、单一错误负向 fixture 和边界 fixture。
6. config 中的注册片段及参数映射。
7. 修改阈值、字段或依赖后需要联动调整的阶段和测试。

代码片段要摘自最终生成的真实文件，标出相对路径和关键行附近的符号。分析中注明业务规则的出处；如果原需求未规定，则说明这是首阶段计划补充的设计决策。

## 防止误报和漏报

最小 fixture 每次只改一个条件，方便定位失败原因——如果一个负向 fixture 同时破坏五个字段，就看不出 Checker 到底验了哪条规则。Checker 避免依赖当前时间、随机顺序或绝对路径；比较路径前先做规范化，防止 `.//workflow/x` 和 `workflow/x` 因字面差异误判。

问题严重程度直接对应影响面：会阻断 UCAgent 启动、导致无限重试、破坏正式文件或误报完成的缺陷优先级最高；文档措辞、非关键提示和可选优化则不要升级为阻断阶段的问题。

## 修改清单

- 同步更新中心 checker spec、生成模板、注册和阶段参数。
- 确保 docstring 说明实际检查内容。
- 补充实例化测试和参数注册一致性测试。
- 为每项业务规则准备正反证据。
- 确认 Checker 自身异常不会伪装成业务失败。
- 运行 Checker 生成回归和相关全流程检查。

## Checker spec 的中心地位

Checker spec 是判定实现、fixture、测试与阶段注册的统一来源。`workflow_build.yaml` 里每个 Checker 应写全名称、描述、入口、规则或源码、fixture、tests 和 register。Builder 先把中心定义写成 `.workflow/checker_specs/<name>.yaml`，再调用 checker generator 生成文件，避免阶段 config、Python 代码和测试各自维护一套口径。

Checker 描述要讲清“拿什么证据证明什么业务条件”。比如只写“检查报告”缺少对象、字段和失败含义；写成“读取 `validation_report.json` 的 `status`、`missing_assets` 和 `output_sha256`，确认 DOCX 可解析且无缺失必需素材”才能有效指导 Agent 和评估者。

## spec 结构校验代码分析

源码位置：`tools/workflow_checker_generator/core.py`，符号 `_validate_spec()`。

`_load_yaml()` 先校验顶层 mapping，`_validate_spec()` 再核对名称、入口、规则或源码，以及测试和内联源码对应的 fixture。中心 `validate_workflow_spec_contract()` 和生成的 `.workflow/checkers/checker_spec_checker.py` 会继续检查详细描述、参数与测试结构。通过生成器的局部校验只说明 spec 可用于生成，阶段注册和 direct 测试仍要单独跑通。

即便 spec 提供了 `source`，结构校验也不能跳过：source 和 entry 要一致，测试和注册参数同样要验收。无论走规则模板还是内联源码，交付质量标准是一致的。

## AST 与 docstring 校验

源码位置：`tools/workflow_checker_generator/core.py`，符号 `_validate_inline_source()`。

以下为省略实现细节的伪代码，完整实现见上述源码。

```text
tree = ast.parse(source)
class_node = next(
    node for node in tree.body
    if isinstance(node, ast.ClassDef) and node.name == entry["class_name"]
)
if not any(base.id == "Checker" ... for base in class_node.bases):
    raise CheckerGenerationError(...)
method = next(node for node in class_node.body if node.name == entry["method"])
if method is None or not ast.get_docstring(method):
    raise CheckerGenerationError(...)
```

AST 校验要求顶层入口类直接继承 `Checker` 或以 `.Checker` 结尾的属性基类，并检查入口方法是否带有 docstring。不过 AST 查不出导入依赖缺失、构造参数不匹配或判定逻辑错误，因此生成后还需要跑 `make check_checkers` 和 `make test_checkers`。

业务 `description` 说明要验证的需求，`do_check()` docstring 则作为 UCAgent 阶段信息展示的检查描述，两处都写具体更稳妥。

## 自动 fixture 生成分析

源码位置：`tools/workflow_checker_generator/core.py`，符号 `_materialize_auto_tests()`。

以下为省略实现细节的伪代码，完整实现见上述源码。

```text
if rule_type == "json_required_keys":
    fixtures[valid_path] = json.dumps({key: 0 for key in keys})
    fixtures[invalid_path] = json.dumps({key: 0 for key in keys[:-1]})
    tests = [
        {"expected_pass": True, ...},
        {"expected_pass": False, ...},
    ]
```

开启 `auto_tests: true` 后，生成器会为规则模板构造最小正反样例并回写 spec 的 `tests`：
- `required_keys` 的负向样例去掉最后一个键；
- `numeric_range` 对照最小值和最大值加一；
- `file_exists` 对照文件存在与不存在；
- `command_exit_code` 使用 `allowed_commands` 第一项执行 Python `-c` 片段，默认预期退出码为 `0`（其他命令或退出码需要显式提供测试）。

内联源码则需要显式提供 fixture 以及通过/失败用例。自动 fixture 主要验证模板基本行为，替代不了业务 fixture——例如只检查“字段存在”时如果还需校验字段间的业务约束，就应该补充显式 fixture 或写内联 Checker，避免往通用模板里不断硬塞业务特例。

## 模板代码分析：JSON 必需字段

源码位置：`tools/workflow_checker_generator/templates.py`，符号 `_render_json_required_keys()`；下例为生成后的检查主体片段。

```python
target = self._resolve()
if not target.is_file():
    return False, {"error": "CHECKER-DATA-001: JSON result file not found", "path": self.path}
data = json.loads(target.read_text(encoding="utf-8"))
if not isinstance(data, dict):
    return False, {"error": "CHECKER-DATA-002: JSON top-level must be mapping", "path": self.path}
missing = [key for key in self.required_keys if key not in data]
```

文件缺失、顶层非 mapping、缺必需键依次返回 `CHECKER-DATA-001`、`CHECKER-DATA-002`、`CHECKER-DATA-003`，JSON 解析等异常统一落入 `CHECKER-DATA-999`。`_resolve()` 把路径限制在 workspace 内，`(passed, evidence)` 会带出路径和缺失键等证据。

需要注意“键存在”不检查值类型和业务含义。如果业务要求 `status == completed` 或哈希非空，应选用更匹配的规则或写业务 Checker，不要把文档里写了一堆条件却只用 required keys 实现。

## 模板代码分析：数值范围与命令

`numeric_range` 模板会显式排除 `bool`（因为在 Python 中 `bool` 是 `int` 的子类）。上下界采用闭区间，若改为开区间会改变业务语义，需同步调整 spec 与 fixture。目前字段缺失和非数字共用同一个错误分支；如果 Agent 修复时需要区分两者，可以拆出新错误码并配一条单一负向用例。

`command_exit_code` 模板只允许 `self.command[0]` 出现在 `allowed_commands` 中，通过参数数组调用 `subprocess.run()`，并固定设置 cwd、capture、text 和 timeout，不经过 shell 拼接，避免用户输入变成管道或重定向。stdout/stderr 只保留尾部截断内容，防止 Checker 返回过长日志撑爆上下文。

程序名白名单挡不住同一可执行文件下的危险参数。对于 `python -m py_compile`、指定 `make check` 这类可控命令这样写足够；一旦涉及用户可控的任意参数，还需要加上参数模式、工作目录和输出路径限制。

## 注册代码分析

源码位置：`tools/workflow_checker_generator/core.py`，符号 `_register_checker()`；下例省略了校验和文件写入。

```python
expected = {
    "name": spec["name"],
    "clss": f"{Path(spec['entry']['file']).with_suffix('').as_posix().replace('/', '.')}.{spec['entry']['class_name']}",
    "args": args if isinstance(args, dict) else {},
}
existing = next((item for item in checker_list if isinstance(item, dict) and item.get("name") == spec["name"]), None)
```

UCAgent 配置字段用的是 `clss`（而不是 `class`）。生成器会自动把文件路径去掉 `.py`、斜杠替换为点，再拼上类名，手工写配置时很容易漏掉或拼错。已有同名项时原地更新而非重复追加，保证阶段检查顺序稳定。

注册信息写入主 `config.yaml` 的 `stage[].checker`。独立生成器省略 `register.stage` 时默认挂到第一阶段，指定了不存在的阶段则返回 `CHECKER-GEN-CFG-003`。中心工作流建议显式绑定使用阶段，并用导入、签名核对和实例化测试验证 `args`。

## Checker 物化主链

源码位置：`tools/workflow_checker_generator/core.py`，符号 `generate_checkers_from_specs()`。

主链按顺序完成：解析 spec → 结构校验 → 生成自动测试 → 写入显式 fixture → 选择内联 source 或模板 renderer → 写入 Checker 源码 → 可选注册，每一步更新 `CheckerGenerationReport`。任意环节失败时都要带出当前 spec 标识，方便批量生成时快速定位问题项。

Builder 调用时固定传 `update_config=False`，由 config generator 在后续统一注入中心阶段规范；独立生成器则可以直接注册进 `config.yaml`。修改这个开关时留意别产生重复注册或漏注册。

## 二次开发案例：扩展业务 Checker 生成能力

以 DOCX 工作流的 `DocumentIntegrityChecker` 为例：它需要确认输出文件不只是挂了 `.docx` 后缀的空壳。构造参数包括相对工作流根的文档路径、必需章节清单和最少图片数；检查方法用 `zipfile` 或 `python-docx` 解析文档，验证 ZIP 完整性、正文段落、标题、关系文件和图片引用，并逐项返回证据。

用例设计上，正向 fixture 放一份最小合法 DOCX；负向 fixture 分别覆盖损坏 ZIP、缺少章节、图片关系丢失和文档路径逃逸。spec 注册在生成文档后的阶段，reference 指向具体的 DOCX 和结构化报告；开发者文档则引用实际的解析源码，说明为什么不能只看文件存在和文件大小。

如果后续新增“页眉必须包含版本号”的要求，需要把需求引用、Checker 构造参数或规则、fixture、阶段任务、开发文档和 `eval_checkers` 业务覆盖一起改到位，只改说明文字不起作用。

## 误报诊断方法

某个阶段反复检查失败时，先用 `make test_checkers` 重跑 spec 用例，再用阶段实际注册的 `args` 和当前工作区文件复现。按顺序排查：
1. 输入文件是否已经生成；
2. 路径比较是否一致；
3. 可选文件是否被误设为必填；
4. fixture 是否落后于当前 schema；
5. 报错究竟出自 import、文件解析还是实际业务条件。

之前遇到过 `.//workflow/x` 和 `workflow/x` 按字面比较导致误判的问题，这类问题要在路径生成和比较层做规范化，而不是要求 Agent 去凑奇怪的路径格式。也遇到过“最新快照版本必须总等于当前版本”在同阶段批内更新时误报，把条件限定到同章节或同检查点语义即可解决。

## 扩展点、修改影响与回归矩阵

| 修改 | 同步范围 |
| --- | --- |
| 新 rule type | spec 校验、renderer、自动 fixture、文档和回归 |
| 修改构造参数 | template、register args、config、实例化测试 |
| 修改路径规则 | `_safe_resolve`、模板 `_resolve`、符号链接和越界 fixture |
| 修改错误码 | FAQ、阶段修复提示、评估证据和负向测试 |
| 修改 `clss` 注册 | UCAgent 加载、配置生成、静态 import 回归 |
| 修改业务语义 | 用户需求、中心 spec、正反 fixture、阶段和开发文档 |

Checker 回归要同时验证“该通过的通过、该失败的失败”。只跑正向样例测不出无条件 `return True` 的空实现。

## 母构建 Checker 完整索引

以下类定义在 `tools/workflow_builder/uc_checkers.py`，大部分继承 `WorkflowBuildConfigChecker` 并复用其 workspace 路径与证据处理逻辑。`WorkflowGeneratedCheckerChecker`、`WorkflowGeneratedConfigChecker` 和 `WorkflowBusinessToolGenerationChecker` 目前未在主 `config.yaml` 注册；其余主流程绑定见下方 alias 表。

| Checker 类 | 检查对象 | 主要失败意义 | 二次开发注意 |
| --- | --- | --- | --- |
| `WorkflowBuildConfigChecker` | `workflow_build.yaml` 的基本结构、路径与核心约定 | 中心设计不可解析或无法驱动后续生成 | 共享基类，调整通用路径/读取行为会影响绝大多数母 Checker。 |
| `WorkflowInputExampleManifestChecker` | `input_example_manifest.yaml` 的用户样例清单、文件存在性和归类 | 输入规范对真实样例覆盖不完整 | 新增样例类型时保持未知/可选分类可表达，避免硬编码特定业务扩展名。 |
| `WorkflowBuildOutputChecker` | Builder 初始产物、目录与报告 | Builder 返回成功但固定交付物缺失 | 新交付物需同步 BuildReport 和 delivery regression。 |
| `WorkflowMinimalInitChecker` | 烟雾工作流的最小可运行骨架 | 尚未到完整实现阶段就无法闭环运行 | 最小可用，只检查本阶段已承诺的文件，避免留空壳。 |
| `WorkflowEnvironmentSetupChecker` | 生成的 Makefile、`ucagent_setup.sh`、`setup.py`、schema 和 requirements | 子工作流不可移植或配置无法生效 | 区分 Python 依赖与非 Python 注释安装说明，测试 dry-run 与重复执行。 |
| `WorkflowMCPToolIntegrationChecker` | 工具源码、config 注册、import、参数和直接/MCP 调用 | 工具文件存在但 UCAgent 无法调用 | 新返回结构或 adapter 需同步修改 direct 和 MCP 证据。 |
| `WorkflowGeneratedCheckerChecker` | 生成 Checker 源码、docstring、fixture、注册和正反运行 | Checker 无法加载、参数错或判定无效 | 防止无条件通过，同时避免用未来阶段产物误报当前阶段。 |
| `WorkflowGeneratedConfigChecker` | 生成 config/inc 的语法、必需字段与基本注册 | 运行配置无法加载 | 配置字段改动时同步生成器与该 Checker。 |
| `WorkflowRuntimeConfigAuditChecker` | 阶段 reference/output 具体文件、可达性、占位符、Tool/Checker/GuideDoc 闭包 | 配置能解析却会在运行时卡死或读不到文件 | 路径比较先规范化；reference/output 不列目录；避免针对某个 `{INPUT}` 表象写特例。 |
| `WorkflowGeneratedGuideDocChecker` | 生成 GuideDoc 的语义章节、操作证据、注册与详细度 | Agent 虽能读文档却无法按步骤执行 | 多语言标题通过稳定 section id 处理，不硬编码中文标题。 |
| `WorkflowMigrationPackageChecker` | 迁移包文件清单、相对路径、哈希、可解压与迁移后检查 | 开发机通过但交付到新环境失败 | 在新临时根下验证，防止依赖绝对路径偶然过关。 |
| `WorkflowToolGenerationChecker` | tool spec、生成状态、基础源码/测试结构 | 生成闭环未建立 | 工具类 Checker 基类，通用规则不混入特定业务文件名。 |
| `WorkflowGeneratedToolChecker` | 单个烟雾业务 Tool 的源码、spec、fixture 与运行结果 | 代表性 Tool 不可用，后续批量生成不可信 | 检查参数由当前 spec 提供，不假设 `diag_checker*.py` 等偶然文件。 |
| `WorkflowBusinessToolGenerationChecker` | 全部规划业务 Tool 的数量、生成、注册、测试与需求覆盖 | 只有烟雾 Tool，业务能力交付不完整 | 允许后续新增 Tool，每个都要回到 manifest/spec 补齐测试证据。 |
| `WorkflowGuideDocSpecChecker` | 文档 spec 的目标路径、类型、section id、详细度与注册计划 | 未经规划就批量生成文档 | 区分 GuideDoc 和 human docs，防止用代码块灌水绕过字数规则。 |
| `WorkflowRequirementCoverageChecker` | requirements manifest 中需求到 Tool、Checker、config、GuideDoc、docs 的可追踪映射 | 产物形式齐全但偏离用户需求 | 同一类以多个 alias 在不同阶段使用，阈值随阶段递进而非一开始要求最终产物。 |
| `WorkflowImplementationPlanChecker` | 初始实施计划的阶段、Tool、Checker、GuideDoc、产物和作用描述 | 母 Agent 未先建立可执行蓝图 | 类/方法 docstring 与计划正文详细度一起测；最小示例标明不满足正文字数。 |
| `WorkflowLivingPlanChecker` | 每阶段标记、追加内容和前序保留 | 后续阶段与前序设计脱节或覆写历史 | 修改 marker 后同步 appender、FAQ、UI 解析和 living-plan regression。 |
| `WorkflowUserDocsChecker` | README、01–05 用户/开发文档、目录、字数、真实源码分析 | 生成工作流无法供人使用或继续开发 | 保留格式与内容自由度；源码片段摘自真实生成文件。 |
| `WorkflowDependencyChecker` | `requirements.txt` 的 Python 依赖、非 Python 工具注释与安装方法 | 用户无法还原运行环境 | 不编造未验证的版本号；可选系统工具说明降级行为。 |

## 评估与增量 Checker 完整索引

以下类定义在 `tools/workflow_evaluation_control/uc_checkers.py`。它们关注评估/增量流程本身的规范性：报告是否按要求收集证据、改动是否受批准约束，以及部署后的回归是否真正完成。

| Checker 类 | 作用 | 二次开发重点 |
| --- | --- | --- |
| `EvaluationJsonReportChecker` | 验证指定 eval 报告 run 的 schema、status、checks、findings、metrics 与本轮身份 | 报告规范变化时同步 schema、模板与校验，不只检查 JSON 可解析。 |
| `EvaluationGuideCoverageChecker` | 验证评估/增量 GuideDoc 是否覆盖必需规则、严重度和执行约束 | 新 check id 同步更新 GuideDoc 和 coverage 清单，避免要求每阶段重读全部长文。 |
| `StaticAuditCoverageChecker` | 确认静态审计覆盖本评估域所有必需规则 | 对比 rule id 和实际 evidence，不用单个“审计成功”布尔值替代。 |
| `IncrementalAuditCoverageChecker` | 确认增量阶段已完成批准新鲜度、候选、边界、部署与回归审计 | 修改状态机后同步审计规则，防止正式文件已替换却卡在等待再批准。 |
| `IncrementalContextReportChecker` | 验证当前 inc run 的认知清单、目标批准、索引与阅读预算 | “初步了解”检查重在导航性而非强制全文打卡或字节总量。 |
| `IncrementalApprovalChecker` | 验证批准/建议的 source、run、fingerprint、decision 及 current 状态 | 禁止 Agent 自批；来源 finding 变化后旧批准及时失效。 |
| `EvaluationStageGateChecker` | 检查评估阶段是否只执行允许操作、写入正确报告并满足完成门槛 | 调整 eval 职责拆分时同步 gate，防止 `eval_tools` 越界评估环境或启动子流程。 |
| `EvaluationEvidenceChecker` | 检查 finding/check 的证据是否指向具体文件、符号、命令或结果 | 无证据的断言不能放行；证据路径可追踪且不越界。 |
| `IncrementalApplicationChecker` | 验证 approved target 到 candidate mapping、部署记录、哈希、备份和未完成项映射 | 生成候选计划不等于完成修复，需要核对正式文件落盘结果。 |
| `IncrementalRegressionChecker` | 核对部署记录、配置语法和正式 `make check` 回执的路径及指纹 | 非零退出时，仅当具备对应回执与 open finding 且属于超授权或外部阻塞时才允许结束，并设 `repair_succeeded: false`。 |

## 配置 alias 与实现类映射

配置里的 Checker `name` 是阶段语义 alias，`clss` 才是 Python 实现。同一个类可以在多个阶段以不同 args 和 alias 复用。修改类签名时请对照下面全部映射逐一排查，不要改完第一个搜索结果就收工。

| 实现类 | 当前主配置 alias |
| --- | --- |
| `WorkflowLivingPlanChecker` | `living_plan_update_check` |
| `WorkflowRequirementCoverageChecker` | `requirements_manifest_check`、`initial_build_requirement_coverage`、`initial_template_requirement_coverage`、`smoke_manifest_check`、`final_requirement_coverage` |
| `WorkflowImplementationPlanChecker` | `workflow_implementation_plan_check` |
| `WorkflowInputExampleManifestChecker` | `input_example_manifest_check` |
| `WorkflowBuildConfigChecker` | `workflow_build_config_check` |
| `WorkflowBuildOutputChecker` | `workflow_builder_output_check` |
| `WorkflowToolGenerationChecker` | `workflow_tool_generation_check` |
| `WorkflowGeneratedToolChecker` | `workflow_business_tool_spec_check`、`workflow_generated_tool_check`、`workflow_generated_tool_strengthened_check` |
| `WorkflowMinimalInitChecker` | `workflow_minimal_init_check` |
| `WorkflowEnvironmentSetupChecker` | `workflow_environment_setup_check` |
| `WorkflowMCPToolIntegrationChecker` | `workflow_mcp_tool_integration_check`、`full_mcp_tool_integration_check` |
| `WorkflowRuntimeConfigAuditChecker` | `runtime_config_reference_audit` |
| `WorkflowGuideDocSpecChecker` | `guidedoc_spec_check` |
| `WorkflowGeneratedGuideDocChecker` | `generated_guidedoc_check` |
| `WorkflowUserDocsChecker` | `generated_user_docs_check` |
| `WorkflowDependencyChecker` | `generated_dependency_check` |
| `WorkflowMigrationPackageChecker` | `generated_migration_package_check`、`final_migration_package_check` |

`inc.yaml` 中的映射如下：
- `generated_workflow_context_complete` -> `IncrementalContextReportChecker`
- `approved_changes_deployed` -> `IncrementalApplicationChecker`
- `applied_changes_have_approval`（部署阶段）与 `all_current_approvals_deployed`（最终阶段）-> `IncrementalApprovalChecker`
- `incremental_report_complete` -> `EvaluationJsonReportChecker`
- `incremental_guide_complete` -> `EvaluationGuideCoverageChecker`
- `incremental_static_audit_covered` -> `IncrementalAuditCoverageChecker`
- `incremental_make_check_passed` -> `IncrementalRegressionChecker`

`eval_*.yaml` 中的映射如下：
- 报告 alias `tools_report_complete`、`checkers_report_complete`、`flow_report_complete`、`env_report_complete`、`run_report_complete` -> `EvaluationJsonReportChecker`
- 指导 alias `tools_guide_complete`、`checkers_guide_complete`、`flow_guide_complete`、`env_guide_complete`、`run_guide_complete` -> `EvaluationGuideCoverageChecker`
- 仅 `eval_flow.yaml` 额外注册 `evaluation_contract_complete`（`EvaluationGuideCoverageChecker`）与 `deterministic_audit_covered`（`StaticAuditCoverageChecker`）
- `EvaluationStageGateChecker` 与 `EvaluationEvidenceChecker` 当前未在七份母流程 YAML 中注册。

## 修改 Checker 的标准步骤

1. 先写清楚一句可验证的命题——“通过时究竟证明了什么”，再判断它属于母构建、评估增量还是生成的业务 Checker。
2. 梳理当前阶段已存在的具体文件和字段，把尚未产生的输出放到后阶段检查或设为显式可选，不要用目录充当 reference 文件。
3. 编写清晰的 docstring、构造参数、路径规范化、分支错误码和有价值的 evidence；异常发生时不要捕获后伪装成业务失败。
4. 在所有 YAML 中搜索对应的 `clss` 和 alias，核对 args 名称、类型、必填性和默认值是否与构造函数签名一致。
5. 补全最小正向 fixture、每次只破坏一个条件的负向 fixture、边界 fixture、import/实例化测试以及配置集成测试。

## 继续阅读

Checker 规定了“什么算完成”，GuideDoc 则告诉 Agent “怎样稳定做到”。请继续阅读[指导文档简介](04_guide_docs.md)，了解阶段指导、FAQ、最小样例与 Checker 语义如何保持一致。