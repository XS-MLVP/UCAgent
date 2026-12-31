# UniUVM

UniUVM 是 UnityChip 为 AI 验证智能体打造的 UVM 解决方案。它将验证规划、测试平台生成、仿真回归和覆盖率补测集成到 UCAgent 中，让 AI 沿用验证团队熟悉的 UVM 工程方法，按需复用已有的验证资产。

**验证计划定义要验证的行为和场景，环境描述规定 UVM 组件如何组织与连接。** AI 智能体据此搭建测试平台、实现用例并执行回归。当验证目标发生变化时，智能体可以根据更新后的计划同步调整测试平台和用例。

## 验证环境结构

```text
+ - - - - - - - - - +
: testplan.yaml     : - - - - - - +
+ - - - - - - - - - +             v
+-------------------+       +-----------+     +---------------+
| testbench.yaml    |---+-->| ucuvmgen  |---->| UVM Testbench |
+-------------------+   |   +-----------+     +---------------+
+-------------------+   |
| SV fills          |---+
+-------------------+
```

### 可追溯的形式化测试计划

[`testplan.yaml`](src/uniuvm/guide_doc/uvm-testplan.md) 将 DUT 的预期行为和需要覆盖的场景分开描述，再由测试用例建立两者之间的多对多关联。用例用自然语言描述激励和判定条件，通过 `behavior_refs` 引用要检查的行为，通过 `coverage_refs` 指定计划命中的覆盖 bin。工程师既可以从一条规格要求追踪到相关用例，也可以从一个未命中的 bin 反查原计划如何触发它。

在 [32 位 Adder 的验证计划](packages/ucuvmgen/examples/adder/testplan.yaml) 中，两条用例检查同一条加法规格，但覆盖的输入范围不同。

| 计划项 | Adder 示例 |
| --- | --- |
| 预期行为 `dut_behaviors` | 两个输入稳定后，`sum` 等于数学和的低 32 位。 |
| 功能覆盖 `covergroups` | 将两个操作数零扩展到 33 位再相加，分别统计完整数学和小于、等于和大于 2³² 的情况。 |
| 测试用例 `testpoints[].cases` | `wrap_to_zero` 检查 `0xFFFF_FFFF + 1` 回绕到零。`adder_smoke` 依次施加 `2 + 3`、`0xFFFF_FFFF + 1` 和 `0xFFFF_FFFF + 2`，检查结果依次为 5、0 和 1。 |

计划验收时，UniUVM 会检查引用是否有效，并列出尚未分配测试用例的预期行为和覆盖 bin。例如，两条用例都能命中恰好回绕的 `at_limit`，但只有 `adder_smoke` 计划覆盖 `above_limit`。如果从计划中移除这条用例，验收就会指出 `below_limit` 和 `above_limit` 缺少对应用例。

### 受形式化约束的 UVM 验证环境

UniUVM 通过 [`testbench.yaml`](src/uniuvm/guide_doc/uvm-testbench.md) 声明 Agent 实例、运行模式、DUT 端口映射和检查组件。UVM 生成器 [`ucuvmgen`](packages/ucuvmgen/README.zh-CN.md) 校验这些声明，按统一规则生成组件层级、实例名称和连接代码。

AI 智能体在预留的 SystemVerilog 文件中实现协议驱动、事务监测、参考模型、覆盖采样和测试激励。平台架构与验证逻辑可以独立维护，生成器可根据同一版本的环境描述和实现文件重建测试平台及编译清单。

[Adder 测试平台](packages/ucuvmgen/examples/adder/testbench.yaml) 将 [Adder Agent](packages/ucuvmgen/examples/adder/agents/adder_agent/agent.yaml) 配置为主动模式，连接 DUT 的 `a`、`b` 和 `sum`。两条用例复用同一个 [加法 Sequence](packages/ucuvmgen/examples/adder/agents/adder_agent/fills/sequences/adder_add_seq.svh)。同一笔事务由 [Scoreboard](packages/ucuvmgen/examples/adder/fills/scoreboard_checks.svh) 检查低 32 位结果，由[覆盖组](packages/ucuvmgen/examples/adder/fills/coverage/addition_cg.svh) 根据完整的 33 位数学和判断命中了哪个 bin。

## 运行流程

```text
+------+    +------+    +-----+    +----------+    +--------+
| Plan |--->| Sync |--->| Run |--->| Targeted |--->| Report |
+------+    +------+    +-----+    +----------+    +--------+
```

