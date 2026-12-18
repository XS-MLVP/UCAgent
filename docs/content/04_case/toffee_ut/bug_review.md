
# 在独立工作区调试 · bug_review

如果复核者希望在一个完全独立的副本里复跑原例、把自己的排查结论单独保存下来，选择 `toffee-ut:bug_review`。如果想把记录直接追加回原工程，用[项目内 review](review.md) 更直接。

## 1. 准备交接材料

交接前需要准备好可核验的原工程、原始运行记录和至少一份在册 CASE——光靠报告包和波形文件没法重跑仿真。一次交接多个 CASE 时，所有用例必须来自同一轮原始运行并使用同一个随机种子。来自 Global 的 CASE 请先[定位任务工作区](project.md#from-global)。

`toffee-ut prepare-review` 命令由独立插件 `ucagent-toffee-ut` 提供。如果手头只有框架自带的工作流，先按[插件环境说明](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/development.md)配好并激活独立环境。运行下面几条命令，确认 `prepare-review` 可用、依赖路径正常且插件校验通过，后续步骤都在同一环境中完成：

```bash
toffee-ut --help
python -I -c 'import toffee, xspcomm; print(toffee.__file__, xspcomm.__file__)'
python -m ucagent --validate-plugin toffee-ut
```

## 2. 创建隔离工作区

把下面命令中的路径、DUT 和报告目录名换成实际值。`--project` 填写原工作区里的工程包名，必须是一个合法的 Python 标识符；如果原工程是用 `--output .` 跑在工作区根目录下的，无法传 `--project .`，请改用[项目内 review](review.md)。这里的 `--output` 则指向原工作区外一个还不存在的新目录：

```bash
toffee-ut prepare-review /abs/workspace MyDUT --project ut_project \
  --report /abs/workspace/ut_project/docs/bugs/open/BUG-001-CASE-001-mismatch/report.md \
  --review-mode reproduce --output /abs/reviews/bug-001
```

需要同时交接多个 CASE 时，重复传多个 `--report` 即可；归因还不清楚时，先用默认的 `reproduce` 模式复现。如果准备阶段报错，保留终端里的错误信息，核对原回执、输入文件和报告版本。程序会自动清理本次创建但未完成的目录（此时可能看不到 `review-plan.json`）；之前已经成功建好的工作区可以留着，重试时给 `--output` 换个还不存在的新目录就行。

## 3. 在新目录执行和交付

确认新工作区里已经生成 `review-plan.json`、`baseline/` 和 `handoff/`，然后以这个新目录作为工作区启动（该工作流的输出目录名固定为 `review`）：

```bash
python -m ucagent /abs/reviews/bug-001 MyDUT --application toffee-ut:bug_review \
  --output review --agent-mode single --backend opencode --tui --loop
```

Agent 会通过 `ReviewCase` 复跑原测试节点。进入 `handoff/<原 run-id>/BUG-001-CASE-001-mismatch/`，对比 `report.md` 与 `reproduce.md` 中的首错和归因，留意每项观察分别出自哪一轮（末级目录沿用原报告的完整目录名，包括描述后缀）。

**核对采样时刻**：如果复跑产生了波形，可以让 Agent 用 `ReviewCase(action="replay_wave")` 查看首错附近的信号变化，再用 `record_reproduction` 保存观察。之后打开 `reproduce.md` 里的[复跑波形链接](../../03_develop/10_waveform_analysis.md)，就能定位到当时选中的信号和时刻。独立工作区会把波形与查看配置存在 `review/waveforms/<复跑 ID>/<完整 CASE 目录名>/` 下。

要给出 `rtl` 结论，必须同时具备独立的需求依据，以及原 CASE 或本次复跑针对同一要求的有效波形观察。如果只有复跑日志、排除了不掉采样问题，就先把原 FAIL 保留下来，结论记为 `inconclusive`。

拿到试修授权且能按原配方重建时，可以改用 `--review-mode fix` 准备新目录。**注意，只有当所选 CASE 全部复现为 RTL 错误时才能进入试修**；如果里面同时存在 `verification` 或 `inconclusive` 的案例，请只挑确认是 RTL 问题的案例另建试修工作区。Agent 只会在 `candidate/` 中修改获准的 RTL；试修完成后，对照 `fix.md` 核对改动内容、重编状态和实测结果，把逐例结论交还负责人。原工程不会自动合入这些修改，也不会自动关闭缺陷。
