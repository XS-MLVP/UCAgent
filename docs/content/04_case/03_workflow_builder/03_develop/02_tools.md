# 母工作流 Tool 生成子系统二次开发

本篇说明如何修改母工作流的 Tool 生成子系统，即调整 `tools/workflow_tool_generator/`、其 UCTool 包装、母配置注册和相关回归测试，让后续生成的业务工作流获得新的工具模板、spec 字段、写入策略或注册能力。

Tool 既是母工作流向 UCAgent 暴露的确定性能力，也是母工作流交付给子工作流的产物类型。开发者需要同时理清“生成器自身的 UCTool”和“生成器产出的业务 Tool”，实际代码改动主要落在前者的源码、spec 规范和模板上。

## 二次开发目标

适合在本子系统完成的任务包括：增加通用工具模板、扩展 tool spec schema、调整已有文件覆盖策略、增强路径安全校验、调整 config 注册方式、完善工具测试基线或修复生成状态记录。专有业务算法写在 tool spec 的描述中，并在生成的 Python 骨架内实现；`from_spec` 不读取内联业务源码。

## 母工作流修改入口

- `tools/workflow_tool_generator/core.py`：spec 校验、生成状态、文件写入与注册。
- `tools/workflow_tool_generator/templates.py`：内置工具与通用源码 renderer。
- `tools/workflow_tool_generator/uc_tools.py`：供母 Agent 调用的参数模型和 UCTool。
- 根 `config.yaml`：配置哪个母阶段调用生成器以及传入哪些 spec。
- `guide_doc/stages/`：说明母 Agent 如何准备 spec 与批量生成。
- `regression/`：工具描述、交付规范和稳定性回归。

下文提到的 DOCX 工具案例，用来演示如何验证母生成器扩展是否能够支撑某类业务，而不是要把 DOCX 逻辑塞进 WorkflowToolGenerator。

## 真实生成链路

工具生成入口在 `tools/workflow_tool_generator/`。中心设计和需求清单先规划工具职责，再由独立的 `.workflow/tool_specs/<name>.yaml` 定义名称、参数、输出、错误和测试。生成器读取这些 spec，在 `tools/` 下生成 Python 骨架并更新注册；母构建器 `tools/workflow_builder/core.py` 负责通用环境、README 和工程骨架。

在 `examples/workflow_builder/` 下检索工具相关实现：

```bash
grep -RnE 'tool_spec|GeneratedTools|tools\.' tools/workflow_builder tools/workflow_tool_generator regression
```

不要只去修改某次 `workspace_x/workspace/workflow/tools/` 里的生成文件，那种改法不会惠及下一次构建。

## 接口结构

每个工具应有稳定的名称、清晰的 docstring、可序列化参数和结构化返回值，推荐格式如下：

```python
{
    "ok": True,
    "data": {"output_path": "output/example/document.docx"},
    "errors": [],
    "warnings": [],
    "meta": {"tool": "BuildDocument", "version": 1},
}
```

失败时 `ok` 设为 `False`，`errors` 中给出稳定错误码、可执行的修复提示以及出错字段或路径。异常时不要吞掉错误后返回成功，也不要只往终端打印文本让 Agent 自己猜结果。

## 关键业务代码分析要求

生成的 `docs/04开发者文档-tools.md` 需要针对每个工具引用真实源码片段，不能用伪代码代替。每个工具至少说清以下六点：

1. 入口函数或类如何接收参数，并做类型、路径和业务前置校验。
2. 核心算法或第三方库调用如何把输入转换成业务产物。
3. 写文件时如何限制到允许目录、使用临时文件以及处理部分失败。
4. 异常如何映射为结构化错误，哪些错误允许重试。
5. 注册代码如何让 UCAgent 发现工具，配置参数与 Python 签名是否一致。
6. 正向、边界和失败测试各自覆盖哪条分支。

源码片段要标出相对路径和符号名，并在片段后面解释关键变量与控制流，避免整文件照搬。如果工具由模板生成，也说明模板来源以及生成后文件里的改动。

## 写入和命令边界

Tool 只能在业务工作流允许的目录中写入。构建阶段的临时数据放在工作区 `tmp/`，不要把调试脚本散落在 `wfgen/` 里。执行批处理或外部程序时，使用命令白名单、参数数组、超时和返回码检查，不要把用户输入直接拼接成 shell 命令。

路径校验先做解析和规范化，再判断归属，防止 `..`、符号链接和绝对路径逃逸。光有输出目录还不够，工具还需检查文件大小、格式或能否重新解析。

