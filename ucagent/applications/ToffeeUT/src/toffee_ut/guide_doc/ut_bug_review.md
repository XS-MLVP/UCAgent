
# 复现和修复：怎么做，怎么记

## 在长期工程中复核或试修

在 `toffee-ut:review` 的 `reproduce_cases`、`toffee-ut:fix` 的 `verify_candidate_cases` 或 `toffee-ut:ut` 的 `follow_up_failed_cases` 阶段，先调用 `ReviewUTCase(action="list")`。后续操作使用返回的完整 `nodeid`（含参数 ID）。按可用证据复核或试修，由工具准备副本。

独立复核列出的 `docs/bugs/closed/` 档案仅供读取原件，不再复跑或追加记录。

沿用原报告目录的 `BUG-<编号>-CASE-<编号>-<描述>`，在 `report.md` 同目录使用 `reproduce.md` 或 `fix.md`。标题使用 `list` 返回的 `reproduce_title` 或 `fix_title`，标题前后各留一行空行。录入前可把草稿交给 `ReviewUTCase(action="check_format", document="reproduce" 或 "fix", nodeid=..., markdown=...)`，由工具返回应使用的路径和标题。录入、发布以及阶段验收仍会检查实际记录。

1. **原版复核**：`toffee-ut:review` 或单元测试后续阶段复用已验收的复现；其余调用 `reproduce` 用原 DUT、原测试、原种子复跑。查看本例原诊断和实际结果，用 `record_reproduction` 提交 Markdown。`refs` 从返回的 `review_root` 起算，如 `baseline/ut_project/...`；`replay_run` 由工具填写。调用 `publish_reproduction` 交付。
2. **授权试修**：`toffee-ut:fix` 直接使用已验收的同一 RTL 首错复现；单元测试后续阶段先完成原版复核再继续。须具备可核验原构建配方及种子证据。调用 `prepare_fix` 取得 `candidate_directory` 和 `editable_rtl`；先读候选文件，再用 `edit_rtl` 指定 `source`、唯一的 `old` 与 `new`。调用 `fix` 按原配方重编并复验原用例，完成后用 `record_fix` 提交预期与未测范围。工具附实际 diff。缺构建记录或运行未完成时保留诊断。
3. **发布**：`publish` 验收试修，也可只发布复核。记录追加到 `list` 中 `report.md` 所在目录。仅复现新增 `reproduce.md`、`reproduce.log`；试修验收后追加 `fix.md`、`fix.log` 和 `candidate.diff`。只链接本例交付文件，不链接临时副本或其他 CASE。原版报告、波形、运行文件不改；流程 YAML 不交付。不同的已有记录不能覆盖。

仅在 `toffee-ut:review` 或 `toffee-ut:ut` 的复核阶段重放原版波形；`toffee-ut:fix` 使用已验收的复现。复核时，若执行副本中的本次复跑波形可用，用 `ReviewUTCase(action="replay_wave", nodeid=..., wave={...})` 读取。`wave` 使用 `WaveInfo` 的信号和窗口参数（不填 `nodeid`、`test_case_name` 或 `run`）。引用观察时，在 YAML 的本例字段下填 `waveform_evidence` 列表：写 `nodeid`、返回的 `waveform` 和 `signal_groups`、所选事件的 `at_time` 和全部 `values`（位串加引号），再用 `analysis` 解释它们与独立要求的关系。判断边沿要看沿前沿后的值。只查日志时，分别写代码定义的采样方式、实际首错及本次未核对采样沿的限制。

GSim 试修只可编辑原构建记录绑定、且列在 `editable_rtl` 中的单一 `.fir` 输入。原 DUT 不支持录制时，明确标出缺失的观察，不能用推测补写波形证据。

## 独立调试任务 `bug_review`

`toffee-ut:bug_review` 在已准备的独立工作区运行。`handoff/<原 run-id>/<CASE>/` 保存单元测试初判；`baseline/` 是原版复现副本。先调用 `ReviewCase(action="reproduce")`，再把以下复核记录写到 `handoff/` 内各自报告旁。这个工作流不提供复跑波形查询；只引用来源明确的已有观察，日志不足以证明本轮采样沿。

