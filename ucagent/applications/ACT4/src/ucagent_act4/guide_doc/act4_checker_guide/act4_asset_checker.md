
# 特权生成的静态资产检查

在 coverpoints、norm mapping 和 generator 阶段分别核对本轮计划、覆盖意图、规则映射、用例链接和 VM 范围。运行 `Check` 后，按 `{OUT}/intermediate/{DUT}/reports/` 下的 `*.asset-consistency.json` 定位失败文件和目标。

## 按阶段准备产物

- **Coverpoints**：完善原生计划，使用 `Check` 派生 `{DUT}.csv`。按 [`guide_doc/act4_template/privileged_coverpoints_template.md section 4`](../act4_template/privileged_coverpoints_template.md#4-coverage-intent) 的完整格式填写 `{DUT}_coverage_intent.yaml`，根据真实语义核对 cross 成员、bin、条件和表达式；确认 coverage/init 实现与计划一致。
- **Norm mapping**：逐项将来源规则映射到真实 coverage 组、点或 bin。完整例子见 [`guide_doc/act4_generation_guide.md section 5`](../act4_generation_guide.md#5-原生规则参数和-ctp)。共享 coverage 可以帮助解释外部符号，不自动扩大本 suite 的审查范围。
- **Generator**：按 [`guide_doc/act4_template/privileged_test_generator_template.md section 3`](../act4_template/privileged_test_generator_template.md#3-testchunk-生命周期) 核对注册、`TestChunk`、分文件和 testcase linkage。冻结 ACT 的 registry 支持多条注册时，每条按自己的 metadata 验证；不能仅因 suite key 相同排除资产。

## 失败后修复

- `coverage_intent_cross_members`：对照相应规则和 SV 定义，补齐真实缺失的维度；不要从现有代码反抄 intent 以掩盖差异。
- `generator_discarded_assembly`：将 helper 返回的汇编加入当前 chunk，重新生成并检查输出。
- 解析不确定时回到实际宏、include、helper 和生成结果核查。动态覆盖、RVVI 时序和规范语义需另有证据；静态通过表示已核对结构和显式对应关系。

修正真实源资产后再运行 `Check`；证据和产物齐全后调用 `Complete`。