## 并行和性能

独立工具可以由 Agent 并行生成或测试，但共享注册文件和中心 spec 的写入需要串行协调。生成阶段不需要加“每次回复只能调用一个工具”的硬性限制；真正需要控制的是避免并发改写同一文件，并在批量生成完成后集中跑一次综合检查。

## 修改清单

- 更新中心 tool spec 和 requirements manifest。
- 更新生成器模板或通用逻辑，而不是只修补单个生成文件。
- 同步更新注册逻辑、GuideDoc 和开发者文档生成规则。
- 补充正向、负向、边界和路径逃逸测试。
- 运行工具生成器回归及总 `make regression`。

## Tool spec 到源码的完整数据流

首阶段先在 requirements manifest 和实现计划里定下工具职责，设计阶段再编写各个工具 spec。生成器校验 spec、生成骨架并保存生成状态，按需更新 `config.yaml`。业务阶段先生成骨架，再补齐真实算法；启动时由 `tools/mcp_adapters.py` 读取 spec，生成 UCTool 适配类并通过 `--ex-tools` 暴露给 UCAgent。

一份好维护的 spec 应写明名称、描述、`entry.file`、`entry.class_name`、`entry.method`、`inputs`、`outputs`、错误定义和测试用例。调用阶段和业务算法都能追溯到设计，`existing_policy` 则作为生成器调用参数传入。输入字段需写清类型、是否必填及含义，输出字段要方便下游 Agent 和 Checker 稳定读取。

## 路径安全代码分析

源码位置：`tools/workflow_tool_generator/core.py`，符号 `_safe_resolve()`。

```python
def _safe_resolve(root: Path, rel_path: str) -> Path:
    path = Path(rel_path)
    if path.is_absolute() or ".." in path.parts or not rel_path:
        raise ToolGenerationError("TOOL-GEN-PATH-001", f"unsafe relative path: {rel_path}")
    resolved_root = root.resolve()
    target = (resolved_root / path).resolve()
    if target != resolved_root and not str(target).startswith(str(resolved_root) + "/"):
        raise ToolGenerationError("TOOL-GEN-PATH-002", f"path outside workflow root: {rel_path}")
    return target
```

这个函数会拦截空路径、绝对路径和显式 `..`；解析完符号链接后，用带 `/` 分隔符的根路径前缀检查归属，避免 `/root/workflow-old` 被误判为 `/root/workflow` 的子目录。`spec_paths` 也支持解析后仍在工作流根目录内的绝对路径，由 `_resolve_existing_under_root()` 负责校验。

需要留意的是，这里的校验只保护生成器自身的写入位置，不代表生成的业务工具在运行时就已经安全。业务工具在运行时仍要对用户传入的路径重新做相对于业务 workspace 的规范化，并限制可读写根目录。

## 生成状态与覆盖策略

源码位置：`tools/workflow_tool_generator/core.py`，符号 `_load_generation_state()`、`_write_generated_file()` 和 `_normalize_existing_policy()`。

生成器在 `.workflow/tool_generation_state.yaml` 中保存文件的 `generated_sha256` 以及按测试名冻结的测试基线。三种已有文件策略的语义如下：
- `create_only`（默认）：保留已有文件，跳过写入。
- `refresh_scaffold`：仅在哈希匹配时替换已跟踪骨架，拒绝覆盖用户改过或未跟踪的文件。
- `force_replace`：显式覆盖已有文件。

构建阶段保护已经写好的业务源码时，应使用 `create_only`；扩充测试时只追加用例，不要删改已冻结的用例。

以下为省略实现细节的伪代码，完整实现见上述源码。

```text
policy = _normalize_existing_policy(existing_policy, overwrite)
if target exists and policy is create_only: record skipped_files
if target exists and policy is refresh_scaffold: require matching generated_sha256
write generated source
record files[rel_path]["generated_sha256"]
```

增加新策略时，要明确目标不存在、哈希匹配、文件已改动和强制替换四种情况下的行为和报告记录。源码写入成功后才更新内存中的哈希；一批生成结束后先保存状态，再更新 config。这三步并非同一事务，中途出错后请先核对磁盘文件和状态文件再重试。

## spec 校验代码分析

源码位置：`tools/workflow_tool_generator/core.py`，符号 `_validate_tool_spec()`。

