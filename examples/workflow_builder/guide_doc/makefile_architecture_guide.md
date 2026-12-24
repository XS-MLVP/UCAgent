
# 生成工作流的 Makefile

## 1. 整体设计

本文件说明 `workflow/` 中由 `WorkflowBuilder` 生成的 Makefile。检查或修改启动入口时，保留输入校验、工作区定位、配置绑定及工具注册。

## 2. 核心变量体系

```
用户输入层                  Makefile 变量层              UCAgent 运行时层
───────────                ────────────────             ────────────────
input/<TARGET>/            TARGET  (纯目标名)    →     {DUT}  (目标名)
                           OUT  (输出根目录)     →     {OUT}  (输出根)
                           WORKFLOW_WORKSPACE    →     UCAgent workspace

output/.runtime_targets/   RUNTIME_DUT           →     prepare_runtime
  <TARGET>/__init__.py     (隐藏 Python 包路径)         (创建 __init__.py)
```

### 2.1 关键变量说明

| 变量 | 默认值 | 用途 |
|------|--------|------|
| `TARGET` | (空，必须显式传入) | 纯目标名，例如 `example`。也是 UCAgent 的 `{DUT}` 值 |
| `OUT` | `output` | 输出根目录，对应 UCAgent 的 `{OUT}` |
| `WORKFLOW_WORKSPACE` | `$(CURDIR)` | 子工作流根目录，作为 UCAgent 的 workspace 参数；从子工作流根目录运行 Make |
| `RUNTIME_DUT` | `$(OUT)/.runtime_targets/$(TARGET)` | 隐藏的运行时 Python 包路径，仅 `prepare_runtime` 使用 |
| `SMOKE_TARGET` | `example` | smoke 测试专用目标名 |
| `MCP_SERVER_PORT` | `-1` | 仅配置端口；启用 MCP 后，`-1` 表示自动分配 |

### 2.2 运行目标和运行包路径

```text
WORKFLOW_WORKSPACE = /path/to/workflow       (传入 UCAgent workspace)
TARGET = example
DUT = example                            (传入 UCAgent)
{OUT}/{DUT} = output/example             ← 正确！
RUNTIME_DUT = output/.runtime_targets/example  (仅供 __init__.py)
```

**原则**：UCAgent 的第一个参数必须是显式工作区 `$(WORKFLOW_WORKSPACE)`，第二个参数才是纯目标名 `$(TARGET)`。所有输出路径通过 config 中的 `{OUT}/{DUT}` 自然解析为 `output/<TARGET>/`。隐藏的 `__init__.py` 由 `prepare_runtime` 独立管理，不污染 DUT 语义。

## 3. 目标依赖链

```
make run / run_tui / smoke / run_inc
  └── prepare_runtime
        └── prepare_input
              └── check_target   ← 校验 TARGET 合法（仅含字母数字下划线）
```

### 3.1 check_target

```makefile
check_target:
	@case "$(TARGET)" in ""|*[!A-Za-z0-9_]*) echo "unsafe or empty TARGET: $(TARGET)"; exit 2;; esac
```

拒绝空值和含特殊字符的 TARGET。所有需要 TARGET 的目标都通过 `prepare_input` 间接依赖它。

### 3.2 prepare_input

示例业务需要 `resource.json` 与 `suggestion.md` 时，规则如下：

```makefile
prepare_input: check_target
	@test -f "input/$(TARGET)/resource.json" || { echo "missing input/$(TARGET)/resource.json"; exit 1; }
	@test -f "input/$(TARGET)/suggestion.md" || { echo "missing input/$(TARGET)/suggestion.md"; exit 1; }
	@$(PYTHON) -m json.tool "input/$(TARGET)/resource.json" >/dev/null
```

校验 `input/<TARGET>/` 下的必需文件存在且格式正确。必需文件列表由 `runtime_contract.required_input` 定义。

### 3.3 prepare_runtime

```makefile
prepare_runtime: prepare_input
	@runtime="$(RUNTIME_DUT)"; \
	mkdir -p "$$runtime" && touch "$$runtime/__init__.py"
```

