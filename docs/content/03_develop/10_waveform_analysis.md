
# 波形分析与查看器

## 按用例读取波形

`RunToffee` 默认记录已登记的原生 DUT 波形，保存到 `ut_project/results/<run-id>/waveforms/`。每条用例的 fixture 在推进仿真前调用 `toffee_register_dut(dut)`，最后调用 `Finish()`。需要补采时，按精确节点调用 `RunToffee(targets=[...], waveforms=true)`。

1. 调用 `WaveInfo(test_case_name="tests/test_response.py::test_order")` 查看实际信号目录和时间范围。`signal_query` 支持点分路径、`*`、`**`、备选和 `/regex/`；`signal_offset` 和 `signal_limit` 控制分页。
2. 如果一个用例有多份波形，按返回的工程相对路径传 `waveform`。默认读取仍适用的定向或全量运行；传 `run="results/<run-id>"` 可明确指定一轮输入仍有效的归档。
3. 从目录选择精确信号，并传 `signal_groups`、`begin_time`（含）和 `end_time`（不含）读取一个有界窗口。时间是记录内的原生时间戳，不是日志里的周期号；用真实时钟、握手和事务身份对齐。窗口最多包含 32 个信号和 512 个事件，保留 X/Z。

`WaveInfo` 只读取已绑定到用例的录制，不重启仿真。Bug 证据格式及复核要求由 `guide_doc/ut_waveform.md` 和 `guide_doc/ut_results.md` 定义。DesignWithPPA 的定向 RTL 检查返回 `rtl_debug.waveform` 时，以 `InspectDesignWaveform` 使用相同的信号目录和时间窗接口。

## 解码器和浏览器查看

在 UCAgent 工作区文件浏览器中打开录制文件。浏览器查看使用框架的波形元数据，与 `WaveInfo` 的用例和运行校验相互独立。

| 录制 | `WaveInfo` 读取依赖 | 浏览器入口 |
| --- | --- | --- |
| FST / VCD | `pywellen` | Surfer |
| FSDB | `wavekit` 与 Verdi `libNPI.so` | Xpra 中的 Verdi |
| USDB | `UVD_HOME`、`UVS_HOME` 下的 `dap` / `usdbaccess` | Xpra 中的 UVD |

GSim 当前不输出原生波形。各后端配置见 [ToffeeUT 仿真器指南](../02_usage/10_vcs.md)。启动 Verdi/UVD 的 CMD 服务须能够访问原录制文件和查看器；配置 [Xpra](../02_usage/09_web_xpra.md) 后再在浏览器打开。

查看器映射位于 `cmd_api.waveform_viewers`。`kind: web` 指向同源查看器（例如 `/surfer/`）；`kind: xpra` 配置启动脚本、参数、环境与闲置超时。脚本参数中的 `{wave_meta}` 由 CMD 替换为校验后的元数据路径。改动配置后重启 CMD 服务。若录制仍存在但元数据已失效，可保留旧证据，重新从工作区原录制文件创建普通查看入口。

旧版重放、扩展注册和 Bug 文档示例见 [UnitTest 历史文档](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UnitTest/docs/guides/waveform_analysis.md)。