`_load_tool_spec()` 检查顶层是否为 mapping，`_validate_tool_spec()` 再核对名称、`entry`、`tools/` 下的入口路径、`inputs` 列表、`outputs.required_keys` 以及非空 `tests`。这层校验只保证 spec 格式满足生成要求；描述是否清晰、字段说明是否完整、业务用例是否到位，还要靠生成工作流里的 spec 检查和实际测试把关。

生成之后，先跑 `make check_tools` 检查类和源码结构，再跑 `make test_tools` 直接执行 spec 用例，分别捕捉语法、接口和行为问题。

## 通用模板渲染代码分析

源码位置：`tools/workflow_tool_generator/templates.py`，符号 `_schema_from_inputs()`、`_output_schema_from_spec()` 和 `_render_generic_tool()`。

```python
def render_tool_from_spec(spec):
    return _render_generic_tool(spec)
```

`_render_generic_tool()` 会把 spec 的输入和输出写入普通 Python 类的 `input_schema` 与 `output_schema`，Pydantic 参数模型由 MCP 适配层在运行时构建；业务返回值统一保留 `ok/data/errors/warnings/meta`。内置工具则由 `generate_tools()` 从 `BUILTIN_TOOLS` 中选取，不经过这个函数。

通用骨架只带基础路径检查、文本读取和默认值填充。如果核心业务输出还停留在 `_default_value()`，构建阶段需要补全真实实现，并用 direct runner 跑通正反用例。扩展内置模板时，同步更新 `BUILTIN_TOOLS`、fixture、需求映射和开发者文档。

## 注册流程代码分析

源码位置：`tools/workflow_tool_generator/core.py`，符号 `_tool_record_from_spec()` 与 `_register_tool_records()`。

每条注册项包含 `name`、`spec`、`file` 和 `enabled`，写入主 `config.yaml` 的 `tools.GeneratedTools`，不额外冗余保存描述或参数模型。生成器收集整批记录后统一更新 config；运行时由 `mcp_adapters.py` 读取 spec 中的入口文件、类名和方法来生成适配类。

验收时需要把 spec、实现和注册连起来看：`file` 与入口类能够导入，且适配层参数与 `inputs` 对齐。生成的 Makefile 会把适配类通过 `--ex-tools` 传给 UCAgent；仅在 `tools.GeneratedTools` 中有一条记录，不足以证明工具已经可以通过 MCP 正常调用。

批量注册还要处理重名问题：重名工具应当更新同一条记录或直接报错，不要静默追加两条相互覆盖的记录。修改注册结构时，请一并检查 `tools/mcp_adapters.py`、tool spec checker、静态 runner 以及评估中的工具注册审查。

## UCTool 包装层代码分析

源码位置：`tools/workflow_tool_generator/uc_tools.py`，符号 `WorkflowToolGeneratorArgs` 与 `WorkflowToolGenerator`。

参数模型负责校验 Agent 传入的 JSON。`WorkflowToolGenerator._run()` 整理参数后，按 `mode='base'` 或 `mode='from_spec'` 调用 core，并返回文本计数或带错误码的消息（前面提到的结构化结果 `ok/data/errors/warnings/meta` 则是给生成后的业务 Tool 使用的）。CLI、回归测试和 UCTool 共用同一套 core。

包装层的 docstring 会直接变成 UCAgent 看到的工具说明，因此要把生成位置、spec 要求、覆盖策略和返回内容写清楚。参数默认值也要谨慎：把 `overwrite=True` 设为默认值很容易让 Agent 在不自知的情况下覆盖掉人工修改的代码。

## 结构化错误设计

生成的业务 Tool 可按以下方式返回业务失败（示例错误码）：

```python
{
    "ok": False,
    "data": {},
    "errors": [{
        "code": "DOCX-INPUT-001",
        "message": "Required source document is missing",
        "location": "input/example/source.md",
    }],
    "warnings": [],
    "meta": {"generated": [], "skipped": []},
}
```

错误码用来在 FAQ、Checker 和 Agent 修复提示之间建立稳定关联；`message` 说清事实与修复方向，`location` 指向出错字段或路径。不要把完整敏感输入或大段 stderr 塞进错误结构——外部命令输出应截断后存进 `tmp/` 日志，返回体只保留摘要和日志路径。

## 二次开发案例：让母生成器支持新的业务 Tool

