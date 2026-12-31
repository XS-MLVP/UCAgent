# UniUVM 功能验证

## 1. 项目介绍

UniUVM 是 UnityChip 为 AI 验证智能体打造的 UVM 解决方案。它将验证规划、测试平台生成、仿真回归和覆盖率补测集成到 UCAgent 中，让智能体沿用验证团队熟悉的 UVM 工程方法，按需复用已有的验证资产。

**验证工程师可以从两份文件审查整个项目。** 在 `testplan.yaml` 中确认要验证哪些行为、如何判断对错，以及还需覆盖哪些场景。在 `testbench.yaml` 中确认由谁驱动和观察接口、如何连接 DUT、由哪些组件执行检查。智能体依据这两份描述实现测试平台和用例。

### 验证计划如何关联行为、场景和用例

以 32 位无符号加法器为例。输入稳定后，输出 `sum` 应等于数学和的低 32 位。普通加法和溢出回绕遵循同一条规则，却需要不同的输入才能验证。UniUVM 将预期行为、覆盖场景和用例分开记录。

| 计划条目 | 回答的问题 | Adder 示例 |
| --- | --- | --- |
| 预期行为 `dut_behaviors` | DUT 应该怎样响应？ | `sum = (a + b) mod 2^32` |
| 功能覆盖 `covergroups` | 哪些场景需要实际发生？ | 将操作数零扩展到 33 位再相加，区分数学和小于、等于、大于 2³² 三种情况。 |
| 测试用例 `testpoints[].cases` | 施加什么激励，何时检查什么结果？ | 输入 `0xFFFF_FFFF` 和 `1`，待组合逻辑稳定后检查 `sum == 0`。 |

一个用例可以检查多条行为、命中多个覆盖分档（bin）。同一条行为或同一个 bin 也可以由多条用例验证。下面摘自生成器的 [Adder 参考计划](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/packages/ucuvmgen/examples/adder/testplan.yaml)，展示一条用例怎样通过 ID 关联两者。

```yaml
- id: wrap_to_zero
  name: 加法回绕到零
  stimulus: 发送 0xFFFF_FFFF + 1。
  check: Scoreboard 在稳定采样后检查 sum 等于 0。
  behavior_refs:
    - unsigned_add_modulo
  coverage_refs:
    - addition_cg.sum_range.at_limit
```

审查时可以沿两个方向追踪。要确认低 32 位结果是否得到检查，就查找引用 `unsigned_add_modulo` 的用例。若 `at_limit` 未命中，就查找引用 `addition_cg.sum_range.at_limit` 的用例，核对它们是否实际产生了恰好达到边界的输入。

### 受形式化约束的 UVM 验证环境

`testbench.yaml` 声明组件层级、实例和连接。生成器 `ucuvmgen` 校验这些声明，并根据计划登记覆盖组和用例。智能体在独立的 SystemVerilog 文件中实现协议与检查逻辑。生成器将这些输入组装为可编译的 UVM 源码。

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

在 [Adder 参考平台](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/packages/ucuvmgen/examples/adder/testbench.yaml)中，一个主动 Agent 驱动 `a` 和 `b`，Monitor 采集两个输入和 `sum`。Scoreboard 检查低 32 位结果，覆盖组件根据完整的 33 位数学和统计场景。增加一条回绕用例时，可以复用已有 Agent 和加法 Sequence，保留原有端口连接。

## 2. 安装与环境配置

UniUVM 的发行包名为 `ucagent-uniuvm`，Python 模块名和应用标识均为 `uniuvm`，要求 `UCAgent>=2.10.0,<4.0.0`。

以下命令在 **UCAgent 仓库根目录** 执行。使用 Python 3.11 或更高版本。已有虚拟环境时，激活该环境并跳过前两行。

若当前环境安装过旧发行包 `uniuvm`，请先执行 `python -m pip uninstall uniuvm`，再安装 `ucagent-uniuvm`，避免重复注册同一个插件。

```bash
python3 -m venv .venv
source .venv/bin/activate
app=ucagent/applications/UniUVM
python -m pip install -e . -e "$app/packages/ucuvmgen" -e "$app"
ucagent plugin validate uniuvm
```

`ucuvmgen` 自带 UVM 1.2 源码。插件校验通过后，还需确认模型和仿真器可用。

- 本例使用 **OpenCode**。先按[安装与环境自检](../01_start/00_installation.md)配置模型，确认 OpenCode 可以收到回复。
- **Verilator** 需要在当前终端中提供 `verilator`、`verilator_coverage`、Make 和 C++ 编译器。
- **VCS** 需要先加载工具环境，确认 `vcs` 和 `urg` 可用并具备有效授权。

已验证的仿真器版本为 **Verilator 5.054** 和 **VCS W-2024.09-SP1**，最低支持版本尚未确定。若通过系统包管理器安装 Verilator，请先运行 `verilator --version`，核实该版本支持 `--timing`、`--coverage-expr` 和 `--coverage-fsm`。

两种仿真器任选其一。若工具依赖特定安装路径或初始化脚本，见第 6 节。

## 3. 快速开始

