
# ToffeeUT 开发指南

## 准备开发环境

UCAgent 主发行包自带 ToffeeUT 应用，使用 `ucagent run <SOURCE> --app toffee-ut` 启动默认工作流 `toffee-ut:ut`。独立开发包名为 `ucagent-toffee-ut`，导入名为 `toffee_ut`，它另行提供 `toffee-ut` 辅助命令。独立安装该包需要 `UCAgent>=2.8.0,<4.0.0`。工作流入口和适用任务见[用户指南](user-guide.md#已注册工作流)。

运行 `python ucagent/applications/ToffeeUT/scripts/setup_env.py --venv /abs/venv` 可创建单独的插件虚拟环境。脚本使用仓库和插件的 requirements 文件安装依赖、以 editable 模式安装独立插件包，并通过 `.pth` 引用所选 UCAgent 源码。激活该环境后运行以下命令；工具和 pytest 使用同一解释器。

使用 `uc-toffee[runner]>=2.5.0,<3`，由发布包提供 `toffee.project.check_project` 和 `init_project`。
独立复核使用同一虚拟环境的 `python -I`。把 Toffee、xcomm 和工程依赖安装到该环境，
再验证隔离进程的导入。只通过 `PYTHONPATH` 接入 Toffee 源码会在独立复核时丢失。

```bash
python -I -c 'import toffee, xspcomm; from importlib.metadata import version; from toffee.project import check_project, init_project; print(version("uc-toffee"), version("uc-xcomm"), toffee.__file__, xspcomm.__file__)'
python -m toffee check /abs/workspace/ut_project
python -m ucagent plugin validate ./ucagent/applications/ToffeeUT
```

同一解释器要能导入选定 UCAgent、ToffeeUT 和 Toffee；重编还需核对 Picker 路径。用户级安装的工具回归
若用临时 HOME 隔离配置，应保留原解释器的 PYTHONUSERBASE，避免子进程误换安装根。

需要编译实际 DUT 时，外部工具链为 Picker、C/C++ 构建工具和[所选仿真器](../../../../docs/content/02_usage/15_simulators.md)。已有 DUT 包的 ABI 须与当前 Python 和 xcomm 绑定匹配。
非重叠 transition 使用 `strategy="auto"` 时，Toffee 会在 xcomm 缺少 `KmpNext` 时改用 Python 采样。
若工程指定 `strategy="native"`，用实际 DUT 绑定验证其提供 `KmpNext`，并用同一刺激核对命中。

## 从工作流名称找到实现

`--app toffee-ut:<名称>` 对应 `src/toffee_ut/workflows/` 里的两个同名文件。Python 文件的 `get_workflow()` 声明资源和启动钩子，`prepare_context()` 根据本次任务配置阶段、权限和模板变量。YAML 列出实际执行的阶段、提示和 Checker。插件按顺序注册这五个入口，第一个 `ut` 是默认工作流。[插件注册](../src/toffee_ut/plugin.py)

| 工作流 | Python 入口 | 阶段定义 | 从这里能查到什么 |
|---|---|---|---|
| `ut` | [ut.py](../src/toffee_ut/workflows/ut.py) | [ut.yaml](../src/toffee_ut/workflows/ut.yaml) | DUT 来源如何进入工作区，哪些验证阶段在本轮启用 |
| `review` | [review.py](../src/toffee_ut/workflows/review.py) | [review.yaml](../src/toffee_ut/workflows/review.yaml) | 如何选择项目中已登记的 CASE 并复现原失败 |
| `fix` | [fix.py](../src/toffee_ut/workflows/fix.py) | [fix.yaml](../src/toffee_ut/workflows/fix.yaml) | 如何核对操作者的试修授权及已验收的 RTL 复现，再验证候选改动 |
| `adopt` | [adopt.py](../src/toffee_ut/workflows/adopt.py) | [adopt.yaml](../src/toffee_ut/workflows/adopt.yaml) | 如何接手已有工程、界定任务范围并准备交接报告 |
| `bug_review` | [bug_review.py](../src/toffee_ut/workflows/bug_review.py) | [bug_review.yaml](../src/toffee_ut/workflows/bug_review.yaml) | 如何载入独立复核工作区的计划，圈定可编辑文件 |

项目内 `review` 和 `fix` 共用 CASE 选择和进度绑定，各自的启动入口决定本次能否试修。独立 `bug_review` 从准备好的复核计划读取模式和所选节点。修改其中一项授权时，先定位对应入口，再核对它的验收规则。[项目内 CASE 启动逻辑](../src/toffee_ut/workflows/_project_failure_review.py) · [插件与应用的模块划分原则](../../../../docs/content/03_develop/09_plugins.md#按变更原因划分模块)

## 按要修改的功能找代码

以下路径以 `src/toffee_ut/` 为起点。工具文件名对应模型看到的工具名，例如 `BuildToffeeDUT` 的参数在 `tools/build_toffee_dut.py` 中。它调用 `simulation/dut_build.py`，由后者组装编译命令并核对构建产物。

| 要修改的功能 | 代码位置 |
|---|---|
| 某个工作流的入口、阶段顺序和提示 | `workflows/<工作流名>.py` 和同名 YAML，五个入口见上表 |
| 整理输入、建立验证工程、读取规格或核对写入权限 | [workspace/source_staging.py](../src/toffee_ut/workspace/source_staging.py)、[project_setup.py](../src/toffee_ut/workspace/project_setup.py)、[specifications.py](../src/toffee_ut/workspace/specifications.py)、[write_permissions.py](../src/toffee_ut/workspace/write_permissions.py) |
| 工具参数、返回值以及当前任务可以调用哪些工具 | [tools/build_toffee_dut.py](../src/toffee_ut/tools/build_toffee_dut.py)、[tools/selection.py](../src/toffee_ut/tools/selection.py) |
| 构建 DUT、执行 pytest、读取覆盖率、核对波形归属与证据 | [simulation/dut_build.py](../src/toffee_ut/simulation/dut_build.py)、[pytest_runner.py](../src/toffee_ut/simulation/pytest_runner.py)、[native_coverage.py](../src/toffee_ut/simulation/native_coverage.py)、[waveform.py](../src/toffee_ut/simulation/waveform.py) |
| 读取已选定的录制、定位信号和事件（含 DesignWithPPA） | [waveforms/query.py](../src/toffee_ut/waveforms/query.py)、[readers.py](../src/toffee_ut/waveforms/readers.py)、[signals.py](../src/toffee_ut/waveforms/signals.py)、[events.py](../src/toffee_ut/waveforms/events.py)；依赖与选择顺序见[波形分析与查看器](../../../../docs/content/03_develop/10_waveform_analysis.md) |
| 发布一份失败用例报告，核对它引用的原始运行和后续记录 | [failure_review/report_documents.py](../src/toffee_ut/failure_review/report_documents.py)、[publication_records.py](../src/toffee_ut/failure_review/publication_records.py) |
| 复现一个失败用例、核实首错、试修候选并交付逐例记录 | [failure_review/replay_and_rebuild.py](../src/toffee_ut/failure_review/replay_and_rebuild.py)、[diagnosis.py](../src/toffee_ut/failure_review/diagnosis.py)、[project_followup.py](../src/toffee_ut/failure_review/project_followup.py) |
| 决定阶段能否通过、给出失败诊断 | 从 YAML 的 `checker.clss` 找到 `checkers/` 中的适配器。判据集中在 [checkers/rules/](../src/toffee_ut/checkers/rules/)，例如[物理行覆盖](../src/toffee_ut/checkers/rules/line_coverage.py)、[项目内 CASE 交付](../src/toffee_ut/checkers/rules/case_publication.py)和[独立复核](../src/toffee_ut/checkers/rules/bug_review.py) |
| 汇总整个工程的验证结论、调整 Markdown 和 JSON 报告 | [verification_report/summary.py](../src/toffee_ut/verification_report/summary.py)、[rendering.py](../src/toffee_ut/verification_report/rendering.py) |

任务运行时读取的指南、可选技能和工程模板分别在 `guide_doc/`、`skills/` 和 `templates/`。开发者文档在应用根目录的 `docs/`。回归用例按功能放在 `tests/` 的同名目录，插件注册、安装和资源检查在 `tests/` 顶层。

### 怎么改一条 Checker

先写明阶段要证明的事实、它对下一步有什么用，以及能核对哪份证据，再据此写 Checker。`ut.yaml` 的 `checker.args.phase` 对应规则目录中的同名函数。项目审计目录按规则文件登记 phase、失败影响和默认修正建议。阶段 Checker、CLI 和 `UTProject(audit)` 共用这里的判据。新增项目审计项时，在所属组登记一次，需要挂到工作流时在 YAML 中引用。[审计目录](../src/toffee_ut/checkers/rules/phase_catalog.py) · [Checker 编写指南](../../../../docs/content/03_develop/07_checkers.md#从阶段目标写到验收规则)

| 从任务里看到的名称 | 从这里读判据 |
|---|---|
| `wrapper_integration` | 能从所选 fixture 追到目标 DUT，或有该 fixture 的实际运行记录可以佐证。[环境验收](../src/toffee_ut/checkers/rules/environment.py) |
| `static`、`static_validation` | 前者检查逐文件审阅和疑点，后者对声称是 RTL 错误的疑点核对已确认要求、真实 FAIL 和逐节点波形。[静态 RTL 审阅](../src/toffee_ut/checkers/rules/static_rtl.py) |
| `random`、`api_tests` | 随机策略须逐场景说明已测或不适用。随机与 API 功能用例共用 `rtl_failure_problem` 核对 FAIL 归因。[随机策略](../src/toffee_ut/checkers/rules/random_tests.py) · [功能用例执行](../src/toffee_ut/checkers/rules/execution.py) |
| UT 的 `review`、`final` | 整轮审阅和最终交付。选择部分阶段会改变要复查的前置项。一旦选择 `final`，仍要用当前全量核对场景、覆盖、归因和交付文件。[整轮交付](../src/toffee_ut/checkers/rules/delivery.py) |
| `toffee-ut:review`、`toffee-ut:fix`、UT 的 `follow_up_failed_cases` | 核对已发布的逐例记录。前两个入口必须选中 CASE，主 UT 启用跟进后可以没有待跟进的失败。[项目内交付](../src/toffee_ut/checkers/rules/case_publication.py) |
| `toffee-ut:bug_review` | 在单独准备的工作区核对原版复跑、归因和获准的候选复验。[独立复核](../src/toffee_ut/checkers/rules/bug_review.py) |

改代码前先区分两个问题：**什么证据可以通过？怎样从文件中取得这份证据？** 前者改规则函数，失败时在同处分配错误码、指出工件和修复动作。后者改证据的读取方。例如：

| 要改变的判断 | 修改位置 |
|---|---|
| 哪些 `conftest.py` 定义或插件算已注册的 pytest fixture | [workspace/pytest_fixtures.py](../src/toffee_ut/workspace/pytest_fixtures.py) |
| fixture 经工厂函数、分支或局部变量返回的对象能否追到登记的 DUT 类 | [workspace/dut_fixture_binding.py](../src/toffee_ut/workspace/dut_fixture_binding.py) |
| 如何从测试台源码识别 Bundle、事务方法、Mock 或参考模型 | [workspace/environment_sources.py](../src/toffee_ut/workspace/environment_sources.py) |
| 如何核对运行记录里的 DUT 类、构建清单和包来源 | [simulation/build_receipts.py](../src/toffee_ut/simulation/build_receipts.py) |

例如，支持一种新的 fixture 写法，改源码识别，并用同名却来自另一个 DUT 的 fixture 做反例。要改变接受哪些证据，改 `wrapper_integration`。回归时同时核对通过结果、错误码、依据和修正动作。[环境阶段测试](../tests/checkers/test_environment_stage_boundaries.py)

## 核对原生覆盖与采样

- Verilator 的原生计数保存在各构建的 `native/<build-id>/coverage.dat`。行覆盖从 DAT 的行和分支源码段
  投影，和 `coverage.html` 的源码行口径一致。分支、翻转保留原生点身份，块、表达式和 FSM 可在 Toffee
  网页查看。`CoverageInfo` 和阶段验收读取本轮原始 DAT，额外生成的摘要只供排查。
- 比较两轮覆盖时用相同口径重读原始计数，核对 `line_coverage.uncovered` 中受影响的条目。需要新的全量基线时调用 `RunToffee()`。
- 自检辅助组用 `instantiate(..., capture=False)` 和 `report()` 核对本地采样。再从同次运行的 `functional-coverage.json` 核对正式组的导出和命中。共享受管组在 `selftest` 期间暂停，功能用例恢复采样。
- Toffee 负责覆盖明细；交付主表按 CK 汇总本轮唯一必验项的实际比较，失败也计入执行进度。点、bin 和交叉的显式关联见[覆盖指南](../src/toffee_ut/guide_doc/ut_coverage.md)，独立 CASE 和可选跨例假设见[交付指南](../src/toffee_ut/guide_doc/ut_results.md)。

需要离线查看 Verilator 源码覆盖详情时，从本轮 manifest 选定实际 DAT，在新的输出位置生成 Toffee 的报告站点。

```bash
toffee-coverage-report --verilator-dat DUT=/abs/run/native/build-id/coverage.dat \
  --coverview-source-root /abs/workspace --site /abs/review/coverage-site
```

## Global/Master 输入准备与编译时机

`toffee-ut:ut` 注册 `prepare_workspace`，由 Master 的准备队列调用。原始 DUT 来源目录复制到新工作区的 `<DUT>/`，保留 RTL、Scala、include 和文档之间的相对位置；例如 `IntegerDivider/IntegerDivider.v` 与 `IntegerDivider/README.md`。已有 `<DUT>/`、`<DUT>_RTL/` 或已登记的 Toffee 工程保持原目录结构。通用复制规则跳过 `.ucagent/` 等目录，但不会自动排除工程的 `results/` 和 `dut/`。全新验证应从原始 DUT 目录或不含旧运行和编译包的输入副本开始，保留原工程供追溯。

Web Launch 新建 `toffee-ut:ut` 任务时，选择一份 Main RTL 和一份 Verification Needs，按需补充 Extra RTL 和 Spec。准备阶段将复制后的工作区相对路径与标签写入 `.ucagent/toffee_ut_launch_inputs.json`。启动和续跑时，`ut_rtl_dirs` 使用主文件和附加源码，`ut_documents` 使用需求和规格，Other Source 不参与自动盘点。`.f` 列表不会展开，请逐个选择实际源码。显式配置选中的文件集合须与标签一致，构建配方的 `source_file` 须匹配 Main RTL。

未通过标签指定输入时，首次盘点默认读取 `<DUT>/README.md`、`<DUT>/Doc/`、`<DUT>_Doc/`、工作区根的 `inputs/docs/` 等资料，以及 `<DUT>/`、`<DUT>_RTL/` 等源码。平铺工作区中存在 `<DUT>.v`、`<DUT>.sv` 或 `<DUT>.fir` 时，也识别根目录 README、Doc 和源码文件。显式 `ut_documents` 和 `ut_rtl_dirs` 分别替换整份默认列表。原始来源中的 `inputs/docs/` 复制后应在 `ut_documents` 中与其他所需资料一起登记为 `<DUT>/inputs/docs/`。构建配方也使用工作区相对路径。

准备阶段整理输入。工作流通过 `UTProject(inspect/scaffold)` 建立输入清单和验证工程，再由 `BuildToffeeDUT` 按登记配方或明确的构建参数调用 Picker。原生包在 `{OUT}/dut/<DUT>/`，构建命令、日志及输入/输出摘要在 `{OUT}/results/build-*/`。

主 UT 的工具也可通过 MCP 接入。项目内 `review` 和 `fix` 需要能限制工具及写入范围的受管后端。[MCP 接入指南](../../../../docs/content/01_start/03_mcp_mode.md)

## 确定性接口

| 入口 | 职责 |
|---|---|
| `UTProject(inspect)` | 真实输入发现、hash、schema2 DUT 映射与资料分流 |
| `UTProject(action="api")` | 查询当前安装版的 `sources`，用 `topic` 读原文。长指南默认返回 `sections`，用 `section` 指定标题或编号；`symbols` 可同查至多六个签名。开启 Skill 时 `ext/toffee-ut/toffee` 直接使用安装包的官方入口，关闭时仍可查询。查询不产生 DUT 证据。 |
| `UTProject(scaffold)` | 新布局来自 Toffee 的 `init_project`；`check_project` 核对平铺或已有分组工程。插件添加验证文档、登记和 pytest 设置。 |
| `BuildToffeeDUT` | 结构化 timing/rtl_defines/include_dirs 编译用户 RTL，复核输入字节与配方；拒绝覆盖已有包，失败保留日志 |
| `RunToffee` | 同一选定解释器运行实际选择，串行/xdist、取消/超时、逐例阶段和构建证据 |
| `WaveInfo` | 从指定运行的用例波形中读取信号目录或事件窗口；查询只读 |
| `CoverageInfo` | 查询受支持的原生行、分支、翻转统计，分页定位可审阅的未命中项 |
| `UTProject(audit)` / Checker | 相同的阶段验收，不自动启动测试或改变资料 |
| `UTProject(summary)` | 从当前全量证据生成 docs/Report.md 和 docs/delivery-summary.json；固定章节与统计由同一结果生成 |

`UTProject(action="export_case", report="docs/bugs/open/<CASE>/report.md", markdown=...)` 核验完整提交并原地发布。省略 `markdown` 只读核验已有交付，不另建副本。`ReviewUTCase` 在同一目录追加复核与试修验收。

安装独立插件包后，可用其 CLI 直接调用这些操作。`--project` 选择原工程位置；`--output` 仅用于 `prepare-review` 指定新的隔离工作区。预编译包没有静态 `SIMULATOR` 声明时，给 `run` 加上 `--simulator verilator|vcs|gsim|uvs`，指定实际后端。例如：

```bash
toffee-ut inspect /abs/workspace MyDUT --rtl-dir inputs/rtl --document inputs/spec.md
toffee-ut scaffold /abs/workspace MyDUT --native-package MyDUT
toffee-ut audit /abs/workspace MyDUT --phase plan
toffee-ut run /abs/workspace MyDUT --workers 1
toffee-ut summary /abs/workspace MyDUT
toffee-ut export-case /abs/workspace MyDUT \
  --report docs/bugs/open/BUG-001-CASE-001-输出不符/report.md --markdown-file /abs/case-draft.md
```

CLI 不经过 UCAgent 的文件写策略，使用者负责只对授权工作区运行；所有路径仍受工作
区边界检查。UTProject/编译/运行工具同时检查词法路径和链接实际目标的写权限。
配置取值见[用户指南](user-guide.md#常用输入和运行选项)，构建参数和输入限制见[工程指南](../src/toffee_ut/guide_doc/ut_project.md)。

在 `kind: design` 中维护行为组和检查点，在 `kind: verification` 中维护场景与结果矩阵。逐行来源映射在 `docs/spec/verification/` 下；静态审阅和运行后的分析写在 `docs/reviews/`，补充分析时不改动该次运行所依赖的规格。
`RunToffee` 的阶段角色标记只说明对应节点真实执行，不自动证明判据独立。
`rtl` 归因逐节点核对当前 run/nodeid、原始波形上的信号取值、独立要求和事件级分析。缺观察时保留实际 FAIL，将归因标为待确认。

## 按任务接入与选择阶段

### 项目内在册 CASE 的复现与试修

`workflows/_project_failure_review.py` 在启动时把所选 CASE 绑定到在册报告、原始运行 ID 和精确 nodeid。
`review.yaml` 和 `fix.yaml` 各声明自己的工作和验收；不能通过角色名、跳阶段或工具参数补授试修。
`fix` 要求 `ut_authorize_fix: true`、每个选择已有同一首错的 RTL 复现，以及能核对的原构建配方。候选须实际重编并复验原节点后才能验收。
两个入口都没有通用写文件、shell、测试启动或构建工具。受管 OpenCode 只暴露 UCA 工具；`ReviewUTCase` 仍按操作校验精确 CASE、候选 RTL 及发布路径。

`failure_review/publication_records.py` 读取明确的 `results/<run-id>/receipt.json`，与 `latest` 无关。`failure_review/review_workspace.py` 在执行前核对原件和当前可比输入；工具在 `.ucagent/toffee-ut-reviews/` 开隔离副本。`failure_review/replay_and_rebuild.py` 用原包和完整 nodeid 复跑；试修时核对完整输入闭包、实编 diff、输出指纹、种子和实际判定。移动引起的绝对路径失效只保留查阅信用；不能改旧回执来恢复运行资格。

`failure_review/report_documents.py` 发布四项题录、七行摘要、十三节的 `report.md`、本例 `original.log` 和已有的原波形。`ReviewUTCase` 复现时加 `reproduce.md`、`reproduce.log`，有经核验的复跑观察时另交付复跑波形。`failure_review/waveform_views.py` 为每份交付波形生成按最终路径签名的查看配置。试修实际重编复验后才加 `fix.md`、`fix.log`、`candidate.diff`。`results/case-reviews/<CASE>/` 记录原运行、报告和各步交付文件的摘要，不随目录打包。总报告直接链接在册 `report.md`，机器摘要独立。
保留原始运行、构建记录、CASE 目录和对应的验收记录。验收后可清理 `.ucagent/toffee-ut-reviews/`，单独打开或继续试修不需要它。历史报告可留作查阅。若同一原运行/节点已经在旧档登记，先请操作者决定如何处理，不并存两份正式材料。

单独 `review` / `fix` 按入口和 CASE 选择分开保存阶段进度，不读写 UT 的 `.ucagent/ucagent_info.json`。

### 在同一个多 Agent 任务里处理失败用例

`follow_up_failed_cases` 从本轮全量运行中选失败节点，由 `ReviewUTCase` 操作隔离副本；项目内 `review` 和 `fix` 也可以选择已登记的历史 CASE。三个入口都把验收过的记录追加在原报告旁。原版和候选按 CASE 分别执行，同一 BUG 号不足以复用其他 CASE 的结论。配置示例见[用户指南](user-guide.md#常用输入和运行选项)。

### 只接手已有工程的一部分

`toffee-ut:adopt` 包含“任务与边界、相关成果与依赖、阶段安排与人工确认”三个阶段。
它不依赖 schema2 或现成完整运行，`--output` 指向通过 Toffee 检查的已有目录；不调用主流程的
准备函数、不生成骨架、不刷新 input_inventory，也不使既有运行因盘点而失效。
业务文件唯一允许写入的位置是 `<OUT>/docs/reviews/<DUT>-adoption.md`，构建、执行、
通用 shell 和 UTProject 均不在该流程的可用工具面。最终使用真实 HumanChecker 批准，
文本 `Check` 只验证结构与本地引用，不认证语义、执行或主流程进度。

`ut_task_stages` 的名称从 `ut.yaml` 读取。只选子阶段时，祖先只作容器；没有选中的兄弟阶段和祖先的汇总检查都不执行。每个选中的阶段仍按原判据验收。切换入口和备份阶段进度见[用户指南](user-guide.md#接手已有工程或只处理部分工作)，交接报告的字段和完整样例见[接入指南](../src/toffee_ut/guide_doc/ut_adoption.md)。

显式选阶段的 `ut` 按 DUT、输出目录、任务说明、所选及实际启用的阶段确定 `vmanager.progress_file`，不从完整任务恢复阶段索引和跳过状态。包含跟进阶段时还区分模式和节点集合；仅选 `follow_up_failed_cases` 时再绑定当前全量运行 ID。包含执行阶段的任务可能自行产生新全量运行，因此其续跑标识不随运行结果改变。

## 方法集合与启用范围

可选方法和不依赖 Skill 的操作见[方法导航](../src/toffee_ut/guide_doc/ut_methods.md)。阶段目标、工具和验收在关闭 Skill 后同样有效。修改方法后用新工作区核对实际复制的内容。源案例用于解释方法，不能充当当前 DUT 的证据。

随包的 ucv4xs 方法和参考材料保留 MPL-2.0 的归属及许可全文；插件代码和工作流为 Apache-2.0。打包时同时校验两者，见[来源记录](../src/toffee_ut/skills/ucv4xs-workflow/references/sources.md)和[资源测试](../tests/test_skills.py)。

## 运行与证据

`results/<run-id>/receipt.json` 记录运行条件和输入版本，`cases.json` 保存逐节点的 pytest 阶段结果，`manifest.json` 列出构建和覆盖工件。复核按运行 ID 和完整 nodeid 查回原件。运行索引、复核计划和验收记录使用普通 JSON。文件摘要用于检查输入、用例结果、清单和交付文件是否变化，不证明记录来源。波形按文件版本（设备、inode、大小和时间戳）检查变更，不逐次读取整个录制文件；未体现在这些元数据中的变化可能漏检。

- **全量是否完整？** `RunToffee` 在独立目录中用同一个 Toffee pytest 后端执行串行或 xdist。全量先收集精确 nodeid，再与实际执行集合对账；空集、收集错误、重复或中断都不能发布 `full`。用例判定取自 setup/call/teardown。日志、JUnit 和 `captured_diagnostics` 用于定位首错，不能从日志文本推断比较已执行或原生种子已生效。[执行回归](../tests/simulation/test_runner.py)
- **哪些结果仍可复用？** `results/<DUT>-runs.json` 区分全量、定向和未完成的尝试。复用时核对输入、构建、种子、运行环境及请求的采集项。改动 `top`、宏等构建配方后，须核对新配方与包的构建证据，必要时请操作者归档旧包并重建，再用 `RunToffee(refresh=true)` 获取新全量。`reused: true` 不能证明配方变更已生效。同一 DUT 的全量请求互斥。保留 CASE 和覆盖对比基线引用的原件；运行记录与实际工件不一致时先定位原因。
- **失败能否作为执行证据？** API 或随机功能用例要能追到相应场景和本 DUT 的构建。真实 call 失败另需有独立依据和波形的在册 RTL 问题。设施失败要修复，空模板不能凭一个 FAIL 取得实现信用。验收结果只说明该阶段所需的证据齐全，原用例仍是 FAIL。[执行阶段边界测试](../tests/checkers/test_execution_stage_boundaries.py)
- **报告如何复查？** Markdown 与 JSON 使用同一份交付数据。缺口、排除项和原判定要如实呈现；场景标签只表示关联，同一节点不能重复计数。`scaffold` 生成并检查固定模板，`summary` 只从当前全量证据生成报告正文与机器摘要，`final` 用当前证据核对两份报告。[报告回归](../tests/verification_report/test_reports.py) · [逐例报告与反例](examples/case-reports/README.md)

## 验证构建和波形证据的改动

构建证据的分级由 [build_receipts.py](../src/toffee_ut/simulation/build_receipts.py) 维护。`package-files` 要求当前包与成功构建的输出、输入和配方相符；`receipt-free-adoption` 只检查接入包的结构。保留原始记录，用[构建证据测试](../tests/simulation/test_build_receipts.py)核对成功与失败构建并存、配方冲突和输出被替换的情况。

波形必须能追到运行 ID、精确 nodeid 和原生实例。多个用例共用一个实例时，不能把它的波形当作单例证据；原件缺失时也不能用文字摘录代替。核对报告中的信号、时间与值见 [waveform.py](../src/toffee_ut/simulation/waveform.py)，完整工件见[波形指南](../src/toffee_ut/guide_doc/ut_waveform.md)。

## 测试与打包

在 UCAgent 仓库根目录，使用已接入当前源码的插件虚拟环境：

```bash
TOFFEE_UT_EXPECTED_SRC="$PWD/ucagent/applications/ToffeeUT/src" \
  python -m pytest -q ucagent/applications/ToffeeUT/tests
python -m build ucagent/applications/ToffeeUT
```

插件回归在临时工作区中运行真实 Toffee/pytest 适配器；编译用受控工具核对参数、产物和取消。硬件结论要另看实际 DUT 的构建与运行。改动资源或模块位置后，在安装包中核对插件入口、工作流 YAML、指南、模板、Skill 及许可，避免源码可用而 wheel 缺文件。

## 公开的原生回归校验接口

`from toffee_ut import verify_native_regression` 供依赖应用只读核对当前工程中已发布的全量和随后一次完整定向运行。包、构建输入、登记配方、Python 与 Toffee 运行时须仍可复查。校验不会启动仿真。

```python
from toffee_ut import verify_native_regression

report = verify_native_regression(
    workspace, dut, recipe=registered_recipe, seed=seed, targets=ordered_nodes,
    scope=top_scope, clock="clk", output="response", witness="pending", cycle=4,
)
```

`recipe` 与 `runtime_options.ut_native_build_recipe` 使用相同的显式顶层、源文件和仿真器字段。`targets` 是定向节点名列表，第一项是观察目标。`cycle` 从录制开始按实际上升沿从零计数。当前接口要求一个原生实例、明确的数字端口方向、独立单比特输出与内部信号，以及不含跳过、预期失败或基础设施故障的运行。辅助用例仅允许出现在全量。可选 `handshake=(valid, ready)` 给出两个引脚的沿前轨迹。

返回值包含 `seed`、`runtime`、`build`、`full`、`targeted`、`waves` 和通过核对的 `observations`。每次运行包含编号、回执摘要、逐节点状态、首错摘要与录制来源。`waves` 包含逐沿输入和输出摘要、目标响应与内部信号轨迹、指定沿的时间与采样值。默认要求 `runtime_options.ut_record_observations: true` 下生成的目标采样回执，读回时会重放原始时间窗。仅复核物理轨迹的调用者可选择 `require_observation=False`，此时没有 `observations` 字段，也无法据此声称做过主动采样。校验不通过会抛出异常。调用方须独立检查任务状态。

`from toffee_ut import has_native_run` 用于按需取证。`has_native_run(workspace, dut)` 只表明该工程曾尝试运行。失败或中断的尝试也要继续校验。索引无效时会抛出异常，调用方不能将其视为没有运行。

工作流可显式设置 `runtime_options.ut_require_waveforms: true`，在任何运行开始前拒绝 `waveforms=false`。该选项默认关闭，与保留既有运行和保存 WaveInfo 观察的选项彼此独立。发起录制后，仍须通过公开证据接口核对实际录制。

可用 `runtime_options.ut_target_nodes` 预先登记按顺序排列的精确节点列表。启用时仍能执行全量，定向选择必须完整匹配，否则在启动前退回。未设置时保持原有选择规则。更正定向运行后，校验只接受当前全量之后最近一次完整且完全匹配的定向执行。更早的回执保留供排查。

以下参数供需要逐沿比较的应用按需启用。

- `pins` 列出相对 DUT 层级的单比特名称，返回首个目标的 `pre_edge` 和 `post_edge` 采样。
- `edge_signatures=True` 额外返回每个上升沿的输入和其他输出摘要。调用方可据此比较长短不同录制的公共前缀。
- `diagnostic_nodes` 只对全量独有的指定节点保留 `TimeoutError` 或 `KeyError` 诊断。定向节点不能降级为诊断，其他基础设施故障仍拒绝。诊断不构成断言恢复的证据。
- `survey={}` 要求核对全量中每个原生用例的录制。在 `full.recordings` 的逐节点 `signature` 中保留上升沿数、原始输入和输出摘要。可登记 `reset` 高有效输入和 `qualifiers` 输出载荷到有效位的映射，分别附加复位外、载荷有效时的摘要。有效位未知时仍保留载荷。零边沿录制仅能说明存在静态用例。默认仅核对定向集合在两次运行中的录制。
