
# 母工作流 Tool 生成子系统二次开发

本篇说明如何二次开发母工作流的 Tool 生成子系统，即修改 `tools/workflow_tool_generator/`、其 UCTool 包装、母配置注册和相关回归，使未来生成的任意业务工作流获得新的工具模板、spec 字段、写入策略或注册能力。它不是教业务 Agent如何调用某个具体工具。

Tool 是母工作流向 UCAgent 暴露的确定性能力，也是母工作流生成给子工作流的交付物类型。开发者需要同时理解“生成器自身的 UCTool”和“生成器产出的业务 Tool”，但实际修改应落在前者的源码、spec 契约和模板上。

## 二次开发目标

适合在本子系统完成的任务包括：增加通用工具模板、扩展 tool spec schema、调整已有文件策略、增强路径安全、调整 config 注册、增加工具测试基线或修复生成状态。专有业务算法由 tool spec 描述，并在生成的 Python 骨架内实现；`from_spec` 不读取内联业务源码。

## 母工作流修改入口

- `tools/workflow_tool_generator/core.py`：spec 校验、生成状态、写入和注册。
- `tools/workflow_tool_generator/templates.py`：内置工具与通用源码 renderer。
- `tools/workflow_tool_generator/uc_tools.py`：给母 Agent调用的参数模型和 UCTool。
- 根 `config.yaml`：哪个母阶段调用生成器、传哪些 spec。
- `guide_doc/stages/`：告诉母 Agent怎样准备 spec 和批量生成。
- `regression/`：工具描述、交付契约和稳定性验证。

后文中的 DOCX 工具案例应理解为“如何验证母生成器扩展是否能支持一种业务”，不是要求开发者把 DOCX 逻辑写入 WorkflowToolGenerator。

## 真实生成链路

工具生成入口位于 `tools/workflow_tool_generator/`。中心设计和需求清单规划工具职责，独立的 `.workflow/tool_specs/<name>.yaml` 再定义名称、参数、输出、错误和测试。生成器从这些 spec 生成 `tools/` 下的 Python 骨架并更新注册。母构建器 `tools/workflow_builder/core.py` 负责通用环境、README 和工程骨架。

从 `examples/workflow_builder/` 搜索工具协议：

```bash
grep -RnE 'tool_spec|GeneratedTools|tools\.' tools/workflow_builder tools/workflow_tool_generator regression
```

不要只修改某次 `workspace_x/workspace/workflow/tools/` 的生成结果，那不会改善下一次构建。

## 接口结构

一个工具应具有稳定名称、清晰 docstring、可序列化参数和结构化返回值。推荐返回：

```python
{
    "ok": True,
    "data": {"output_path": "output/example/document.docx"},
    "errors": [],
    "warnings": [],
    "meta": {"tool": "BuildDocument", "version": 1},
}
```

失败时 `ok` 必须为 `False`，`errors` 应包含稳定错误码、可行动消息和相关字段或路径。不能捕获异常后仍返回成功，也不能只打印终端文本让 Agent 猜测结果。

## 关键业务代码分析要求

生成的 `docs/04开发者文档-tools.md` 必须逐工具引用真实源码片段，而不是伪代码。每个工具至少分析：

1. 工具入口函数或类如何接收参数并进行类型、路径和业务前置校验。
2. 核心算法或第三方库调用如何把输入转为业务产物。
3. 写文件时如何限制到允许目录、使用临时文件和处理部分失败。
4. 异常如何映射为结构化错误，哪些错误允许重试。
5. 注册代码如何让 UCAgent 找到工具，配置参数与 Python 签名是否一致。
6. 正常、边界和失败测试分别覆盖哪条分支。

源码引用应注明相对路径和符号名。片段后必须解释关键变量和控制流，不能只粘贴整文件。若工具由模板生成，也要标出模板来源和生成后的真实文件差异。

## 写入和命令边界

Tool 只能在业务工作流允许的目录写入。构建过程的临时数据进入工作区 `tmp/`，不应在 `wfgen/` 散落调试脚本。执行 batch 或外部程序时必须使用白名单、参数数组、超时和返回码，不允许把用户输入拼接成任意 shell。

