
# 专家审核包

在 `generate_final_human_report`，`Check` 或 `Complete` 通过后自动发布 `{OUT}/{DUT}-expert-review.zip`。最终阶段完成后发送此包供离线审核；复跑原生命令仍使用固定版本的 ACT checkout。

## 准备按问题拆分的 PR

以 `{OUT}` 为下列路径的起点。在 `final.md` 的一级标题后、摘要前留出两个独占行：

```markdown
<!-- ACT4 pr_series -->
<!-- /ACT4 pr_series -->
```

阅读 `review/final-accepted.json`（位于 `intermediate/{DUT}/`）、总补丁和原生验证收据，再编写 `intermediate/{DUT}/pr-series/plan.yaml`。每个 PR 只解决一个问题：把同一个行为所需的计划、生成器、覆盖点和回归放在一起，不按文件类型切分或把其他修复搭进来。每个有源码改动的已修复 finding 都要有对应草案；新增功能选用已验收的 ISA requirement，不编造缺陷。一个大问题可分多个可解释的小步。单一问题允许只有一个 PR；总补丁为空时不需要计划，也不产生空 PR。

完整计划示例（假定 F1、I2、路径、检查名在本轮真实存在）：

```yaml
prs:
  - issue: F1
    title: "H: Emit the missing guest trap witness"
    body: "The guest trap path previously emitted no observable signature. Record the trap cause so the reference run checks the intended behavior."
    paths: [generators/H.py, testplans/H.yaml]
    checks: [regeneration, run_0]
    partial: true
  - issue: I2
    title: "H: Cover the disabled guest path"
    body: "Add the disabled-mode stimulus and its expected signature to distinguish it from the enabled trap path."
    paths: [generators/H.py]
    checks: [run_0, coverage_0]
```

`issue` 和 `paths` 从 `intermediate/{DUT}/review/final-accepted.json` 的 `source_changes` 选择，覆盖每项实际变更。保留部分交付时要说明未解决项，不得称为已修复。`checks` 使用 `intermediate/{DUT}/native-validation/receipt.json` 的 `results[].name`，不填写希望得到的状态。`title` 和 `body` 使用英文，标题为单行，正文写清问题及解决方法，不冒签 DCO。首项相对导入基线，后续项相对前序结果；默认提取所列文件尚未纳入前序 PR 的差异。

若一次修复同时解决多个 finding，且已验收记录具有相同的 `root_cause_key` 并关联同一修改路径，可在主问题下填写 `related: [F2]`，不为完全相同的修复再造补丁。仅仅改到同一个文件不是合并理由。

若同一文件含多个问题，像示例的第一项一样使用 `partial: true`。在独立临时副本重建导入基线，将前序分片应用到暂存区，用 `git write-tree` 记下本项起点。只暂存本问题的修改（包括新文件），用 `git diff --cached --binary <起点树>` 导出整个 PR，写到计划同目录的 `PR-01.patch`（编号随顺序变化）。不要在正式 ACT 副本提交或改写已验收源码。最后一个涉及该文件的 PR 通常直接取剩余差异。若检查报路径、应用顺序或最终内容不一致，修正计划或该中间补丁，不改总补丁或验证收据。

## 专家收到什么

普通 `Check` 先填入 `final.md` 的 **Reading guide** 和 **PR index**。每项列出问题或规范要求、证据摘要、实际原生检查状态，以及 `prs/PR-01/changes.patch` 和 `prs/PR-01/message.md` 等可点击链接。先审每项，再核对整组的 Coverage scope 和限制。逐片应用一致不代表每个 PR 都独立通过 Sail、覆盖率或 CI；需要单独合并的 PR 应在其实际目标基线上复验。确认报告内容稳定后再登记报告哈希。

例如 `Zicfiss-expert-review.zip` 的审阅入口是 `README.md`。从 `intermediate/Zicfiss/review-results/final.md` 查看未解决的问题，从 `sources/` 阅读改后的 ACT 源文件。根 `changes.patch` 是整组差异（包括删除），不是另一个待提交 PR；只有已验证的其他仓库补丁才出现在 `dependency-patches/`。最终阶段只准备本地投稿材料，不在 GitHub 上创建 PR。

解压后可运行 `sha256sum -c SHA256SUMS` 核对文件。报告链接到的原始日志、覆盖数据库、本地输入和工具留在工作区，按需单独提供。如果打包失败，先处理指出的缺失文件或摘要不一致，重新验证改动后重试最终阶段；不要手写压缩包或收据。
