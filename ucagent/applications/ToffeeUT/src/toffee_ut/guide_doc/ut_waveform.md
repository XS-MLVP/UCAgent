
# 波形观察与 Bug 根因复核

## 获取实际观察

默认查询只读取录制文件。工作流若显式设置 `runtime_options.ut_record_observations: true`，带 `at_time` 的成功采样会在允许写入的 `results/observations/` 下创建新回执，返回 `observation_receipt`。不指定采样点的查询不落盘。回执引用精确运行、节点、波形、窗口和数值。复核仍需原始波形。

`RunToffee` 默认请求采集功能用例的原生 DUT 波形。波形是否可用取决于 DUT 包是否支持录制并实际写出。
每个用例的 fixture 各自创建 DUT，在复位或驱动前用 `toffee_register_dut(dut)` 登记，并在收尾调用 `Finish()`。
同一用例使用同包多个 DUT 实例，或多个用例共用一个实例时，录制无法唯一归属。若候选为空，先核对 `waveform_errors`，保留原始失败，修正 fixture 为每例使用该包的一个独立实例，再定向补采。
没有可用观察时工具报告具体缺口，不把缺波形变成 PASS。需要补采时才重跑对应选择；
仅修改分析说明、已有有效原件时无需仿真。`RunToffee(waveforms=false)` 不要求波形；新执行不采集，复用已有全量时也只能查询该运行实际录制的波形。无原件时保留失败并报告缺口；若工具提示读取环境不可用，请操作者修复后重试 `WaveInfo`。

先调用 `WaveInfo(test_case_name="<exact-nodeid>")`。若提示有多份录制，从候选路径中选定目标 DUT，
补传 `waveform` 后重试，再查看实际信号目录和记录范围。
省略 `run` 时，优先查询该用例仍适用的 `delta`，其次查询 `full`。任务固定了 seed 时，默认查询只选择该 seed 的运行。顶层 `run` 对应实际录制。
默认查询若另有 `latest_case_attempt.run`，它只标明同一节点和 seed 最近未完成的尝试，不能用作录制来源。复核某一轮的 Bug 时，传报告对应的
`run="results/<run-id>"`。显式选择的归档需要匹配当前输入；只查询实际执行的功能节点。
可按层次用 `signal_query` 筛选目录，并用 `signal_offset`、`signal_limit` 分页。然后传 `signal_groups`
和明确的 `begin_time`（含）、`end_time`（不含）取得事件窗口。以目录结果为 `catalog`，须满足
`catalog.begin_time <= begin_time < end_time <= catalog.end_time + 1`；取上限可包含最后时刻的变化。例如：

```json
{
  "test_case_name": "testbenches/queue/tests/test_response.py::test_order",
  "run": "results/toy-wave",
  "signal_groups": {
    "clocks": ["TOP.clk"],
    "inputs": ["TOP.in_valid", "TOP.in_data", "TOP.out_ready"],
    "outputs": ["TOP.in_ready", "TOP.out_valid", "TOP.out_data"],
    "internal": ["TOP.read_ptr"]
  },
  "begin_time": 80,
  "end_time": 131
}
```

以上运行、信号和时间是教学算例；替换成工具返回的实际值。`inputs`、`outputs` 各至少填一个信号，各组合计最多 32 个精确路径，每个路径只填一次；无时钟 DUT 的 `clocks` 用空数组。用真实时钟变化、有效条件及事务身份将日志周期对齐到波形时间戳。`timeline` 最多返回 512 个时间点（含窗口起点，同一时刻的变化合并），超限时缩小窗口或减少信号后重试。输出保留 X/Z，未知值不能当零。

## 定位事件和日志周期

目录查询可加 `signal_metadata=true` 查看可用的声明范围、方向、类型和枚举。单 bit 或位片按声明的方向和下标选取，如 `TOP.out_data[3]`、`TOP.out_data[7:4]`。数组先从目录复制完整元素路径，再选择元素中的位片。

