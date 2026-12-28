
# 按用例查看波形

遇到比对失败时，最先要弄清的是：**在采样那一刻，DUT 实际收到的输入和给出的输出分别是什么？** 下面沿用 [Adder 仿真报告](../../01_start/adder_lab.md)里最高位丢失的例子来演示；放到你自己的工程里时，换成实际的运行目录、节点名和信号即可。

## 1. 找到这条用例的录制

在[该轮运行目录](project.md#run-files)下打开 `cases.json`，搜出完整用例名 `tests/test_adder.py::test_addition[9223372036854775808-0-0]`，查看该节点的 `waveforms` 字段。本例对应的录制文件是 `results/<run-id>/waveforms/main/dut-2.fst`——注意不要靠文件序号去猜对应哪条用例。

- **自己查看**：在 Web 工作区的文件浏览器中，从工程目录（默认 `ut_project/`）点进上面的路径，点击波形文件旁的 **Wave** 即可打开。打不开时检查[读取器与查看器配置](../../03_develop/10_waveform_analysis.md)。
- **让 Agent 查询**：在 `ut` 任务里提供 `run` 路径和完整用例名，把下面提问里的占位符换成实际值：

> 请用 WaveInfo 查询 `results/<run-id>` 中 `<完整用例名>` 的原始录制。先列出信号和时间范围，再查看出错时刻的输入、输出和时钟。给出实际取值，说明怎样与断言的采样时刻对齐。

如果 `waveforms` 为空，去查看 `waveform_errors` 里的报错信息。需要补采波形时，保留原失败记录，让 Agent 用 `RunToffee` 指定原节点和 `waveforms: true` 重跑一遍（补采得到的属于新一轮观察）。

## 2. 选择信号和时间窗口

先让 Agent 用 `WaveInfo` 传入 `test_case_name` 和 `run` 拉取信号目录。这个加法器是纯组合逻辑，没有时钟；信号在 `TOP.Adder_top` 下，录制时间范围为 0 到 1。为了把时刻 1 包含进来，查询窗口取左闭右开的 `[0, 2)`。

下面是这次查询传给 `WaveInfo` 的参数（`run` 路径相对工程根目录，使用前替换 `<run-id>`）：

```json
{
  "run": "results/<run-id>",
  "test_case_name": "tests/test_adder.py::test_addition[9223372036854775808-0-0]",
  "signal_groups": {
    "clocks": [],
    "inputs": ["TOP.Adder_top.a", "TOP.Adder_top.b", "TOP.Adder_top.cin"],
    "outputs": ["TOP.Adder_top.sum", "TOP.Adder_top.cout"]
  },
  "begin_time": 0,
  "end_time": 2,
  "at_time": 1
}
```

对于有时钟的时序电路，记得把实际时钟、valid 信号和关键握手信号一并加上，并用时钟沿和事务对齐日志里的周期——日志里的第 11 拍未必正好是录制时间 11。面对长录制时，可以先[按事件或周期查范围](../../03_develop/10_waveform_analysis.md#query)。

## 3. 用信号值核对断言

查看返回的 `timeline`，它会列出窗口起点的状态及随后的变化。本例只有时刻 0 一行记录，后面没有再变，说明时刻 1 仍是同一组值：

| 信号 | 实测 | 根据 64 位无符号加法应得到什么 |
| --- | --- | --- |
| `a`、`b`、`cin` | `2^63`、`0`、`0` | 与测试输入一致 |
| `sum` | `0` | `2^63`，最高位应保留在和中 |
| `cout` | `1` | `0`，这次相加没有溢出 |

到这里就能确认输入没错、输出不符合预期，接着再对照 [Adder 的位宽和另一条进位测试](../../01_start/adder_lab.md#boundaries)定位原因。要把这段观察写进问题报告时，按[从 FAIL 到 CASE](failures.md)核对原运行、独立需求和首个偏差。