路径校验应在解析和规范化后完成，防止 `..`、符号链接和绝对路径逃逸。输出目录存在不等于产物有效，工具还应校验大小、格式或可重新解析性。

## 并行和性能

独立工具可以由 Agent 并行生成或测试，但共享注册文件和中心 spec 的写入必须串行协调。生成阶段不应规定“每次回复只能调用一个工具”；真正约束应是避免并发修改同一文件，并在批量生成后一次运行综合检查。

## 修改清单

- 更新中心 tool spec 和 requirements manifest。
- 更新生成器模板或通用实现，而非仅修单个产物。
- 更新注册、GuideDoc 和开发者文档生成规则。
- 增加正向、负向、边界和路径逃逸测试。
- 运行工具生成器回归及总 `make regression`。

## Tool spec 到源码的完整数据流

首阶段先在 requirements manifest 和实现计划中明确工具责任，设计阶段再编写各工具 spec。生成器验证 spec、生成骨架并保存生成状态，按需更新 `config.yaml`。业务阶段先生成再补齐真实算法；启动时由 `tools/mcp_adapters.py` 读取 spec，生成 UCTool 适配类并通过 `--ex-tools` 暴露给 UCAgent。

一个可维护的 spec 应说明名称、描述、`entry.file`、`entry.class_name`、`entry.method`、`inputs`、`outputs`、错误和测试。调用阶段及业务算法应能追溯到设计；`existing_policy` 是生成器调用参数。输入字段需要类型、必选性和含义；输出字段应能被后续 Agent 与 Checker 稳定消费。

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

此函数拒绝空路径、绝对路径和显式 `..`；解析符号链接后，以带分隔符的根路径前缀检查归属，避免 `/root/workflow-old` 被当作 `/root/workflow` 的子目录。`spec_paths` 还可以是解析后仍在工作流根内的绝对路径，由 `_resolve_existing_under_root()` 检查。生成文件和运行参数各自仍需校验路径。

路径安全验证只证明生成器写入位置安全，不等于生成出来的业务工具运行时安全。运行时工具仍需对用户传入路径相对于业务 workspace 重新规范化，并限制允许读写根。

## 生成状态与覆盖策略

源码位置：`tools/workflow_tool_generator/core.py`，符号 `_load_generation_state()`、`_write_generated_file()` 和 `_normalize_existing_policy()`。

生成器在 `.workflow/tool_generation_state.yaml` 保存文件 `generated_sha256` 和按测试名冻结的测试基线。`create_only`（默认）保留已有文件；`refresh_scaffold` 只替换哈希匹配的已跟踪骨架，拒绝修改过或未跟踪的文件；`force_replace` 显式替换。构建阶段保护已实现的业务源码，应使用 `create_only`；扩充测试时只追加用例，不能删除或改写已冻结用例。

以下为省略实现细节的伪代码，完整实现见上述源码。

```text
policy = _normalize_existing_policy(existing_policy, overwrite)
if target exists and policy is create_only: record skipped_files
if target exists and policy is refresh_scaffold: require matching generated_sha256
write generated source
record files[rel_path]["generated_sha256"]
```

增加策略时要定义目标不存在、哈希匹配、已漂移和显式替换时的行为及报告。源码写入成功才更新内存中的哈希；一批结束后保存状态，再更新 config。三者不是一笔事务，失败后应核对实际文件与状态再重试。

## spec 校验代码分析

源码位置：`tools/workflow_tool_generator/core.py`，符号 `_validate_tool_spec()`。

`_load_tool_spec()` 验证顶层 mapping，`_validate_tool_spec()` 再检查名称、`entry`、`tools/` 下的入口路径、`inputs` 列表、`outputs.required_keys` 及非空 `tests`。描述、字段说明和业务用例质量要继续用生成工作流的 spec 检查及测试验证；通过 core 校验只说明规格可用于生成。

生成后用 `make check_tools` 检查实际类和源码，再用 `make test_tools` 直接执行 spec 用例。两者分别发现语法、接口和行为问题。