长录制先查 `events`。每个条件使用精确 `signal`，任一命中即返回，按时间合并。`change` 查变化，`rising`、`falling` 查确定的单 bit 边沿，`equals` 查进入指定值（`value` 为等宽的 `01xz` 位串），`unknown` 查从全已知进入含 x/z 的状态。初始值不算变化。可另传 `signal_groups` 查看命中时的上下文，合计最多 32 个信号。`event_limit` 默认 64、最多 100；用 `next_begin_time` 作为下一页的 `begin_time`，直到它为空。

例如，已知日志周期 11、首个上升沿对应周期 0 时，可以这样查找附近的时钟沿：

```json
{
  "test_case_name": "testbenches/queue/tests/test_response.py::test_order",
  "run": "results/toy-wave",
  "cycle": {"clock_signal": "TOP.clk", "clock_edge": "rising", "cycle_origin": 0, "logged_cycle": 11, "cycle_tolerance": 1}
}
```

`cycle_origin` 是日志第 0 周期对应的边沿序号，从录制起点按真实边沿从 0 计数。容差按边沿数计算，默认 0。一起传 `events` 时只保留同一时间戳触发的候选。多个候选会提示 `insufficient_anchor`，唯一候选 `candidate_selected` 也要核对握手和事务。

定位后去掉 `events`、`cycle`，再用信号组和明确窗口取证。可传 `statistics=true` 查看窗口内变化次数及含 x/z 的状态数。

## 逐拍查找握手

用 `WaveInfo` 的 `cycle_search` 查同一采样点的联合条件。以下查询返回出队握手的每一拍，即使两个信号连续保持高电平。可附加 `signal_groups` 查看上下文，含时钟与条件引用合计最多 32 个不同信号。目录、事件、日志周期候选、时间窗口和统计另行查询。

```json
{
  "test_case_name": "testbenches/queue/tests/test_response.py::test_order",
  "run": "results/toy-wave",
  "cycle_search": {
    "clock_signal": "TOP.clk", "start_cycle": 8, "end_cycle": 13,
    "where": {"logic": "all", "clauses": [
      {"signal": "TOP.out_valid", "op": "equals", "value": "1"},
      {"signal": "TOP.out_ready", "op": "equals", "value": "1"}
    ]}
  }
}
```

周期号为边沿序号减去 `cycle_origin`，区间为 `[start_cycle, end_cycle)`。默认取上升沿（`rising`），下降沿用 `falling`。默认 `pre_edge` 取严格早于边沿的最后状态，缺初始值时调晚起始拍；`post_edge` 取该时间戳全部变化后的状态。按接口时序选择采样相位。

`where` 可省略以查看每拍。`all`、`any` 可嵌套至 4 层，合计最多 16 个原子条件。`equals`、`not_equals` 用等宽 `01xz` 位串，`signal_eq`、`signal_neq` 用等宽 `other_signal`，逐位区分 x 和 z。`has_xz` 查含未知或高阻位，`known` 查全部已知。每页 `limit` 默认 64、最多 100；只需定位时可设 `include_total=false` 跳过总数统计。

`match_mode` 默认用 `each_sample` 返回每个满足条件的周期，`enter` 仅返回每次条件变真的首拍，`change` 返回每次真假切换的周期并用 `matched` 标明切换后的真假，后两种模式需提供 `where`，均可用 `next_start_cycle` 连续分页。

## 对齐两份录制

先用 `WaveInfo` 核对两侧节点、时钟和信号路径，以复位释放或同一笔事务确定各自第 0 拍，再调用 `WaveDiff`。两侧分别按 `WaveInfo` 规则选择 `run` 和 `waveform`。时钟异名时填写 `target_clock_signal`，采样相位和周期区间与逐拍搜索相同。

```json
{
  "baseline": {"test_case_name": "testbenches/queue/tests/test_response.py::test_order", "run": "results/control"},
  "target": {"test_case_name": "testbenches/queue/tests/test_response.py::test_order", "run": "results/toy-wave"},
  "clock_signal": "TOP.clk", "cycle_origin_baseline": 2, "cycle_origin_target": 3,
  "signals": ["TOP.out_valid", {"baseline": "TOP.data", "target": "TOP.out_data"}, "TOP.read_ptr"],
  "ignore_signals": ["TOP.read_ptr"], "context_cycles": 2
}
```

