
# 从 CASE 报告到 Bug Review：声明裁决与修复复验

参考版本：[UCAgent Bug Review，`a544de43`](https://github.com/XS-MLVP/UCAgent/tree/a544de43b17f780f65d04cd352c31f8be5302aa9/plugins/bug_review)。以下区分已有插件能力和建议的 ToffeeUT 交接方式。

逐阶段的 checker、配置、现有 HTML/Markdown 报告模板，以及拆分后两份成稿的 HPM 填表示例，见[工作流逐项对照](workflow-comparison.md)。

## 已有工作流：逐条裁决原报告的主张

[流程定义](https://github.com/XS-MLVP/UCAgent/blob/a544de43b17f780f65d04cd352c31f8be5302aa9/plugins/bug_review/src/bug_review/workflows/analysis.yaml)包含六步：盘点输入、登记原声明与关联用例、定向复核、按需分析波形、裁决及根因整理、发布。默认只复跑关联用例，独立波形阶段与全量回归默认关闭。原测试、断言、模型和 RTL 均为受保护输入；没有应用修复补丁的阶段。

| 可借鉴的规则 | 对设计评审的意义 |
|---|---|
| 对每条原声明给出成立、排除或未定之一 | 不因一次复跑通过就排除；排除须给具体反证，未定须指明缺哪项证据、下一步如何取得。 |
| 审查预期与执行来源 | 不能用 Bug 报告证明它自己；核对独立条款、实际端口上的合法事件、采样沿及所选运行的首错。历史失败与本次复现分别标记。 |
| 违例和根因分别裁决 | 接口已违反规格但内部原因未知时可确认违例，根因留空。共同根因只定义一次，各 CASE 保留自己的结果。 |

[实际校验逻辑](https://github.com/XS-MLVP/UCAgent/blob/a544de43b17f780f65d04cd352c31f8be5302aa9/plugins/bug_review/src/bug_review/core/validation.py)要求失败行属于所选执行、DUT 归因有适用的独立规格；引用共同根因的声明必须已经确认。接口为 `unity_test/` 和原插件的执行记录；ToffeeUT 的 `ut_project/`、签名运行和精确 pytest 节点需要显式映射。仅有一份设计交付包可用于阅读，不能当成完整的可复跑工程。

## 建议：一次评审记录，不再复制一份 CASE 正文

| 原声明与关联 CASE | 独立证据／可推翻它的观察 | 声明裁决 | 根因及证据边界 | 修复版本／复验结果 |
|---|---|---|---|---|
| 保留原话、BUG 号和各 CASE 链接 | 规格条款、受验源码、各自 run/nodeid、首错；相关替代解释 | 成立／排除／未定及理由 | 可留空；区分源码推断与同实例实测 | 候选、局部实验或正式构建；列出每例和相邻对照的结果 |

CASE 第 10 节保留便于设计理解的最小候选 diff。Bug Review 评议修改能否解释所有相关 CASE，以及是否误伤合法行为。每个 CASE 在自己的 `fix.md` 摘录实际 diff 并记录修后运行结果；同组只用 BUG 编号关联。

例如 HPM 的候选修改涉及 `iommu_acd_riscv_hpm_cnt.sv:93`（PID）和 `:101`（PSCID）。只改第 93 行，预计 PID 的低位近似值不再命中，而 PSCID 原例仍失败；这是能区分两条分支的**待做实验**，不是已得到的修后结果。两行都改后，除了两个反例不计数，还要看到完全匹配仍加一、设备字段的合法掩码行为不变。仅有原版 FAIL 或局部实验通过，不足以关闭正式构建上的 CASE。

## 启动 ToffeeUT Bug Review

UT 完成逐例交付后，从其原工作区选择一个或数个同轮 CASE。用插件环境运行，目标为原工作区之外的新目录：

```bash
toffee-ut prepare-review /abs/ut-workspace MyDUT \
  --report /abs/ut-workspace/ut_project/docs/bugs/open/<BUG-CASE-目录> \
  --review-mode fix --output /abs/reviews/bug-001
ucagent /abs/reviews/bug-001 MyDUT --plugin /abs/UCAgent/ucagent/applications/ToffeeUT \
  --plugin-workflow toffee-ut:bug_review --output review
```

仅复现时使用 `--review-mode reproduce`（默认）；多个 CASE 可重复 `--report`。正式 open 报告也可作为输入。`prepare-review` 从原工程核对签名运行并准备执行副本；单独收到的 report.md 与波形可供设计阅读，但不含可执行 DUT 和测试环境。复核在副本里执行，原 UT 运行仍是原判定。补丁以逐例定向复验结果交接，不自动提交到设计分支。报告与工具字段见[复核指南](../../../src/toffee_ut/Guide_Doc/ut-bug-review.md)。
