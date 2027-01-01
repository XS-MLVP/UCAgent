
# 执行、失败归因与交付

## 使用真实结果

`RunToffee()` 执行当前 DUT 的声明测试及 shared 自检。传精确 `targets`、`keyword` 或
`markers` 做定向测试，`delta` 按完整 `nodeid` 和 `seed` 分别保留结果。不同种子的 PASS 不能替代原种子的失败。用 `UTProject(action="runs")` 查看已发布的
`full_run`（已发布全量）、`latest_attempt` 和最近的定向结果。交付报告使用当前有效的全量。改动稳定后或进入全量阶段需要新证据时，
调用 `RunToffee()` 取得完整证据；适用的已有全量会返回 `reused: true`。覆盖补测可按
`guide_doc/ut_coverage.md` 的“原生覆盖补测与全量执行”可选提交批次声明。有缺口也可执行全量。引用实际 `run` 和完整 `nodeid`；中断时查看最新尝试和日志，不把中断当成已发布的全量。

需要逐次保留证据时，由工作流设置 `runtime_options.ut_preserve_runs: true`。该模式在发布新全量后保留已完成的运行目录及波形，并拒绝 `refresh=true`。如需重新取得全量，请使用新工作区。结果索引仍正常更新，历史证据按原始运行编号引用。未启用时沿用常规清理策略。

`error_code: UT_RUN_ERROR` 不带新 `run`。先读 `error`，按提示核对工程、输入和测试选择；运行环境不可用时请操作者修复后重试。复用全量时，若 `error` 以 `RUN_EVIDENCE_MISMATCH` 开头，核对原全量的 `receipt.json`、`cases.json` 和 `manifest.json`。新执行因证据冲突、收集失败或输入变化等返回 `RUN_INCOMPLETE` 时，按返回的 `run` 查看 `attempt.json` 和实际生成的日志，该次尝试没有已发布回执。保留原件；查清冲突后用 `RunToffee(refresh=true)` 重新取全量，不传筛选条件或 `coverage_batch`。

每次实际执行的结果保存在新的 `results/<run-id>/`：cases.json 保留精确 nodeid 和 setup/call/
teardown，manifest.json 列真实覆盖产物。总日志、JUnit 和覆盖网页供排查，验收使用
实际用例结果、覆盖数据和引用的波形。完整跑完且有 FAIL 的全量仍会发布，报告保留失败。
`RunToffee` 在 `coverage_reports` 中返回实际生成的覆盖报告路径，例如 `functional`、`html`、`vendor_html` 或 `native_viewers`。完成写入并归属本节点的波形才记入 `cases.json`，按 `guide_doc/ut_waveform.md` 查询。
`uncertain` 最多列出 12 个证据不足的节点及原因。`uncertain_total` 给出总数，完整明细见同轮 `cases.json`。

分批运行时，`Check` 列出当前场景，`missing_cells` 指出其中尚未比较的必验项。按 `guide_doc/ut_contracts.md` 核对 `ut_check` 的矩阵 id，在 `cases.json` 对应节点的 `phases.call.comparisons` 查看结果。同一场景可由多个节点共同完成。矩阵项有结果不代表该项的所有输入都比较过。

独立向量用参数化节点隔离，依赖前态的多笔事务作为一条序列验证。`ut_check` 失配时让当前节点立即失败，保留首错；其他节点继续执行。核对该节点首错前实际比较到哪一笔，首错挡住的独立检查另建节点补测，所需前序在该节点重建。不要捕获异常后继续用失步状态比较，也不要只抛出循环中的 `first_error`。

按 `guide_doc/ut_environment.md` 用独立预期或事件前基准值 `pre` 检查。`expected = obs` 仍是同一观察，`ok = obs == obs` 再传 `condition=ok` 仍是自比。遇到 `UT_TEST_WEAK_ASSERTION`、`*_VACUOUS` 或摘要 `weak_assertions`，按文件和行号修复断言；被拦截节点的 PASS 不计入矩阵或契约。`UT_TEST_SWALLOWED_FAILURE` 表示用例捕获了失败的 `ut_check` 或 `ut_contract_check` 却正常返回，应保留并抛出原始失败。修复测试后复跑，不能把断言写法问题归为 RTL 缺陷。

