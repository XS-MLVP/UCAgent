
# 功能与原生覆盖复盘

## 覆盖组和真实检查

读取 `guide_doc/ut_contracts.md` 的需求、行为类别、结果域矩阵和场景。按当前 DUT
在已登记验证源码目录的 `coverage.py` 或同名包组织覆盖组、覆盖点、bin 及必要交叉。
小模型用 `CoverGroupDef` 和 `CoverPointDef`；复用分桶规则或建模跨拍事件时，可用
`toffee.declarative` 的覆盖类，包括 `SignalCoverGroup` 和 `TemporalCoverPoint`。

用 `UTProject(action="api", symbols=["CoverGroupDef", "CoverPointDef", "Bin.values", "CoverGroupDef.instantiate", "CoverGroup.sample", "CoverGroup.report"])` 批量查签名。若有 `coverage-guide`，只取当前需要的章节，例如 `UTProject(action="api", topic="coverage-guide", section="定义 covergroup")`。查询不产生覆盖证据。

在覆盖点或组的 `description` 中说明计数来源。按验证目标选择，并不要求为每项建立四组：

| 计数来源 | 可证明的事实 | 不能据此推断 |
|---|---|---|
| 实际激励 | 请求已驱动，或已在协议指定条件下被接受 | 计划发送就是已接受 |
| 独立预期 | 输入历史按规格应产生哪类结果 | DUT 已输出该值 |
| DUT 实测 | 同一事务的有效快照出现了什么 | 输出符合规格 |
| 比较事件 | 指定字段在该检查点实际执行了比较 | 执行过就代表比较通过 |

例如某配置应产生进位，预期为 1 而实测为 0：预期分桶计 1，实际输出分桶计 0，比较保留 FAIL。先保存快照和实际计数，再执行可能中止用例的断言。不能用预期值替代缺失输出；端口恢复后应能采样完整范围。覆盖用的窄字段投影不得传回比较器。

建模时先问：合规 DUT 能否仅靠合法激励达到全部正式目标？协议规定的错误响应可以是必测行为。规格禁止的错值、重复或漏发由比较器判错；要保留分布时，单设 `weight=0` 的诊断点及相应诊断交叉，不要求出现违例才算达标。自检时固定合法请求只改响应，再单独移除触发条件，核对激活、实测分桶和比较是否各自正确。跨拍事务依身份对齐：未发起第二笔不能记成第二笔命中，已接受却到期未返回则要检出失败。

- 覆盖点直接来自信号时，按合同用 `bind(trigger=..., fields=...)` 绑定采样相位和字段，
  将组交给 `Execution(backend, coverage=[group])`。`SignalCoverGroup` 使用 `bind(pins=..., sample=...)`，
  声明式覆盖类将 `group.runtime` 交给 `Execution`。
  `strategy="auto"` 会在原生采样不可用时回退，具体路径见同轮报告的 `sampling_backend` 和 `sampling_fallback`。
- 需要按身份匹配、计算事务延迟或按执行结果归类时，由 Monitor 捕获真实快照，在同一个消费路径完成比较和 `sample()`。
  每组使用一种采样方式。每个采样路径都要用实际运行的 bin 和独立比较核对。

例如，已确认 `busy` 是在上升沿观察的状态信号时，可以在覆盖模块定义并装配以下采样路径：

```python
from toffee import Bin, CoverGroupDef, CoverPointDef, Execution, RisingEdge


QUEUE_ACTIVITY = CoverGroupDef("activity", (
    CoverPointDef("busy", {"idle": Bin.values(0), "busy": Bin.values(1)},
                  description="[CK-QUEUE-ACTIVITY] observed busy at the rising edge"),
))


def queue_execution(backend, clock, busy):
    """Sample the DUT's busy signal on the specified rising edge."""
    group = QUEUE_ACTIVITY.instantiate("queue.activity")
    group.bind(trigger=RisingEdge(clock), fields={"busy": busy}, strategy="auto")
    return Execution(backend, coverage=[group])
```

env 进入这个 `Execution` 后，通过真实事务推进并独立比较输出。用同轮 `RunToffee` 的功能覆盖 JSON
核对 `queue.activity` 的实际采样和 bin 计数。自检辅助组用 `capture=False`，可以通过 `report()`
做局部断言。`selftest` 的 fixture、用例和清理期间暂停受管功能采样；不要把自检与真实 DUT 的功能命中合算。
复核同轮汇总中正式组的命中与辅助组的隔离。

