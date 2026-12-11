
# 普通模式

本章直接启动一个 `toffee-ut:ut` 验证任务，由单个 Agent 执行。先完成[安装与模型、仿真工具准备](00_installation.md)。以下 CLI 示例面向 pip 安装；源码用户可在仓库根目录运行 `make test_Adder` 使用自带示例，产物位于 `workspace/Adder/ut_project/`。OpenCode 运行模型，通过 MCP 调用验证工具。想先启动 UCAgent、再用一句话指定 DUT，请见 [Global Agent](../02_usage/13_global_agent.md)。

本章使用一个有意截断 `sum` 位宽的 64 位加法器示例。示例用于说明流程，实际项目应替换为自己的 RTL 和验证需求。

## 2.1 准备 DUT

在项目目录中创建 RTL 输入目录：

```bash
mkdir -p Adder
```

`Adder/Adder.v`：

```verilog
module Adder #(
    parameter WIDTH = 64
) (
    input  [WIDTH-1:0] a,
    input  [WIDTH-1:0] b,
    input              cin,
    output [WIDTH-2:0] sum,
    output             cout
);
    assign {cout, sum} = a + b + cin;
endmodule
```

同时准备 `Adder/README.md`，明确期望行为，例如：

```markdown

# Adder 验证需求

验证一个无时钟、无复位的 64 位无符号组合加法器。

- 输入：`a`、`b` 各 64 位，`cin` 为 1 位进位输入。
- 期望输出：`sum` 为 64 位结果低位，`cout` 为第 65 位进位。
- 运算规则：完整结果等于无符号 `a + b + cin`，不能丢失结果位。
- 验证范围：零值、最大值、进位、边界组合及随机输入。
```

这里的 RTL 有意少提供一位 `sum`，用于演示发现与规格不一致的问题。实际项目应写清接口、时序和约束；README 是工作流输入，不能让 Agent 自行猜测规格。

## 2.2 准备 ToffeeUT 工作区

以下命令中的 `--source` 是原始输入目录，`--workspace` 是准备后的任务目录，`--dut` 是 DUT 名称。这里三者分别使用 `Adder`、`workspace/Adder` 和 `Adder`。安装依赖后，从项目目录运行：

```bash
ucagent prepare-workspace --application toffee-ut:ut \
  --source Adder --workspace workspace/Adder --dut Adder
```

使用源码仓库自带的示例时，在仓库根目录运行，并将 `--source Adder` 换成 `--source examples/Adder`。准备后的工作区包含：

```text
workspace/Adder/
└── Adder/
    ├── Adder.v
    └── README.md
```

准备命令保留 RTL、规格和相对 include 路径。ToffeeUT 会先盘点输入、初始化工程，再在构建阶段通过 `BuildToffeeDUT` 调用 Picker 和 Verilator。复杂 DUT 可在 `--config` 中登记规格和构建配方；各工作流用途与任务操作见 [ToffeeUT 用户指南](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md)。

## 2.3 配置模型

已在 OpenCode 中配置模型和认证时，可以直接沿用。使用 OpenAI 兼容服务时，也可通过环境变量配置连接：

```bash
export OPENAI_MODEL="<model_name>"
export OPENAI_API_KEY="<api_key>"
export OPENAI_API_BASE="https://<provider>/v1"
```

也可以在 `config.yaml` 中写入 `common.agent.openai.model_name`、`common.agent.openai.openai_api_key` 和 `common.agent.openai.openai_api_base`。配置加载顺序和覆盖规则见[工作流配置](../03_develop/03_workflow.md#3-配置加载和模板变量)。

内置配置默认将 `--no-embed-tools` 视为开启，即禁用嵌入/检索工具。需要使用这些工具时显式传入：

```bash
--no-embed-tools false
```

这只影响嵌入工具，不影响普通文件和测试工具。

## 2.4 启动验证

使用本章准备的 `workspace/Adder/`，在项目目录中启动：

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
  --backend opencode --mcp-server --mcp-server-port -1 --tui --loop
```

`--loop` 在 TUI 就绪后开始执行；省略它时，可以在控制台输入 `loop` 或 `loop "补充要求"`。再次打开同一任务时，使用相同的工作区、DUT 和输出目录。

## 2.5 运行中干预

在 TUI 底部输入 `status` 查看阶段状态，输入 `current_tips` 查看当前阶段指导。需要介入时按 `Ctrl+C` 请求取消当前前台操作，等待结束后修复文件或环境，再使用 `tool_invoke Check` 检查；等待检查返回后输入 `loop` 继续。完整命令和人工审核流程见[人机协同验证](../02_usage/02_assit.md)与[TUI](../02_usage/04_tui.md)。

## 2.6 结果位置

ToffeeUT 默认写入 `workspace/Adder/ut_project/`。规格和验证总结在 `docs/`；实际构建与测试的日志、逐例结果、覆盖率和可用波形在 `results/`。文件用途见[结果分析与流程总结](06_summary.md)。