参数化用例按精确 nodeid 核对实际执行的分支；源码检查仍要求修复其他分支中的弱断言。`phases.call.invalid_checks` 表示参数无效，例如比较同一个可变对象或用计数代替布尔条件。此类调用不计入已比较进度，也不算契约失配；真实比较失败仍保留 FAIL。

`all([])` 恒真；样本个数由运行时决定时，先检查非空或预期长度。对 `assertion_warnings` 提示的未守卫 `all(...)`、`len(set(...)) == 1` 和 `first_error` 逐项复核。`RunToffee()` 复用全量前会复核功能用例的 PASS，发现阻断性弱断言时重新执行。

在 `cases.json` 的出错阶段查 `captured_diagnostics`，可看到该阶段捕获的 stdout、stderr 和日志。`original_chars`、`retained_chars`、`truncated` 表明该段是否截断，`omitted_sections`、`omitted_chars` 表明另有多少段和字符被省略。引用首错时写明看到的内容及缺口；日志中的预期值、完成提示或种子声明不能替代独立比较和观察。成功用例也可能有日志，没有输出不能推出没有行为。

| 判定 | 处置 |
|---|---|
| PASS | 本用例按当前判据通过，不等于所有行为均已证明 |
| FAIL | 核对 call 首错、输入合法性、采样和独立判据；只有满足下文证据要求才能归因为 RTL |
| ERROR | 先修复 setup 或 teardown。若 call 也失败，分别保留首错及清理诊断，修复设施后复跑原节点，再核对是否仍有 FAIL |
| XPASS | 核对预期失败标记和真实断言，修正后复验；交付前须消除意外通过 |
| XFAIL / SKIP | 对照测试标记和同轮 `junit.xml`、日志查明原因；不能计为功能 PASS，缺失的必验场景仍须补测 |
| UNCERTAIN | 用例真实执行且检查通过，但依据不足；不计 PASS，通常仍返回退出码 0 |
| INCOMPLETE | 运行阶段不完整，不能导出 CASE 或改标 UNCERTAIN；检查 `RUN_INCOMPLETE` 诊断，修复后重跑至各阶段完整 |
| 运行中断 | 从 `latest_attempt` 和日志定位；中断的尝试不能替代当前可用的全量运行 |

需要 UNCERTAIN 时使用 `@pytest.mark.uncertain(reason="...", reference="...")`；
真实断言失败和清理错误仍优先成为 FAIL/ERROR。不可观察或未运行的范围留在规格中，
不制造一个 UNCERTAIN 用例代替验证。

## 在 `docs/bugs/open/` 写给接手者的缺陷报告

从当前运行记录中的失败清单逐个核对，保留参数化后完整的 nodeid 和实际阶段。接手者只读
Markdown 正文就应能了解复现条件、指出首错、决定谁做什么。提交时附 `kind: issue` YAML
绑定证据，正式 `report.md` 不含机器关联块。一句“详见日志”、一张汇总表或一大段 YAML 都不能代替分析。

正式 CASE 报告以 `docs/bugs/issue_template.md` 为版式标准：一个文题、四项题录（项目/版本、主题、依据、报告状态）、十三个编号章节。沿用 KMH-V2 的概述、字段摘要、架构、正常语义、RTL、触发、意图边界、影响、根因、修复与对比的顺序，最后列结论和参考。保留摘要七行原名和次序；适用性受限时写明原因，不删节、改名或将正文折叠到验证附录。第 11 节把修前实测、修后预期与修后实测分列。第 13 节由工具添加本例日志和原波形的链接（有才附）。正文的本地链接只指向本目录内实际交付的文件；工程里的规格、源码和原运行记录用路径或编号引用，不写跨目录链接。

