
# 复现和修复：怎么做，怎么记

## 在长期工程中复核或试修

在 `toffee-ut:review` 的 `reproduce_cases`、`toffee-ut:fix` 的 `verify_candidate_cases` 或 `toffee-ut:ut` 的 `follow_up_failed_cases` 阶段，先调用 `ReviewUTCase(action="list")`。后续操作使用返回的完整 `nodeid`（含参数 ID）。按可用证据复核或试修，由工具准备副本。

独立复核先看 `availability`：`accepted_reproduction` 可复用，`replayable` 可重跑。`incomparable` 时按 `detail` 请操作者恢复原始输入、执行环境和构建证据，再查 `list`。`historical_only`（含已关闭 CASE）仅供查阅；`rebuild_required` 需另在单元测试任务按原配方重建并记录新运行。无法复核时保留未解决原因，请操作者调整 `ut_review_cases`、仅选择可复核项后重启；不用新运行替代原件。

若启动、`list` 或验收提示交付文件、验收记录、独立规格或波形依据缺失或不一致，请操作者恢复完整发布材料。无法恢复时保留原件和未解决原因，不得手写补证。需要重新验证时另选新工作区，仍失败则另立 CASE。

仅需处理其他用例时，请操作者停止当前实例并限定任务范围：独立 `review`/`fix` 用 `ut_review_cases` 选择其余 CASE 编号；`ut` 在原工程另设非空 `ut_task`、`ut_task_stages: [follow_up_failed_cases]`，保留已授权的 `ut_case_followup`，用 `ut_followup_cases` 列出本轮其余功能 FAIL 的精确 nodeid。单独跟进可独立续跑。完整任务的 `record_and_report_bugs` 仍须验收所有失败节点，缩小跟进范围不能解决交付缺件。

沿用原报告目录的 `BUG-<编号>-CASE-<编号>-<描述>`，在 `report.md` 同目录使用 `reproduce.md` 或 `fix.md`。标题使用 `list` 返回的 `reproduce_title` 或 `fix_title`，标题前后各留一行空行。录入前可把草稿交给 `ReviewUTCase(action="check_format", document="reproduce" 或 "fix", nodeid=..., markdown=...)`，由工具返回应使用的路径和标题。录入、发布以及阶段验收仍会检查实际记录。

1. **原版复核**：`toffee-ut:review` 或单元测试后续阶段复用已验收的复现；其余调用 `reproduce` 用原 DUT、原测试、原种子复跑。查看本例原诊断和实际结果，用 `record_reproduction` 提交 Markdown。`refs` 从返回的 `review_root` 起算，如 `baseline/ut_project/...`；`replay_run` 由工具填写。调用 `publish_reproduction` 交付。
2. **授权试修**：`toffee-ut:fix` 直接使用已验收的同一 RTL 首错复现；单元测试后续阶段先完成原版复核再继续。须具备可核验原构建配方及种子证据。调用 `prepare_fix` 取得 `candidate_directory` 和 `editable_rtl`；先读候选文件，再用 `edit_rtl` 指定 `source`、唯一的 `old` 与 `new`。调用 `fix` 按原配方重编并复验原用例，完成后用 `record_fix` 提交预期与未测范围。工具附实际 diff。缺构建记录或运行未完成时保留诊断。
3. **发布**：`publish` 验收试修，也可只发布复核。记录追加到 `list` 中 `report.md` 所在目录。复现新增 `reproduce.md`、`reproduce.log`；提交了经核实的复跑观察时，还会交付复跑波形，在 `reproduce.md` 自动链接本次信号、窗口和游标。试修验收后追加 `fix.md`、`fix.log` 和 `candidate.diff`。只链接本例交付文件，不链接临时副本或其他 CASE。原版报告、波形、运行文件不改；流程 YAML 不交付。不同的已有记录不能覆盖。

在 `toffee-ut:review` 或 `toffee-ut:ut` 的复核阶段可用 `ReviewUTCase(action="compare_batch")` 比较已选原件与已有复跑，每页最多 20 例，续页传 `case_offset=next_case_offset`。`changed` 时核对失败阶段、首错和关键取值差异。`matched` 只说明所比较的项目一致；`not_replayed`、`archived_only`、`incomparable` 分别表示尚未复跑、仅有存档、缺少可比依据。它不启动测试、不发布结论。逐例核对事务、判据及诊断后再提交。`toffee-ut:fix` 使用已验收的复现。

用 `ReviewUTCase(action="replay_wave", nodeid=..., wave={...})` 读取本次复跑波形。`wave` 使用 `guide_doc/ut_waveform.md` 的信号、事件和窗口参数（不填 `nodeid`、`test_case_name` 或 `run`）。`record_reproduction` 草稿可在本例 `waveform_evidence` 中用一条 `observation_id` 和 `analysis` 引用本次复跑窗口里指定 `at_time` 得到的观察，也可填完整记录。判断边沿要看沿前沿后的值。只查日志时，分别写代码定义的采样方式、实际首错及本次未核对采样沿的限制。