`signals` 最多 32 项，配对信号须等宽。快照和 `ignore_signals` 使用基准侧名称，忽略项仍在快照中展示。默认从对齐后的第 0 拍比到末尾。`diverged` 时查看 `first_divergence` 和 `context_window`，按两侧各自的时间戳回查。`length_mismatch` 表示重叠部分未见差异，但两侧无法完整覆盖比较范围。`identical` 仅适用于所比较的信号和区间。

两种查询都用 `next_start_cycle` 续填 `start_cycle`，为空时结束。命中与分歧只用于定位。取证时另调 `WaveInfo` 查询明确窗口，注意 `pre_edge` 的值应在边沿之前核对。

## 分析与工件

原始 FAIL 保留。先排除非法刺激、采样/完成、比较和独立 oracle 错误，再判断 DUT
是否违反已确认的功能要求或适用引理 CK。后者须把波形中的对象、触发条件和例外与失败矩阵项逐一核对。每个 `rtl` 节点在 `waveform_evidence` 中填写精确 `nodeid` 和 `waveform` 路径、
实际 `signal_groups`、分析窗口 `begin_time`、`end_time` 和关键时刻 `at_time`。取 `timeline` 中时间不晚于该时刻的最后一行，将该行所有
`values` 原样写为带引号的位串，保留前导零和 x/z。正文和 `analysis` 说明这些值为何违反独立要求。
验收时直接从本轮登记的原始波形读回这些值；原件缺失、归属不符或值不同，就不能确认。

提交 `UTProject(action="export_case")` 时可省去转抄：在上述窗口查询中加 `at_time=120`，核对该时刻的值，再用以下两项作为草稿中的一条 `waveform_evidence`。工具会补齐下方完整示例中的机器字段并回读原件。时间点落在两次变化之间时使用之前保持的状态。

```yaml
waveform_evidence:
  - observation_id: <本次 WaveInfo 返回的 observation_id>
    analysis: 第二次握手仍交付第一条数据，违反已确认的顺序要求
```

引用仅在本次任务内有效，过期后重查同一运行。不要混填引用和手写取值。静态候选文件直接填写完整记录。

发布时自动保存本例的信号、窗口和游标。从 `report.md` 的“打开波形并定位”即可复核。选择覆盖触发前态和首错后果的窗口，把游标放在首个可解释偏差。完整记录中 `begin_time` 和 `end_time` 成对提供，满足 `begin_time <= at_time < end_time`；只核对单点时可同时省略二者，仅定位到该点。若要在发布前分享原运行的视图，可调用 `UTProject(action="focus_wave", observation_id=...)`。

以下是 `BUG-002-CASE-001-恢复出队时重复交付旧条目/report.md` 的**教学提交示例**：假设一个玩具 Queue 的同轮窗口已取得下述观察，演示如何写已确认
分支。时间和数据不是 DUT 实测；真实报告只引用本例原件与实际观察。如果没有这样的窗口，按 `guide_doc/ut_results.md` 的未确认示例记录缺口。

````markdown

# BUG-002-CASE-001 · Queue：恢复出队时读指针没有前进，消费者第二次仍收到旧条目

**项目/版本**：Queue 教学样例，构建见 toy-wave。

**主题**：连续出队时第二笔重复第一条。

**依据**：FIFO 接口约定、两次输入握手和本例出队波形。

**报告状态**：FAIL / open / rtl；尚未复验。

## 1. Bug 概述

本次观察已定位到 DUT 的出队端口。第二次握手交付了第一条的值，
不是 monitor 把同一次握手记了两次；修复尚未验证。

## 2. 问题摘要

| 项目 | 内容 |
|---|---|
| 模块 | Queue，出队数据选择 |
| 触发条件 | 两条不同数据入队后连续允许出队 |
| 直接错误 | 第二次出队应交付 0x52，实际为 0x31 |
| 受影响机制 | 首次消费后的读槽选择 |
| 最终现象 | 接收方两次获得同一条数据 |
| Bug 类型 | FIFO 顺序交付错误 |
| 修复原则 | 握手消费一次后，下一次必须交付下一个未消费条目 |

## 3. 相关硬件架构

生产者经 `in_valid/in_ready/in_data` 入队，消费者在 `out_valid && out_ready` 的上升沿接收 `out_data`。`read_ptr` 是内部选择状态，不是独立判据。