**从设计人员的第一步写起。** 对 DUT 功能失败，先给出模块/实例、输入端口及配置、事件的有效条件、预期与实测的输出。贴出受验 RTL 中决定这个结果的几行（工程相对路径和行号，标清当前实现或候选修法），用本笔具体数值解释判断为何走错。用带单位的波形时间区分组合误判、寄存器采样与顶层后果；列一次层次前缀，数组索引、lane、packed 字段写全。没有 ready 的事件口不能写成握手；接口激励不证明片外/上层事务也实际发生。黑盒、信号没有导出或仿真前失败时，交代证据止于哪里，不强行编造内部代码。复跑命令、nodeid、日志放在硬件经过之后。

| 正文要回答的问题 | 写到什么程度 |
|---|---|
| 怎样复现这个节点？ | 给出 run、构建/配置原件、精确选择、有关种子、合法前态和触发步骤。区分原始失败、实际重现和待做实验。 |
| 为什么期望是这个值？ | 指向独立合同的具体条款/要求和适用前提；说明按什么输入、在哪个事件、怎样推出 expected。依据待确认就写缺哪条。 |
| 第一处偏差在哪里？ | 对到具体 phase、断言/事务、采样事件、字段及 expected→observed；链接同 run 的原始诊断。多阶段报错分开写。调用未到达、值未记录或日志截断时写明，不倒推 DUT 输出。 |
| 谁受影响，现有证据排除了什么？ | 给出已观察的用例/行为和相邻对照；区分事实、仍可能的解释、没有测到的配置/边界。没有做过对照就说没有。 |
| 现在如何处理，怎样才可关闭？ | 保留 raw 判定，说明 open 状态和分类依据；列出验证侧可做的下一实验，以及设计/接口侧在什么条件下需提供什么。给出原节点和邻近控制的复验标准；做过才引用新 run 和结果。 |

**一例一档。** 当前运行记录中的 `FAIL`、`ERROR` 或 `XPASS` 节点（含参数化及设施自检）逐例核对；交付时保留每个失败节点的 `docs/bugs/open/BUG-001-CASE-001-具体症状/report.md`。`nodeids` 只列该节点，一个节点挂多个场景仍只有一档。目录名中 BUG、CASE 编号各用至少两位十进制数字，描述非空、不带空白。编号按 DUT 工程管理，分配前查 open/closed。同一 CASE 的复现和试修留在原目录；不能改绑原 run，也不能用前一轮波形分析当前失败。设施错误须修复复验，建立 CASE 不替代修复。

**`BUG` 编号拆分与归并原则（避免过度粗归并）：**

- **应独立分配 `BUG-xxx`**：不同独立子模块 / RTL 责任位置（即使症状文字相似）、不同核心业务操作 / 通道 / 状态机制，或不同失效模式（如零值编码错、溢出标志丢失、舍入偏差、陈旧状态复用、复位沿错误）必须各自编号；不要用笼统的“某族边界/异常缺失”把多处独立缺陷压进同一个 `BUG-001`。
- **可共用同一 `BUG-xxx`**：仅同一责任位置与同一失效机制在不同参数、长度、重复触发或复测阶段下的复现共享 `BUG` 号，例如短背压和长背压触发同一顺序交付错误，分别用 `BUG-001-CASE-001-短背压后第二条重复/`、`BUG-001-CASE-002-长背压后第二条重复/`。
- **未确认时宁拆勿并**：`unconfirmed` 阶段尚未证实同源时，按“子模块/操作 × 失效模式”独立编号；若后续波形或源码证实同源，可在可选 RCA（`docs/bugs/<DUT>-root-causes.md`）中关联，不要提前合并 `BUG` 号丢失缺陷维度。

每份 CASE 的合法输入、首错、独立判据、波形或缺口和复验结果各写各的；分组不是根因裁定，`classification` 仍只表达证据确信度（`rtl`、`verification`、`unconfirmed`、`out-of-domain`、`ruled-out`）。静态候选另在 `docs/reviews/<DUT>-static-review.md` 维护。

