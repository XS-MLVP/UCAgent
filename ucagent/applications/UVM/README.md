# UCAgent UVM

UCAgent UVM 是面向 SystemVerilog / UVM 1.2 功能验证的 UCAgent 应用。它从 RTL 和规格出发，规划验证内容、同步可复用的 UVM 测试平台、编译运行用例、按覆盖缺口补测，最终生成 Markdown 验证报告。

```text
RTL 与规格 -> Plan -> Sync -> Run -> Targeted -> 验证报告
```

验证计划集中记录 DUT 预期行为、需要覆盖的场景，以及验证这些行为或场景的用例。用例通过 `behavior_refs` 和 `coverage_refs` 分别引用行为和覆盖 Bin。修改计划后，可以在同一工作区运行 Sync，将变化落实到验证环境和用例。 [验证计划编写规范](src/ucagent_uvm/Guide_Doc/uvm-testplan.md)

`ucuvmgen` 根据 `testbench.yaml`、可复用的 `vip.yaml` 和 SV 填充文件生成测试平台。YAML 固定组件、实例与连线，填充文件承载协议驱动、采样、检查和激励。Agent 和工程师都可以在同一套结构下修改实现，并用 Checker 和编译结果逐步验收。 [生成器文档](packages/ucuvmgen/README.zh-CN.md)

## 安装

需要 Python 3.11 或更新版本。工作流依赖 UCAgent 2.0.2。仓库包含独立的 `ucuvmgen` 包，并随生成器提供 Accellera UVM 1.2 源码和项目基类。在仓库根目录安装项目和生成器。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ./packages/ucuvmgen -e .
ucagent --validate-plugin .
```

运行 Agent 工作流需要配置可用的模型后端。下面的命令使用已登录的 [Codex CLI](https://github.com/openai/codex)。执行涉及编译或仿真的阶段前，在同一个终端初始化 Synopsys 环境，确保 `vcs` 和 `urg` 可用。仅试用生成器时，Python 环境即可生成和检查源码。

## 快速上手

### 从 RTL 跑完整工作流

仓库提供两个从 RTL 开始的示例。每个示例都包含 RTL、文件清单和设计规格，供 Plan 阶段生成验证计划。

| 示例目录 | `example` | `dut` |
| --- | --- | --- |
| [32 位组合加法器](examples/adder/) | `adder` | `Adder` |
| [MCDF 多通道数据整形器](examples/mcdf/) | `mcdf` | `MCDF` |

以下命令默认运行 Adder。运行 MCDF 时，将 `example` 和 `dut` 改为上表对应的值。`dut` 同时用作工作区中的 DUT 目录名和启动参数。

```bash
example=adder
dut=Adder

mkdir -p output
work="$(mktemp -d "$PWD/output/$example-verify-XXXXXX")"
mkdir "$work/$dut"
cp -R "examples/$example/." "$work/$dut/"

ucagent "$work" "$dut" \
  --plugin . --workflow uvm:verify \
  --agent-mode single --backend codex --no-embed-tools \
  --mcp-server --mcp-server-port -1 \
  --loop --tui
```

`--loop` 启动 Agent，`--tui` 打开终端界面。报告生成后可在 `$work/uvm_project/verification_report.md` 查看。验证自己的 DUT 时，按相同目录布局准备输入，并传入实际 DUT 目录名。

完整的 VIP、测试平台描述与实现填充见 [ucuvmgen Adder 示例](packages/ucuvmgen/examples/adder/README.md)。

## 工作流入口

`uvm:verify` 在同一个工作区完成以下阶段。调试某个环节或同步已有项目时，可以在启动命令中替换 `--workflow`，单独运行对应阶段。

| 阶段 | 工作流 | 主要产物或动作 |
| --- | --- | --- |
| Plan | `uvm:plan` | 规划预期行为、功能覆盖和测试用例，输出 `testplan.yaml`。 |
| Sync | `uvm:sync` | 确定 VIP 与 Agent 实例，接好 DUT，再实现 Driver、Monitor、Scoreboard、覆盖率与测试用例。 |
| Run | `uvm:run` | 每轮编译一次，再按用例和 Seed 仿真。复核运行异常并按需重跑。疑似 DUT 缺陷关联日志和波形证据。 |
| Targeted | `uvm:targeted` | 读取累计覆盖缺口并迭代补测。缺口复核前核对当前采样版本，缺少计划用例或 Seed 时执行全量回归。 |
| 报告 | `uvm:verify` 的最后一步 | 汇总验证范围、平台结构、用例结果、覆盖率和遗留缺口。Agent 根据证据撰写一段结论。 |

Sync 可拆成 `uvm:sync-testbench` 和 `uvm:sync-implement`，在两者之间审查 `testbench.yaml` 与预览。只需补充指定用例时，使用 `uvm:targeted-supplement-tests` 更新相关用例和环境填充并验收编译，随后用 Run 执行仿真。 [工作流定义](src/ucagent_uvm/workflows/)

## 项目产物

以下路径相对于工作区中的 `uvm_project/`。

| 路径 | 内容 |
| --- | --- |
| `testplan.yaml` | 预期行为、功能覆盖组及测试用例。 |
| `testbench.yaml` | DUT、Agent、端口映射和环境组件配置。 |
| `vip/`、`fills/` | 项目复用的 VIP 描述及实现，以及平台自身的检查、采样和激励。 |
| `preview/`、`generated/` | 模板预览及供编译的 SystemVerilog 源码。 |
| `run.yaml` | 用例范围、Seed、并发、超时和可配置的启动命令。 |
| `runs/<编号>/` | 每轮的编译、仿真、日志与波形。有覆盖率数据时，也保存缺口索引。 |
| `bugs.yaml`、`coverage_gap_review.yaml` | 疑似 DUT 缺陷及复现证据、补测后已复核缺口的归因与理由，代码缺口支持按行号范围填写，未填项在报告中计入待核查。 |
| `verification_report.md` | 最终结论、统计与证据索引。附录包含功能覆盖计划和预期行为对应的用例结果。 |

## 许可证

项目采用 [Apache License 2.0](LICENSE)。随包提供的 UVM 源码附有 [独立许可文件](packages/ucuvmgen/src/ucuvmgen/_vendor/accellera_uvm_1_2/LICENSE.txt)。