### 运行 Adder

[工作流示例](https://github.com/XS-MLVP/UCAgent/tree/main/ucagent/applications/UniUVM/examples/adder)只提供规格和 RTL。智能体会从头生成计划和测试平台，用例名称和数量可能与第 1 节的参考实现不同。

```bash
export UCAGENT_UVM_SIMULATOR=verilator
ucagent run ucagent/applications/UniUVM/examples/adder \
  --dut Adder --app uniuvm --root ./output \
  --backend opencode --loop --ui tui
```

`--app uniuvm` 默认选择完整工作流 `uniuvm:verify`。`--ui tui` 打开终端界面，`--loop` 让智能体自动执行。若希望在环境搭建前审查计划，启动时将 `--loop` 换成 `--no-loop`，按第 4 节设置审核。

UCAgent 在 `output/` 下分配一个编号任务目录。运行中可在 Console 输入 `task_status` 查看阶段，输入 `current_tips` 查看当前要求。完成后先打开任务目录中的 **`uvm_project/verification_report.md`**。

### 验证自己的 DUT

以顶层模块 `MyDut` 为例，准备一个包含设计规格、RTL 和依赖的目录。

```text
MyDut/
├── README.md
└── rtl/
    ├── mydut.f
    ├── MyDut.sv
    └── ...
```

在 `README.md` 中写明顶层模块、编译入口、接口方向与时序、复位行为和结果判定规则。尤其要说明边界情况下的合法输入与预期输出。可参考 [Adder 规格](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/examples/adder/README.md)和[文件清单](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/examples/adder/rtl/adder.f)。

```bash
ucagent run /path/to/MyDut --dut MyDut --app uniuvm \
  --root ./output --backend opencode --loop --ui tui
```

## 4. 验证工作流

```text
Plan  ───>  Sync  ───>  Run  ───>  Targeted  ───>  Report
```

### Plan · 审查验证计划

智能体先梳理预期行为，再细化覆盖组、覆盖点和 bin，最后按验证目标组织用例。计划检查会找出无效引用、没有用例检查的行为和没有用例计划命中的 bin。还需要对照独立规格确认计划本身是否完整。

要在进入 Sync 前审核 `testplan.yaml`，用 `--no-loop` 启动后，在 Console 输入 `task_status`，找到 `plan_cases` 的阶段索引。假设索引为 `4`，依次执行以下命令。

```text
hmcheck_set 4 true
loop
```

等工作流请求人工审核，再检查计划。例如，若计划只检查了恰好回绕到零，可以要求补充越过边界的情况。

```text
hmcheck_fail 缺少数学和大于 2^32 的定向用例
loop 请补充 0xFFFF_FFFF + 2 的激励，检查 sum 等于 1，并核对关联的覆盖 bin
```

修改后再次核对计划，确认通过时输入 `hmcheck_pass_and_continue 已确认回绕边界`。完整操作见[人工介入与阶段审核](../02_usage/02_assit.md)。

### Sync · 审查并同步测试平台

先看 `testbench.yaml` 中的 `env.agents`。每个独立协议端点对应一个实例，同协议、同角色的多个实例可引用同一份 `agent.yaml`。驱动任一协议输入的实例使用 `active`，包括返回 `ready` 或 `grant` 的实例。只观察接口的实例使用 `passive`。

再检查 `tb.dut.ports` 的映射和 `env.scoreboards` 的检查逻辑。初建骨架时，端口映射可以尚未填写。后续阶段会实现接口和事务、Driver 和 Monitor，补齐连线、Scoreboard、覆盖采样和用例，最后生成完整源码并编译。

### Run · 确认回归实际执行

智能体按照 `run.yaml` 编译并执行用例。发生错误时，先结合日志和波形区分编译、激励、采样、检查及 DUT 行为问题。修正验证实现后，用原用例和随机种子复查。疑似 DUT 缺陷及相关证据记录在 `bugs.yaml` 中。

### Targeted · 根据缺口补测

智能体从 `coverage_gaps.yaml` 定位未命中的功能和代码覆盖项，按需补充计划和用例，默认最多补测三轮。最后核对当前采样版本是否已有全部计划用例和配置种子的执行记录。记录齐全时复用累计结果，否则执行全量回归。剩余缺口的分析见 `coverage_gap_review.yaml`。

### Report · 根据结果决定下一步

报告汇总验证范围、平台结构、用例结果、覆盖率及缺陷证据。若发现计划遗漏，先保存当前版本的计划和报告，再在原任务中修订计划。下表列出常见改动对应的恢复位置。

| 改动 | 建议从哪个阶段继续 |
| --- | --- |
| 在既有行为和覆盖项下新增用例 | `plan_cases`，重新检查用例分配，再同步平台。 |
| 计划已核验，需要调整 Agent 或连接 | `sync_testbench`，重新检查架构及下游实现。 |
| 仅调整用例范围、种子或并发数 | `prepare_uvm_run`，保留已完成的平台实现。 |

等原执行退出后，用 `ucagent resume --path` 指向**编号任务目录**。下例假设目标阶段的索引为 `4`。请按原任务的 `task_status` 替换目录和从零开始的索引，续跑前在终端确认阶段。

```bash
ucagent resume --path ./output/task-1@Adder@uniuvm@verify \
  --from-stage 4 --backend opencode --no-loop --ui tui
```

输入 `current_tips` 核对要求，再输入 `loop`。修改 YAML 后，相关实现和报告会在对应阶段重新执行时更新。详见[任务生命周期](../02_usage/00_lifecycle.md)。

## 5. 项目目录与关键文件

以下是任务目录中 `uvm_project/` 的常见布局。隐藏目录 `.uniuvm/` 中同时存放可维护的实现和自动生成的预览。

```text
uvm_project/
├── testplan.yaml
├── testbench.yaml
├── run.yaml
├── .uniuvm/
│   ├── agents/
│   ├── fills/
│   └── preview/
├── tb/
│   └── filelist.f
├── runs/
│   └── 001/
│       ├── report.json
│       ├── build/
│       └── cases/
├── bugs.yaml
├── coverage_gap_review.yaml
└── verification_report.md
```

| 要做的事 | 从哪里入手 |
| --- | --- |
| 修改验证目标和激励要求 | `testplan.yaml` |
| 调整组件、端口映射或实现文件路径 | `testbench.yaml` |
| 修改可复用 Agent 或测试平台逻辑 | `.uniuvm/agents/` 中的 Agent 描述和实现、`.uniuvm/fills/` 下的 SV 文件 |
| 查看未完成的组件将如何组装 | `.uniuvm/preview/` |
| 查看完整测试平台和编译清单 | `tb/`、`tb/filelist.f` |
| 复查某轮编译和仿真 | `runs/<id>/report.json` 和同目录的日志、波形 |

建议将计划、环境描述及其引用的 Agent 和实现文件一起纳入版本管理。生成器会刷新预览和 `tb/`。若要长期保留修改，请编辑对应的描述或实现文件。

## 6. 仿真器与运行配置

首次运行可用 `UCAGENT_UVM_SIMULATOR` 选择 `verilator` 或 `vcs`，未指定时默认使用 `vcs`。已有项目优先读取 `run.yaml` 中的 `simulator`。智能体会在工作流中准备该文件，以下配置可用于核对或调整。

```yaml
simulator: verilator
cases: all
seeds: [1]
jobs: auto
compile_timeout_seconds: 600
timeout_seconds: 60
```

| 字段 | 使用方法 |
| --- | --- |
| `cases` | `all` 运行全部计划用例。也可列出计划中已有的用例 ID，例如 `[wrap_to_zero]`。 |
| `seeds` | 每条用例分别运行列表中的所有随机种子。 |
| `jobs` | `auto` 根据可用 CPU、任务数和 `UCAGENT_UVM_MAX_JOBS` 确定并发。正整数指定上限，`1` 表示串行。 |
| `compile_timeout_seconds` | 限制单次编译时间，单位为秒。 |
| `timeout_seconds` | 限制单个用例与种子组合的仿真时间，单位为秒。 |

例如，选择 2 条用例并设置 `seeds: [1, 7, 42]`，本轮会执行 6 次仿真。`jobs: 2` 表示最多同时执行 2 次。

若 VCS 依赖初始化脚本，可在上面的配置中将 `simulator` 改为 `vcs`，再加入以下片段。请替换为实际存在且可信的脚本路径。

```yaml
environment:
  setup: ./scripts/vcs-env.sh
```

相对路径以 `run.yaml` 所在目录为基准。若需指定可执行文件，可配置 `environment.executable` 和 `environment.coverage_executable`。切换仿真器后，重新编译并建立新的回归基线。更多选项见[运行配置说明](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/src/uniuvm/guide_doc/uvm-run.md)。

## 7. 查看验证结果

从 `verification_report.md` 的结论出发，按以下顺序核对证据。

1. **确认验证范围。** 将报告中的预期行为与规格逐项对照。即使计划中所有 bin 都命中，遗漏的规格要求仍需补入计划。
2. **核实用例执行。** 从用例表进入对应的 `runs/<id>/report.json`，确认用例和种子确实执行。编译失败时先查 `build/compile.log`。用例异常时，按用例 ID、种子和尝试编号查找 `sim.log` 和 `wave.vcd`。
3. **解释覆盖率。** 区分功能 bin、代码覆盖率和断言结果。`N/A` 表示该指标未报告覆盖点。若数据库读取或合并失败，先修复数据问题，再评估覆盖目标。
4. **复核遗留问题。** 对照 `bugs.yaml` 中的复现用例与波形，核实疑似缺陷。查看 `coverage_gap_review.yaml` 时，区分有证据支持的原因和仍待核查的缺口。

回到 Adder，**命中回绕场景和验证回绕结果需要两份证据**。用 33 位数学和确认输入确实达到 2³²，再用 Scoreboard 确认同一笔事务的 `sum` 为 `0`。只检查输出为零会把 `0 + 0` 也算作回绕。若用例通过而回绕 bin 仍未命中，优先检查采样时机，以及覆盖表达式是否提前截断了进位。