**有根据才给修复建议。** 说明被打破的不变量、候选责任位置、为什么这一改动会改变本例首错，以及哪项观察足以推翻建议。另给一个必须保持正确的相邻输入，防止粗粒度屏蔽把用例变绿。接口合同待定或尚未区分 DUT/monitor 时，明确请谁提供哪个版本的字段定义、或做哪个最小对照；不要求猜改法。把“修前已观察 / 修后应见 / 修后实测（或未复验）”分开写。

`selftest` 失败属于验证设施问题，须修复并复验通过，不能标成 RTL 缺陷或仅靠登记 CASE 交付。
分类取 `rtl`、`verification`、`unconfirmed`、`out-of-domain` 或 `ruled-out`；没有足够
证据时保留原失败和 `unconfirmed`。`rtl` 选择一项判据：场景对应的 confirmed `requirement`，或该节点实际违反的适用引理 `checkpoint`。例如 `checkpoint: CK-COUNT` 要求该 CK 的 `planned` 单元在本节点 `ut_check` 记录 FAIL。说明具体目标、合法激励、引理前提与例外排除依据；同节点其他比较失败不算。
按 `guide_doc/ut_waveform.md` 为**每个**失败节点引用同 run、同 DUT 的
原始波形、关键事件的窗口、时间与信号取值及分析。发布工具自动在报告里添加定位链接，保留核对过的信号、窗口和游标，不手写查看链接。setup/teardown 设施错误不能分类为 RTL；已知验证
错误必须修复并复验。复验记录不改原始判定、也不自动关闭。操作者确认关闭时保留整例原件，
将整个 CASE 目录移到 `docs/bugs/closed/`；历史 closed 不抵当前失败。

## 完整提交示例：短背压后重复读到第一条

以下是玩具 Queue 的**教学算例**。路径、诊断和取值是为说明写法而设，不是任何工程的
运行证据。发布路径为 `docs/bugs/open/BUG-001-CASE-001-短背压后第二条重复/report.md`。本例只有比较器诊断，没有独立引脚观察，故保留 `unconfirmed`。

````markdown

# BUG-001-CASE-001 · Queue：短背压解除后，比较器把第二次出队读成了第一条

**项目/版本**：Queue 教学样例，构建见 `toy-queue`。

**主题**：短背压后第二笔比较得到第一笔数据。

**依据**：FIFO 接口约定及本例 call 诊断。

**报告状态**：FAIL / open / unconfirmed；未修复。

## 1. Bug 概述

消费者应依次收到两条不同的数据，本用例在第二条报错。当前只能确认比较器看到了重复值，还不能判定是 DUT 重发还是 monitor 重采。

## 2. 问题摘要

| 项目 | 内容 |
|---|---|
| 模块 | Queue 出队端口与对应 monitor |
| 触发条件 | 依次入队 A、B，背压一拍后连续允许出队 |
| 直接错误 | 第二次比较期望 0x52，实际样本为 0x31 |
| 受影响机制 | FIFO 顺序交付或采样 |
| 最终现象 | 第二项不能验收 |
| Bug 类型 | 未确认 |
| 修复原则 | 先区分 DUT 重发与 monitor 重采 |

## 3. 相关硬件架构

Queue 接收生产者的 `in_data`，消费者在出队端握手时接收 `out_data`。monitor 应只记录交易成立的沿。

## 4. 正常行为与规范依据

原件在 `results/toy-queue/`，其中 `cases.json` 保留原失败，回执和 `manifest.json`
定位测试选择、源码和构建。从空队列开始，禁止出队时按握手依次送入 A、B；保持背压一拍后，连续允许两次出队。
中途无复位。`docs/spec/design/Queue.md` 中的 Q-ORDER 引用 `inputs/queue-interface.md#fifo`：
只在握手沿消费，已接受项恰好按顺序返回。因此第二次有效出队的预期是输入历史里的 B，
不是根据 DUT 的读指针猜下一个数。定向复现选择如下；尚未执行独立复跑：

