
# 专家审核包

在 `generate_final_human_report`，`Check` 或 `Complete` 通过后自动发布 `{OUT}/{DUT}-expert-review.zip`。最终阶段完成后发送此包供离线审核；复跑原生命令仍使用固定版本的 ACT checkout。

在 `validate_native_contribution` 准备拆分计划并验证生成草案。按 `guide_doc/act4_checker_guide/act4_mutation_checker.md` 逐份完成故障注入。最终报告阶段调用 `ACT4DeliveryPreflight()` 检查缺项，普通 Check 核对草案并汇总变异结果后登记稳定摘要，最后 Complete。不要手写生成的草案或收据。`LINKS.md` 区分可离线打开的入口与仅在原工作区保留的原始证据。

## 准备按问题拆分的 PR

以 `{OUT}/intermediate/{DUT}/` 为起点。读 `review/final-accepted.json` 和 `review-results/changes.patch`，编写 `pr-series/plan.yaml`。每份 PR 只解决一个可独立验证的问题，把实现、调用、相关覆盖和回归放在一起。无关问题分别提交；同一修复涉及多个 finding 或 ISA requirement 时在 `issues` 列出。不要为了控制行数拆散必要的改动。总补丁为空时无需计划，也不产生空 PR。

补测按根因而不是按 bin 或配置拆分。本轮改动引入的回退应在原草案中修复；同一生成器遗漏造成多处缺口时合成一份；基线上可独立复现的问题分别验证。用实际目标配置、bin 和自检结果说明补测效果，区分实测与预期。`coverage_opportunities` 是调查线索，不能单独作为 `issues` 或生成空补丁的理由。

例如新增一个内存访问场景时，把该场景的计划、规则映射、覆盖定义、生成函数及其注册调用和回归放进同一份；不要另交一个只含函数定义的 PR。已有输入足够时不重复修改。另一项无关修复从原基线另起。先核对 `final.md` 中的基线、配置与单份补丁摘要；含本地输入时只报告对导入版本的验证，不能宣称可直接应用到上游。

除仅修复共享 `repair_only` 原件外，每份草案都要独立证明新增检出。只改说明或覆盖定义通常不能改变自检结果；与对应场景一起提交，不要借用无关测试的结果。

完整计划示例（假定 F1、I2、I3 和对应路径已通过评审；F1 与 I2 修改同一行为，I3 独立检查访客态切换）：

```yaml
prs:
  - issues: [F1, I2]
    title: "H: Add the guest trap witness and its regression case"
    review_focus:
      path: generators/H.py
      check: "Does the disabled-path case capture the guest trap cause before the handler overwrites it?"
      dut: "With guest access disabled, check trap routing and compare the cause CSR at trap entry with the saved signature."
    body:
      problem: "H.py omits the guest trap cause, and the regression plan has no disabled-path case."
      cause: "H.py:42 skips the cause store; H.yaml does not list the disabled guest path."
      changes:
        - "Read the guest trap cause before returning."
        - "Store it in the existing signature slot."
        - "Add the disabled guest case and its expected signature."
      impact: "Guest trap cases only; the host signature layout is unchanged."
      reproduce: "make spike EXTENSIONS=H"
      conflicts: "Open PRs not checked; compare the guest trap and signature paths before submitting."
    paths: [generators/H.py, testplans/H.yaml]
  - issues: [I3]
    title: "H: Check guest privilege after a trap return"
    review_focus:
      path: generators/guest_return.py
      check: "Would the post-return probe distinguish a wrong privilege level from an unrelated trap?"
      dut: "For the selected guest profile, check the restored privilege at return and the cause of the first privilege-sensitive probe."
    body:
      problem: "The guest return test cannot detect a return to the wrong privilege mode."
      cause: "guest_return.py:76 does not check the privilege after the return."
      changes:
        - "Execute a privilege-sensitive instruction after the return."
        - "Check the expected trap cause in the signature."
        - "Add a bin for the guest transition."
      impact: "Guest return cases only; host-mode checks are unchanged."
      reproduce: "make spike EXTENSIONS=H"
      conflicts: "Open PRs not checked; compare H_coverage.svh before submitting."
    paths: [generators/guest_return.py, coverpoints/H_coverage.svh]
```

每项必填 `issues`、`title`、`body`、`paths`、`review_focus`。从 `review/final-accepted.json` 的 `source_changes` 选问题与对应路径，覆盖每组改动及所有涉及源码的已修复 finding。新增功能引用已验收的 ISA requirement，不编造缺陷。保留未解决项时如实说明。默认从总补丁提取所列文件的完整差异，编号只是索引。

`review_focus` 只供专家在 `final.md` 中阅读，不写进上游 `message.md`。每份 PR 都要填写，包括免做变异的共享资产修复：

- `path`：从本 PR 的 `paths` 选择专家应先看的文件。即使文件被删除或跨 PR 修改，也以当份补丁为准。
- `check`：用一行指出具体函数、用例、规则或签名槽，以及哪种错误可能漏检或误报。不要只重复标题。
- `dut`：另用一行说明在什么配置和刺激下，应检查哪条执行路径、寄存器、异常、访存或其他可见状态，以及如何判断结果。只有共享资产变化时，说明要核对的配置或消费者及预期影响。没有 RTL 证据就不要猜测模块或信号名，不能把模型结果写成 DUT 结论。