| 阶段 | 主要工作 | 关键文件 |
| --- | --- | --- |
| **Plan** 验证规划 | 根据规格和 RTL 梳理预期行为与覆盖场景，规划用例的激励和检查条件。 | `testplan.yaml` |
| **Sync** 环境同步 | 按计划创建或更新 UVM 测试平台，实现检查、覆盖采样和用例，并编译验证。 | `testbench.yaml`、`tb/` |
| **Run** 仿真回归 | 按配置运行用例，结合日志和波形排查失败，修复验证环境问题并记录疑似 DUT 缺陷。 | `run.yaml`、`runs/`、`bugs.yaml` |
| **Targeted** 定向补测 | 针对覆盖缺口更新计划和用例，按需补测，核对全量回归结果并分析剩余缺口。 | `testplan.yaml`、`coverage_gap_review.yaml` |
| **Report** 验证报告 | 汇总验证范围、用例结果、覆盖率和缺陷证据，说明验证目标的达成情况。 | `verification_report.md` |

## 快速开始

### 1. 安装

发行包 `ucagent-uniuvm` 要求 Python 3.11 或更高版本及 `UCAgent>=2.10.0,<4.0.0`，应用标识为 `uniuvm`。以下命令在 **UCAgent 仓库根目录** 执行，安装框架、测试平台生成器和 UniUVM 应用。生成器已包含 UVM 1.2 源码。

若当前环境安装过旧发行包 `uniuvm`，请先执行 `python -m pip uninstall uniuvm`，再安装 `ucagent-uniuvm`，避免重复注册同一个插件。

```bash
python3 -m venv .venv
source .venv/bin/activate
app=ucagent/applications/UniUVM
python -m pip install -e . -e "$app/packages/ucuvmgen" -e "$app"
ucagent plugin validate uniuvm
```

### 2. 运行 Adder

已验证的仿真器版本为 **Verilator 5.054** 和 **VCS W-2024.09-SP1**，最低支持版本尚未确定。若使用其他 Verilator 版本，先运行 `verilator --version`，确认支持 `--timing`、`--coverage-expr` 和 `--coverage-fsm`。

以下命令从 [Adder 的规格和 RTL](examples/adder/) 开始生成验证计划与测试平台。上文引用的是生成器的参考实现，实际生成的用例名称和数量可能不同。以下示例使用 OpenCode 和 Verilator。启动前，请确认 [OpenCode 已能连接模型](../../../docs/content/01_start/00_installation.md)，并且当前终端可以运行 `verilator`、`verilator_coverage`、Make 和 C++ 编译器。

```bash
export UCAGENT_UVM_SIMULATOR=verilator
ucagent run ucagent/applications/UniUVM/examples/adder \
  --dut Adder --app uniuvm --root ./output \
  --backend opencode --loop --ui tui
```

命令会打开终端界面并自动开始验证。`--app uniuvm` 默认运行完整工作流 `uniuvm:verify`。使用 VCS 时，先加载 VCS 环境，再将上面的 `verilator` 改为 `vcs`。

### 3. 查看结果

每次运行会在 `output/` 下创建一个编号任务目录。打开其中的 **`uvm_project/verification_report.md`**，先看验证结论、用例通过情况和覆盖率，再根据报告中的链接查看失败日志、波形和未覆盖原因。

报告中的结论可以通过同一项目目录下的文件进一步核查。

| 想确认的问题 | 查看位置 |
| --- | --- |
| 哪些行为和场景需要验证？由哪些用例检查？ | [`testplan.yaml`](src/uniuvm/guide_doc/uvm-testplan.md) |
| 测试平台用了哪些 Agent？如何连接 DUT？ | [`testbench.yaml`](src/uniuvm/guide_doc/uvm-testbench.md) 和 `tb/` 下的 UVM 源码 |
| 本次运行用了哪些用例和随机种子？ | [`run.yaml`](src/uniuvm/guide_doc/uvm-run.md) 和 `runs/` 下各轮的运行记录 |
| 哪些问题还需要人工复核？ | `bugs.yaml` 中的疑似设计缺陷和 `coverage_gap_review.yaml` 中的遗留覆盖缺口 |

## 验证自己的设计

将 `ucagent run` 后的路径换成设计目录，把 `--dut` 改为对应的 DUT 名称。目录中应包含 RTL 和一份 `README.md`，说明顶层模块、编译入口、接口时序和预期行为。目录组织可参考 [Adder 规格](examples/adder/README.md)、[RTL 文件清单](examples/adder/rtl/adder.f)和[顶层源码](examples/adder/rtl/Adder.v)。

维护验证环境时，请将 `testplan.yaml`、`testbench.yaml` 和 `.uniuvm/` 下引用的 Agent 与实现文件一同纳入版本管理。生成器会更新 `tb/` 下的源码，直接修改该目录的内容可能在下次生成时丢失。

## 许可证

UniUVM 沿用 UCAgent 的 [Apache License 2.0](../../../LICENSE) 和[版权声明](../../../NOTICE.md)。`ucuvmgen` 随附的 Accellera UVM 1.2 源码保留[原许可文件](packages/ucuvmgen/src/ucuvmgen/_vendor/accellera_uvm_1_2/LICENSE.txt)和[第三方归属声明](packages/ucuvmgen/src/ucuvmgen/_vendor/accellera_uvm_1_2/NOTICE.txt)。