每个 bin 至少要给合法激励入口、真实采样沿和比较器/断言。功能 bin 的 reached、
场景标记、实际字段 checked 是三个不同的证据层级，不能互相替代。自检里反转预期
或输入映射的错误控制须在承诺的比较点失败，而不是仅 setup error。环境和 DUT 构建
要与本轮运行记录关联。

只在对应覆盖点或交叉的 `description` 字面量开头声明关联，例如 `[CK-SUM, CK-CARRY] 已接受请求的操作数顺序`。方括号后用空格分隔说明。一个 CK 可关联多项，多个 CK 可共享一个点，无需重复填写 FG、FC 或测试名。只关联某个普通 bin 时，在点上写 `[CK-IDLE=idle, CK-BUSY=busy] 实测状态`。当设计规格在 `hazards` 声明了 active 项且其关联到已确认的 `planned` 矩阵行（经矩阵行、场景或检查点任一引用）时，也须在对应覆盖点或交叉的 `description` 开头显式声明 `[HZ-...]`（不能仅靠同行 `[CK-...]` 自动替代）。声明式覆盖使用 `@coverpoint(description="[CK-QUEUE-ACTIVITY] 实测忙闲")`。组说明、类注释和正文顺带提及的 ID 不作关联。

定义阶段不要求环境已接线。集成时，核对同一个覆盖组实例是否已经绑定并登记到 `Execution`，或由手工调用或回调执行 `sample()`。跨模块路径只能看出接口时，留到实际运行核对采样字段和 bin 计数。

## 功能覆盖达标

从当前全量 `RunToffee` 结果取 `coverage_reports.functional`，或优先用 `CoverageInfo(metric="functional", view="groups" | "points" | "bins")`（支持 `group`、`item`、`only_unmet`、`offset`/`limit`，默认剥离大体积 `provenance`）分页查看未达目标的覆盖组、覆盖点/交叉与未命中 bin，避免直接用 `ReadTextFile` 整份读取 `functional-coverage.json`。
默认目标是 100%；任务另有约定时按各组和覆盖项的 `goal` 核对。缺少报告或覆盖组、未达目标、
报告采集不完整或有非法命中，都不能完成「按功能点补充测试」。综合复核和最终交付按届时最新的有效全量重查。
`ok=true` 表示查询成功。看顶层 `state=complete`、`covered=true` 判断当前全量的功能覆盖是否达标。筛选、分页不改变这个结论。`groups` 和 `points` 默认只列未达标项；即使列表为空，也要看 `missing_checkpoints`、`missing_hazards` 和 `unknown_checkpoints`（各列前 12 项，总数见对应的 `_total`）。对 `missing_hazards`，先核对 active Hazard 是否由 `planned` 或 `gap` 矩阵行承接，再核对必测项的独立命中。仅命中 CK 不能代替 Hazard 命中。
例如覆盖目标为 50%，两个 bin 仅 `idle` 命中时，组可能已达标，但 `[CK-BUSY=busy]` 仍缺命中。用 `view="bins"` 查看剩余 bin；未命中的非必测 bin 不会单独否决已达标的自定义目标。
`coverage` 和 bin 的 `count` 保留 Toffee 累计值；核对目标和必测命中时看功能用例贡献的 `case_count`。模块导入时的采样和 `selftest` 都不能补足 `at_least`。若 bin 显示 `unattributed`，或顶层为 `unattributed_hits`，将采样移到实际功能事务中再跑全量。功能用例在真实失配前的命中仍可证明到达，不能证明比较通过。
`comparison_only` 是历史对照，`partial_selection` 是定向结果。遇到 `unverified_plan`，按 `plan_error` 核对规格和矩阵。三者都不能用作当前全量达标证据。
核对 `manifest.json` 的 `functional_groups` 和报告组数。每个有独立确认依据且有 `planned` 单元的 CK 至少需要一项正式关联命中；待确认、仅有缺口或出域的 CK 保留其原有范围，不造命中。正式点或交叉需有普通 bin 达到 `at_least`，指定 bin 时只认该项。`weight=0`、仅有忽略值、默认值、未匹配值或仅设置 `goal=0` 都不能提供命中。汇总命中不能证明某个矩阵单元做过比较。
若 `artifacts` 没有 `kind: functional`、报告为空或缺组，检查正式组的登记、实际采样和 `capture` 设置。
若返回 `invalid_collection`，逐组检查 `collection_complete=false` 的采集中断和 `has_illegal=true` 的非法命中。即使百分比是 100%，也要回到原记录区分采集问题、激励越界和真实设计行为。
若有未命中的 bin，区分未驱动、未接受、未观察和未比较，再补合法激励和独立比较。若已确认的 RTL 缺陷阻止实测命中，保留 FAIL、缺口和对应节点，不用改成预期值、删 bin 或降低目标来补齐。定向复验受影响用例后，用 `RunToffee(refresh=true)`
独立执行新全量，不传筛选或 `coverage_batch`，再调用 `Check`。仅有测试 PASS、定向结果或原生行覆盖达标，都不能替代这道检查。