以 DOCX 工作流的 `DocumentStructurePlanner` 为例：tool spec 定义 `content_path`、`requirements_path` 和 `assets_index_path`，输出 `plan_path`、章节数量和 warnings。先用通用生成器创建并注册骨架，再把章节规划算法写入生成文件。只有多个业务都能复用同一套稳定算法时，才考虑把它沉淀进公共生成器；目前 `from_spec` 不按 `template` 字段分发 renderer。

生成后要逐项验证：
- 缺正文时返回稳定错误码；
- 未知标题层级产生 warning；
- 资源引用不存在路径逃逸；
- 相同输入两次运行得到一致的计划；
- 注册类可正常 import；
- 正向 fixture 覆盖标题、列表和图片，负向 fixture 每次只缺一个必需文件。

同时，GuideDoc 要说明调用顺序和失败恢复方式，`docs/04开发者文档-tools.md` 要引用实际的规划算法源码。如果后续还要支持表格，不只是改 Python 实现，需求能力、spec 输出 schema、测试样例、GuideDoc、用户输入说明和开发者代码分析都要同步更新；若输出字段有变化，消费这些字段的 Checker 和下游 DOCX renderer 也得跟着调整。

## 并行生成的正确边界

不同工具的源码和独立 fixture 可以并行准备，因为它们互不覆盖。而中心 tool spec、生成状态、config 注册和综合报告属于共享资源，需要由单一协调步骤串行提交。推荐做法是：并行生成各工具的候选内容，串行调用生成器完成落盘和注册，最后统一跑一次 tool static/direct/MCP 综合检查。

不要加“每次只能调用一个工具”的全局限制，那会把互不依赖的工作强行拖慢；反过来，也不能放任多个生成器并发写同一份 config。能否并行取决于写集合是否相交，而不是工具数量本身。

## 扩展点、修改影响与回归矩阵

| 修改 | 必须检查 |
| --- | --- |
| 新增 spec 字段 | schema、校验、模板、控制台视图、可选字段的默认值 |
| 修改路径规则 | safe resolve、符号链接、绝对路径、Windows/Posix 表达、写入边界回归 |
| 修改返回结构 | UCTool、Agent 指导、direct runner、评估工具可用性检查 |
| 修改覆盖策略 | generation state、哈希、用户修改、重复运行和增量流程 |
| 新增模板 | renderer、requirements、正反 fixture、注册和开发者文档 |
| 修改注册 | import 测试、MCP adapter、config generator 和 eval_tools |

专项测试通过后，再跑一遍总回归。验证母流程时确认它真的通过生成器产出了骨架再补全业务源码；验证子流程时让它自己调用生成工具产出业务结果。手工放进去成品文件测不出生成链路是否可靠。

## 母工作流 UCTool 完整清单

下表汇总当前源码中真正继承 `UCTool` 的类。“注册上下文”指哪类 YAML 会把它暴露给 Agent，并非每个配置都会用完所有工具。改动类名、参数模型或返回结构后，请全局搜索 `config.yaml`、`inc.yaml`、`eval_*.yaml` 中的 `ex_tools` 并同步 GuideDoc 和回归测试。