在 `output/.runtime_targets/<TARGET>/` 下创建隐藏的 `__init__.py`。该目录不在用户可见的输出路径上，仅用于满足 Python 包导入需求。

### 3.4 运行目标对比

| 目标 | 模式 | config | 说明 |
|------|------|--------|------|
| `run` | loop（非交互） | `config.yaml` | 主工作流，自动完成所有阶段后退出 |
| `run_tui` | TUI（交互） | `config.yaml` | 主工作流，手动操作 |
| `run_inc` | loop（非交互） | `config/inc.yaml` | 增量工作流 |
| `run_inc_tui` | TUI（交互） | `config/inc.yaml` | 增量工作流，手动操作 |
| `smoke` | loop（非交互） | `config.yaml` | smoke 测试，TARGET 自动设为 `$(SMOKE_TARGET)` |

### 3.5 检查目标

```makefile
check: check_config check_inc_config check_layout check_docs check_tool_specs check_tools \
       test_tools check_checker_specs check_checkers test_checkers check_package
```

`make check` 运行语法、布局、文档、spec、工具和 Checker 的直接检查，以及 `install.py --check`。`make test_mcp` 是独立入口；构建阶段的 MCP 验证另行运行。可单独运行检查目标：

```bash
make check_tool_specs       # 只检查 tool spec 格式
make test_tools             # 只运行 direct tool tests
make check                  # 全量检查
```

## 4. Config 与 Makefile 的变量对接

### 4.1 变量传递路径

```
Makefile                    UCAgent 命令行                    Config 模板
────────                    ──────────────                    ──────────
TARGET=example      →       $(WORKFLOW_WORKSPACE) $(TARGET) → {DUT} = example
OUT=output          →       --output $(OUT)           →       {OUT} = output

Config 中使用:
  {OUT}/{DUT}          = output/example
  input/{DUT}/...      = input/example/...
  tmp/...           = 构建验证使用的根级临时区，make clean 后清空
```

### 4.2 template_overwrite 的作用

Config 中的 `template_overwrite` 可以在 UCAgent 解析前覆盖变量：

```yaml
template_overwrite:
  INPUT_ROOT: input/{DUT}       # 阶段中可用 {INPUT_ROOT}
  OUTPUT_ROOT: '{OUT}/{DUT}'    # 阶段中可用 {OUTPUT_ROOT}
```

先用本次命令行与配置解析 `{DUT}`、`{OUT}` 等内建值，再将 `template_overwrite` 中的自定义变量展开到任务与文件路径。自定义变量可以引用内建变量；不要让一个自定义变量依赖另一个自定义变量。

### 4.3 生成工具的动态注册

```makefile
GENERATED_TOOLS_CMD = $(PYTHON) -c \
  "from tools.mcp_adapters import ADAPTER_CLASS_NAMES; \
   print(','.join('tools.mcp_adapters.' + name for name in ADAPTER_CLASS_NAMES))"
```

用 `=` 将 `$(PYTHON)` 的展开推迟到运行目标执行时，确保首次配置前可运行 `make help` 和 `make configure`。运行时动态读取 `tools/mcp_adapters.py` 提供的适配器类名，通过 `--ex-tools` 传入 UCAgent。新增工具时用 `WorkflowToolGenerator` 更新 spec、源码和 `config.yaml` 的 `tools.GeneratedTools`；保持通用 adapter 和 Makefile 的动态发现方式。

`tools/mcp_adapters.py` 同时用于两种场景：

- `make test_mcp` 启动子 UCAgent 后，通过 MCP `call_tool` 调用生成工具。
- `run`、`run_tui` 和 `smoke` 读取 `config.yaml`，增量入口读取 `config/inc.yaml`。按 `tools.GeneratedTools` 的登记顺序通过 `--ex-tools` 注册启用的工具，逐项核对名称、规格和实现。
- 主流程、增量和 smoke 的进度文件按模式和 `TARGET` 分开。用 `runtime_progress_path(workspace)` 读取最近一次运行选定的文件。

