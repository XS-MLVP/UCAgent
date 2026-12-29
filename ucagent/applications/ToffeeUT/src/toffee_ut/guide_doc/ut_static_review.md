
# RTL 静态候选与动态复核

## 当前阶段

调用 `UTProject(action="inspect")` 确认本轮每份 RTL 的路径。逐文件阅读真实源，
对照 `guide_doc/ut_contracts.md` 中的已确认合同、层级与合法输入，检查控制、位宽、
状态与并发。疑点只是候选，不能由源码表象直接推断真实可达缺陷。

在 `docs/reviews/<DUT>-static-review.md` 保留一份 `kind: static_review` 的
typed YAML；`sources` 一项一份已盘点 RTL，`candidates` 可以为空数组。静态候选
须有唯一 ID、已盘点的源码路径、真实物理行号和可证伪假设。动态复核逐项填状态、
当前执行依据或缺少什么及下一实验；缺原生运行或独立判据保持 `unconfirmed`。

提交逐文件分析后在 `static_bug_analysis` 调用 `Check`。若在后续阶段发现 RTL 已变化，先用 `Status` 确认该阶段的索引，再用 `GoToStage` 返回；若任务未包含该阶段，请操作者调整范围后重启。刷新盘点并重审列出的文件，
更新受影响的分析或候选，再调用 `Check(stage_args={"reviewed_sources":["inputs/queue.sv"]})`。
只提交本次已重审的路径。

## 完整工件示例

````markdown

# Queue 静态候选审查

## 逐源与待确认事项

输入时序与输出有效沿由当前规格定义；静态疑点待合法事务验证。

```yaml
kind: static_review
dut: Queue
sources:
  - path: inputs/queue.sv
    review: 已逐项检查复位、入队、出队和背压状态路径；候选见下方
candidates:
  - id: S-RESET-1
    source: inputs/queue.sv
    line: 42
    hypothesis: 在途条目的复位取消条件可能没有覆盖全部输出状态
    status: unconfirmed
    evidence: 接口负责人尚未确认复位边沿；未运行可区分的 DUT 对照
```

## 后续实验

先确认复位语义，再构造有在途条目的合法请求与邻近对照。
````

允许 `unconfirmed`、`ruled-out`、`out-of-domain` 和具有实际根因证据的 `rtl`。
`ruled-out` 须填写已确认的 `requirement` 或实际比较通过的引理 `checkpoint`，以及能区分原假设的 `active` 场景 `scenario`。引用仍匹配当前输入的定向或全量 `run`，并列出该轮实际执行此场景的非自检原生 PASS 用例 `nodeids`。场景须关联所引要求；若使用引理，各节点须有该场景和 CK 的 `ut_check` 比较。用 `evidence` 解释合法刺激、独立比较和实际观察如何推翻原假设；只写 PASS 或引用其他场景都不够。

`guide_doc/ut_contracts.md` 中的 `Q-RESET` 仍为 `open`，上例复位候选应保留 `unconfirmed`。以下是另一条背压候选，使用同一合同中已确认的 `Q-ORDER` 和 `guide_doc/ut_environment.md` 中的用例。仅在取得相应反证后填写，路径、行号、运行和观察均以实际材料为准：

```yaml
id: S-ORDER-1
source: inputs/queue.sv
line: 38
hypothesis: 连续接收两个不同条目后背压三周期，恢复出队时可能重复首项
status: ruled-out
requirement: Q-ORDER
scenario: Q-BACKPRESSURE
run: results/toy-backpressure
nodeids: ["testbenches/queue/tests/test_response.py::test_order_after_backpressure"]
evidence: 依次送入 0x12 和 0xA7，背压三周期后两次出队的身份和值与独立输入队列逐项一致，随后两个观察周期无额外响应，排除了该条件下的首项重复。
```

`out-of-domain` 须说明承接范围和独立依据；`rtl` 须引用已确认的 `requirement` 或每个节点实测失败的引理 `checkpoint`，
并提供当前 `run`、失败 `nodeids`，以及 `guide_doc/ut_waveform.md` 定义的
`waveform_evidence`。纯文本备注不生成用例或波形；证据未齐保留原始 FAIL 与未确认状态，
不能据此宣称完成要求根因确认的任务。