```text
RunToffee(targets=["testbenches/queue/tests/test_response.py::test_resume[stall-1]"], seed=17)
```

## 5. 当前 RTL 行为

无本例独立引脚观察，当前不能定位读指针或数据选择逻辑，不能将比较器的值当作引脚值。

## 6. 缺陷触发过程

`testbenches/queue/tests/test_response.py::test_resume[stall-1]` — **FAIL / call**。
入队 A=0x31、B=0x52，背压一拍。cases 的该节点 call 诊断记下第一次比较 0x31 相等，
首错是 `pop #2: expected=0x52 observed=0x31`。第二条触发断言后用例停止；后续是否
还能读到 0x52 没有观察。验证侧先用此最短历史核对恢复后的两个握手沿。

## 7. 设计意图与边界

背压期间保持首条合法；在它被接受后，不能将它作为第二条再次消费。本例不覆盖长背压及复位。

## 8. 故障传播与影响

若端口真的重复，消费者会把 A 处理两次，B 没有在约定的第二次握手交付；当前证据只到比较器。不能由这例推断最终丢数，或断言长背压的根因相同。

## 9. 根因分析

DUT 重发与 monitor 重采都能解释当前日志。须对齐本例两个出队握手沿的 `out_data` 与 monitor 样本才可区分。

## 10. 修复建议

暂无可确认的 RTL 改动。若引脚为 A、B 而 monitor 记录 A、A，应修采样；若引脚本身为 A、A，再核对条目选择。

## 11. 修复前后行为对比

| 条件 | 修前实测 | 修后预期 | 修后实测 |
|---|---|---|---|
| 短背压 | 比较器 A、A | 两次握手交付 A、B | 未复验 |
| 无背压 | 本记录未测 | 仍按序交付 | 未复验 |

## 12. 结论

保留原失败，暂不申请 RTL 修改；同组长背压 CASE 须独立复验。

## 13. 参考信息

运行 `toy-queue`，seed 17；精确节点见第 6 节。本轮未取得该节点的独立波形，下一步应采集该节点的出队窗口。

## 机器关联

```yaml
kind: issue
run: results/toy-queue
nodeids:
  - testbenches/queue/tests/test_response.py::test_resume[stall-1]
classification: unconfirmed
requirement: Q-ORDER
evidence: stall-1 的 call 诊断在第二次比较首次偏离，期望 0x52，比较器读到 0x31；尚无独立引脚采样
next_action: 验证侧对齐本节点两个出队握手与 monitor 样本，以区分重发与重采
```
````

新工程可从 `docs/bugs/issue_template.md` 起稿；已登记工程也可直接按上例维护，无需重新建骨架。

首次调用 `UTProject(action="export_case", report="docs/bugs/open/BUG-001-CASE-001-短背压后第二条重复/report.md", markdown=...)`，把上例这种完整 Markdown（含 `kind: issue`）传入 `markdown`，不要先建目标目录或写 `report.md`。正式 `docs/bugs/open/`、`docs/bugs/closed/` 中的材料通过专用工具发布和复核；通用文件工具拒绝修改或清空原件。只传 `report` 可复核已发布的材料，不重写。给设计直接发送返回的 CASE 目录：`report.md` 链接本例 `original.log` 和原波形（如有）。波形未登记、已缺失、已采集但未分析、来自其他运行或不适用，须分别说明；不拿日志代替采样沿。机器回执只留在工程 `results/`。

`UTProject(action="summary")` 在 `docs/Report.md` 逐例链接在册报告，例如 `[BUG-001-CASE-001：短背压后第二条重复](bugs/open/BUG-001-CASE-001-短背压后第二条重复/report.md)`。无需手工再维护失败清单。若任务启用了后续处理，按 `guide_doc/ut_bug_review.md` 使用 `ReviewUTCase` 把验收后的记录追加到本例目录。已存在的历史报告和交付不得覆盖；若工具提示归属冲突，请操作者裁定。