因此 adapter 必须遵守 UCAgent/LangGraph 工具返回协议：动态类只实现 `_run()`，不要覆盖 `BaseTool.run()`，也不要在动态类字典中注册 `"run": run`。`_run()` 可以返回 `json.dumps(result, ensure_ascii=False, sort_keys=True)`；直接运行时 `BaseTool.run()` 会自动把它包装成 `ToolMessage`，MCP 测试再从 ToolMessage 的文本内容解析 JSON。若覆盖 `run()` 并直接返回字符串，生成工作流会在真实运行时报 `Tool <name> returned unexpected type: <class 'str'>`。

## 5. 如何调整

### 5.0 配置当前系统

生成工作流后先运行 `make configure`，由根目录 `setup.py` 探测并确认 UCAgent、
Python、代理、tmux 以及工作流声明的额外系统工具。`make configure-check` 用于
无交互校验。程序只更新 Makefile 和 `ucagent_setup.sh` 中标记为
`generated by setup.py` 的区块，其他人工内容保持不变。新增可配置工具时修改
`config/environment.schema.yaml`，不要直接在两个受控区块里固化机器路径。

### 5.1 修改必需输入

修改 `runtime_contract.required_input`（在 `wfgen/workflow_build.yaml` 中），然后重新运行 Builder。Makefile 的 `prepare_input` 会自动生成对应的文件校验规则。

### 5.2 添加新 make 目标

将交付要求加入需求清单，在生成的 Makefile 中编写实际目标及依赖。`makefile.targets` 只声明预期目标，不会自动生成自定义目标的 recipe。

### 5.3 修改 UCAgent 启动参数

运行目标使用 `"$(WORKFLOW_WORKSPACE)" $(TARGET)`，并按上表传入 `--config`。各目标同时传入 `--output $(OUT)`、`--guide-doc-path ./guide_doc/`、`--append-py-path .` 和动态 `--ex-tools`，以及 `-s` 和 `--mcp-server-port $(MCP_SERVER_PORT)`。`-s` 仅启用流式输出。需要显式启动 MCP 服务时，另加 `--mcp-server`；独立的 `make test_mcp` 使用 `--mcp-server-no-file-tools`。交互目标使用 `--tui`；非交互目标由 `--loop` 和 `--exit-on-completion` 控制。

`WORKFLOW_WORKSPACE` 默认等于 `$(CURDIR)`。`run`、`run_inc` 和 `smoke` 通过 `"$(PYTHON)" -m ucagent.interfaces.cli.automatic $(UCAGENT) -- "$(WORKFLOW_WORKSPACE)" $(TARGET)` 启动。只有本次任务完成、正常清理并以零状态退出时，自动目标才能成功。

需要调整时（例如添加额外的 Python path、修改 loop 行为），直接编辑对应目标的 recipe，但必须保持 `"$(WORKFLOW_WORKSPACE)" $(TARGET)` 这个参数顺序。

## 6. 常见问题

### 6.1 产物输出路径错误

**症状**：产物出现在 `output/output/...`（双重嵌套）或 `.runtime_targets/` 下。

**原因**：Makefile 传入的 workspace 或 DUT 不符合契约。常见错误包括把 workspace 写成 `./`，或者把包含 `output/` 前缀的路径作为 DUT。

**修复**：确保 `run`/`smoke`/`run_tui` 中 UCAgent 的 workspace 参数为 `$(WORKFLOW_WORKSPACE)`，DUT 参数为 `$(TARGET)`（纯目标名），而非 `./` 或 `$(RUNTIME_DUT)`。同时检查 config 中的 `OUTPUT_ROOT` 使用 `{OUT}/{DUT}`。

### 6.2 make check 在 clean 后失败

**症状**：`make check` 报告 checker_specs 或 config 检查失败。

**原因**：测试或配置可能依赖运行日志、缓存、临时目录等被清理的内容。

**修复**：确认 `make clean` 保留源码、spec 和持久 fixture；让测试从持久 fixture 重建运行证据，再运行 `make check`。

### 6.3 MCP 测试失败

**症状**：`make test_mcp` 报 "MCP server did not become ready"。