若同一文件的不同改动确实独立，在每个涉及该文件的条目加 `partial: true`。分别在临时副本重建同一导入基线（含选定本地输入），用 `git add -A`、`git write-tree` 记下基线树。只暂存当前问题的完整改动，用 `git diff --cached --binary <基线树>` 导出到 `pr-series/PR-01.patch` 等相应编号文件。不要应用其他 PR。各份必须能单独应用，合起来正反两种顺序都要与总补丁一致。上下文冲突、缺少调用所需的定义或对应测试时，重新划分或合并关联问题，不改验收补丁和收据。

用英文写 `组件: 一句话结论` 标题（例如 `testgen:`、`H:`、`Coverage:`），让专家仅凭标题就能区分各 PR，不重复同一主张。`body` 渲染为五段，连同自动署名不超过 1,000 字符：

1. `problem`：点名文件和可观察的错误或缺失行为，不以 finding ID 代替解释。
2. `cause`：用实际 `norm:<id>` 或 `file:line` 定位，并解释原因。
3. `changes`：列出 3–5 条能对照片段核对的变化；百分比在同一项给出分子/分母，不把预期写成实测。
4. `impact`：说明影响与非目标；`reproduce` 提供一行与本主张对应的复现命令，不声称该 PR 已独立通过。
5. `conflicts`：写明与在途 PR 的重叠位置及处理方式；未核查就明说并指出提交前要比对的范围，不能猜 PR 编号或声称无冲突。

每份 `message.md` 末尾自动生成两行，均计入正文长度。`[TO FILL]` 代表待审核，不是已获批准。不要在计划中填写署名、审核或代签 `Signed-off-by`。

```text
Co-authored-by: UnityChip verfication AI-Agent<unitychip@bosc.ac.cn>
and Reviewed by Expert [TO FILL]
```

按 `guide_doc/act4_checker_guide/act4_native_validation_checker.md` 运行验证。若拆分变化，返回 `validate_native_contribution` 重新验证。最终阶段在 `{OUT}/final.md` 的一级标题后、摘要前留出两个独占行：

```markdown
<!-- ACT4 pr_series -->
<!-- /ACT4 pr_series -->
```

## 专家收到什么

先核对 `final.md` 的 **Expert review focus**。每份 PR 的 **Review first** 指向本补丁的首查文件，**DUT focus** 给出待核对的问题。**ISA Manual** 直接使用 `I` 需求，或经 `review/final-accepted.json` 的 `review_obligations` 从 `F` 经 `O` 关联到 `I`。按 `review/isa-plan-accepted.json` 的 `basis` 核对引文、文件行号及可识别的章节标题。**DUT scenario** 是初始计划的适用条件、刺激和预期观察，须与 **Final review** 的最新要求、状态和目标配置对照，不能把初稿当成最终结论。没有关联时不得猜章节或声称违反 ISA。另查 **Open finding** 的原位置和后续动作。

普通 `Check` 在 `final.md` 的 **PR index** 列出问题、依据、单份验证结果以及 `prs/PR-01/changes.patch` 和 `prs/PR-01/message.md` 等链接。对照 **Combined contribution** 查看整组结果。只验证选定配置；覆盖采集 `passed` 仍可伴随 `limited` 或 `unverified` 的对照提示。若投稿基线或补丁变化，必须复验。

`final.md` 的 **Source attribution review** 按验收补丁的最终内容列出带 `Generated/Assisted by UCAgent` 注释的 ACT4 贡献文件；没有则明确写无。专家在实际投稿分支逐文件判断：主要由 UCAgent 生成的保留 `Generated by UCAgent`，主要由人工编写、UCAgent 辅助的保留 `Assisted by UCAgent`，均保留应用链接。改后重新验证，不直接改已验收的 ZIP、补丁或收据。

真人投稿前将分支 rebase 到上游 `act4`，确认在途 PR、源码 SPDX，运行 `mise run prek --all-files`。AI 辅助修改测试后，重新生成 `tests/`、`coverpoints/`，构建并通过 Sail 和至少一个其他模型，例如 `EXTENSIONS=<suite> make sail spike`。非维护者投稿需命中本次预期 bin；能测时用 `make coverage EXTENSIONS=<suite>` 展示证据。目标尚未命中时保留为待完善的草案。专家实际审核同意后，由真人在投稿副本中将占位行替换为经确认的 `Reviewed-by: Name <email>`，保留共同作者行，用 `git commit -s -S -F reviewed-message.md` 签署。本地草案不代表这些门槛已通过。

例如 `Zicfiss-expert-review.zip` 的审阅入口是 `README.md`。从 `intermediate/Zicfiss/review-results/final.md` 查看未解决的问题，从 `sources/` 阅读改后的 ACT 源文件。根 `changes.patch` 是整组差异（包括删除），不是另一个待提交 PR；只有已验证的其他仓库补丁才出现在 `dependency-patches/`。最终阶段只准备本地投稿材料，不在 GitHub 上创建 PR。

解压后可运行 `sha256sum -c SHA256SUMS` 核对文件。报告链接到的原始日志、覆盖数据库、本地输入和工具留在工作区，按需单独提供。如果打包失败，先处理指出的缺失文件或摘要不一致，重新验证改动后重试最终阶段；不要手写压缩包或收据。
