
# 把失败 CASE 交给独立工作区复核

要把同一轮失败交给另一位复核者，在装有 ToffeeUT 独立插件的环境中用 `toffee-ut prepare-review` 准备工作区。仅凭报告和波形无法复跑。提供原工程、可核对的原始运行和至少一份在册 CASE 后，复核者就能在准备好的 `baseline/` 副本中复跑原用例。要把结果直接追加回原工程，则使用[项目内 `review` 或 `fix`](../../user-guide.md#复核一个已有失败-case)。

## 准备并启动

把下面的 workspace、DUT 和 CASE 路径换成实际值。准备命令的 `--output` 必须是原工作区以外、尚不存在的目录。多个 CASE 可重复 `--report`，所选节点须来自同一原始运行。

```bash
toffee-ut prepare-review /abs/ut-workspace MyDUT \
  --report /abs/ut-workspace/ut_project/docs/bugs/open/BUG-001-CASE-001-输出不符/report.md \
  --review-mode reproduce --output /abs/reviews/bug-001
ucagent /abs/review-tasks MyDUT --source /abs/reviews/bug-001 \
  --application toffee-ut:bug_review --output review --agent-mode single --backend opencode --tui --loop
```

`reproduce` 是默认模式。若已授权试修且原构建可按相同配方重建，准备时选 `--review-mode fix`。已有只读复现工作区不能靠编辑报告升级为试修工作区。

## 接手后查什么

1. **核对原例。** 在 `handoff/<原运行>/<CASE>/report.md` 查原节点、独立规格、合法激励和首错。`baseline/` 是复跑原测试和原版 DUT 的副本。
2. **复现与归因。** 用 `ReviewCase(action="reproduce")` 重跑原节点，逐例对比首次偏差的事件、字段及值。在各自的 `reproduce.md` 写出 `rtl`、`verification` 或 `inconclusive` 的依据。两个结果同为 FAIL 并不足以判为同一首错。
3. **按授权试修。** 所选用例均确认为 RTL 问题时，只在 `candidate/` 修改获准的 RTL，用 `ReviewCase(action="fix")` 重新编译并复跑。没有 RTL 问题就交付复核记录；结论混合时，另选确认的 RTL 用例准备试修，保留其他用例的原结论。
4. **交付。** 在实际完成候选复验的 CASE 旁提供 `fix.md`，说明改了什么、该节点修前和修后的实测以及未测范围。编译失败不能写成修后 PASS。记录与原报告留在这份交接副本中，不自动改写原工程、关闭 CASE 或合入补丁。

字段和完整示例见[复核指南](../../../src/toffee_ut/guide_doc/ut_bug_review.md)；如何区分两条相关用例的结论，见[HPM 逐例对照](workflow-comparison.md#用两个-hpm-反例读懂范围)。
