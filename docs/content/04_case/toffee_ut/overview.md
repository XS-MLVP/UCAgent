
# ToffeeUT 单元验证

ToffeeUT 根据设计需求为待测电路（DUT）编写仿真测试，对比预期值与实际输出；测试用例、运行记录和逐例问题报告（CASE）都会统一保存在同一个验证工程里。

## 开始使用

- **第一次体验**：[用 Global 验证 Adder](../../01_start/first_verification.md)，从提交文件到查看结果。
- **已有 RTL 和需求**：[验证自己的电路](../../01_start/02_normal_mode.md)，直接启动单个 Agent。
- **拿到工程目录**：[认识验证工程](project.md)，找到工作区、用例和运行记录。

## 工作流指南 {#选择工作流}

这五个工作流各自独立，按当前手头的任务选一个来用就行，**不需要从头到尾依次跑一遍**。

| 我要做什么 | 适用场景与结果 |
| --- | --- |
| [验证与回归 · ut](ut.md) | 新建、续跑或回归。完整验证会交付测试和报告。 |
| [接手工程 · adopt](adopt.md) | 还没定好哪些要重跑，先梳理工程现状并确认复验计划。 |
| [复现失败 · review](review.md) | 已有 CASE，在原工程里复跑并记录首错是否一致。 |
| [试修 RTL · fix](fix.md) | 已复现 RTL 错误并通过验收，拿到授权后在副本上试修。 |
| [独立调试 · bug_review](bug_review.md) | 把同一轮的 CASE 交给他人复核，结论保存在独立副本。 |

## 结果与调试 {#global-review}

- **手里有报告**：[核对交付范围](../../01_start/06_summary.md)，或用 [Adder 四例](../../01_start/adder_lab.md)读懂仿真报告和覆盖率。
- **只看到 FAIL**：[从 FAIL 到 CASE](failures.md)，[按用例查看波形](waveforms.md)，区分测试问题和电路错误。
- **从 Global 收到 CASE**：先[找到原任务的工作区](project.md#from-global)，再选择复核方式。

## 仿真与配置

[仿真器与构建配方](../../02_usage/15_simulators.md) · [使用 VCS](../../02_usage/10_vcs.md) · [波形工具与查看器](../../03_develop/10_waveform_analysis.md) · [配置参数](options.md) · [主验证阶段清单](options.md#ut-stages) · [自动跟进本轮失败](options.md#case-followup)