## 通用模板渲染代码分析

源码位置：`tools/workflow_tool_generator/templates.py`，符号 `_schema_from_inputs()`、`_output_schema_from_spec()` 和 `_render_generic_tool()`。

```python
def render_tool_from_spec(spec):
    return _render_generic_tool(spec)
```

`_render_generic_tool()` 把 spec 的输入和输出写成普通 Python 类的 `input_schema`、`output_schema`；Pydantic 参数模型由 MCP 适配层建立。业务返回须保留 `ok/data/errors/warnings/meta`。内置工具另由 `generate_tools()` 从 `BUILTIN_TOOLS` 选择，不经过此函数。

通用骨架只提供基础路径检查、文本读取和默认值。若必需业务数据仍由 `_default_value()` 填充，构建阶段必须补齐实现，并用 direct runner 跑正反用例。扩展内置模板时，同步更新 `BUILTIN_TOOLS`、fixture、需求映射和开发者文档。

## 注册流程代码分析

源码位置：`tools/workflow_tool_generator/core.py`，符号 `_tool_record_from_spec()` 与 `_register_tool_records()`。

注册项包含 `name`、`spec`、`file`、`enabled`，通常位于主 `config.yaml` 的 `tools.GeneratedTools`，不保存描述或参数模型。生成器收集本批记录后更新 config；`mcp_adapters.py` 从 spec 的入口文件、类名和方法生成运行时适配类。

验收同时核对 spec、实现和注册：`file` 和入口类应存在并可导入，适配层参数应与 `inputs` 一致。运行时由生成的 Makefile 将适配类通过 `--ex-tools` 传给 UCAgent；单有 `tools.GeneratedTools` 记录不能证明 MCP 可调用。

批量注册还要处理同名工具。重复名称通常应更新同一记录或明确失败，不能静默生成两个顺序依赖的记录。修改注册结构时要同时检查 `tools/mcp_adapters.py`、tool spec checker、静态 runner 和评估工具注册审查。

## UCTool 包装层代码分析

源码位置：`tools/workflow_tool_generator/uc_tools.py`，符号 `WorkflowToolGeneratorArgs` 与 `WorkflowToolGenerator`。

参数模型负责校验 Agent 传入的 JSON。`WorkflowToolGenerator._run()` 归一化参数，并按 `mode='base'` 或 `mode='from_spec'` 调用 core。它返回文本统计或带错误码的消息；下面的结构化结果是给生成后的业务 Tool 用的。CLI、回归和 UCTool 共用 core。

包装层 docstring 会成为 UCAgent 看到的工具说明，必须写出生成位置、spec 要求、覆盖策略和返回内容。参数默认值要谨慎：把 `overwrite=True` 作为默认值可能让 Agent 在没有意识到的情况下覆盖用户维护代码。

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

错误码用于 FAQ、Checker 和 Agent 修复提示的稳定关联；message 说明事实与修复方向；location 指向 spec 字段。不要把完整敏感输入或巨大 stderr 放入错误。外部命令输出应截断并保存在 `tmp/` 日志，返回结构只提供摘要和路径。

## 二次开发案例：让母生成器支持新的业务 Tool

以 DOCX 工作流的 `DocumentStructurePlanner` 为例：tool spec 定义 `content_path`、`requirements_path` 和 `assets_index_path`，输出 `plan_path`、章节数量和 warnings。用通用生成器创建并注册骨架，再把章节规划算法写入该文件。只有多个业务复用稳定算法时才考虑扩展公共生成器；当前 `from_spec` 不按 `template` 字段分派 renderer。

生成后要验证：缺正文返回稳定错误；未知标题层级形成 warning；资源引用没有路径逃逸；两次相同输入得到稳定计划；注册类可 import；正向 fixture 包含标题、列表和图片，负向 fixture 只缺一个必需文件。GuideDoc 说明调用顺序和失败恢复，`docs/04开发者文档-tools.md` 引用真实规划算法源码。

如果后续改为支持表格，不只修改 Python 实现。还要更新需求能力、spec 输出 schema、测试样例、GuideDoc、用户输入说明和开发者代码分析。若输出字段变化，使用它的 Checker 和后续 DOCX renderer 也要同步。

