
# 核对 ToffeeUT 交付报告

完整验证交付后，先看 `docs/Report.md`：这次测了什么，哪些用例失败，还有哪些需求没验证？如果你打开的是仿真生成的 `coverage.html`，可直接对照 [Adder 四例](adder_lab.md)读图。

## 1. 找到这次交付 {#工作区结构}

**从 Global 提交的任务**，先取[该次执行的验收快照](first_verification.md#read-delivery)。在 Global 对话框中提问，把编号换成自己的任务：

> 请查看 task-1 已验收的报告，告诉我这次运行测了什么、哪些用例没通过、哪些要求还没有验证。请列出执行 ID、运行 ID 和对应的报告位置。

**直接启动的任务**，在[任务工作区](../04_case/toffee_ut/project.md#workspace)打开 `ut_project/docs/Report.md`。同目录的 `delivery-summary.json` 是机器可读摘要。若只执行了[部分阶段](../04_case/toffee_ut/ut.md#scope)，先确认本次是否包含交付阶段，避免读到上次的报告。

## 2. 确认测了什么 {#主要产物}

1. 在 **ToffeeUT 验证结果** 找到 **本轮运行**。它指向一轮仿真，如 `results/<run-id>`。一个任务可以有多轮仿真，核对报告引用的[这一轮运行记录](../04_case/toffee_ut/project.md#run-files)。
2. 看 **全量选择**。`true` 表示选中了工程登记的全部测试，不能据此推断每个用例都通过或每条需求都已验证。
3. 在 **FG / FC / CK 验证进度** 从功能组（FG）找到功能点（FC）及检查点（CK）。**已比较 / 计划** 按计划项计数，每项只计一次，失败也算已比较。核对 **结果** 和 **验证范围与证据缺口**，确认还有哪些要求缺少证据。
4. 从 **逐例运行详情** 找到完整用例名（pytest 节点 ID，保留方括号里的参数），再到 **Bug 与逐例问题记录** 核对已登记的逐例问题报告（CASE）。

例如，计划分别检查加法结果和进位。即使比较了十次加法结果，只要没检查进位，进度仍是 **1 / 2**。两项都比较过，进度就是 **2 / 2**，还要看 **结果** 才知道是否通过。

按层级查看 `tier_summary` 时，每层的计划项数应等于 `PASS + FAIL + UNCERTAIN + MISSING`。`UNCERTAIN` 表示已经比较但结论待确认，不能计为通过。

若用例在执行阶段失败，却没有对应的失败比较项，先看 `delivery-summary.json` 的 `checkpoints_for_review`。例如，列表中有 `C1`，就从 `checkpoints.C1.unmapped_failures` 取出完整节点 ID，到同轮 `cases.json` 中核对 `phases.call.evidence.comparisons` 和失败日志。列入复核只说明用例和检查点涉及同一场景，不能据此判定 `C1` 比较失败。

## 3. 读懂交付状态 {#读懂交付状态}

**本轮运行**、**全量选择** 和 **交付状态** 对应 `delivery-summary.json` 中的 `run`、`full_selection` 和 `status`。

| 交付状态 | 含义与下一步 |
| --- | --- |
| `FAIL` | 存在 `FAIL`、`ERROR`、`XPASS` 或 `INCOMPLETE` 的测试节点。从 `failing_nodes` 找到原例，[追查第一处偏差](../04_case/toffee_ut/failures.md)。 |
| `INCOMPLETE` | 没有上述失败节点，但仍有缺口。例如需求未确认、场景缺失、覆盖未达标，或有 `UNCERTAIN`、`SKIP`、`XFAIL`。查看 **验证范围与证据缺口**。 |
| `PASS` | 本次纳入检查的用例和证据满足交付条件。结论限于当前输入、规格和验证范围。 |

**报告里的状态和工作流是否验收通过是两回事。** 如果测试节点出现 `INCOMPLETE`，本次运行回执会直接被拦截；遇到 `ERROR`、`XPASS`、自检失败，或者仍有问题被归为验证环境故障时，最终交付也无法通过。不过，如果验证流程本身完整走通，只是如实测出了 DUT 的 `FAIL`，报告依然可以验收通过——接下来[选择复核方式](../04_case/toffee_ut/failures.md#next)即可。

## 4. 核对覆盖目标和交付范围 {#验证质量与交付}

- **规格来源**：即使只生成摘要或执行交付，也要核对 `specification_issues`。若原文标为待确认，不能把它当作已确认要求。按提示检查来源、行号和对应的需求或检查点。
- **断言有效性**：`weak_assertions` 按用例列出无法作为通过证据的断言和源码位置。自比较不能证明矩阵项或契约通过。参数无效的调用会使功能用例失败，但不算已比较，也不能据此认定 DUT 失配。先修复测试，再复跑。
- **功能覆盖**：看 `delivery-summary.json` 的 `functional_coverage.covered` 或 `CoverageInfo(metric="functional")` 的顶层 `covered`。即使每组都达到了 `goal`，还要核对 `missing_checkpoints`、`missing_hazards` 和 `unknown_checkpoints`。例如目标为 50%，两个 bin 命中了一个，但必测的是另一个，功能覆盖仍未达标。用 `view="bins"` 对比累计值 `count` 和功能用例贡献的 `case_count`；模块导入时的采样不计入验收。完整数据见全量 `RunToffee()` 返回的 `coverage_reports.functional`（相对工程根目录）。
- **原生代码覆盖**：启用行覆盖审阅时，查看 `CoverageInfo()` 的 `targets`，按[配置的阈值](../04_case/toffee_ut/options.md)复核缺口及排除项。
- **交给下一位负责人**：写明规格版本、已验证和未验证范围、复跑命令、报告位置和已知缺陷。需要复跑时，一并提供对应的工程和运行记录。