## 4. 正常行为与规范依据

原件在 `results/toy-wave/`，其中回执和清单定位源与构建。
选择 `RunToffee(targets=["testbenches/queue/tests/test_response.py::test_order"])`。空队列
起步，拉低出队 ready，按握手先写 0x31 再写 0x52，随后连续允许出队，全程无复位。
按 `docs/spec/design/Queue.md` 中 Q-ORDER 的独立依据 `inputs/queue-interface.md#fifo`，
每个有效握手消费最早尚未交付的条目；两次出队应为 0x31、0x52。

## 5. 当前 RTL 行为

本教学样例只给出端口与内部指针观察，没有受验源码行号；不能从波形反推出某一条赋值语句。

## 6. 缺陷触发过程

[本例原日志](original.log) 的 call 诊断在第二笔报
`expected=0x52 observed=0x31`，原始判定 FAIL。对齐本节点 WaveInfo 窗口 [80, 131) 的
时钟和握手：t=90、100 两次输入握手分别接受 0x31、0x52；t=110 第一次出队交付
0x31，正确。但这次消费后 `read_ptr` 到下一次出队前一直指向槽 0；t=120 第二次
有效出队时，`out_data` 仍为 0x31。这是首个对外违约事件。独立的入队历史和同沿
端口值分别支持预期和实际，说明重复值在进入 monitor 之前就已出现。

## 7. 设计意图与边界

背压期间允许保持旧值；完成第一次握手后，第二次握手不能把已消费项作为新交付项。

## 8. 故障传播与影响

已证实的是本配置下连续两次出队中的重复交付；不能据此断定所有背压长度都丢数，
也没有证明是哪一行 RTL 应改。

## 9. 根因分析

已消费的槽仍然被选中，与 FIFO 的顺序不变量相冲突。重复值在 DUT 引脚上已出现，可排除仅由 monitor 重采导致；具体指针更新条件待查。

## 10. 修复建议

核对恢复后首次握手时的读指针使能。尚无已验证的 RTL 修改。

## 11. 修复前后行为对比

| 条件 | 修前实测 | 修后预期 | 修后实测 |
|---|---|---|---|
| 背压后连续出队 | 0x31、0x31 | 0x31、0x52 | 未复验 |
| 无背压 | 未测 | 仍按序各交付一次 | 未复验 |

## 12. 结论

第二次握手已构成端口违约。保留 FAIL，待原节点及邻近控制有修后结果再关闭。

## 13. 参考信息

`results/toy-wave`；`testbenches/queue/tests/test_response.py::test_order`；需求 `Q-ORDER`；原件 `results/toy-wave/waveforms/main/dut-0.fst`。

## 机器关联

```yaml
kind: issue
run: results/toy-wave
nodeids:
  - testbenches/queue/tests/test_response.py::test_order
classification: rtl
requirement: Q-ORDER
evidence: call 第二笔比较失败，同轮窗口中的第二次出队握手仍交付槽 0 的旧值
next_action: 设计侧核对恢复后首次消费的指针更新使能，验证侧在修后构建复跑原节点及无背压控制
waveform_evidence:
  - nodeid: testbenches/queue/tests/test_response.py::test_order
    waveform: results/toy-wave/waveforms/main/dut-0.fst
    begin_time: 80
    end_time: 131
    at_time: 120
    signal_groups:
      clocks: [TOP.clk]
      inputs: [TOP.out_ready]
      outputs: [TOP.out_valid, TOP.out_data]
      internal: [TOP.read_ptr]
    values: {TOP.clk: '1', TOP.out_ready: '1', TOP.out_valid: '1', TOP.out_data: '00110001', TOP.read_ptr: '0'}
    analysis: t=110 首次消费后 read_ptr 仍指槽 0，t=120 第二次出队端口重复 0x31，与已接受的第二条 0x52 不符
```
````

静态候选的 `status: rtl` 同样需要 `requirement`、当前 `run`、实际失败 `nodeids` 和
相同的 `waveform_evidence`。`unconfirmed` 是证据未齐的真实状态，不是完成根因任务的
替代方案。检查只读核对波形，不重新仿真。波形取值吻合不等于根因解释正确。
