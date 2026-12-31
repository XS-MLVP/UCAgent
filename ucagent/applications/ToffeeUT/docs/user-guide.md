
# ToffeeUT 用户指南

第一次使用，按[安装与自检](../../../../docs/content/01_start/00_installation.md)连接模型并准备仿真工具，再跟着 [Adder 教程](../../../../docs/content/01_start/first_verification.md)发起验证。

## 操作指南：按任务选择入口

### 已注册工作流

在[单元验证应用中心](../../../../docs/content/04_case/toffee_ut/overview.md)按已有材料选择工作流。以下入口可直接进入对应步骤：

| 手上的材料和目标 | 使用指南 |
| --- | --- |
| RTL、需求和验收范围，或需要继续回归的工程 | [toffee-ut:ut](../../../../docs/content/04_case/toffee_ut/ut.md) |
| 需要确认本次任务范围的已有工程 | [toffee-ut:adopt](../../../../docs/content/04_case/toffee_ut/adopt.md) |
| 已登记的原版失败，需要复现 | [toffee-ut:review](../../../../docs/content/04_case/toffee_ut/review.md) |
| 同一 RTL 失败已有验收通过的复现，已获试修授权 | [toffee-ut:fix](../../../../docs/content/04_case/toffee_ut/fix.md) |
| 要把原例交给独立工作区调试 | [toffee-ut:bug_review](../../../../docs/content/04_case/toffee_ut/bug_review.md) |
| 单模块 RTL/Spec 变更或补充说明驱动的通用增量 UT，以及集成前跨模块审计 | [toffee-ut:incremental 通用增量 UT](../src/toffee_ut/guide_doc/ut_cross.md) · [CrossVerify 跨模块审计](../../CrossVerify/README.md) · [多模块示例](../../../../examples/CrossVerify/README.md) |

### 接手已有工程或只处理部分工作

先确认[原工作区与输出目录](../../../../docs/content/02_usage/15_workspaces.md)。切换 `adopt` 和完整 `ut` 前，按[接入步骤](../../../../docs/content/04_case/toffee_ut/adopt.md)保存进度。目标明确时可直接[限定 ut 的执行阶段](../../../../docs/content/04_case/toffee_ut/ut.md)。

### 复核一个已有失败 CASE

从[原工程复核](../../../../docs/content/04_case/toffee_ut/review.md)或[独立复核示例](examples/case-reports/bug-review.md)进入。复跑时如提交了波形观察，`reproduce.md` 会链接本次复跑视图；波形查看方式见[波形分析指南](../../../../docs/content/03_develop/10_waveform_analysis.md)。要判断一份记录能支持哪些结论，参见[同一失败在不同工作流中的交付对照](examples/case-reports/workflow-comparison.md)。

## 从源码仓库使用 Make

在 UCAgent 仓库根目录按目的选择一条命令。已安装的 CLI 用户可直接[准备和启动单任务](../../../../docs/content/01_start/02_normal_mode.md)。

| 操作 | 命令 |
| --- | --- |
| 从对话发起任务 | `make global`，在 Global 输入“对 examples/Adder 进行 ToffeeUT 验证” |
| 准备并启动仓库示例 | `make test_Adder` |
| 指定项目配置与后端 | `make test_Adder CFG=custom.yaml BACKEND=opencode` |
| 只查看初始界面、手动调用工具 | `make test_Adder LOOP= ARGS="--no-loop --embed-tools off"` |
| 直接启动 Multi 工作流 | `make test_multi_Adder MAX_PARALLEL_SUBS=2` |
| 连接本地 Master | `make test_with_master_Adder MASTER_IP=127.0.0.1` |
| 继续原 single 示例 | `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--ui tui --loop'`，沿用原 `CWD`、`CFG`、`APPLICATION`、`OUTPUT` 和 `BACKEND` |

`test_<DUT>`、`test_multi_<DUT>` 和 `test_with_master_<DUT>` 使用 `APPLICATION`，默认 `toffee-ut:ut`。普通单任务从 `SRC/<DUT>`（默认 `examples/<DUT>`）准备到新分配的任务目录，如 `workspace/task-1@Adder@toffee-ut@ut/`。`continue_<DUT>` 直接打开原工作区。ToffeeUT 的 `PREPARE_OPTIONS` 只接受空对象 `{}`，可省略。顶层、源文件、包含路径和仿真器在 `CFG` 中用[构建配方](../../../../docs/content/02_usage/15_simulators.md)指定。

`make global` 默认在 `./workspace` 管理项目，换项目用 `WORKSPACE`。`GLOBAL_TASK_WORKFLOW` 选择初始任务工作流，`GLOBAL_WORKFLOW` 只限制目录。详见[Global 编排](../../../../docs/content/02_usage/13_global_agent.md)。

## 常用输入和运行选项

[ToffeeUT 配置参考](../../../../docs/content/04_case/toffee_ut/options.md)列出输入目录、可选阶段、覆盖目标、运行预算和失败跟进。注意区分主任务 `ut_followup_cases` 的完整 pytest 节点与独立复核 `ut_review_cases` 的 CASE 编号。

## 结果在哪里

按[结果与交付](../../../../docs/content/01_start/06_summary.md)从 `ut_project/docs/Report.md` 追溯到本轮回执、逐例结果和报告，再按[波形分析指南](../../../../docs/content/03_develop/10_waveform_analysis.md)核对信号。需要对照实测的通过率、覆盖率和失败详情时，参见 [Adder 仿真报告示例](../../../../docs/content/01_start/adder_lab.md)。逐阶段产物见[阶段指南](../src/toffee_ut/guide_doc/ut_stages.md)，修改工作流或验收规则见[开发指南](development.md)。