| Tool | 源码 | 注册上下文 | 核心责任与副作用 |
| --- | --- | --- | --- |
| `WorkflowBuilder` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 读取中心构建设计，生成子工作流骨架、固定配套文件和报告，是构建 core 的受控入口。 |
| `WorkflowCommandRunner` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 在构建工作区内运行白名单命令，限制 cwd、超时、参数和输出，不作为通用 shell 使用。 |
| `WorkflowArtifactInspector` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 只读操作 `yaml_summary`、`release_tree`、`migration_manifest`，提供配置、发布树与迁移包的结构化证据。 |
| `WorkflowEnvironmentPreflight` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 报告当前 Python、UCAgent 源码/venv、缺失的环境文件和代理问题；可检查 tmux 全局代理变量。 |
| `WorkflowPlanAppender` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 按阶段标记追加实施计划并保留前序内容，负责维持 living plan 只增不改的约束。 |
| `WorkflowToolGenerator` | `tools/workflow_tool_generator/uc_tools.py` | 主流程和 `inc.yaml` | 生成指定内置 Tool 或从 spec 生成业务骨架，按需更新注册并维护已有文件策略与测试基线；业务 fixture 和测试由阶段编写。 |
| `WorkflowCheckerGenerator` | `tools/workflow_checker_generator/uc_tools.py` | `inc.yaml` | 从 checker spec 生成源码、fixture 并支持注册；主构建由 Builder 直接调用 checker generator 的 core。 |
| `WorkflowConfigGenerator` | `tools/workflow_config_generator/uc_tools.py` | 主流程和 `inc.yaml` | 从 config spec 生成 `config.yaml`、`config/inc.yaml` 等配置，并按中心 workflow spec 注入阶段文件和 Checker 规范。 |
| `WorkflowGuideDocGenerator` | `tools/workflow_guidedoc_generator/uc_tools.py` | 主流程和 `inc.yaml` | 校验文档 spec，生成 GuideDoc 和用户/开发者文档，只注册 Agent 需要的指导。 |
| `ChildWorkflowSupervisor` | `tools/workflow_child_supervisor/uc_tools.py` | 主流程有限验证和 `eval_run.yaml` | 通过独立 tmux session 启动、查询、截取或停止子工作流，返回 run id 和可观察状态；不注册进静态 eval_tools/checkers/flow/env。 |
| `IncrementalContextInventory` | `tools/workflow_evaluation_control/uc_tools.py` | `inc.yaml` | 在受控阅读预算下整理子工作流、报告、批准和资源，输出导航索引而非复制全文。 |
| `StructuredJsonStore` | `tools/workflow_evaluation_control/uc_tools.py` | 全部评估和 `inc.yaml` | 读取允许清单内的 `eval/` 与 `res/` JSON；对指定 `eval/` 记录执行带 schema、revision 和审计的 CRUD。 |
| `EvaluationCommandRunner` | `tools/workflow_evaluation_control/uc_tools.py` | 全部静态评估和 `inc.yaml` | 运行评估/回归白名单命令，保存返回码和截断证据；静态评估阶段禁止用它启动子工作流。 |
| `StaticEvaluationAudit` | `tools/workflow_evaluation_control/uc_tools.py` | 全部静态评估和 `inc.yaml` | 静态解析配置、引用和 Python 源码规范，输出规则 ID 和证据；不导入生成代码，也不启动子工作流。 |
| `EvaluationControl` | `tools/workflow_evaluation_control/uc_tools.py` | 当前七份 YAML 均未注册 | 管理独立控制 YAML 的 run/skip/block/terminate 状态；审批、建议和聚合另有结构化接口。 |
| `IncrementalCandidateStager` | `tools/workflow_evaluation_control/uc_tools.py` | `inc.yaml` | 把指定的 `workflow/` 正式文件复制到当前 run/batch/attempt 的候选目录并记录源哈希；逐文件批准在部署时校验。 |
| `IncrementalChangeDeployer` | `tools/workflow_evaluation_control/uc_tools.py` | `inc.yaml` | 校验候选映射与当前批准，备份旧版，原子替换正式文件并登记 `eval/applied_changes.json`；部署中途失败时尝试回滚。 |

## 构建控制工具的二次开发

`WorkflowBuilder` 接收 `build_config_path`、可选的 `base_dir` 和 `input_example_manifest_path`，覆盖行为由构建设计的 `root.overwrite` 控制，具体生成逻辑在 `tools/workflow_builder/core.py`。新增固定交付物时，同步更新骨架、BuildReport、需求覆盖、交付回归和产物文档。

`WorkflowCommandRunner` 与 `EvaluationCommandRunner` 名字相近，但权限边界完全不同：前者负责构建工作区的生成与检查，后者负责评估证据采集与增量回归。给白名单加命令时要写精确的参数规则，不能因为一处需要 `make check` 就放开任意 `make <target>`。对应回归需覆盖非白名单命令、超时、越界 cwd、非零返回码和输出截断。

`WorkflowArtifactInspector` 用结构化摘要替代全量文本扫描，新增查询同样需要限制输出体积。`WorkflowEnvironmentPreflight` 是只读诊断工具，不去探测业务命令版本或安装依赖；扩展检查项时请区分必需项和可选项。

`WorkflowPlanAppender` 通过阶段 begin/end 标记与前缀 SHA-256 链保护历史记录。调整计划格式时，要测同阶段重试、拦截前序记录篡改以及 `WorkflowLivingPlanChecker` 的配套校验。

## 四类生成器 Tool 的二次开发

`WorkflowToolGenerator`、`WorkflowCheckerGenerator`、`WorkflowConfigGenerator` 和 `WorkflowGuideDocGenerator` 共用一套包装模式：Pydantic Args 校验 Agent 输入类型，core 处理路径规范化和业务校验，UCTool 返回完成摘要或带错误码的文本。新增参数时同时修改 Args 和 core 调用。

