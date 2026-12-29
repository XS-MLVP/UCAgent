
# 验证与回归 · ut

`toffee-ut:ut` 是默认工作流。完整验证会从需求分析一路做到交付测试与报告；在已有工程里，也可以只挑其中几项工作来跑（比如修复测试环境）。如果刚接手工程、重跑范围还没定，建议先用 [adopt](adopt.md)。

## 1. 确认任务和工作区 {#resume}

- **全新输入**：准备好 RTL、独立需求和[仿真环境](../../02_usage/15_simulators.md)，然后通过 [Global 提交](../../01_start/first_verification.md)或[直接验证自己的电路](../../01_start/02_normal_mode.md)。跑源码示例时，在仓库根目录执行 `make test_Adder` 即可。
- **未完成的 Global 任务**：在原项目中[继续原任务](../../02_usage/00_lifecycle.md)，保留原任务编号。
- **已有 single 工程**：先停掉旧实例，沿用原来的工作区、DUT、工作流、配置和输出目录。使用 `ucagent resume --path <任务工作区>` 续跑（把 `<任务工作区>` 换成[任务工作区](project.md#paths)，`MyDUT` 换成实际 DUT 名；如果工程本身就在工作区根目录，使用 `--output .`）。

## 2. 选择完整验证或指定阶段 {#scope}

**完整验证**：默认执行所有已启用的阶段。要先从独立需求里确认合法输入、采样时机和预期行为；手头只有 RTL 时，推断出来的行为仍需人工确认。可按设计需要开启[参考模型、Mock 组件或人工审核](options.md)。

**指定阶段**：只验收选中的那部分工作。比如只想修复测试环境的漏采问题，可以把下面这段保存为 `task.yaml`，并在启动命令里加上 `--config /abs/task.yaml`，同时保留工程原有的构建等配置：

```yaml
runtime_options:
  ut_task: 修复 monitor 同拍多通道漏采，并验证受影响路径
  ut_task_stages: [env_fixture_implementation, evaluate_env_fixture]
```

顶层阶段名见[阶段清单](options.md#ut-stages)，子阶段名可查[工作流定义](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/src/toffee_ut/workflows/ut.yaml)。选中父阶段时会一并执行它下面已启用的子阶段；如果只选子阶段，则不会运行父级汇总和其他兄弟阶段。需要逐行映射文本资料时，选 `functional_source_review`，或者同时选 `functional_line_mapping_gap_analysis` 和 `functional_specification_review`。

限定阶段的进度与完整流程分开记录，但工程文件和运行产物是共用的；一旦修改了任务说明或阶段列表，就会另存一份进度。要切回完整验证时，先停止当前实例，再恢复原来的启动配置即可。

## 3. 启动并检查本轮证据

下面的命令会启动全新默认工作流（已有编号任务目录请改用 `ucagent resume --path /abs/workspace/task-1@MyDUT@toffee-ut@ut ...`），请按上一步的范围和原工程设置补上对应的 `--config`。如果想在交付后自动复现本轮失败，记得在启动前[配好失败跟进](options.md#case-followup)。

```bash
# 新建任务
ucagent run MyDUT --root /abs/workspace --app toffee-ut --output ut_project \
  --single --backend opencode --embed-tools off --ui tui --loop

# 已有 Single 任务目录原地续跑
ucagent resume --path /abs/workspace/task-1@MyDUT@toffee-ut@ut --dut MyDUT \
  --app toffee-ut --output ut_project --backend opencode --embed-tools off --ui tui --loop
```

源码示例用 `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--ui tui --loop'` 续跑，并重传[原来的 Make 参数](../../02_usage/15_workspaces.md)。按实际走到的阶段检查结果：

| 到了哪一步 | 核对什么 |
| --- | --- |
| 梳理与规划 | `results/input_inventory.json` 是否识别了正确的 RTL、资料与测试入口；`docs/spec/` 是否写明要求和判据 |
| 构建与实现 | `BuildToffeeDUT` 的构建记录是否对应目标版本；原生包和测试环境是否能正常驱动所选 DUT |
| 执行与分析 | `RunToffee` 的运行 ID、选择范围和逐例比对；出现失败时[追查首错并核对 CASE](failures.md) |
| 复盘与交付 | `record_and_report_bugs` 要求当前全量运行覆盖所有 active 场景，逐例对账后核对[交付总结](../../01_start/06_summary.md) |

已有在册 CASE 也可以单独[复现失败](review.md)。

## 4. 改动后重新回归 {#regression}

改动 RTL 或构建输入后，建议在新工作区[按配方重建](../../02_usage/15_simulators.md)，或者先把旧的 `ut_project/dut/<DUT>/` 移出工程归档（构建工具不会自动覆盖旧包）。先定向复验受影响的用例，再跑完一轮全量回归来更新整体结论。如果只是改了文档说明且原有证据依然有效，核对一遍引用即可；材料不足的部分保留为未核实项。

如果只有某一次历史运行的数据损坏或无法读取，保留工程索引，改用其他可核对的运行记录或重跑该用例就行。要是整个运行索引或 CASE 格式不符合要求，请保留原工作区备查，在新工作区里用原始输入和测试重新梳理、构建、运行；仍有失败时，按新的运行 ID 登记 CASE。