GSim 试修只可编辑原构建记录绑定、且列在 `editable_rtl` 中的单一 `.fir` 输入。原 DUT 不支持录制时，明确标出缺失的观察，不能用推测补写波形证据。

## 独立调试任务 `bug_review`

`toffee-ut:bug_review` 在已准备的独立工作区运行。`handoff/<原 run-id>/<CASE>/` 保存单元测试初判；`baseline/` 是原版复现副本。先调用 `ReviewCase(action="reproduce")`，再为每例保存复核记录。

有复跑波形时调用 `ReviewCase(action="replay_wave", nodeid=..., wave={...})`，参数与上文相同。核对首错后，用 `ReviewCase(action="record_reproduction", nodeid=..., markdown=...)` 一次提交下方格式的完整复核记录，在该节点下附 `waveform_evidence`。工具填写 `replay_run`，在原报告旁生成 `reproduce.md`，链接本次复跑的波形视图。不要预写文件或手工拼定位链接。只引用原件观察或日志时，直接在原报告旁写 `reproduce.md`，注明本次没有核对的采样。

在原报告旁保存记录后，用 `ReviewCase(action="check_format", nodeid=..., document="reproduce" 或 "fix")` 检查。两个标题分别为 `# <BUG 编号>-<CASE 编号> <模块> 问题复核记录` 和 `# <BUG 编号>-<CASE 编号> <模块> 修复验证记录`，编号与原报告目录一致，无需带目录中的描述。格式检查只读文件，可在等待仿真结果时使用。

## 《问题复核记录》：每个 CASE 目录的 `reproduce.md`

用旧 DUT 重跑原用例后，链接 `report.md`，只补这次查清的事。两个 run 都是 FAIL，并不一定是同一个错误：要比对哪笔事务、哪个采样沿、哪个字段先错。先核对输入是否合法、模型是否按规范算预期、监视器是否在正确的沿采样，再判断问题出在哪里。用到原报告的波形时注明来自哪次运行；这次只查了日志，就写日志，不写“本次波形显示”。

`same_failure: true` 表示复跑状态、失败阶段和首错诊断与原件一致，不代表根因相同。每例按证据填写 `verdict`：

- `rtl`：非自检用例使用原生原包和相同种子，setup、teardown 均通过，call 重现同一 FAIL；独立判据和实际观察排除了模型、监测和采样错误。填写已确认的 `requirement`，在 `refs` 中列出独立来源 `baseline/<source>`（去掉 `#` 及其后锚点）；或填写原 CASE 的引理 `checkpoint`，在 `refs` 中引用 `baseline/<工程>/docs/spec/verification/<DUT>.md`，核对原引理版本、对象和失败矩阵项。只有已验收的 `rtl` 且 `same_failure: true` 才能用于授权试修。
- `verification`：有具体证据定位到验证设施、模型、监测、fixture 或输入错误，写明位置和修复动作。
- `inconclusive`：证据不足，保留原 FAIL，写明缺少的观察和下一步取证动作。未复现或先遇到其他错误时，如实记录本次结果。

判为 `rtl` 时，原 CASE 必须已有本节点、同一判据下经核实的波形观察，否则需提交本次复跑的 `waveform_evidence`。`ReviewUTCase(action="reproduce", nodeid=...)` 新复跑返回的 `original_rtl_requirement` 或 `original_rtl_lemma` 标明可沿用的原件判据；用 `replay_wave` 取得复跑实际值。两轮的信号值和时间点不能混用。

两个复核流程均可在本例节点下这样引用本次复跑的窗口。按 `guide_doc/ut_waveform.md` 选择覆盖触发前态、采样沿和首错后果的信号与时间范围，`at_time` 设为关键观察时刻。

```yaml
waveform_evidence:
  - observation_id: <本例 replay_wave 返回的 observation_id>
    analysis: 第二次有效出队时输出仍为第一条数据，读指针没有前进
```

以下 FIFO 示例仅说明写法。实际记录使用本例完整 nodeid 和工具返回的运行路径；不要照抄示例中的 `toy-*` 或 `fix-example`。

````markdown

# BUG-001-CASE-001 Queue 问题复核记录

**BUG-001-CASE-001** · [原缺陷报告](report.md)

旧 DUT 重跑后，第二次出队仍报同一首错。按 FIFO 规格，两次成功入队的数据依次是 `0x31`、`0x52`，模型也按这个顺序比较。测试应在 `out_valid && out_ready` 的上升沿比较 `out_data`；本次日志显示第二次比较期望 `0x52`、读到 `0x31`。尚未核对采样沿，不能区分 DUT 重发与 monitor 重采，因此保留原 FAIL，复核结论为 `inconclusive`。