## 可选的跨 CASE 联合分析（RCA）

每份 CASE 都要能独立阅读、复现与复验，保留第 9–11 节的本例分析和不确定性。有值得联合排查的线索时，可在 `docs/bugs/<DUT>-root-causes.md` 补充假设。只引用当前全量已发布的开放功能 FAIL（`rtl` 或 `unconfirmed`），每条假设至少关联两个不同 CASE。`id` 使用唯一的 `RCA-` 编号。`evidence` 写支持与冲突证据或证据边界，`next_action` 给出区分其他解释的实验。

以下是假设 Queue 另有一个长背压失败时的完整附录：

~~~markdown

# Queue 跨例排查假设

```yaml
kind: rca
dut: Queue
run: results/toy-queue
hypotheses:
  - id: RCA-REPEAT
    related_cases: [BUG-001-CASE-001, BUG-001-CASE-002]
    hypothesis: 背压解除后 monitor 可能重复消费了同一次出队。
    evidence: 短、长背压两例第二次都读到第一笔值；尚缺独立引脚观察，不能排除 DUT 重发。
    next_action: 分别对齐两次出队握手的引脚和 monitor 样本；若引脚已重复，转查读指针。
```
~~~

假设可以拆分或撤销，不改变逐例判定、验证进度和复验状态，也不据此统计独立缺陷。无联合线索无需建文件。`summary` 会提示并略过过期或无效的关联；更新附录后重新汇总即可。

## 生成交付报告

`docs/Report.md` 是交付入口，`docs/delivery-summary.json` 保存机器摘要。首次由 `UTProject(action="scaffold")` 从模板创建报告骨架，调用 `UTProject(action="summary")` 根据当前有效全量生成完整章节和链接。不要手写或改写报告里的统计、状态和结构化结论；补充必要事实时维护对应规格、审阅或逐例问题记录，再重新汇总。从报告出发，`bugs/open/` 指向逐例分析，`../results/` 指向同轮证据。

FG / FC / CK 主表每个 CK 一行，展开看场景、必验项及实际比较节点。`progress` 按本轮有原生比较的唯一矩阵 id 数除以 `planned` 总数；同一项重复执行只计一次，有 FAIL 就保留 FAIL。缺比较记为 `MISSING`；没有计划项时进度显示 `—`。Toffee 列链接同轮覆盖报告，`unhit` 表示该关联没有有效命中。

每层的计划单元数等于 `PASS + FAIL + UNCERTAIN + MISSING`。同一单元有多个结果时，`FAIL` 优先于 `UNCERTAIN`，后者优先于 `PASS`。`UNCERTAIN` 计入已比较进度，不计为通过。若 `specification_issues` 列出依据升格或映射缺口，按 `guide_doc/ut_contracts.md` 复核；已有失败仍保留。

只有 `na` 或 `out-of-domain` 的 CK 显示 `EXCLUDED`。实际比较失败优先；依据或比较未确认记 `UNCERTAIN`，缺比较、缺必需覆盖或仍有 `gap` 记 `INCOMPLETE`。引理 CK 另以 `MISSING` 标明缺实测比较，`DEFERRED` 表示跨层移交。`lemma_results` 按适用目标汇总各 CK，不增加功能需求数。若同一场景的原生功能用例在正文失败，却没有失败的矩阵单元，相关 CK 不能仅凭其他比较通过就判 PASS。按 `checkpoints_for_review` 查看表中链接和 `unmapped_failures`，核对逐笔判据及复现条件。场景关联只提示复核，不把该失败归给任一单元。

