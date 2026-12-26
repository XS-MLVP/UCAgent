
# 试修 RTL 并复验原例 · fix

`toffee-ut:fix` 用来验证一份候选 RTL 修改能否真正消除已经确认的第一处错误；原有的 RTL 代码和失败证据都会原封不动地留在原工程里。

## 1. 核对试修前提

- 手头已有开放 CASE、[验收通过的原版复现](review.md)以及可核验的构建配方，且复现结论指向同一个 RTL 问题。
- 已拿到针对所选 CASE 的试修授权。如果目前只有失败报告、两次首错不一致或归因尚未确定，请先退回 `review`。

## 2. 明确选例和授权

本流程仅适用于已准备的 Single UT 编号任务目录。停止原有实例，把下面命令中的工作区、DUT、工程目录和 CASE 编号换成实际值（来自 Global 的 CASE 请先[定位任务工作区](project.md#from-global)）。为了控制候选修改的权限范围，自动试修只支持 UCAgent 管理的 [OpenCode](../../01_start/00_installation.md#3-配置模型后端) 或 LangChain。命令末尾的 `--override` 用来授权 Agent 修改隔离副本：

```bash
ucagent resume --path /abs/workspace/task-1@MyDUT@toffee-ut@ut --dut MyDUT --output ut_project \
  --app toffee-ut:fix \
  --override "runtime_options.ut_review_cases=['BUG-001-CASE-001']" \
  --override "runtime_options.ut_authorize_fix=True" \
  --single --backend opencode --embed-tools off --ui tui --loop
```

Agent 会先用 `ReviewUTCase` 核对选中的 CASE。如果已经存在 `accepted_fix` 就直接复用；否则在隔离副本里尝试修改，按原配方重新编译，并用原来的断言和随机种子复跑对应节点。如果缺少授权或构建依据，需先补齐启动条件。

## 3. 决定是否进入回归

在原 CASE 目录下对照查看 `candidate.diff`、`fix.log` 和 `fix.md`，确认实际编入了哪些改动、首错是否消失以及有没有出现新的偏差。如果编译或执行中途中断，先看日志查明原因，不要把没跑完的测试当成通过。

注意，这里的定向 PASS 只针对这几个复验节点有效，工作流不会自动合并补丁或关闭缺陷。决定采纳修改后，仍需在正式版本上[重建并跑全量回归](ut.md#regression)，把受影响的场景和原先通过的用例一并复查。
