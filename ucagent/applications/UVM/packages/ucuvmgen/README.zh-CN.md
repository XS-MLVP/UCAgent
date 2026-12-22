# ucuvmgen

[English](README.md)

`ucuvmgen` 面向 AI 辅助的 SystemVerilog 功能验证，用于构建可复用的 VIP 和完整的 UVM 验证环境。`testbench.yaml` 定义环境结构和 DUT 连线，SV 填充文件实现驱动、采样、检查、覆盖率和测试逻辑。生成器把两类输入组装成可编译的环境。

```text
+----------------+
| testbench.yaml |
| Structure      |--+
+----------------+  |   +-----------+   +---------------+
                    +-->| Generator |-->| UVM Testbench |
+----------------+  |   +-----------+   +---------------+
| SV fills       |--+
| Implementation |
+----------------+
```

**该生成模式为整套 UVM 测试平台提供受形式约束的实现结构。**

该规范涵盖组件层级、命名、接口连接和填充位置。不同项目可以沿用同一套结构约定，并通过配置接入或替换兼容的 VIP。AI Agent 根据 `testplan.yaml` 更新环境描述和实现填充，工程师可以审查这些输入的变更，并从同一版本重建验证环境。

## 安装与依赖

使用 Python 3.11 或更新版本。从仓库根目录进入 `packages/ucuvmgen/` 并安装生成器。PyYAML 用于读取 YAML，pyslang 用于从 SystemVerilog 解析 DUT 端口。

```bash
cd packages/ucuvmgen
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
ucuvmgen help
```

生成源码只需上述 Python 依赖。编译时使用 SystemVerilog 仿真器和随生成器安装的 [Accellera UVM 1.2](src/ucuvmgen/_vendor/accellera_uvm_1_2/README.md) 与 [UnityChip 基类](src/ucuvmgen/sv)。

以下命令可查询安装后的源码路径。

```bash
python -c 'from ucuvmgen.resources import uvm_home; print(uvm_home())'
python -c 'from ucuvmgen.resources import base_source_root; print(base_source_root())'
```

## 快速上手

在 `ucuvmgen` 包目录中运行以下命令，用示例的 VIP、测试计划和 SV 填充生成完整的 Adder 验证环境。

```bash
ucuvmgen testbench generate examples/adder/testbench.yaml \
  --testplan examples/adder/testplan.yaml -o output/adder-demo
```

产物包含 VIP、Env、DUT 连线、Coverage、Scoreboard、Test 和 RTL 文件清单。VCS 命令及预期结果见 [Adder 示例](examples/adder/README.md)。

[从零构建 Adder 验证环境](docs/TUTORIAL.zh-CN.md) · [English](docs/TUTORIAL.md)

`vip.yaml`、`testbench.yaml` 和 `testplan.yaml` 的字段与示例见 [YAML 格式说明](docs/YAML.zh-CN.md)。

## 命令参考

| 命令 | 用途 |
| --- | --- |
| `help` | 查看顶层帮助和可用的命令组。 |
| `vip init` | 创建 VIP 骨架和可编辑的填充模板。 |
| `vip generate` | 根据 VIP 描述和填充生成完整 VIP。 |
| `vip check` | 独立校验 VIP 描述、实现填充和 SystemVerilog 语法。 |
| `vip sequence` | 添加或移除可复用的 Flat Sequence。 |
| `testbench init` | 创建 Testbench 描述和共用的 Scoreboard 填充。 |
| `testbench agent` | 新增、更新或删除 Agent 实例。 |
| `testbench coverage` | 同步或移除功能覆盖率。 |
| `testbench tests` | 同步或移除生成的测试。 |
| `testbench preview` | 刷新已连线的验证环境和项目内 VIP 预览。 |
| `testbench generate` | 生成完整验证环境和测试源码。 |
| `testbench check` | 校验测试平台配置并报告错误和待补项。 |

### `help`

