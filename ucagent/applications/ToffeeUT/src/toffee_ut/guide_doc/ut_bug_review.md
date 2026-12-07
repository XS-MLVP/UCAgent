
# 复现和修复：怎么做，怎么记

## 在长期工程中复核或试修

在 `review`、`fix` 或 UT 的后续阶段，先调用 `ReviewUTCase(action="list")` 查看本次要处理的 CASE。所有后续调用都用返回的完整 `nodeid`。不用自己建目录或调用 CLI。

沿用原报告目录的 `BUG-<编号>-CASE-<编号>-<描述>`，在 `report.md` 同目录使用 `reproduce.md` 或 `fix.md`。标题使用 `list` 返回的 `reproduce_title` 或 `fix_title`，标题前后各留一行空行。录入前可把草稿交给 `ReviewUTCase(action="check_format", document="reproduce" 或 "fix", nodeid=..., markdown=...)`，由工具返回应使用的路径和标题。录入、发布以及阶段验收仍会检查实际记录。

1. **原版复核**：已验收的复现直接复用。其余调用 `reproduce` 用原 DUT、原测试、原种子复跑。查看本例原诊断和复跑结果，按模板用 `record_reproduction` 提交 Markdown。`refs` 从返回的 `review_root` 起算，如 `baseline/ut_project/...`；`replay_run` 由工具填写。调用 `publish_reproduction` 交付，不建 `fix.md`。
2. **授权试修**：只处理已核验的 RTL 复现。调用 `prepare_fix` 取得 `candidate_directory` 和 `editable_rtl`；先读相关候选，再用 `edit_rtl` 指定 `source`、唯一的 `old` 与 `new`。用 `fix` 按原配方重编并复验原用例。编译并复验完成后，用 `record_fix` 提交本例预期和未测范围；工具附实际 diff，不手抄。缺构建记录或运行没完成时保留实际诊断，不填写已复验。
3. **发布**：`publish` 验收试修，也可只发布复核。记录追加到 `list` 中 `report.md` 所在目录。仅复现新增 `reproduce.md`、`reproduce.log`；试修验收后追加 `fix.md`、`fix.log` 和 `candidate.diff`。只链接本例交付文件，不链接临时副本或其他 CASE。原版报告、波形、运行文件不改；流程 YAML 不交付。不同的已有记录不能覆盖。

如果确实要说明复跑波形，先用 `ReviewUTCase(action="replay_wave", nodeid=..., wave={...})` 读取本次复跑的原波形。`wave` 使用 `WaveInfo` 的参数（不填 `test_case_name` 或 `run`）；在 YAML 的本例字段中附上 `waveform_evidence`，格式同缺陷报告。要说明某个边沿，查看沿前沿后的时钟值，不把单点电平当边沿。只查日志时，把测试代码的采样方式和日志实际证明的首错分开写；明确说本次没有用波形核对采样沿，不写“测得同一上升沿／下降沿”。

## 独立调试任务 `bug_review`

已有独立复核工作区时，`handoff/` 保存 UT 初判，`baseline/` 是原版的复现副本。使用 `ReviewCase` 和文件工具，按 CurrentTips 处理所选用例。下方的正文和字段与任务内复核共用。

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
replay_run: <复跑工具返回的 run>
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

仅复现时到这里结束，不建空的 `fix.md`。任务内提交可省略模板中的 `replay_run`；独立 Bug Review 手写文件时保留。

## 《修复验证记录》：同目录的 `fix.md`（尝试修复时）

只改已复现且确认为 RTL 错误的用例所涉及的 RTL。若同组有模型错误或原因未明的用例，另为确认是 RTL 错误的用例准备修复工作区。在 `candidate/` 修改后调用 `ReviewCase(action="fix")`，用原构建参数重新编译 DUT，再用同一种子跑原用例、模型和断言。

````markdown

# BUG-001-CASE-001 Queue 修复验证记录

**改了哪里：** <文件、行号；原来怎么算，现在怎么算。受管流程会附实际编译的 diff。>

| 原用例及输入条件 | 旧 DUT 实测 | 修后预期 | 重编后实测 |
|---|---|---|---|
| <CASE、原 nodeid、触发条件> | <第一处错误及实测值> | <原断言应见的值> | <本例 PASS 或 FAIL、首次不符处或确认通过的断言、修后日志链接> |
| <原本正确、应保持不变的对照条件> | <原实测值或未测> | <应保持的行为> | <实测值及出处；没跑就写“未测”> |

**结论：** <本例的原错误是否还在？有没有出现新错误？还有哪些输入没测？是否跑过全量回归？>

```yaml
kind: review_result
expected: <用原断言应见的信号值或事务结果>
scope: <本次跑了哪些原例和对照，还有哪些没测>
```
````

同一 BUG 下各例都能独立阅读。即使改的是同一行，也在本例的 `fix.md` 写明，不链接共用修复记录。无需改 RTL，就在 `reproduce.md` 说清原因。编译或运行未完成时保留工具诊断，不作正式试修交付。

`record_fix` 的运行号、nodeid 和实际结果由工具填入。独立调试 `bug_review` 手写文件时，还需填 `nodeid`、`outcome`（本例通过为 `targeted_pass`，仍失败为 `still_failing`）、`replay_run`、`fix_run`，并引用本次实际补丁。