```yaml
kind: review_decision
replay_run: baseline/ut_project/results/toy-replay
cases:
  testbenches/queue/tests/test_fifo.py::test_order:
    verdict: inconclusive
    same_failure: true
    first_mismatch: 第二次出队期望 0x52，实测 0x31，同原始 FAIL
    stimulus: 两次有效入队握手，随后连续允许出队
    oracle: FIFO 条款要求严格按已接受顺序交付；模型独立记账
    sampling: 在 out_valid 且 out_ready 的上升沿比较 out_data
    refs: [baseline/ut_project/testbenches/queue/tests/test_fifo.py, baseline/ut_project/docs/spec/design/Queue.md]
    next_action: 核对两次出队握手沿的 out_data、读指针和 monitor 采样时刻
```
````

仅复现时到这里结束，不建空的 `fix.md`。通过 `record_reproduction` 提交可省略 `replay_run`；独立调试中直接写记录时，填 `reproduce` 返回的实际 `run`。

若原 CASE 已核实 `Q-ORDER` 的波形，且独立来源为 `inputs/fifo.md#order`，下例展示可用于试修的本例字段。正文还须指出哪些观察来自原件、哪些来自复跑，以及如何排除采样错误。

```yaml
verdict: rtl
same_failure: true
requirement: Q-ORDER
refs: [baseline/inputs/fifo.md, baseline/ut_project/testbenches/queue/tests/test_fifo.py]
first_mismatch: 原件与复跑均在第二次有效出队比较时读到 0x31，预期为 0x52
stimulus: 顺序入队 0x31 和 0x52，随后连续两次有效出队
oracle: 独立 FIFO 规格要求先入先出，模型在第一次交付后已移除 0x31
sampling: 原轮波形中第二次握手沿前后数据均为 0x31，读指针未推进；复跑日志首错相同
next_action: 核对读指针更新条件，获准后在候选副本试修
```

## 《修复验证记录》：同目录的 `fix.md`（尝试修复时）

独立调试时，若同一选择中有 `verification` 或 `inconclusive`，只为已确认的 RTL 错误准备另一个试修工作区。在允许的 `candidate/` 路径修改后调用 `ReviewCase(action="fix")`，用返回的 `run`、`statuses` 和 `patch` 写本例 `fix.md`。以下是另一种教学情形：同例原报告已有 `waveform_evidence`，结合独立规格证实首次握手后读指针未推进，且同一首错的 `rtl` 复现已验收并获得试修授权。不得将上例未核验采样沿的结论改写成 `rtl`。

````markdown

# BUG-001-CASE-001 Queue 修复验证记录

**改了哪里：** `inputs/queue.sv:42` 的读指针更新只依赖有效出队握手。实际编译补丁中与本例相关的改动如下：

```diff
-    if (out_valid && out_ready && advance_request) rd_ptr <= rd_ptr + 1'b1;
+    if (out_valid && out_ready) rd_ptr <= rd_ptr + 1'b1;
```

| 原用例及输入条件 | 旧 DUT 实测 | 修后预期 | 重编后实测 |
|---|---|---|---|
| `testbenches/queue/tests/test_fifo.py::test_order`，两次入队后连续出队 | 第二次出队仍读到 `0x31` | 依次读到 `0x31`、`0x52` | 定向 PASS，两次比较均与独立 FIFO 一致 |
| 出队背压期间无握手 | 未测 | 读指针保持，尚未消费的条目不变 | 未测 |

**结论：** 原节点未再出现重复读，同一节点未见其他错误；背压对照未测，未执行全量回归。

```yaml
kind: review_result
nodeid: testbenches/queue/tests/test_fifo.py::test_order
outcome: targeted_pass
replay_run: baseline/ut_project/results/toy-rtl-replay
fix_run: attempts/fix-example/work/ut_project/results/toy-fix
expected: 两次有效出队按入队顺序返回 0x31、0x52，原断言保持不变
scope: 只复验原 test_order 节点；背压对照和全量回归未执行
```
````

同一 BUG 下各例都能独立阅读。即使改的是同一行，也在本例的 `fix.md` 写明，不链接共用修复记录。无需改 RTL，就在 `reproduce.md` 说清原因。编译或运行未完成时保留工具诊断，不作正式试修交付。

独立调试的 `outcome` 按本例实际结果填 `targeted_pass` 或 `still_failing`。若用 `ReviewUTCase(action="record_fix", nodeid=..., markdown=...)` 在原工程内提交，同样写明改动、修前和修后实测及未测范围，YAML 只需 `kind: review_result`、`expected` 和 `scope`；工具填入运行号、nodeid、实际结果和已编译的 diff。