## 并行生成的正确边界

不同工具源码和独立 fixture 可以并行准备，因为它们写不同文件。中心 tool spec、生成状态、config 注册和综合报告属于共享资源，必须由单一协调步骤提交。推荐流程是并行生成候选内容，串行调用生成器写入并注册，最后一次运行 tool static/direct/MCP 综合检查。

禁止“每次只能调用一个工具”的全局规则，因为它会把无依赖工作强制串行。也不能无约束并行调用多个会重写同一 config 的生成器。并行策略应根据写集合是否相交，而不是根据工具数量决定。

## 扩展点、修改影响与回归矩阵

| 修改 | 必须检查 |
| --- | --- |
| 新增 spec 字段 | schema、校验、模板、控制台视图、可选字段的默认值 |
| 修改路径规则 | safe resolve、符号链接、绝对路径、Windows/Posix 表达、写入边界回归 |
| 修改返回结构 | UCTool、Agent 指导、direct runner、评估工具可用性检查 |
| 修改覆盖策略 | generation state、哈希、用户修改、重复运行和增量流程 |
| 新增模板 | renderer、requirements、正反 fixture、注册和开发者文档 |
| 修改注册 | import 测试、MCP adapter、config generator 和 eval_tools |

目标测试通过后还要运行总回归。验证母流程时检查它确实调用生成器后完成业务源码；验证子流程时由它调用生成工具并产出业务结果。开发者手工放置最终文件不能证明生成链路可用。

## 母工作流 UCTool 完整清单

下表以当前源码中真正继承 `UCTool` 的类为准。“注册上下文”表示哪类配置会将它暴露给 Agent，不表示每个配置都使用全部工具。修改类名、参数模型或返回结构后，必须搜索 `config.yaml`、`inc.yaml`、`eval_*.yaml` 中的 `ex_tools` 并同步 GuideDoc 和回归。