## 原生覆盖与不适用

用 `CoverageInfo()` 读取当前全量的原生覆盖；查询定向覆盖时传 `RunToffee` 返回的 `run`。按所选仿真器解读结果：

- **Verilator**：`line` 对行、分支的源码行段按构建和源文件投影，同一物理行取最大计数。`CoverageInfo(metric="branch")` 和 `CoverageInfo(metric="toggle")` 分别给出精确原生点。
- **VCS**：`line` 总量使用厂商累计语句统计；工具列出可唯一定位至源码行的未命中项。分支、翻转可返回累计数；`metrics.<metric>.unlocated` 是无法定位到源码的未命中数量，不能为这些项填写 selector。低于适用阈值时依据厂商报告补测，再取新全量。
- **UVS / GSim**：跳过原生行覆盖阶段。UVS 原生指标见 `RunToffee` 返回的厂商报告（如有）；GSim 不提供原生代码覆盖。两者仍按实际运行检查功能覆盖。

行覆盖关闭时，`review.state=not_required`，无需补行覆盖复盘。`RunToffee` 返回 `vendor_coverage_error`
表示可选厂商报告不可用。保留本轮实际用例判定，请操作者检查报告处理日志。修复后如需重新生成报告，调用
`RunToffee(refresh=true)` 执行新的全量。必需报告处理失败时，先让操作者修复再重跑。取消的运行不能作为本轮证据。

`metrics.line.missing_builds` 列出缺少行数据的构建；未采集时保留 `not_collected`。
使用工具返回的实际零点说明缺用例、不可达、出本层责任或观测受限的依据、承接、影响和下一实验。当前构建下不可达、配置未启用或由合同规定为常量的点，有独立依据
即可登记为 `justified`，原始计数和百分比照实保留。缺数据、缺复核和任何 `gap` 仍阻止阶段及
必需的最终覆盖验收。

## 可配置的原生覆盖阈值

`runtime_options.ut_native_coverage_thresholds` 默认使用 `default`：行覆盖 99%、分支覆盖 99%、
翻转覆盖 90%。行覆盖仍要求采集；默认分支和翻转目标只用于本轮采集到的指标。操作者可用映射替换
默认目标，例如 `{line: 95, branch: 90}`（数值范围 0 到 100）；显式设置的指标缺计数时阻止验收，
映射中未列的指标继续逐项处置缺口。设为 `null` 可取消所有比例目标，沿用逐项验收；没有比例目标时，未定位的累计缺口也须交接。启用行覆盖后，先用 `RunToffee()` 获取按本次要求采集的全量。

`CoverageInfo` 的 `metrics` 保留原始统计；`targets` 汇总各构建，显示阈值、
排除 `justified` 后的有效覆盖率、排除点数与剩余可选缺口。有效覆盖率是命中数除以采集点数减去
有依据的 `justified` 点数。全部采集点都有不适用依据时，该指标为 `not_applicable`；缺计数时
为 `not_collected`。

只把项目依据确定为非必验的未命中点登记为 `optional`，在审阅的 `source` 和逐项 `reason` 写明
依据。`optional` 留在有效覆盖率的分母中；对应指标达到阈值后可带着这些缺口交付。必验缺口、
缺合同而尚未确认的项继续记 `gap`。覆盖阈值不改变必验场景、用例结论或功能覆盖目标。

## 原生覆盖补测与全量执行

功能或原生覆盖出现缺口时，可用 `UTProject(action="lemmas", lemma_view="all")` 二次排查所有已加载层，含初筛遗漏、`static` 和主动过滤的条目。按具体 ID 展开触发和观察方法；初筛缺席不是豁免证据。若新增 `APPLIES`，按 `guide_doc/ut_contracts.md` 逐对象补 CK、矩阵及比较。每条实测引理 CK 及关联的 active hazard 都需要覆盖声明与实际命中，即使没有对应的 confirmed FC。受验规格变动后重新全量运行。