四类生成器各自的交付和校验重点不同：
- Tool generator 维护工具源码与生成哈希；
- Checker generator 负责生成正反 fixture；
- Config generator 执行跨文件引用闭包、占位符和阶段连接审计；
- GuideDoc generator 区分 Agent GuideDoc 与面向人类的文档。

不建议为了追求复用而抽象一个只会“读 spec 写文件”的通用生成器，那样会把各自的语义校验丢掉。

## 评估与增量 Tool 的二次开发

`IncrementalContextInventory` 的输出应当是一份导航索引：包含配置阶段、工具/检查器索引、目标 finding、直接依赖和按需阅读顺序，而不是把 `docs/`、全部源码和历史报告塞进一份大报告里。扩展整理项时设置单文件和总字节预算，并保留 `truncated` 标记，防止评估或增量 Agent 在上下文压缩后陷入重复全文读取。

读取允许清单中的整份文档时使用 `StructuredJsonStore(action="get_document", document="eval/summary.json")`。`list`、`get`、`create`、`update`、`upsert`、`delete` 仅用于定义了记录集合的文档。新增结构化文档时，同步更新 `json_store.py` 的允许清单、初始文档、集合和 ID 规则，以及 CLI、控制台和回归测试。

`StaticEvaluationAudit` 输出 `checks` 和 `findings`，新增规则时给出稳定的 `rule_id`、严重程度、文件位置和修复建议，并配上最小正反 fixture。`EvaluationControl` 负责分阶段运行决策，不管审批；如果后续要注册它，需要明确由哪些阶段读取和更新控制状态。

`IncrementalCandidateStager` 与 `IncrementalChangeDeployer` 保持职责分离：Stager 只负责把正式文件复制到当前候选目录并记录哈希，Deployer 才做批准校验、备份和原子替换；合并两者会让未经检查的候选直接污染正式文件。改动 mapping 格式时，同步更新 incremental report、applied changes、历史索引、控制台和 rollback 测试。

`ChildWorkflowSupervisor` 的 `start/status/capture/list/stop` 操作实现在 `tools/workflow_child_supervisor/core.py`，目前只开放 `run_tui`、`run`、`run_inc`、`run_inc_tui` 等明确 Make target。新增 target 前先确认不会绕开评估成本门禁，并为 session 命名、run metadata、启动失败、超时、停止和残留 tmux 清理补全回归测试。修改 capture 时保持行数上限，避免把超长 TUI 日志灌进 Agent 上下文。

## 生成产物的 MCP 适配器

`tools/workflow_builder/mcp_templates.py` 中的 `MCP_TOOL_ADAPTERS` 是生成产物 `tools/mcp_adapters.py` 的实际模板。它会按 spec 动态生成 `<ToolToken>MCPTool`，根据 `entry.file`、`class_name` 和 `method` 加载并调用业务类；`ADAPTER_CLASS_NAMES` 则提供传给 `--ex-tools` 的类名列表。`core.py` 中内嵌的固定 `ReadTextFileMCPTool`、`WriteTextFileMCPTool` 和 `RunCommandMCPTool` 已被这套模板替代。

修改适配模板后，在生成目录运行 `make test_tools` 验证 direct 用例，并用 `make test_mcp` 通过真实的 UCAgent MCP 服务跑通调用。`make test_mcp` 会为每个 spec 挑选一条 `expected.ok: true` 的用例；反例和路径边界仍由 direct 测试负责覆盖。

## 新增或修改 UCTool 的标准步骤

1. 先对照上表确认工具归属（母构建、生成器、评估增量还是子产物），明确可读根、可写根和调用方。
2. 在对应的 `uc_tools.py` 中增改 Args 模型和 Tool 类，保持 docstring、默认值、core 参数和结构化返回一致。
3. 把路径校验、业务逻辑和安全写入写进 core，UCTool 的 `_run()` 只做轻量包装。
4. 只在真正需要该工具的 YAML `ex_tools` 里注册，并同步更新对应阶段 GuideDoc 中的参数来源、输出、失败恢复和 Checker 证据说明。
5. 补齐 Args 校验、直接调用、越界路径、重复执行、部分失败和配置注册回归，然后运行组件回归和总回归。

## 继续阅读

工具的输出如何由阶段判定，请继续阅读 [Checker 简介](03_checkers.md)。如果要修改生成出来的子工作流工具，还需结合 [工作流产物二次开发指南](07_generated_workflow_development.md) 判断改动应该回流母生成器还是保留为单个业务扩展。