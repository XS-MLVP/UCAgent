
# ToffeeUT 仿真器与运行结果

ToffeeUT 通过 Picker 构建原生 DUT，再用 Toffee 托管的 pytest 运行用例。按[安装指南](../01_start/00_installation.md)准备工具链；Picker、UCAgent 和生成的 DUT 包需要匹配的 Python 环境及原生库。

| 仿真器 | 主输入 | Picker 访问模式 | 波形 | 原生代码覆盖 |
| --- | --- | --- | --- | --- |
| Verilator | Verilog/SystemVerilog | `mem_direct` | FST | DAT，支持物理行审阅和精确点差分 |
| [VCS](10_vcs.md) | Verilog/SystemVerilog | `dpi` | FSDB | VDB，支持累计指标和可定位未命中项 |
| [GSim](#gsim) | 一个完整的 FIRRTL `.fir` circuit | `mem_direct` | 取决于 DUT 包的录制接口 | 当前 Picker 不导出原生代码覆盖 |
| [UVS](#uvs) | Verilog/SystemVerilog | `dpi` | USDB | 每实例 CDB，由 `uvcov` 生成摘要 |

四种后端都记录精确用例结果和 Toffee 功能覆盖。Verilator 和 VCS 默认执行物理行覆盖审阅；UVS 的原生语句、条件、翻转和 FSM 指标不作为物理行统计。

## 选择和构建 DUT

使用 `--application toffee-ut:ut`。默认选择 Verilator；确保 `verilator`、`verilator_coverage` 和编译工具可用。使用其他后端时，可在 `--config` 中登记编译配方，例如：

```yaml
runtime_options:
  ut_native_build_recipe:
    simulator: vcs
    source_file: Adder/Adder.v
    top: Adder
```

输入路径相对于任务工作区。也可通过 `runtime_options.ut_simulator` 单独选择后端，再用 `BuildToffeeDUT` 提供输入。复用已编译包时，把工作区内的相对目录设置为 `runtime_options.ut_dut_package`；所选后端须与包一致。切换后端后重新编译 DUT。

从 [Web Master](07_web_master.md) 启动时，导入 RTL 和规格，在 **Picker Simulator** 选择后端并编译，再用 **UT** 启动。后端置灰时检查 Master 进程的 `PATH`，然后点击 **Refresh**。厂商工具的环境变量须在启动使用它们的服务前设置。

## GSim

将 `gsim` 加入 `PATH`。提供一个完整 `.fir`，顶层使用 FIRRTL `circuit` 名；Web Master 将该文件标为 **Main RTL**。构建使用 `mem_direct`，不传 SystemVerilog 文件列表、include 或宏。

GSim 本身支持 `--trace-fst`，可为生成的 C++ 模型启用 FST 录制。当前 Picker 的 GSim wrapper 未接通该录制接口，给 Picker 传入 `.fst` 文件名也不会产生录制。如果已有 DUT 包实现了 `SetWaveform` 且用 `GetWaveFormat()` 声明 `fst`，`RunToffee` 会按同一接口录制并发布用例的 FST，可用 `WaveInfo` 和 Surfer 查看。缺少波形时，仍保留用例结果和功能覆盖；需要波形证据时，使用有录制接口的构建复验。

## UVS

让 UCAgent 进程能找到 `uvs` 和 `uvcov`；`uvcov` 也可位于 `$UVS_HOME/bin`。配置 `UVD_HOME` 和 `UVS_HOME`，供 `usdbaccess`、`dap` 查询 USDB。实数变量不参与数字信号分析。浏览器中的 UVD 由服务端启动，需安装 `uvd` 和 [Xpra](09_web_xpra.md)；可在 `cmd_api.waveform_viewers.usdb.args` 中用 `--dbdir` 指定工作区内的设计数据库。

UVS 运行需要编译时写入的原绝对路径下的设计 CDB。应在执行用例的工作区编译，搬移后在新位置重建。使用 Master 时，在 `~/.ucagent/setting.yaml` 中设置 `launch.default_args.use_zip_workspace: false`，让子 Agent 使用原共享工作区。

## 找到当前运行的证据

用 `RunToffee()` 运行全量用例，或用 `targets` 传入确切 pytest 节点定向执行。fixture 在推进仿真前调用 `toffee_register_dut(dut)`，并在收尾时调用 `Finish()`。VCS 的实例构造和覆盖率配置见 [VCS 专页](10_vcs.md)。

| `ut_project/results/<run-id>/` 下的工件 | 内容 |
| --- | --- |
| `cases.json`、`junit.xml`、`stdout.log`、`stderr.log` | 精确节点、结果、阶段和失败诊断 |
| `receipt.json`、`manifest.json` | 运行选择、输入与工件身份 |
| `RunToffee` 返回的覆盖报告链接 | Toffee 功能覆盖、Verilator 原生覆盖或 VCS/UVS 的 `vendor-coverage.html` |
| `waveforms/` | 已完成写入的逐用例录制 |

在当前工作区文件区预览 Markdown，或从 **Open in browser** 打开 HTML。对照本次 run 与精确用例节点查报告；阶段完成并不代表所有 DUT 用例通过。波形筛选和浏览器查看见[波形分析与查看器](../03_develop/10_waveform_analysis.md)。
