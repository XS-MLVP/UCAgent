
# 在原工程复现失败 · review

这个工作流用来验证一个具体问题：“保留原 DUT、用例和随机种子，能否稳定重现**同一个首错**？”使用 `toffee-ut:review` 时，复现记录会直接追加在原 CASE 旁边。如果要交给另一位复核者到独立副本里排查并留存结论，改用 [bug_review](bug_review.md)。

## 1. 找到在册编号

到 `ut_project/docs/bugs/open/` 下找到类似 `BUG-001-CASE-001-mismatch/report.md` 的报告，记下原运行 ID 和带参数的 pytest 节点。下面以 `BUG-001-CASE-001` 为例，使用时请换成你的实际编号。如果失败目前只存在于 `cases.json` 中尚未建档，先去[追查原因并登记 CASE](failures.md)。

## 2. 启动复核

本流程仅适用于已准备的 Single UT 编号任务目录。停止原任务实例，沿用原来的 DUT 和工程目录（来自 Global 的 CASE 请先[定位任务工作区](project.md#from-global)）。为了把可用工具限制在复核范围内，自动复核只支持由 UCAgent 管理的 OpenCode 或 LangChain，下面以 [OpenCode](../../01_start/00_installation.md#3-配置模型后端) 为例：

```bash
ucagent resume --path /abs/workspace/task-1@MyDUT@toffee-ut@ut --dut MyDUT --output ut_project \
  --app toffee-ut:review \
  --override "runtime_options.ut_review_cases=['BUG-001-CASE-001']" \
  --single --backend opencode --embed-tools off --ui tui --loop
```

先让 Agent 调用 `ReviewUTCase(action="list")` 查看每个用例的 `availability`：

| 状态 | 如何处理 |
| --- | --- |
| `accepted_reproduction` | 直接复用已验收记录，并在报告中注明复用来源 |
| `replayable` | 使用原 DUT、原节点和原随机种子定向复跑 |
| `incomparable` | 根据 `detail` 提示恢复可核验的原始输入、环境和构建，再重新检查 |
| `historical_only` | 留作历史查阅，改选其他可复跑的开放 CASE |
| `rebuild_required` | 保留原件，回到主验证重建并跑出新一轮结果；如果依然失败，再另立 CASE |

## 3. 比较首个偏差

逐个对照 `reproduce.md` 和 `reproduce.log`，仔细核对输入激励、采样时刻、第一处不符的字段和数值，以及预期值所依据的独立需求——两次都报 FAIL 不一定出自同一个根因。如果原 CASE 缺少针对该要求的波形观察，可以让 Agent 用 `ReviewUTCase(action="replay_wave")` 查看本次复跑波形，并写明每项观察分别来自哪一轮。

当复核记录写入了经过核验的复跑波形观察后，原 CASE 目录下会生成 `waveform-<CASE 目录名>-reproduce.<扩展名>` 及对应的查看配置，`reproduce.md` 也会附带跳转到复跑视图的链接；原始波形则仍可通过 `report.md` 的“打开波形并定位”入口查看。文件命名和查看器行为见[波形分析指南](../../03_develop/10_waveform_analysis.md)。

每个选中的 CASE 都需要有一份验收通过的复现记录。如果发现原规格、波形或交付材料缺失，先尝试恢复原件；实在找不回来就保留“未确定”的结论。如果想继续复核列表里的其他用例，停掉当前实例，把缺材料的编号从 `ut_review_cases` 里移走再重启。

确认复现的是同一个 RTL 错误、复现已验收且获得修改授权后，就可以进入 [fix](fix.md)；如果查出是测试环境或断言本身的问题，则回到 [ut](ut.md) 修正并复验。