核对失败清单：每个失败都能按 run/nodeid 找到问题正文，反向也能回到该节点的真实阶段
和诊断。未归因、未执行和出域的项如实列出；未归因失败不因汇总或合并而消失。失败节点
数、问题文档数和独立根因数不是同一个数。引用 `summary` 的 `case_counts`，分别核对全体 `all`、功能候选 `functional` 和设施自检 `selftest`；
一个 case 可对应多个场景，不按场景行数累计通过。合同里的 stimulus/expected/oracle/
completion、标签和 call 通过不能证明已实际比较或逐条结清；请求与声明的种子不证明原生
种子生效。功能覆盖命中不能代替此类证明，first/last metadata 也不是完整的逐例归因。

生成区的“验证范围与证据缺口”单列 active 场景下的 `gap` 和缺少本轮 `ut_check` 比较的 `planned` 单元；“Bug 与逐例问题记录”单列与正式 full 同源、同构建、同种子的定向 FAIL 冲突。
这两类内容使交付状态不能为 PASS：先补足必验缺口或按提示取得覆盖同一选择的新
full，再重新 summary。定向结果不并入 full 计数，也不能替代全量选择；无关的定向 PASS 不
要求重跑全量。

如果需要补充 Queue 的失败范围，分别更新验证规格中的场景、`docs/bugs/open/` 中的逐例报告和当前审阅，再调用 `UTProject(action="summary")`。不要在 `docs/Report.md` 另写手工统计或平行的失败清单。

下面是另一份**合成输入**的完整交付入口：Block 的一个用例通过，但 R1 仅有推断依据，且缺少功能覆盖报告，
所以整体验收仍是 INCOMPLETE。生成区由 `summary` 写入，不是待填写的模板。这里的路径和数据是合成示例，实际任务应跟随本次工具生成的链接。

````markdown

# Block 单元验证报告

<!-- toffee-ut-summary:start -->

## ToffeeUT 验证结果

**交付状态：INCOMPLETE**

- 本轮运行：[results/synthetic](../results/synthetic)
- 全量选择：true；请求种子：17
- 工作区说明：[README.md](../../README.md)
- 机器摘要：[delivery-summary.json](delivery-summary.json)

用例按 pytest 精确节点 ID 统计。功能候选的筛选标签不证明已实现或已检查。退出码为 0、覆盖点命中或流程完成都不代表 DUT 硬件验收通过。

| 用例范围 | 总数 | 原始结果 |
|---|---:|---|
| 全部用例 | 1 | PASS: 1 |
| 功能候选 | 1 | PASS: 1 |
| 设施自检 | 0 | — |

### FG / FC / CK 验证进度

FG：1；FC：1；CK：1 （UNCERTAIN: 1）。

**已比较：1 / 1 个计划项（100.00%）** · PASS: 1。每个矩阵项只计一次，失败项仍计入。

| FG | FC / 引理对象 | CK | 检查内容 | 已比较 / 计划 | 结果 | Toffee 覆盖 | 失败 CASE |
|---|---|---|---|---:|---|---|---|
| G1 | R1 | C1 | Compare with input | 1 / 1 | UNCERTAIN | — | — |

<details><summary>C1 · PASS: 1</summary>

