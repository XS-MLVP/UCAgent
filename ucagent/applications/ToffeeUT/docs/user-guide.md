
# ToffeeUT 用户指南

本指南按 Diátaxis 的教程、操作指南、参考和解释组织。第一次使用从“教程”开始；已经有工程或失败 CASE 时，按“操作指南”选择入口。本文面向使用者，开发契约见 [`development.md`](development.md)。

## 教程：完成第一次 DUT 验证

### 准备工具和输入

先按[安装指南](../../../../docs/content/01_start/00_installation.md)安装 UCAgent、RTL 工具链和 OpenCode，并在 OpenCode 中连接模型。需要编译 RTL 时，准备 Picker、Verilator、CMake、Make 和 C/C++ 编译器。安装指南中的预编译 Picker 示例面向 Linux x86-64 与 CPython 3.11/3.12；其他平台按 Picker 的安装说明配置。

在自己的工程目录中准备一个 DUT 子目录，至少包含 RTL 和说明接口、时序及验证目标的 README：

```text
my-project/
└── Adder/
    ├── Adder.v
    └── README.md
```

可直接沿用[普通模式中的 Adder 示例](../../../../docs/content/01_start/02_normal_mode.md#21-准备-dut)。RTL、include 文件及其相对目录结构应一并放入 DUT 资料中；规格不完整时，先补齐关键行为和合法输入条件。

### 用 Global 发起任务

在 `my-project/` 中启动 Global：

```bash
ucagent --agent-mode multi --backend opencode --tui --log
```

项目自动创建在 `my-project/workspace/`，源码保留在 `my-project/Adder/`，任务准备由 Global 完成，无需手动复制。另起项目只需更换 workspace；完整目录规则见[项目工作区](../../../../docs/content/02_usage/15_workspaces.md)。

在 Global 对话中明确指定 ToffeeUT、DUT 顶层、RTL 文件和规格，例如：

> 用 ToffeeUT 新建一个独立验证任务：用 Picker/Verilator 编译 `Adder/Adder.v`（顶层 `Adder`），按 `Adder/README.md` 验证进位和边界输入，运行仿真并生成报告。

任务启动后，在侧栏查看进度。ToffeeUT 的结果保存在该任务工作区的 `ut_project/` 中；不同任务使用独立工作区。

### 直接启动已准备的工作区

如果不使用 Global，可先把 DUT 资料准备到工作区：

```bash
ucagent prepare-workspace --application toffee-ut:ut \
  --source Adder --workspace output/toffee_Adder --dut Adder
```

然后在项目目录启动 ToffeeUT：

```bash
ucagent toffee-ut output/toffee_Adder Adder --agent-mode single \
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

`init_<DUT>`、`test_<DUT>`、`test_multi_<DUT>` 和 `test_with_master_<DUT>` 统一使用 `APPLICATION`，默认 `toffee-ut:ut`。准备阶段从 `SRC/<DUT>`（默认 `examples/<DUT>`）复制输入到 `CWD`（默认 `output/workspace_<DUT>`），不提前编译；工作流通过 `BuildToffeeDUT` 构建。ToffeeUT 的准备参数 `PREPARE_OPTIONS` 默认是空 JSON 对象，不接受 `simulator` 或 `blackbox`。原生构建当前使用 Verilator；需要指定 RTL、顶层、包含路径等时，在 `CFG` 中登记 `runtime_options.ut_native_build_recipe`。

`continue_<DUT>` 直接打开原工作区，不再复制输入。启动和续跑应使用相同的 `CWD`、`CFG`、`APPLICATION` 和输出目录；`OUTPUT=verification` 会传入 `--output verification`，未指定时使用工作流或配置文件中的输出目录（ToffeeUT 默认 `ut_project`）。旧 UnitTest 任务需显式使用 `APPLICATION=unittest:unittest`，不能把原阶段进度交给 ToffeeUT。UnitTest 准备参数见 [UnitTest 使用说明](../../UnitTest/README.md)。

`make multi` 默认项目根为 `./workspace`，用 `MULTI_WORKSPACE` 切换项目；默认从启动目录及项目根发现源码；在对话中输入“对 examples/Adder 进行 ToffeeUT 验证”即可直接使用仓库示例。其他来源根可通过 `multi.global.policy.workspace_roots` 配置。它是 Global 交互入口，不指定初始任务时等待用户输入；`MULTI_TASK_WORKFLOW` 选择初始任务工作流，`MULTI_WORKFLOW` 只限制目录。`test_multi_<DUT>` 则使用 `APPLICATION` 选择初始任务，任务产物位于 Global 创建的子工作区。

裸 `make` 显示帮助。`make all` / `make unittest` 执行框架 Python 和 JavaScript 测试，不自动清理工作区。

## 操作指南：按任务选择入口

### 继续已有 ToffeeUT 工程

使用原来的 workspace、DUT 名称和输出目录重新启动：

```bash
ucagent toffee-ut /abs/workspace MyDUT --output ut_project \
  --agent-mode single --backend opencode --no-embed-tools --tui --loop
```

如果 Toffee 工程本身就是 workspace 根目录，使用 `--output .`。不要为续跑另建副本或移动已有测试、规格和构建材料；工作区历史与同一 DUT 工程的签名结果一起用于判断哪些证据仍可复用。

### 接手已有工程或只处理部分工作

已有 Toffee 工程需要先明确本次任务范围时，使用 `adopt`：

```bash
ucagent /abs/workspace MyDUT --output ut_project \
  --application toffee-ut:adopt --no-history --backend opencode --tui --loop
```

`adopt` 只盘点与本次任务有关的资料和成果，在 `ut_project/docs/reviews/<DUT>-adoption.md` 提出工作范围、依赖和复验建议，最后等待人工确认。它不初始化骨架、不构建、不运行测试，也不替全工程背书。确认后由操作者另行启动 `ut`，并决定本次要做的工作；切换工作流前先阅读[开发和运行契约中的历史边界](development.md#只接手已有工程的一部分)，不要把另一工作流的阶段进度当成本流程进度。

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

`ut_task_stages` 使用工作流中的稳定阶段名，不使用界面显示的序号。只选择子阶段不会自动执行父阶段汇总检查或无关兄弟阶段；局部任务完成也不等于整个 DUT 验收通过。阶段名称和细化规则见[工作流参考](../../../../docs/content/03_develop/03_workflow.md)。

### 复核一个已有失败 CASE

原始 UT 已发布 `docs/bugs/open/` 下的 CASE 报告后，可用 `review` 在原工程中复核所选 CASE。将编号换成报告目录中的实际 CASE ID：

```bash
ucagent /abs/workspace MyDUT --output ut_project \
  --application toffee-ut:review \
  --override "runtime_options.ut_review_cases=['BUG-001-CASE-001']" \
  --agent-mode single --backend opencode --no-embed-tools --tui --loop
```

`review` 使用原版 DUT 和原用例复跑并记录本次复核；它不修改 RTL。必须有可核验的原始运行和在册 CASE。复核记录追加在原 CASE 目录，不覆盖原报告或失败证据。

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

`bug_review` 是报告驱动的独立调试入口，不是正常 `ut` 的前置步骤。它需要 ToffeeUT 独立插件环境提供的 `toffee-ut prepare-review` 命令，从原工程的签名运行和 CASE 报告准备新的隔离工作区；框架主包的新手安装路径不提供这个辅助命令，仅有发给设计人员的报告文件也不足以重跑。准备流程和命令见[Bug Review 示例](examples/case-reports/bug-review.md)。日常 CASE 复核或试修优先使用上面的 `review` / `fix`。

## 参考：工作流与常用配置

### 已注册工作流

| 工作流 | 何时使用 | 是否执行 DUT 构建/测试 | 主要产物或边界 |
|---|---|---:|---|
| `toffee-ut:ut` | 新验证或继续主验证工程；这是 ToffeeUT 主工作流 | 是，按所选阶段和配置执行 | 默认工程目录 `ut_project/`；生成规格、测试和真实运行证据 |
| `toffee-ut:adopt` | 先把已有工程中的一项任务、相关资产和复验计划交接清楚 | 否 | `ut_project/docs/reviews/<DUT>-adoption.md`；需人工确认 |
| `toffee-ut:review` | 在原工程中复核已登记的失败 CASE | 只复跑选中原用例 | 原 CASE 目录中的复核记录；不修改 RTL |
| `toffee-ut:fix` | 对已确认且可复现的 RTL CASE 做授权试修 | 候选 RTL 重建并复验选中原例 | 原 CASE 目录中的试修记录与实际 diff；不替代全量回归 |
| `toffee-ut:bug_review` | 在新隔离工作区开展独立报告驱动调试 | 依准备计划复现；fix 模式可试修 | 先用 `toffee-ut prepare-review` 准备；见独立 Bug Review 示例 |

从 UCAgent CLI 选择应用工作流时，使用 `--application toffee-ut:<name>`。只运行 `ucagent toffee-ut` 或省略 `--application` 时，应用选择其默认工作流 `ut`。Global 可从可用目录选择工作流；要使用 `adopt`、`review` 或 `fix`，应在请求中明确提出目标。

当前 PyPI `UCAgent 2.0.0` 上直接使用 ToffeeUT 时显式写 `ucagent toffee-ut ...`，或在 Global 请求中点名 ToffeeUT。新默认选择规则随工作区中的开发改动生效，发布版本以其实际 CLI 和工作流目录为准。

### 常用输入和运行选项

| 选项 | 用途 |
|---|---|
| `--output <目录>` | ToffeeUT 工程目录；默认 `ut_project`。工程就是 workspace 根目录时用 `.`。 |
| `runtime_options.ut_documents` | 只登记工作区内明确的规格文件；`null` 使用自动发现。 |
| `runtime_options.ut_rtl_dirs` | 只登记工作区内明确的 RTL 目录；`null` 使用自动发现。 |
| `runtime_options.ut_dut_package` | 接入已存在且 ABI 匹配的原生 DUT 包。 |
| `runtime_options.ut_native_build_recipe` | 为真实 RTL 登记可复用的构建配方；未登记时需在构建阶段提供必要参数。 |
| `runtime_options.ut_task` / `ut_task_stages` | 指定本次任务说明与稳定阶段名范围。 |
| `runtime_options.ut_timeout` / `ut_workers` | 设置测试时间预算（秒）和并行 worker 数。默认 1200 秒、1 个 worker。 |
| `runtime_options.ut_run_seed` | 固定本任务的运行种子；`null` 时由任务/单次运行决定。 |
| `runtime_options.ut_reference_model` / `ut_mock_components` | 按工程需要启用参考模型或上游 Mock；默认关闭。 |
| `runtime_options.ut_line_coverage` | 是否执行原生行覆盖复盘；默认开启。阈值见覆盖配置。 |
| `runtime_options.ut_case_followup` | 在主 UT 完成后处理失败 CASE：`none`（默认）、`reproduce` 或 `fix`。 |

`ut_case_followup: reproduce` 只复现并交付记录；设为 `fix` 时，UT 尾阶段会先逐例复现，再对确认属于 RTL 且首错一致的 CASE 试修、重建和复验。因此一次 UT 可以完成 reproduce + fix，不必先单独启动 `review`。两种设置都要求本轮有有效的全量签名运行和相应 CASE 报告；默认 `ut_followup_cases: null` 处理符合条件的本轮功能 FAIL，也可填写精确 pytest node ID 限定范围。非 RTL、未复现或构建条件不足时不会继续试修。

例如，为一次 UT 明确启用复现加试修：

```yaml
runtime_options:
  ut_case_followup: fix
  ut_followup_cases: null
```

在 Multi 模式下，UT 的 Super 会将后续阶段交给 reviewer Sub；Global 本身不执行复核或改 RTL。Global 启动 UT 时只有在操作者给 `multi.global.policy.target_configs["toffee-ut:ut"]` 配置了上述选项，才会运行这段后续流程；否则仍使用 `none`，UT 结束后不会自动再启动独立 `review` / `fix` 工作流。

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
| `ut_project/results/<run-id>/` | 本轮运行的日志、逐例结果、覆盖及可用波形证据 |
| `.ucagent/` | 本地任务状态、配置快照和签名密钥；不要手工编辑或复制密钥 |

文件是否生成取决于实际执行的阶段和运行结果。看报告时从本轮 `receipt.json`、`cases.json` 和当前 CASE 链接确认来源，不用目录存在、历史 PASS 或 LLM 总结替代当前证据。

## 解释：工程、工作区与验证结论

ToffeeUT 把每个 DUT 的规格、测试环境、用例和结果维护为长期工程。workspace 是 UCAgent 的任务边界，默认 `ut_project/` 是 ToffeeUT 工程目录；两者可以是不同目录，也可以通过 `--output .` 指向同一个根目录。Global 通常为任务准备独立 workspace；直接启动已有工程时，应持续使用原 workspace 和工程目录。

`ut` 按阶段盘点输入、明确需求、实现环境与判据、构建实际 DUT、运行用例并交付结果。Picker/Verilator 构建成功只是得到可运行 DUT 包，不是功能验证通过。测试 PASS 只表示该用例按当前判据通过；FAIL/ERROR 需区分 DUT 问题和验证设施问题；UNCERTAIN 或未运行的范围不能算 PASS。阶段完成也不能自动推出整个 DUT 验收通过。

`adopt` 回答“这次要接手什么、复用哪些已有资料、哪些工作仍要做”；它不会替主工作流补全验证。`review` 和 `fix` 回到原 CASE 的运行身份，前者核对原问题，后者只在授权下处理候选 RTL。独立 `bug_review` 使用新工作区承接调试，不改变原运行结论。它们服务于不同任务，不应仅因名字相似而互相替代。

完整阶段表和配置契约见[开发和运行契约](development.md)及[工作流参考](../../../../docs/content/03_develop/03_workflow.md)。