| Tool | 源码 | 注册上下文 | 核心责任与副作用 |
| --- | --- | --- | --- |
| `WorkflowBuilder` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 读取中心构建设计，物化子工作流骨架、固定配套文件和报告；是构建 core 的受控入口。 |
| `WorkflowCommandRunner` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 在构建工作区内运行白名单命令，限制 cwd、超时、参数和输出；不应演变为任意 shell。 |
| `WorkflowArtifactInspector` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 只读操作 `yaml_summary`、`release_tree`、`migration_manifest`，提供配置、发布树与迁移包的结构化证据。 |
| `WorkflowEnvironmentPreflight` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 报告当前 Python、UCAgent 源码/venv、缺失的环境文件和代理问题；可检查 tmux 全局代理变量。 |
| `WorkflowPlanAppender` | `tools/workflow_builder/uc_tools.py` | 主 `config.yaml` | 以阶段标记追加实施计划，保留前序阶段内容；负责 living plan 的不覆盖约束。 |
| `WorkflowToolGenerator` | `tools/workflow_tool_generator/uc_tools.py` | 主流程和 `inc.yaml` | 生成指定的内置 Tool 或从 spec 生成业务骨架，按需更新注册，维护已有文件策略与测试基线。业务 fixture 和测试由阶段编写。 |
| `WorkflowCheckerGenerator` | `tools/workflow_checker_generator/uc_tools.py` | `inc.yaml` | 从 checker spec 生成源码、fixture，并可注册；主构建由 Builder 直接调用 checker generator 的 core。 |
| `WorkflowConfigGenerator` | `tools/workflow_config_generator/uc_tools.py` | 主流程和 `inc.yaml` | 从 config spec 生成 `config.yaml`、`config/inc.yaml` 等配置，按中心 workflow spec 注入阶段文件和 Checker 契约。 |
| `WorkflowGuideDocGenerator` | `tools/workflow_guidedoc_generator/uc_tools.py` | 主流程和 `inc.yaml` | 验证文档 spec，生成 GuideDoc 和用户/开发者文档，只对 Agent 需要的指导执行注册。 |
| `ChildWorkflowSupervisor` | `tools/workflow_child_supervisor/uc_tools.py` | 主流程有限验证和 `eval_run.yaml` | 通过独立 tmux session 启动、查询、截取或停止子工作流，返回 run id 和可观察状态；不应在静态 eval_tools/checkers/flow/env 中注册。 |
| `IncrementalContextInventory` | `tools/workflow_evaluation_control/uc_tools.py` | `inc.yaml` | 在受控阅读预算下盘点子工作流、报告、批准和资源，产生本轮认知索引而非复制全文。 |
| `StructuredJsonStore` | `tools/workflow_evaluation_control/uc_tools.py` | 全部评估和 `inc.yaml` | 读取允许清单内的 `eval/` 与 `res/` JSON；对指定 `eval/` 记录执行带 schema、revision 和审计的 CRUD。 |
| `EvaluationCommandRunner` | `tools/workflow_evaluation_control/uc_tools.py` | 全部静态评估和 `inc.yaml` | 运行评估/回归白名单命令，保存返回码和截断证据；不允许静态评估通过它启动子工作流。 |
| `StaticEvaluationAudit` | `tools/workflow_evaluation_control/uc_tools.py` | 全部评估和 `inc.yaml` | 静态解析配置、引用和 Python 源码契约，输出规则 ID 和证据；不导入生成代码，也不启动子工作流。 |
| `EvaluationControl` | `tools/workflow_evaluation_control/uc_tools.py` | 当前七份 YAML 均未注册 | 管理独立控制 YAML 的 run/skip/block/terminate 状态；审批、建议和聚合另有结构化接口。 |
| `IncrementalCandidateStager` | `tools/workflow_evaluation_control/uc_tools.py` | `inc.yaml` | 把指定的 `workflow/` 正式文件复制到当前 run/batch/attempt 的候选目录并记录源哈希；部署时才验证逐文件批准。 |
| `IncrementalChangeDeployer` | `tools/workflow_evaluation_control/uc_tools.py` | `inc.yaml` | 验证候选映射与当前批准，备份旧版，原子替换正式文件并登记 `eval/applied_changes.json`；部署中途失败则尝试回滚。 |

## 构建控制工具的二次开发

`WorkflowBuilder` 接收 `build_config_path`、可选 `base_dir` 和 `input_example_manifest_path`；覆盖由构建设计的 `root.overwrite` 决定。物化逻辑在 `tools/workflow_builder/core.py`。增加固定交付物时，同步骨架、BuildReport、需求覆盖、交付回归和产物文档。

`WorkflowCommandRunner` 与 `EvaluationCommandRunner` 的名称相近，权限却不同。前者服务于构建工作区的生成和检查，后者服务于评估证据与增量回归。增加允许命令时必须在对应执行器的白名单增加精确参数规则，不能因为一处需要 `make check` 就允许任意 `make <target>`。回归要包含非白名单、超时、越界 cwd、非零返回码和输出过长。

`WorkflowArtifactInspector` 用结构化结果替代全量文本扫描；新增查询也应限制输出。`WorkflowEnvironmentPreflight` 是只读诊断，不检查实际业务命令版本或安装依赖。扩充环境检查时应区分必需项和可选项。

`WorkflowPlanAppender` 使用阶段 begin/end 标记与前缀 SHA-256 链保护历史记录。修改计划格式时，要检查同阶段重试、对前序记录的改写与 `WorkflowLivingPlanChecker` 的对应行为。

## 四类生成器 Tool 的二次开发

`WorkflowToolGenerator`、`WorkflowCheckerGenerator`、`WorkflowConfigGenerator` 和 `WorkflowGuideDocGenerator` 使用相同的包装方式：Pydantic Args 校验 Agent 输入类型，core 完成路径规范化和业务验证，UCTool 返回完成摘要或带错误码的文本。新增参数时需同时更新 Args 和 core 调用。

四类生成器的交付不同：Tool generator 维护工具源码与生成哈希；Checker generator 还需物化正反 fixture；Config generator 要做跨文件引用闭包、占位符和阶段连接审计；GuideDoc generator 需区分 Agent GuideDoc 与人类文档。不应抽象一个只会“读 spec 然后写文件”的通用生成器，因为这会丢失各自的语义校验。