顶层帮助会列出命令组。在组名或具体命令后加 `--help` 可以查看参数。

```bash
ucuvmgen help
ucuvmgen testbench agent --help
```

### `vip init`

```text
vip init <name> [-o <directory>] [--response] [--sequence <operation>]
```

```bash
ucuvmgen vip init my_bus \
  --response --sequence read --sequence write -o output/my_bus_vip
```

- `<name>` 是 VIP 名称，用于派生类型和 package 名称。`-o` 指定一个新目录，默认是 `<name>_vip/`。
- `--response` 增加独立的响应事务和对应填充。每传一次 `--sequence` 就添加一个 Flat Sequence 操作。省略时，`sequences` 为空。
- 产物包括 `vip.yaml`、`README.md`、空填充和 `preview/` 下的 SV 填充骨架。填好接口、事务、Driver、Monitor 和 Sequence 后，再调用 `vip generate`。

### `vip generate`

```text
vip generate <vip.yaml> [-o <directory>]
```

```bash
ucuvmgen vip generate examples/adder/vip/adder_vip/vip.yaml \
  -o output/adder-vip-sv
```

- 传入已经填好实现的 `vip.yaml`。它引用的填充路径都相对于该文件所在目录。
- 输出默认在 `vip.yaml` 同目录的 `generated/`，包含接口、事务 package、Agent 组件和汇总组件的 Agent package。登记了 Flat Sequence 的 VIP 还会生成 Sequence package。

### `vip check`

```text
vip check <vip.yaml>
```

```bash
ucuvmgen vip check output/adder_vip/vip.yaml
```

在接入测试平台前，可独立校验 VIP。命令要求接口、Driver、Monitor、由生成器定义的请求和响应事务，以及已登记的扁平 Sequence 具有非空实现。命令核对 `interface.drives` 是否引用已声明的接口信号，并解析生成的 SystemVerilog 源码及其引用文件。协议行为由仿真测试验证。

报告同时核对 VIP 的 `preview/` 与 `vip.yaml`，列出缺失、内容不一致或已失效的生成文件。

命令将 JSON 报告写入标准输出。`issues` 为诊断列表，每项包含 `check` 和 `message`。`check` 取值为 `vip`、`syntax` 或 `preview`，`message` 提供错误详情。`pending` 始终为空数组。

退出码 `0` 表示校验通过，`1` 表示校验失败。语法检查的临时源码写入独立目录，并在检查结束后清理。

Adder VIP 校验通过时，返回以下报告。

```json
{
  "issues": [],
  "pending": []
}
```

如果 Driver 实现填充为空，报告会指出待填写的字段和文件。

```json
{
  "issues": [
    {
      "check": "vip",
      "message": "/project/adder_vip/vip.yaml: agent.driver.drive_trans still needs an implementation (fills/adder_drive_trans.svh)"
    }
  ],
  "pending": []
}
```

### `vip sequence`

```text
vip sequence -a <vip.yaml> <操作名>
vip sequence -d <vip.yaml> <操作名>
```

```bash
ucuvmgen vip sequence -a output/my_bus_vip/vip.yaml burst
ucuvmgen vip sequence -d output/my_bus_vip/vip.yaml burst
```

- `-a`（`--add`）在 `sequences` 登记操作，并在缺少文件时创建 `fills/sequences/<vip>_<操作名>_seq.svh`。在这个文件里填写 Sequence 的实现。
- `-d`（`--delete`）移除注册，保留填充文件供以后复用。
- 两个操作都会刷新 VIP 的 `preview/` 骨架。删掉最后一个 Sequence 会一并移除预览中的 Sequence package。填充完成后可调用 `vip generate` 展开实现。

### `testbench init`

```text
testbench init <name> [-o <directory>]
```

```bash
ucuvmgen testbench init adder -o output/adder_dv
```

