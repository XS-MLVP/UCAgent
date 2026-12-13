
# ToffeeUT 用户指南

第一次验证 DUT，从下面的教程开始。已有工程或失败 CASE，可直接跳到[按任务选择入口](#操作指南按任务选择入口)；修改插件本身见[开发指南](development.md)。

## 教程：完成第一次 DUT 验证

### 准备工具和输入

先按[安装指南](../../../../docs/content/01_start/00_installation.md)安装 UCAgent、RTL 工具链和 OpenCode，并在 OpenCode 中连接模型。用 `ucagent --version` 和 `ucagent --list-apps` 确认当前安装的版本及 `toffee-ut` 是否可用。需要编译 RTL 时，准备 Picker、Verilator、CMake、Make 和 C/C++ 编译器。其他后端的依赖见[仿真器指南](../../../../docs/content/02_usage/15_simulators.md)。

在自己的工程目录中准备一个 DUT 子目录，至少包含 RTL 和说明接口、时序及验证目标的 README：

```text
my-project/
└── Adder/
    ├── Adder.v
    └── README.md
```

可直接沿用[普通模式中的 Adder 示例](../../../../docs/content/01_start/02_normal_mode.md)。RTL、include 文件及其相对目录结构应一并放入 DUT 资料中；规格不完整时，先补齐关键行为和合法输入条件。

### 用 Global 发起任务

在 `my-project/` 中启动 Global：

```bash
ucagent --agent-mode multi --backend opencode --tui --log
```

项目自动创建在 `my-project/workspace/`，源码保留在 `my-project/Adder/`，任务准备由 Global 完成，无需手动复制。另起项目只需更换 workspace；完整目录规则见[项目工作区](../../../../docs/content/02_usage/15_workspaces.md)。

在 Global 对话中明确指定 ToffeeUT、DUT 顶层、RTL 文件和规格，例如：

> 用 ToffeeUT 新建一个独立验证任务：用 Picker/Verilator 编译 `Adder/Adder.v`（顶层 `Adder`），按 `Adder/README.md` 验证进位和边界输入，运行仿真并生成报告。

任务启动后，在侧栏查看进度。结果默认保存在该任务工作区的 `ut_project/` 中。Global 创建独立任务时会准备新工作区；继续未完成的任务时复用原工作区。

### 直接启动已准备的工作区

如果不使用 Global，可先把 DUT 资料准备到工作区：

```bash
ucagent prepare-workspace --application toffee-ut:ut \
  --source Adder --workspace workspace/Adder --dut Adder
```

然后在项目目录启动 ToffeeUT：

```bash
ucagent toffee-ut workspace/Adder Adder --agent-mode single \
  --backend opencode --no-embed-tools --mcp-server --mcp-server-port -1 --tui --loop
```

`--loop` 会在界面就绪后开始执行。省略时可在 TUI 输入 `loop`。工作流会盘点输入、准备工程，并在构建阶段调用 Picker/Verilator；只完成工作区准备或编译，都不代表验证已通过。

### 从源码仓库使用 Make

在 UCAgent 仓库根目录执行：

```bash
make test_Adder
make test_Adder CFG=custom.yaml BACKEND=opencode
make test_Adder LOOP= BACKEND=blank
make test_multi_Adder MAX_SUBAGENTS=2
make test_with_master_Adder MASTER_IP=127.0.0.1
make continue_Adder CFG=custom.yaml BACKEND=opencode
```

`init_<DUT>`、`test_<DUT>`、`test_multi_<DUT>` 和 `test_with_master_<DUT>` 统一使用 `APPLICATION`，默认 `toffee-ut:ut`。准备阶段从 `SRC/<DUT>`（默认 `examples/<DUT>`）复制输入到 `CWD`（默认 `workspace/<DUT>`），不提前编译；工作流通过 `BuildToffeeDUT` 构建。ToffeeUT 的准备参数 `PREPARE_OPTIONS` 默认是空 JSON 对象，不接受 `simulator` 或 `blackbox`。Verilator 是默认仿真器；需要指定仿真器、RTL、顶层、包含路径等时，在 `CFG` 中登记 `runtime_options.ut_native_build_recipe`。见[仿真器指南](../../../../docs/content/02_usage/15_simulators.md)。

`continue_<DUT>` 直接打开原工作区，不再复制输入。启动和续跑应使用相同的 `CWD`、`CFG`、`APPLICATION` 和输出目录；`OUTPUT=verification` 会传入 `--output verification`，未指定时使用工作流或配置文件中的输出目录（ToffeeUT 默认 `ut_project`）。旧 UnitTest 工作区的迁移方式见 [UnitTest 迁移说明](../../UnitTest/README.md)。

`make multi` 默认项目根为 `./workspace`，用 `MULTI_WORKSPACE` 切换项目；默认从启动目录及项目根发现源码；在对话中输入“对 examples/Adder 进行 ToffeeUT 验证”即可直接使用仓库示例。其他来源根可通过 `multi.global.policy.workspace_roots` 配置。它是 Global 交互入口，不指定初始任务时等待用户输入；`MULTI_TASK_WORKFLOW` 选择初始任务工作流，`MULTI_WORKFLOW` 只限制目录。`test_multi_<DUT>` 则使用 `APPLICATION` 选择初始任务，任务产物位于 Global 创建的子工作区。

## 操作指南：按任务选择入口

### 继续已有 ToffeeUT 工程

使用原来的 workspace、DUT 名称和输出目录重新启动：

```bash
ucagent toffee-ut /abs/workspace MyDUT --output ut_project \
  --agent-mode single --backend opencode --no-embed-tools --tui --loop
```

如果 Toffee 工程本身就是 workspace 根目录，使用 `--output .`。不要为续跑另建副本或移动已有测试、规格和构建材料；工作区历史与同一 DUT 工程的运行记录一起用于判断哪些证据仍可复用。

如果工具报告运行索引、CASE 或复核计划格式不符合要求，请保留原工作区供查阅。在新工作区用原始输入和测试重新盘点、构建并运行，按新的运行 ID 发布 CASE；独立复核用 `prepare-review` 准备新目录。仅某次历史运行无法读取时，保留当前工程索引，改用可读取的原始运行或重新执行该用例。

### 接手已有工程或只处理部分工作

已有 Toffee 工程需要先明确本次任务范围时，使用 `adopt`：

```bash
ucagent /abs/workspace MyDUT --output ut_project \
  --application toffee-ut:adopt --no-history --backend opencode --tui --loop
```

`adopt` 只盘点与本次任务有关的资料和成果，在 `ut_project/docs/reviews/<DUT>-adoption.md` 提出工作范围、依赖和复验建议，最后等待人工确认。它不初始化工程、不构建或运行测试。确认后由操作者按商定的范围另行启动 `ut`。

如果该 workspace 曾用其他工作流运行，先把 `.ucagent/ucagent_info.json` 另存到 workspace 外，再传 `--no-history`。在同一 workspace 从 `adopt` 切换到 `ut` 时也要先保存当前进度并显式使用该选项；它只禁止加载旧进度，不会隔离或迁移历史，后续仍会写入本次进度。

如果任务目标和验收范围已明确，可以直接用 `ut` 的任务选择配置，不必先跑 `adopt`：

```yaml
runtime_options:
  ut_task: 修复 monitor 同拍多通道漏采，并验证受影响路径
  ut_task_stages:
    - env_fixture_implementation
    - evaluate_env_fixture
```

把配置保存为 `task.yaml`，然后启动：

```bash
ucagent toffee-ut /abs/workspace MyDUT --output ut_project \
  --config /abs/task.yaml --agent-mode single --backend opencode --tui --loop
```

`ut_task_stages` 使用 [ut.yaml](../src/toffee_ut/workflows/ut.yaml) 中的稳定阶段名，不使用界面序号。只选子阶段不会执行父阶段汇总或无关兄弟阶段。如果显式选中最终交付 `record_and_report_bugs`，仍需当前全量运行覆盖所有 active 场景，并提交与它一致的报告。只完成局部任务时，结论限于该任务。

有原始文本资料时，选择 `functional_specification_review` 还需同时选择 `functional_line_mapping_gap_analysis`，也可直接选择父阶段 `functional_source_review`。只有 PDF 或没有资料时，可单独选择规格复核。

### 复核一个已有失败 CASE

单元测试已发布 `docs/bugs/open/` 下的 CASE 报告后，可用 `toffee-ut:review` 在原工程中复核所选 CASE。将编号换成报告目录中的实际 CASE ID：

```bash
ucagent /abs/workspace MyDUT --output ut_project \
  --application toffee-ut:review \
  --override "runtime_options.ut_review_cases=['BUG-001-CASE-001']" \
  --agent-mode single --backend opencode --no-embed-tools --tui --loop
```

`review` 要求可核验的原始运行和在册 CASE。它复用已验收的复现；其余 CASE 使用原版 DUT、原用例和原种子复跑。验收后的 `reproduce.md` 和 `reproduce.log` 追加到原 CASE 目录；原 RTL、报告及失败证据保留。

### 对已确认的 RTL 问题做候选试修

单独的 `toffee-ut:fix` 只处理已有已验收复现的 CASE；若还没有复现记录，先用 `toffee-ut:review` 完成并发布复现。原版 CASE 必须确认是同一 RTL 失败，原构建配方也须可核验。操作者显式授权：

```bash
ucagent /abs/workspace MyDUT --output ut_project \
  --application toffee-ut:fix \
  --override "runtime_options.ut_review_cases=['BUG-001-CASE-001']" \
  --override "runtime_options.ut_authorize_fix=True" \
  --agent-mode single --backend opencode --no-embed-tools --tui --loop
```

候选改动在隔离副本中进行，按原配方重建并复验原用例；不会修改原 RTL，也不代表完整回归通过或自动关闭缺陷。复核与试修记录格式见 [`guide_doc/ut_bug_review.md`](../src/toffee_ut/guide_doc/ut_bug_review.md)。

### 使用独立 Bug Review 调试工作区

`toffee-ut:bug_review` 是报告驱动的独立调试工作流。使用独立插件包 `ucagent-toffee-ut` 提供的 `toffee-ut prepare-review`，从原工程的运行记录和在册 CASE 准备新的隔离工作区。发给设计人员的报告包可供查阅，复跑还需原工程。设置与命令见 [Bug Review 示例](examples/case-reports/bug-review.md)。

## 参考：工作流与常用配置

### 已注册工作流

| 工作流 | 何时使用 | 是否执行 DUT 构建/测试 | 主要产物或边界 |
|---|---|---:|---|
| `toffee-ut:ut` | 新验证或继续主验证工程；这是 ToffeeUT 主工作流 | 是，按所选阶段和配置执行 | 默认工程目录 `ut_project/`；生成规格、测试和真实运行证据 |
| `toffee-ut:adopt` | 先把已有工程中的一项任务、相关资产和复验计划交接清楚 | 否 | `ut_project/docs/reviews/<DUT>-adoption.md`；需人工确认 |
| `toffee-ut:review` | 在原工程中复核已登记的失败 CASE | 复用已验收复现，或定向复跑选中原用例 | 原 CASE 目录中的复核记录；不修改 RTL |
| `toffee-ut:fix` | 对已确认且可复现的 RTL CASE 做授权试修 | 候选 RTL 重建并复验选中原例 | 原 CASE 目录中的试修记录与实际 diff；不替代全量回归 |
| `toffee-ut:bug_review` | 在新隔离工作区开展独立报告驱动调试 | 依准备计划复现；fix 模式可试修 | 先用 `toffee-ut prepare-review` 准备；见独立 Bug Review 示例 |

用 `ucagent <workspace> <DUT> --application toffee-ut:<name>` 显式选择工作流；`ucagent toffee-ut <workspace> <DUT>` 使用应用默认工作流 `ut`。未在 CLI 或配置中选择其他应用时，默认的直接任务也使用 `toffee-ut:ut`。接手、复核和试修应按上面的操作指南直接打开原工程；Global 创建新任务时会准备新的执行工作区。

### 常用输入和运行选项

| 选项 | 用途 |
|---|---|
| `--output <目录>` | ToffeeUT 工程目录；默认 `ut_project`。工程就是 workspace 根目录时用 `.`。 |
| `runtime_options.ut_documents` | 登记工作区内的规格文件或目录；`null` 沿用已有登记或自动发现。 |
| `runtime_options.ut_rtl_dirs` | 登记工作区内的 RTL 文件或目录；`null` 沿用已有登记或自动发现。 |
| `runtime_options.ut_dut_package` | 接入已存在且 ABI 匹配的原生 DUT 包。 |
| `runtime_options.ut_native_build_recipe` | 为真实 RTL 登记可复用的构建配方；未登记时需在构建阶段提供必要参数。 |
| `runtime_options.ut_simulator` | 选择仿真器，须与构建配方和已有包一致。未指定时从配方或包识别；已有包但无法确定后端时须显式指定。没有配方和包时默认 Verilator。 |
| `runtime_options.ut_task` / `ut_task_stages` | 指定本次任务说明与稳定阶段名范围。 |
| `runtime_options.ut_timeout` / `ut_workers` | 设置测试时间预算（默认 1200 秒，最大 3600 秒）和并行 worker 数（默认 1）。 |
| `runtime_options.ut_run_seed` | 用 1–2147483647 的整数固定种子；设为 `null` 时可在单次调用指定，否则使用任务默认种子。 |
| `runtime_options.ut_reference_model` / `ut_mock_components` | 按工程需要启用参考模型或上游 Mock；默认关闭。 |
| `runtime_options.ut_line_coverage` | 默认 `null`：Verilator、VCS 执行行覆盖复盘，GSim、UVS 跳过；后两种不支持开启该阶段。默认阈值及指标口径见[覆盖指南](../src/toffee_ut/guide_doc/ut_coverage.md)。 |
| `runtime_options.ut_case_followup` | 在 `toffee-ut:ut` 的交付阶段之后处理失败 CASE：`none`（默认）、`reproduce` 或 `fix`。 |

`ut_case_followup: reproduce` 只复现并交付记录；设为 `fix` 时，`toffee-ut:ut` 会先逐例复现，再对确认属于 RTL 且首错一致的 CASE 试修、重建和复验。两种设置都要求本轮有有效的全量运行记录和相应 CASE 报告；默认 `ut_followup_cases: null` 处理符合条件的本轮功能 FAIL，也可用非空列表填写精确 pytest node ID（含参数 ID）限定范围。非 RTL、未复现或构建条件不足时不会继续试修。启用后续处理或单独运行 `review`／`fix` 时，使用 UCAgent 管理的 OpenCode 或 LangChain 后端。

例如，为一次单元测试启用复现加试修：

```yaml
runtime_options:
  ut_case_followup: fix
  ut_followup_cases: null
```

在 Multi 模式下，Super 将后续阶段交给复核 Sub。可将含上述选项的 YAML 路径配置到 `multi.global.policy.target_configs["toffee-ut:ut"]`，供 Global 启动该任务时使用；配置文件的选择顺序见 [Global 指南](../../../../docs/content/02_usage/13_global_agent.md)。未启用时默认 `none`，结束后不会再启动独立 `review`／`fix`。

在 YAML 中通过 `--config` 传入选项，例如：

```yaml
runtime_options:
  ut_documents:
    - docs/interface.md
  ut_rtl_dirs:
    - rtl
  ut_timeout: 1800
  ut_workers: 2
```

相对路径以 workspace 为基准。列表配置会整体替换，不会与先前列表逐项合并。模型、系统依赖和完整配置层级见[安装指南](../../../../docs/content/01_start/00_installation.md)与[工作流配置](../../../../docs/content/03_develop/03_workflow.md)。

### 结果在哪里

以下路径相对 workspace；默认 ToffeeUT 工程根目录为 `ut_project/`：

| 路径 | 用途 |
|---|---|
| `ut_project/docs/spec/design/`、`ut_project/docs/spec/verification/` | 设计依据、验证范围、场景和判据 |
| `ut_project/docs/README.md`、`ut_project/docs/delivery-summary.json` | 人读总览和机器可读交付摘要 |
| `ut_project/docs/bugs/open/` | 尚未关闭的逐 CASE 报告；真实失败不会被改写为 PASS |
| `ut_project/results/<run-id>/` | 本轮运行的日志、逐例结果和实际采集的覆盖及波形；用 `RunToffee` 返回的链接查报告 |
| `.ucagent/` | 本地任务状态和配置快照 |

看报告时从本轮 `receipt.json`、`cases.json` 和当前 CASE 链接确认来源。可采集的覆盖与波形因仿真器和 DUT 包而异，见[仿真器指南](../../../../docs/content/02_usage/15_simulators.md)。

## 解释：工程、工作区与验证结论

ToffeeUT 把每个 DUT 的规格、测试环境、用例和结果维护为长期工程。workspace 是 UCAgent 的任务边界，默认 `ut_project/` 是 ToffeeUT 工程目录；两者可以是不同目录，也可以通过 `--output .` 指向同一个根目录。Global 通常为任务准备独立 workspace；直接启动已有工程时，应持续使用原 workspace 和工程目录。

`ut` 按阶段盘点输入、明确需求、实现环境与判据、构建实际 DUT、运行用例并交付结果。Picker/Verilator 构建成功只是得到可运行 DUT 包，不是功能验证通过。测试 PASS 只表示该用例按当前判据通过；FAIL/ERROR 需区分 DUT 问题和验证设施问题；UNCERTAIN 或未运行的范围不能算 PASS。阶段完成也不能自动推出整个 DUT 验收通过。

`adopt` 回答“这次要接手什么、复用哪些已有资料、哪些工作仍要做”；它不会替主工作流补全验证。`review` 和 `fix` 回到原 CASE 的运行身份，前者核对原问题，后者只在授权下处理候选 RTL。独立 `bug_review` 使用新工作区承接调试，不改变原运行结论。它们服务于不同任务，不应仅因名字相似而互相替代。

逐阶段的交付物见[阶段指南](../src/toffee_ut/guide_doc/ut_stages.md)，修改阶段或验收规则见[开发指南](development.md)。