| 场景 | 矩阵项 | 检查内容 | 计划状态 | 比较结果 |
|---|---|---|---|---|
| S1 | M1 | identity | planned | [C1](#case-1): PASS |

</details>

### 验证范围与证据缺口

- 依据未确认的需求: R1

Toffee 功能覆盖率：—。覆盖检查达标：false。原生覆盖是否必需：false；审阅状态：not&#95;required。

| 原生指标 | 采集状态 | 命中 / 总数 | 零命中点 | 原始覆盖率 | 有效覆盖率 | 有依据排除 | 可选缺口 | 目标 |
|---|---|---:|---:|---:|---:|---:|---:|---|
| 行覆盖 | not&#95;collected | 0 / 0 | 0 | — | — | 0 | 0 | — |
| 分支覆盖 | not&#95;collected | 0 / 0 | 0 | — | — | 0 | 0 | — |
| 翻转覆盖 | not&#95;collected | 0 / 0 | 0 | — | — | 0 | 0 | — |

### 场景与用例追溯

每行对应一个计划合同。关联项是带场景标签且 call 阶段通过或失败的非自检用例，并不证明 DUT 已原生执行或检查了每个字段。原始用例结果不等于需求结论，同一用例可关联多个场景。

维护中的合同：[设计规格](spec/design/Block.md)；[验证计划](spec/verification/Block.md)；[人工审阅](reviews)。

| 场景 | 需求 / 依据 | 来源 | 范围 / 原因 | call 阶段用例 | 原始结果 |
|---|---|---|---|---|---|
| S1 | R1 / inferred | [inputs/interface.md&#35;identity](../../inputs/interface.md#identity) | active | [C1](#case-1) | PASS: 1 |

### Bug 与逐例问题记录

失败用例数：0；本轮问题记录数：0。

### 逐例运行详情

按精确 nodeid 在 [cases.json](../results/synthetic/cases.json) 中查看完整阶段字段、采集文本和截断计数。场景标签引用上方计划合同。本轮回执不证明实现状态、判据独立性、激励已接受或逐 UID 义务已完成。采集消息不会被解析为比较、完成状态或有效种子证据。波形链接也不证明波形已分析或文件仍可用。

<a id="case-1"></a>

<details><summary>C1 · PASS · testbenches/block/tests/test&#95;contract.py::test&#95;value&#91;param&#93;</summary>

- 设施自检：false；角色：api；场景标签：S1
- 声明的原生种子：17；回执未证明实际生效的原生种子。
- 原生 DUT：class: DUTBlock; source: /work/ut&#95;project/dut/Block/&#95;&#95;init&#95;&#95;.py；匹配的构建 ID：synthetic-build

| 阶段 | 结果 | 耗时（秒） | wasxfail |
|---|---|---:|---|
| setup | passed | 0.01 | not recorded |
| call | passed | 0.01 | not recorded |
| teardown | passed | 0.01 | not recorded |

**call 阶段运行时采集诊断，不构成独立证明：**保留 1 个片段；省略片段数：0；省略字符数：0。
首个片段（Captured stdout call；保留/原始字符数：13/13；采集时截断：false）：runtime note<br>

</details>

### 运行来源与原始产物

- 记录的运行环境：python: /runtime/bin/python; toffee&#95;version: synthetic
- 记录的用例选择：keyword: ; markers: ; targets: testbenches/block/tests
- 记录的退出码：0（不是硬件验收结论）
- 源码映射身份：files: 3; sha256: synthetic-source-map-digest

回执和清单保留源码哈希与构建身份。请求种子或声明种子相同，不能证明不同版本的原生激励完全相同。

- [results/synthetic/cases.json](../results/synthetic/cases.json)
- [results/synthetic/manifest.json](../results/synthetic/manifest.json)
- [results/synthetic/receipt.json](../results/synthetic/receipt.json)
- [results/synthetic/stdout.log](../results/synthetic/stdout.log)

<!-- toffee-ut-summary:end -->
````

最后核对生成结果的运行、范围、失败与覆盖缺口，再调用 `Check` 和 `Complete`。生成内容
与当前证据不符时核对原件、问题关联并重新调用 `summary`。允许交付报告，不等于 DUT
通过或根因确认；原任务要求硬件通过而尚未达到时，明确报告未达成。

## 工作流指定的定向节点

工作流要求录制时，请为全量和定向运行都保留默认的 `waveforms=true`。如果重新执行全量，需用最新结果重新取得定向运行和波形观察。

当操作者设置 `runtime_options.ut_target_nodes` 时，工作流仍可用 `RunToffee()` 取得全量。定向执行必须按登记顺序传入所有精确节点名，不得附加关键字或标记过滤。选错时工具会在运行前拒绝并给出允许的选择。未设置时沿用常规选项。即使更早的定向记录仍然保留，比较也只采用成功发布且选择与登记一致的运行。