**原因**：可能端口被占用、UCAgent 启动超时、或 adapter 注册不完整。

**修复**：
1. 查看本轮 `.workflow/logs/tool_mcp_run.log`，区分端口绑定、启动环境与注册错误。
2. 确认 `tools/mcp_adapters.py` 可以加载交付的工具 spec 和实现。
3. 用 `WorkflowCommandRunner(workflow_root='workflow', command='make test_mcp')` 重新验证。

### 6.4 run_inc 找不到输入

**症状**：`make run_inc TARGET=example` 报 "missing input/..."

**原因**：`run_inc` 使用与 `run` 相同的 TARGET 和输入目录，增量工作流期望输入已存在。

**修复**：选择已有 `input/<TARGET>/` 的目标，使用 `make check_input TARGET=example` 等命令核对所需输入。该命令验证的是子工作流的输入；外层增量修复使用 `eval/approvals.json` 和本轮运行目录。

### 6.5 output/ 目录被 Agent 写入了脚本等非产物文件

**症状**：`output/` 根目录下出现了 `.py` 脚本、临时文件等不属于任何 TARGET 子目录的文件。

**原因**：`config.yaml` 的 `write_dirs: [output]` 过于宽泛。Agent 可以在 `output/` 下任意位置写入文件。当 Agent 判断调用已有工具不如手写代码更可控时，会选择 improvisation——写一个独立脚本放在 `output/` 下。

**根本预防**：收窄 `write_dirs` 到 `{OUT}/{DUT}`，让 UCAgent 只能在目标子目录下写文件：

```yaml
write_dirs:
  - '{OUT}/{DUT}'
```

这样即使 Agent 想写脚本，也只能放在 `output/example/` 内，不会污染 `output/` 根目录。

### 6.6 产物路径出现 output/output/ 双重嵌套

**症状**：产物出现在 `output/output/.runtime_targets/example/` 或类似的嵌套路径下。

**原因**：两重因素叠加：
1. Makefile 的 `RUNTIME_DUT`（=`output/.runtime_targets/$(TARGET)`）被作为 DUT 传给 UCAgent
2. Config 中使用 `{OUT}/{DUT}`，而 `{DUT}` 已经是含 `output/` 前缀的完整路径

结果为 `output/output/.runtime_targets/example/`。

**修复**：按 `guide_doc/makefile_architecture_guide.md` 的「运行目标和运行包路径」传递纯目标名 `$(TARGET)`。

## 7. write_dirs 约束原理

### 7.1 为什么 write_dirs 很重要

生成的业务配置只允许文件工具写当前目标目录。`un_write_dirs` 固定为空列表：

```yaml
write_dirs: ['{OUT}/{DUT}']
un_write_dirs: []
```

外层 Builder 的一次性验证脚本使用候选根级 `tmp/`，由 `WorkflowCommandRunner` 执行后清理；这与业务配置的文件写入范围分开。

### 7.2 Agent Improvisation 的触发条件

Agent 会在以下情况选择 improvisation（手写脚本而非调用工具）：

1. **工具不存在**：所需工具尚未生成或未注册
2. **工具加载失败**：`--ex-tools` 传入失败（如 Python 版本不兼容导致 import 崩溃）
3. **工具接口不匹配**：工具的 input schema 与阶段需求差距太大，Agent 判断无法通过参数传递实现目标
4. **Mission 过于开放**：prompt 强调"自主决策"时，Agent 可能认为手写是实现复杂度需求的最优路径

前三种情况的修复方向是确保工具正确生成、可加载、接口匹配。第四种需要在 mission prompt 中明确约束：「必须使用已注册的工具完成任务，不得创建新的 Python 脚本或绕过工具直接操作文件」。

### 7.3 如何在 config spec 中指定 write_dirs

在 `.workflow/config_specs/main.yaml` 中：

```yaml
write_dirs:
  - '{OUT}/{DUT}'
```

`workflow_config_generator` 会保留 spec 中指定的 `write_dirs`。如果 spec 未指定，默认使用 `{OUT}/{DUT}`。
