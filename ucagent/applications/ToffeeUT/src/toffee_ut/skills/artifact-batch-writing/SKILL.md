---
name: artifact-batch-writing
description: 将已分析的需求、场景、来源映射和复核记录批量合入 ToffeeUT 工件，并从当前覆盖证据展开零点处置；适合条目多或需要按身份反复更新的阶段。
---

# 批量维护结构化工件

先读 `guide_doc/ut_batch_writing.md`，按当前阶段选择 kind 和 section。分析依据、合法输入、
预期及处置理由仍由你提供；脚本负责精确定位、批量更新和写入，不产生测试或验收结论。

1. 少量修改直接用 `UTBatchWrite`。较大请求用文件工具写到项目 `docs/reviews/batch-request.json`，
   内容就是同一工具的 JSON 参数；不要把辅助脚本或请求放进测试源码目录。
2. 用 `UTBatchWrite(action="preview", ...)`，或调用：
   `RunSkillScript(commands=[["ext/toffee-ut/artifact-batch-writing", "write_batch.py", "--request ut_project/docs/reviews/batch-request.json"]])`。
   项目目录按当前任务替换。
3. 核对目标、更新数量和覆盖处置摘要。将返回的 `current_sha256` 原样传给
   `expected_sha256`，再用相同请求执行 `action="apply"`。脚本参数可用
   `--action apply --expected-sha256 <实际返回值>`，无需重写请求文件。
4. 写入后运行当前阶段的 `Check`。存在 gap、未复核点或无效证据时继续分析与补测。

覆盖率直接使用 `coverage` 参数读取当前全量零点；只填写范围、判断和理由，不抄写几万条
selector。`gap_reason` 仅明确登记尚待分析的项，不代表已完成逐项分析。整组统一理由必须
适用于每一点，否则拆范围或提供精确 point。切换 run 时重新分析，不能自动继承不适用结论。

重试前检查 `changed/written` 和文件版本；相同批次不会重复追加 ID。修改 list 中已有 ID 时
提交该条完整记录，未提供的其他记录保留。脚本执行成功不等于阶段通过。

此 Skill 可选。不可用时直接使用 `UTBatchWrite` 和 `guide_doc/ut_batch_writing.md` 完成相同批次；
仍可用文件编辑工具修订正文。Bug 发布、运行回执和自动汇总继续使用各自已有工具。