`RunToffee()` 可直接取得当前完整运行证据。覆盖未达标、审阅未完成、没有可比基线或新增节点
尚未定向运行，都不阻止全量执行。输入、seed、构建或运行环境变化，以及必需计数或运行工件缺失时，
可用该调用重新建立全量。已有满足本次请求的完整证据时，工具返回 `reused: true` 并保留原判；
只查询计数或修订审阅时直接复用。若旧运行工件损坏，保留原件，用 `RunToffee(refresh=true)` 独立执行新的全量。真实 `FAIL` 保留失败，不为启动全量改成 PASS。

先用已发布全量圈定同一行为、字段族或数据路径涉及的 RTL 范围，在现有阶段日志列出可补的
零点、应保持的旧命中及有依据需另行处理的项。补用例和试激励时，优先用
`RunToffee(targets=["项目相对路径::实际节点"])` 定向执行受影响的节点；需要当前完整证据时调用
`RunToffee()`。随机和原生覆盖改动可合批，合批不限制取得中间全量证据。

使用 VCS 时，`CoverageInfo` 的原生报告是累计统计。定向复验用例行为后，用 `RunToffee()`
取得新全量，再对照报告审阅可定位的缺口。以下精确点差分和 `coverage_batch` 只适用于 Verilator。

用 `CoverageInfo(view="delta", run="results/<定向-run>", metric="line", source="rtl/queue.sv", line=42, end_line=49)`
核对这段 RTL 的基线零点和定向计数；对该范围已采集的 `branch`、`toggle` 分别查询。
`targeted_count` 为 `null` 表示本次没有该点的计数，`0` 表示已采集但未命中；
`new_hits` 和 `unverified` 分别统计新命中及尚无命中证据的零点。仍适用的 `justified` 处置
保留原计数，计入 `justified_unhit`。按 `pending_coverage_total` 继续处理可做的项。
`projected_target` 用基线和查询范围中已证明的新命中估计覆盖；达到阈值而可保留的点标记为
`disposition: optional`。这些信息用于决定补测工作，最终以完整运行的实际计数验收。

需要在全量前核验本批覆盖声明时，可选传入 `coverage_batch`：`baseline` 是
`UTProject(action="runs")` 显示的 `full_run`，`targeted` 是本批定向运行；两份记录须同 DUT、构建和
请求 seed。定向须基于当前输入执行精确节点，包含真实 DUT 用例且完整结束；PASS 和真实 FAIL
均可提供计数证据，FAIL 的归因和验收要求仍须满足。

- `expect_hits` 列预期新命中的原精确零点；不声明新命中时用 `[]`，无需基线审阅先通过。
  `retain_hits` 列本批需要保持的旧命中。声明的点必须存在，且定向计数满足声明。
- `scope` 是范围对象列表，每项填写 `build`、`source`、`line` 和 `end_line`，起止行均含在内，合起来须包含全部 `expect_hits`。
  省略时，核对 `expect_hits` 所在的构建和源文件；旧命中始终按 `retain_hits` 逐点检查。
- 需要明确另批处理或外部依赖时，在 `deferred` 中按精确点写 `reason` 和支持该边界的
  `evidence`（现有工作区相对文件，可带 `#章节`）。这些点仍保留真实审阅状态。
  精确点的身份使用 `metric/build/source/line/point`，物理行省略 `point`。

显式声明不成立时，修正对应字段和证据；工具不会忽略错误声明后继续执行。基线无法比较时，
省略 `coverage_batch` 调用 `RunToffee()` 取得独立全量。声明有效时，即使还存在缺口或未达目标，
也会执行全量，并在结果的 `coverage_batch` 中返回 `pending_coverage`、`pending_coverage_total`、
`unmet_coverage_targets` 和 `review_state`，供继续补测和审阅。

全量结束后，`UTProject(action="runs")` 的 `comparison_run` 指向前一份全量；传给 `CoverageInfo(run=...)`
读取旧计数。对同构建的两次完整结果核对新增命中和回零，重新核验受影响的处置；定向只证明执行过的节点。
Check/Complete 仍要求当前适用的完整运行、必需指标的实际计数以及有效审阅；缺数据、未审零点、必验
`gap` 和未满足的覆盖处置条件继续阻止验收。全量执行成功不等于覆盖阶段通过。

## 暂停等待外部输入时的交接清单

