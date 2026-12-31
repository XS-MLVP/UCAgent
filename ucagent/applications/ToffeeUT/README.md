
# ToffeeUT

ToffeeUT 是 UCAgent 的单元测试应用。一个 DUT 对应一个长期验证工程；规格、环境和用例在工程内维护，复核和试修也从原工程的 CASE 开始。

按任务选择工作流，见 [ToffeeUT 用户指南](docs/user-guide.md)。

跨模块协同验证可以启用[跨模块证据导出与通用增量 UT](src/toffee_ut/guide_doc/ut_cross.md)，并与 [CrossVerify](../CrossVerify/README.md) 配合使用。

## 开始验证

使用 `uc-toffee[runner]>=2.5.0,<3`。实际编译需要 Picker 及所选仿真器（默认 Verilator）。其他后端和结果查看见[仿真器指南](../../../docs/content/02_usage/15_simulators.md)。

```bash
python -m ucagent run /abs/inputs/MyDUT --root /abs/workspace --app toffee-ut --output ut_project \
  --single --backend opencode --embed-tools off --mcp full --mcp-port -1 --loop
```

默认工作流为 `toffee-ut:ut`，默认工程目录为 `ut_project`。首次可通过 `--config` 登记 `runtime_options.ut_documents` 和 `ut_rtl_dirs`（工作区相对路径）。使用 `BuildToffeeDUT` 从真实输入构建，或通过 `ut_dut_package` 接入已有原生 DUT 包。Toffee 初始化工程骨架，ToffeeUT 补充验证规格模板；环境和用例按实际合同实现。

## 继续已有工程

使用启动时返回的编号任务目录重新打开，例如 `python -m ucagent resume --path /abs/workspace/task-1@MyDUT@toffee-ut@ut --dut MyDUT --output ut_project --ui tui`。工程就是工作区时用 `--output .`。已有 `testbenches/<DUT>/` 工程先核验再沿用，不搬目录、不重写可以复用的规格和测试。只接手部分工作时，可用 `toffee-ut:adopt` 盘点，或在 `ut` 用 `ut_task` 和 `ut_task_stages` 指定范围。

停止已准备的 Single UT 实例后，在续跑命令中加上 `--app` 选择原地辅助工作流，再指定 CASE。辅助执行保留主任务的验收结果。

| 入口 | 操作者提供 | 工作内容 |
|---|---|---|
| `toffee-ut:review` | `--override "runtime_options.ut_review_cases=['BUG-001-CASE-001']"` | 核对原运行、精确用例、种子和首错；有已验收的复现就复用，不改 RTL。 |
| `toffee-ut:fix` | 同一 CASE 选择，另加 `--override runtime_options.ut_authorize_fix=True` | 已确认是同一 RTL 失败且原构建配方可核验时，只改候选、实际重编、复验原例。 |

选多个 CASE 时，用 `--config` 提供 `runtime_options.ut_review_cases` 的 YAML 列表，每例各自复核和交付。单元测试任务也可以显式启用 `ut_case_followup` 来处理本轮失败。工作流、后续处理和独立调试入口见[操作指南](docs/user-guide.md#操作指南按任务选择入口)。

## 去哪里看结果

| 路径（相对工程） | 内容 |
|---|---|
| `docs/spec/design/`、`docs/spec/verification/` | 长期维护的设计依据和验证规格。 |
| 工作区根 `README.md` | 关键工程路径、规格、报告和运行记录的导航入口。已有的用户 README 会保留原样。 |
| `docs/Report.md`、`docs/delivery-summary.json` | 交付报告与独立机器摘要。 |
| `docs/bugs/open/BUG-…-CASE-…-症状/report.md` | 一例一目录。`report.md` 保留初判；同目录有本例原日志和原波形（如有），复核、试修验收后追加各自的记录。 |
| `results/<run-id>/` | 运行记录、逐例结果、日志和实际采集的覆盖与波形。 |

查看历史 CASE 时按报告引用的原始运行核对结果。候选通过的范围以实际复验选择为准。

独立复核请先[生成交接目录](docs/examples/case-reports/bug-review.md)，再以它为 `ucagent run` 的输入目录 新建任务。导入其他路径的工程时，先盘点输入并在最终任务目录重新构建和验证本地 DUT 包。工具、权限、入口及开发回归见[开发和运行契约](docs/development.md)。