## 评估与增量 Tool 的二次开发

`IncrementalContextInventory` 的产物应是“可导航的认知清单”：配置阶段、工具/检查器索引、目标 finding、直接依赖和按需阅读顺序。它不应将 `docs/`、全部源码和历史报告嵌入一份大报告。扩展盘点项时要设置每文件和总字节预算，并保留 `truncated` 证据，避免评估/增量 Agent 连续压缩后重复读取。

`StructuredJsonStore` 的 `get_document` 可读取允许的资源；`list`、`get`、`create`、`update`、`upsert`、`delete` 只适用于定义了记录集合的文档。增加结构化文件时，同步 `json_store.py` 的允许清单、初始文档、集合和 ID 规则，以及相应 CLI、控制台和回归。

`StaticEvaluationAudit` 输出 `checks` 和 `findings`；新增发现应包含稳定 `rule_id`、严重程度、文件位置和可行动建议，并提供最小正反 fixture。`EvaluationControl` 处理分阶段运行决策，不负责批准；新增注册时要说明由哪些阶段读取和更新控制状态。

`IncrementalCandidateStager` 与 `IncrementalChangeDeployer` 必须分开。Stager 只复制正式文件到本轮候选并记哈希，Deployer 才能验证批准、备份和原子替换。把两者合并会让候选尚未检查就污染正式文件。修改 mapping 格式时要同步 incremental report、applied changes、历史索引、控制台和 rollback 测试。

`ChildWorkflowSupervisor` 的 `start/status/capture/list/stop` 操作由 `tools/workflow_child_supervisor/core.py` 实现，只允许 `run_tui`、`run`、`run_inc` 和 `run_inc_tui` 等明确 Make target。增加 target 时必须先确定它不会绕过评估成本门禁，并为 session 命名、run metadata、启动失败、超时、停止和残留 tmux 清理增加回归。修改 capture 时要继续限制行数，不把整个长期 TUI 日志返回 Agent 上下文。

## 生成产物的 MCP 适配器

`tools/workflow_builder/mcp_templates.py` 中的 `MCP_TOOL_ADAPTERS` 是 `tools/mcp_adapters.py` 的实际模板。它按 spec 动态生成 `<ToolToken>MCPTool`，以 `entry.file`、`class_name` 和 `method` 加载并调用业务类；`ADAPTER_CLASS_NAMES` 提供 `--ex-tools` 使用的类名列表。`core.py` 中的固定 `ReadTextFileMCPTool`、`WriteTextFileMCPTool` 和 `RunCommandMCPTool` 属于已被该模板替代的内嵌定义。

修改适配模板后，在生成目录运行 `make test_tools` 验证 direct 用例，并用 `make test_mcp` 验证通过真实 UCAgent MCP 服务调用。后者为每个 spec 选一个 `expected.ok: true` 试例，反例和路径边界仍由 direct 测试覆盖。

## 新增或修改 UCTool 的标准步骤

1. 先在上表中确定工具属于母构建、生成器、评估增量还是子产物，明确其可读根、可写根和调用者。
2. 在对应 `uc_tools.py` 增加或修改 Args 模型和具体 Tool，保持 docstring、默认值、core 参数和结构化返回一致。
3. 在 core 实现路径校验、业务逻辑和安全写入，不把大段逻辑放在 UCTool `_run()` 里。
4. 只在真正需要它的 YAML `ex_tools` 注册，然后更新该阶段 GuideDoc 中的参数来源、输出、失败恢复和 Checker 证据。
5. 增加 Args 校验、直接调用、越界路径、重复执行、部分失败和配置注册回归，再运行相关组件回归与总回归。

## 继续阅读

工具的输出如何被阶段判定，请继续阅读 [Checker 简介](03_checkers.md)。若要修改生成出来的子工作流工具，还需结合[工作流产物二次开发指南](07_generated_workflow_development.md)判断修改应回流母生成器还是保留为单个业务扩展。