仅在使用 `StageWork` 准备暂停等待外部输入，且已到达启用的原生覆盖或交付阶段时，
用 `{OUT}/docs/reviews/{DUT}-handoff-inventory.md` 对账当前全量运行和未完成阶段的余项。
正常完成和正式人工审批无需此清单。
先核对覆盖审阅、报告/缺口清单及设施首错，再登记；没有独立预期的点不可补造。
只改文档不跑仿真。`review_stale`、`selector_mismatch` 和未审零点应先复用当前运行记录修审阅。
在 Markdown 的 YAML 围栏内记录清单。事项的 `source` 使用工作区相对路径，可带 `#章节`。
`run` 使用运行记录中的项目相对路径 `results/...`。

````markdown

# Example 交接清单

## 当前全量与待确认事项

已复核当前完整运行的报告和覆盖缺口。保留字段的合法输入取决于协议规格负责人确认。

```yaml
kind: handoff_inventory
schema_version: 2
dut: Example
run: results/实际全量目录
scope_review: 已核对当前全量的用例结果与覆盖审阅，保留字段的检查仍需输入定义
items:
  - id: missing-encoding
    state: external
    source: ut_project/docs/spec/design/Example.md#编码合同
    observation: 该消息的保留字段缺少独立定义
    owner: 协议规格负责人
    missing_input: 带版本号的字段和非法编码处置定义
    impact: 当前不能独立判断该消息的非法编码响应
    native_gaps:
      - metric: line
        build: <actual-build-id>
        source: rtl/example.sv
        line: 42
      - metric: toggle
        build: <actual-build-id>
        source: rtl/example.sv
        line: 42
        group: {scope: source-line}
```
````

- `id` 与本任务中唯一的 `StageWork` id 一致。`ready`（独立可做）和 `stalled`（验证侧无进展）都写 `next_action`；`done` 写 `result`、引用完成证据并与 `StageWork(done)` 对账；`external` 写具体 `owner/missing_input/impact`，与 `StageWork(human)` 对账。不把设施修复或“下一轮 UCA”作为外部依赖。
- 用 `native_gaps` 引用当前覆盖审阅的阻塞项。`CoverageInfo.review.gaps` 只预览前 12 项；更多条目按本轮 `line_coverage.uncovered` 核对。每项写 `metric`、`build`、`source` 和 `line`；分支或翻转再写原样的 `point` 或 `group`。每个阻塞项只由一个事项承接；达阈值的 `optional` 留在覆盖报告中。无缺口的事项和 `done` 项省略 `native_gaps`。
- `review.aggregate_gaps` 中没有源码坐标的累计缺口，交接时按指标登记，例如 `native_gaps: [{metric: line, group: {scope: aggregate}}]`。这只分配后续工作，不为未定位的点补造行号或排除理由。
- 原生审阅只证明缺口存在，不是这些组都需要外部输入的独立证据。给 `external` 项指定 `native_gaps` 时，引用能说明该项受哪个外部规格、权限或决定限制的独立材料，不把同一份原生审阅当作唯一的 `source`。把未构造的合法测试、验证环境缺功能和已确认需设计方修复的问题分别登记；不能用一个覆盖收尾决定承接混合缺口。
- 清单用当前运行记录及审阅核对，不凭 `StageWork(review)` 或报告销项。不确定如何处理且无具体外部输入时按验证侧停滞保留，不重复试同一路。`items: []` 只适用于确已复核且无余项的范围；保留历史清单/报告和旧回执，不覆盖旧记录。

条目较多时可按 `guide_doc/ut_batch_writing.md` 使用 `UTBatchWrite` 批量维护结构化记录；
覆盖零点可直接从当前证据展开。Skill 不启用时也可使用，写入不替代分析和 Check。

## 原生零点选择器

`CoverageInfo(run="results/<run-id>")` 查询指定运行，核对运行记录、覆盖数据、构建和输入。
结果中的 `full_selection` 表明是否跑了完整选择。可显式读取 `UTProject(action="runs")` 列出
的 `full_run` 或 `comparison_run` 作补测基线；`comparison_baseline: true` 表示只能用来对比。
当前验收使用仍适用的 `full_run`。最近定向中断时，通过 `latest_attempt` 指向的运行目录排查该次尝试。

`docs/spec` 是运行输入。最终用例、场景、判据或规格有必要变更时，先合并这些变更，再跑一次正式全量；
全量后把 run ID、实际计数、结果和附带复核写在 `docs/reviews` 或交付报告，不回填 `docs/spec`。
否则仅写入新 run ID 也会让该 run 过期，并形成「写回编号 → 回执过期 → 再跑」的循环。