在原报告旁保存记录后，用 `ReviewCase(action="check_format", nodeid=..., document="reproduce" 或 "fix")` 检查。两个标题分别为 `# <BUG 编号>-<CASE 编号> <模块> 问题复核记录` 和 `# <BUG 编号>-<CASE 编号> <模块> 修复验证记录`，编号与原报告目录一致，无需带目录中的描述。格式检查只读文件，可在等待仿真结果时使用。

## 《问题复核记录》：每个 CASE 目录的 `reproduce.md`

用旧 DUT 重跑原用例后，链接 `report.md`，只补这次查清的事。两个 run 都是 FAIL，并不一定是同一个错误：要比对哪笔事务、哪个采样沿、哪个字段先错。先核对输入是否合法、模型是否按规范算预期、监视器是否在正确的沿采样，再判断问题出在哪里。用到原报告的波形时注明来自哪次运行；这次只查了日志，就写日志，不写“本次波形显示”。

下面以 FIFO 为例说明写法，不是运行结果。按实际情况填写；每例保留完整 nodeid 和自己的复核结论。没再看到原首错，就写“本次未复现”；若先遇到别的错误，写出错误位置。若两种原因仍分不清，写还需看哪根信号。不把一次通过写成“没有问题”。

````markdown

# BUG-001-CASE-001 Queue 问题复核记录

**BUG-001-CASE-001** · [原缺陷报告](report.md)

旧 DUT 重跑后，还是在第二次出队时读到第一笔数据。按 FIFO 规格，两次成功入队的数据依次是 `0x31`、`0x52`，模型也按这个顺序比较。测试按 `out_valid && out_ready` 时的上升沿比较 `out_data`；本次日志显示第二次比较期望 `0x52`、读到 `0x31`，未用复跑波形核对采样沿。还需检查第一次出队时读指针是否更新。

```yaml
kind: review_decision
replay_run: baseline/ut_project/results/toy-replay
cases:
  testbenches/queue/tests/test_fifo.py::test_order:
    verdict: rtl
    same_failure: true
    first_mismatch: 第二次出队期望 0x52，实测 0x31，同原始 FAIL
    stimulus: 两次有效入队握手，随后连续允许出队
    oracle: FIFO 条款要求严格按已接受顺序交付；模型独立记账
    sampling: 在 out_valid 且 out_ready 的上升沿比较 out_data
    refs: [baseline/ut_project/testbenches/queue/tests/test_fifo.py, baseline/ut_project/docs/spec/design/Queue.md]
    next_action: 核对首次握手的读指针使能
```
````

仅复现时到这里结束，不建空的 `fix.md`。用 `ReviewUTCase` 提交可省略 `replay_run`；用 `ReviewCase` 独立调试时，填 `reproduce` 返回的实际 `run`。

## 《修复验证记录》：同目录的 `fix.md`（尝试修复时）

只改已复现且确认为 RTL 错误的用例所涉及的 RTL。独立调试时，若同一选择中有模型错误或原因未明的用例，只为确认是 RTL 错误的用例准备另一个试修工作区。在允许的 `candidate/` 路径修改后调用 `ReviewCase(action="fix")`，用返回的 `run`、`statuses` 和 `patch` 写本例 `fix.md`。以下接续 Queue 教学示例；按本次实测替换示例值。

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
replay_run: baseline/ut_project/results/toy-replay
fix_run: attempts/fix-example/work/ut_project/results/toy-fix
expected: 两次有效出队按入队顺序返回 0x31、0x52，原断言保持不变
scope: 只复验原 test_order 节点；背压对照和全量回归未执行
```
````

同一 BUG 下各例都能独立阅读。即使改的是同一行，也在本例的 `fix.md` 写明，不链接共用修复记录。无需改 RTL，就在 `reproduce.md` 说清原因。编译或运行未完成时保留工具诊断，不作正式试修交付。

独立调试的 `outcome` 按本例实际结果填 `targeted_pass` 或 `still_failing`。若用 `ReviewUTCase(action="record_fix", nodeid=..., markdown=...)` 在原工程内提交，同样写明改动、修前和修后实测及未测范围，YAML 只需 `kind: review_result`、`expected` 和 `scope`；工具填入运行号、nodeid、实际结果和已编译的 diff。