- `<name>` 是验证项目名，用于生成 Env 和 Test 等类名。默认目录是 `<name>_dv/`。可以指定已经有 `testplan.yaml` 的项目目录，已有的 `testbench.yaml` 会受到保护。
- 命令创建 `testbench.yaml`，其中包含 DUT 模块名和 RTL 文件清单的占位字段、空的 Agent 清单，以及共用的 `fills/scoreboard_checks.svh`。
- YAML 用注释示例列出 DUT 连线、可选的时钟和复位、TB Top 填充，以及环境和测试条目。采用 Agent、覆盖率或测试的注释示例时，替换对应的空映射。
- 初始化同时在 `preview/` 创建 Env、TB Top 和共享测试骨架。`testbench agent`、`testbench coverage` 和 `testbench tests` 会随配置更新自动刷新草稿。DUT 信息可以随后补齐。登记 Agent 前先初始化或复用 VIP。
- 根据 DUT 和 VIP 接口补齐 DUT 信息与连线，字段和映射规则见 [YAML 格式说明](docs/YAML.zh-CN.md#testbenchyaml)。

### `testbench agent`

```text
testbench agent -a <testbench.yaml> <instance> --spec <vip.yaml> [--mode active|passive]
testbench agent -u <testbench.yaml> <instance> [--spec <vip.yaml>] [--mode active|passive]
testbench agent -d <testbench.yaml> <instance>
```

```bash
ucuvmgen testbench agent -a output/adder_dv/testbench.yaml agent \
  --spec ../../examples/adder/vip/adder_vip/vip.yaml --mode active
ucuvmgen testbench agent -u output/adder_dv/testbench.yaml agent --mode passive
ucuvmgen testbench agent -d output/adder_dv/testbench.yaml agent
```

- `-a` / `--add` 在 `env.agents` 下登记一个新实例。VIP 路径以 `testbench.yaml` 所在目录为基准，必须指向已存在的 VIP 描述。模式默认为 `active`。多个实例可以引用同一份 VIP。
- `-u` / `--update` 修改已有实例。至少指定 `--spec` 或 `--mode` 其中一项。更新后的 VIP 描述路径必须存在。
- `-d` / `--delete` 删除实例，同时清理它在 `tb.dut.ports` 和 `tb.dut.unconnected` 中的条目。VIP 源码和实现填充仍可复用。重新生成前，检查测试或分析组件的填充是否还引用了这个实例。

### `testbench coverage`

```text
testbench coverage [-s] <testbench.yaml> --testplan <path>
testbench coverage -d <testbench.yaml>
```

```bash
ucuvmgen testbench coverage -s output/adder_dv/testbench.yaml --testplan plans/adder.yaml
ucuvmgen testbench coverage -d output/adder_dv/testbench.yaml
```

- `-s`（`--sync`）使用 `--testplan` 指定计划文件，同步覆盖组 ID 到 `env.coverage.groups`，在 `fills/coverage/` 下创建缺失的填充，保留仍已登记的路径。
- `-d`（`--delete`）移除 `env.coverage`，并从 `preview/` 清理 Coverage 组件及其连接。保留计划和已有填充。移除后重新同步会使用默认填充路径。

### `testbench tests`

```text
testbench tests [-s] <testbench.yaml> --testplan <path>
testbench tests -d <testbench.yaml>
```

```bash
ucuvmgen testbench tests -s output/adder_dv/testbench.yaml --testplan plans/adder.yaml
ucuvmgen testbench tests -d output/adder_dv/testbench.yaml
```

- `-s`（`--sync`）使用 `--testplan` 指定计划文件，同步计划中的 case ID 到 `tests.cases`，并登记共享的 `tests.hierarchical_sequences`。在 `fills/tests/` 下创建缺失的填充，保留仍已登记的路径。
- `-d`（`--delete`）移除 `tests`，并从 `preview/` 清理 Test 和 Virtual Sequence 骨架。保留计划和已有填充。移除后重新同步会使用默认填充路径。

### `testbench preview`

```text
testbench preview <testbench.yaml> --testplan <path>
```

在 `testbench.yaml` 中修改 DUT 连线或填充路径后，可以用此命令刷新预览。

```bash
ucuvmgen testbench preview output/adder_dv/testbench.yaml \
  --testplan output/adder_dv/testplan.yaml
```

命令读取显式指定的测试计划，要求 DUT 连线有效且已登记的填充文件存在。覆盖组和用例可在后续登记。命令刷新项目和项目内 VIP 的 `preview/` 目录，并在标准输出列出写入的文件路径。

### `testbench generate`

```text
testbench generate <testbench.yaml> [-o <directory>] [--testplan <path>]
```

```bash
ucuvmgen testbench generate output/adder_dv/testbench.yaml
```

- 先完成 DUT 连线和引用的 VIP、环境填充。用 `testbench coverage` 和 `testbench tests` 确保登记的 ID 与 `testplan.yaml` 一致。
- `--testplan` 可为生成代码补充计划描述，并核对已登记 ID。同步时传入的计划路径只在该次命令使用，YAML 只保存登记结果。
- 命令读取各份引用的 VIP 描述并一次生成完整源码。完整源码默认输出到 `testbench.yaml` 同目录的 `generated/`，也可以用 `-o` 指定。参考骨架保存在 `preview/`。
- 生成的 `tb_top.sv`、`rtl.f` 以及 `agents/`、`env/`、`tests/` 下的源码供编译仿真使用。VCS 调用示例见 [Adder 示例](examples/adder/README.md)。

### `testbench check`

```text
testbench check <testbench.yaml> [--testplan <path>]
```

校验环境骨架、VIP 引用、RTL 文件清单和已配置的 DUT 端口映射，并核对项目和项目内 VIP 的 `preview/`。外部 VIP 通过项目预览核对。命令同时检查 SystemVerilog 语法，已配置端口映射时会检查完成连线的 TB Top。尚未填写的端口映射列为待补项。

传入 `--testplan <path>` 后，报告还会核对覆盖率和用例预览中依赖测试计划的内容，并检查计划用例源码的语法。

```bash
ucuvmgen testbench check output/adder_dv/testbench.yaml
ucuvmgen testbench check output/adder_dv/testbench.yaml \
  --testplan output/adder_dv/testplan.yaml
```

命令将 JSON 报告写入标准输出。`issues` 为空时退出码为 `0`，包括存在待补项的情况。有校验错误时退出码为 `1`。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `issues` | 数组 | 空数组表示本次校验未发现错误。 |
| `issues[]` | 对象 | `issues` 数组中的单条诊断。 |
| `issues[].check` | 字符串 | 诊断类别，见下表。 |
| `issues[].message` | 字符串 | 诊断信息。可定位时包含文件路径或源码位置。 |
| `pending` | 字符串数组 | 待补配置项的 YAML 字段路径。 |

| 类别 | 含义 |
| --- | --- |
| `structure` | 配置、VIP 引用、RTL 清单或已登记的端口映射有误。 |
| `preview` | VIP、Agent、Env 或 TB Top 骨架预览缺失或与配置不一致。 |
| `preview_wiring` | DUT 连线或 RTL 清单的预览与配置不同步。 |
| `preview_implementation` | 覆盖率或用例预览缺失或与当前输入不一致。 |
| `syntax` | SystemVerilog 语法检查失败。 |

DUT 端口映射尚未填写且预览与配置一致时，报告如下。

```json
{
  "issues": [],
  "pending": ["tb.dut.ports"]
}
```

引用的 VIP 描述缺失时，报告包含对应的诊断信息。

```json
{
  "issues": [
    {
      "check": "structure",
      "message": "/project/testbench.yaml：env.agents.agent.spec references a missing VIP description: vip/adder_vip/vip.yaml. Initialize the VIP or reference an existing description."
    }
  ],
  "pending": []
}
```

## Python API

从下表列出的模块导入函数。文件和目录参数使用 `pathlib.Path`。`configure_agent` 的 `spec` 使用相对于 `testbench.yaml` 的字符串。

### 配置、生成与校验

配置与生成操作返回受影响的路径列表 `list[Path]`，失败时抛出 Python 异常。校验操作返回校验报告。

`refresh_testbench_preview` 的可选 `check_path(Path)` 回调可通过抛出异常，在写入前阻止不允许的预览文件写入或清理。

| 函数 | 导入模块 | 用途 | 对应命令 |
| --- | --- | --- | --- |
| `init_vip(name, output=None, *, response=False, sequences=None)` | `ucuvmgen.vip` | 初始化 VIP 描述、填充文件和预览。 | `vip init` |
| `configure_sequence(description, action, operation)` | `ucuvmgen.vip` | 登记或移除扁平 Sequence，操作为 `add` 或 `remove`。 | `vip sequence` |
| `generate_agent(description, output=None)` | `ucuvmgen.vip` | 根据 `vip.yaml` 生成完整 VIP 源码。 | `vip generate` |
| `init_testbench(name, output=None)` | `ucuvmgen.testbench` | 初始化 `testbench.yaml`、共用填充文件和预览。 | `testbench init` |
| `configure_agent(description, action, instance, *, spec=None, mode=None, testplan=None)` | `ucuvmgen.testbench` | 新增、更新或移除 Agent 实例。`add` 和 `update` 完成后的 VIP 描述路径必须存在。 | `testbench agent` |
| `configure_coverage(description, *, testplan=None, delete=False)` | `ucuvmgen.testbench` | 根据指定的 `testplan` 同步覆盖组登记，或用 `delete=True` 移除登记。 | `testbench coverage` |
| `configure_tests(description, *, testplan=None, delete=False)` | `ucuvmgen.testbench` | 根据指定的 `testplan` 同步测试登记，或用 `delete=True` 移除登记。 | `testbench tests` |
| `refresh_testbench_preview(description, *, testplan, check_path=None)` | `ucuvmgen.testbench` | 刷新已连线的验证环境预览并返回写入的文件路径。 | `testbench preview` |
| `generate_tb(description, output=None, *, testplan=None)` | `ucuvmgen.testbench` | 生成完整的验证环境和测试源码。 | `testbench generate` |
| `check_testbench(description, *, testplan=None)` | `ucuvmgen.testbench` | 返回校验报告。 | `testbench check` |

在 `ucuvmgen` 包目录运行以下 Python 代码，生成示例的 Adder 验证环境。

```python
from pathlib import Path

from ucuvmgen.testbench import generate_tb

project = Path("examples/adder")
files = generate_tb(
    project / "testbench.yaml",
    output=Path("output/adder-python"),
    testplan=project / "testplan.yaml",
)
```

## 回归测试

安装 `ucuvmgen` 后，在包目录运行 CLI 测试。测试覆盖初始化、配置、完整生成，以及撤回增删后生成文件和源码是否逐字节恢复。

```bash
python -m unittest discover -s tests -v
```

## 源码目录

以下路径相对于 `src/ucuvmgen/`。

| 路径 | 职责 |
| --- | --- |
| `__main__.py` | 处理 CLI 参数并调用包级 API |
| `vip/` | VIP API、骨架和单个 VIP 的 SystemVerilog 渲染 |
| `testbench/config.py` | 初始化环境、编辑 YAML 和登记填充 |
| `testbench/` | 验证环境 API、DUT 连线、Agent 和 Env 组装、覆盖率及测试 |
| `templates/` | 随输出使用的 SystemVerilog 模板 |
| `component.py`、`plan_schema.py` | 描述校验和 SystemVerilog 填充处理 |
| `_config_edit.py`、`output.py` | 修改 YAML，写入生成文件 |
| `sv/` | 随生成器发布的 SystemVerilog 基类包 |
| `_vendor/accellera_uvm_1_2/` | 固定版本的 Accellera UVM 库及许可声明 |