先用 `CoverageInfo(metric="toggle", view="groups", offset=0, limit=50)` 分页查询
目录。每项包含精确 `metric/build/source/line`、真实 `zero_points` 数及 `selector`，
`groups_total`、`uncovered_total` 和 `next_offset` 分别表示目录项数、零点总数和下一页。
branch 同样查询；line 的目录项仍是一条物理行，不允许合并行范围。
`view="points"` 为默认精确零点视图，保留原始 `point`。可用精确 `build`、`source`、
`line` 筛选任一视图，例如 `CoverageInfo(metric="toggle", build="<actual-build-id>",
source="rtl/queue.sv", line=42)`；`view="delta"` 还可以加 `end_line` 查一段 RTL。
不支持 glob，也不规范化 source 拼写。
分页仅控制返回量，不改变计数或审阅范围。没有正行号的分支或翻转条目不能用组 selector；
仍有非空 `source` 时，可用工具返回的 `line` 和精确 `point`。若来源字段缺失，先排查采集和构建，不能补造路径。
错误诊断中的超长身份仅显示有界预览，未复核总数不变；不要把诊断预览当作 selector，
精确身份仍从 points/groups 查询取得。预览不改变原始值的匹配或审阅范围。

`uncovered` 只使用以下两种表示，二者可混用但不能重叠：

- **精确点**：`source`、`line`、`status: gap/justified/optional`、非空 `reason`；物理行可省略
  `metric`，branch/toggle 必须带 `metric` 和工具原样返回的 `point`。
- **显式位置组**：仅 branch/toggle，复制目录的 `selector`，即 `metric`、`source`、
  正整数 `line`、`group: {scope: source-line}`，再写 `status` 和 `reason`。它仅覆盖
  当前 run、对应 build 和该位置的全部**零计数点**，不覆盖命中点或其他位置。

多构建时每条处置都必须带精确 `build`；单构建可省略。未知位置、空组、未知 selector
字段、范围、重复或 point/group 交叠都无效；遗漏零点仍未完成。组不能带 `point`。
同位置可能包含多个 instance、信号和 bit，不代表同一语义：**只有独立依据适用于整组
每一点才能统一 `justified`**；否则整组保持 `gap`，或删除该组改为逐 point 处置。
“blocked by known RTL bug”只能说明未解决缺口，不是 `justified` 理由。工具校验集合和
理由非空，不替项目批准理由、修改覆盖目标、原始百分比或硬件 verdict。

对上述分析使用 `guide_doc/ut_stages.md` 中的完整 `kind: stage_evidence` 工件示例，
在 `line_coverage` 条目里引用支持处置的独立资料或规格，明确缺口与补法。原始计数由
`RunToffee`、汇总由 `UTProject(action="summary")` 生成，禁止手写 PASS 或改 manifest。

## 完整复核示例

示例使用当轮运行记录和实际来源。每项 `justified` 需有支持该处置的独立合同。

````markdown

# Queue 原生覆盖复核

## 当前观察与范围

本轮已查询实际原生计数。下面形状同时给出一个物理行和 branch/toggle 的位置组；
只有对应真实零集合存在且独立依据覆盖每一点时才能使用，未采集指标不得虚构条目。

```yaml
kind: stage_evidence
dut: Queue
reviews:
  line_coverage:
    run: results/<actual-run-id>
    source: inputs/queue-interface.md
    observation: 已核对当前计数、适用配置和实际零命中点，不以行覆盖代替行为检查
    next_action: 保留独立排除依据；后续配置或受验输入变化时重新复核
    uncovered:
      - source: rtl/queue.sv
        line: 42
        build: <actual-build-id>
        status: justified
        reason: 接口合同明确本配置禁用扩展响应，该行仅属于扩展模式；由扩展配置验证承接
      - metric: branch
        build: <actual-build-id>
        source: rtl/queue.sv
        line: 42
        group: {scope: source-line}
        status: justified
        reason: 已逐点核对该位置全部分支零点，均仅属合同禁用的扩展模式；其他配置另行验证
      - metric: toggle
        build: <actual-build-id>
        source: rtl/queue.sv
        line: 42
        group: {scope: source-line}
        status: justified
        reason: 已核对该位置所有instance和bit零点，独立合同规定本配置扩展输出恒定；扩展模式另行验证
```

## 剩余工作

本结论只说明本次覆盖复核完成，不替代 DUT 功能或根因验收。
````
