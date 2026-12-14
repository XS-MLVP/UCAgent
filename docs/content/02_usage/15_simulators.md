
# 单元测试：仿真器与运行结果

单元测试通过 Picker 构建原生 DUT，再用 Toffee 托管的 pytest 运行用例。按[安装指南](../01_start/00_installation.md)准备工具链；Picker、UCAgent 和生成的 DUT 包需要匹配的 Python 环境及原生库。

| 仿真器 | 主输入 | Picker 访问模式 | 波形 | 原生代码覆盖 |
| --- | --- | --- | --- | --- |
| Verilator | Verilog/SystemVerilog | `mem_direct` | FST | DAT，支持物理行审阅和精确点差分 |
| [VCS](10_vcs.md) | Verilog/SystemVerilog | `dpi` | FSDB | VDB，支持累计指标，仅行覆盖缺口可定位到源码 |
| [GSim](#gsim) | 一个完整的 FIRRTL `.fir` circuit | `mem_direct` | 取决于 DUT 包的录制接口 | 当前 Picker 不导出原生代码覆盖 |
| [UVS](#uvs) | Verilog/SystemVerilog | `dpi` | USDB | 每实例 CDB，由 `uvcov` 生成摘要 |

托管运行用同一套流程记录四种后端的精确用例结果和功能覆盖。Verilator 和 VCS 默认要求物理行覆盖审阅；UVS 的原生语句、条件、翻转和 FSM 指标不作为物理行统计。

## 选择和构建 DUT

使用 `--application toffee-ut:ut`。未指定后端且没有已编译包时，默认使用 Verilator。构建环境需有 `picker`、`verilator` 和编译工具；原生覆盖率处理还需 `verilator_coverage`。Verilator 支持版本以及数组、结构体要求取决于安装的 Picker 发布版；请查阅相应的 [Picker 兼容性说明](https://github.com/XS-MLVP/picker/blob/master/doc/zh/reference/compatibility.md)。可以在 `--config` 指定的文件中登记构建配方，例如：

```yaml
runtime_options:
  ut_native_build_recipe:
    simulator: verilator
    source_file: Alu/rtl/Alu.sv
    top: AluCore
    filelist: [Alu/rtl/Decoder.sv]
    include_dirs: [Alu/include]
```

示例中 DUT 名是 `Alu`，主文件的顶层模块叫 `AluCore`，因此显式设置 `top`；新工程默认使用 DUT 名。所有路径相对于准备好的任务工作区。将额外的 `.v` / `.sv` 源文件逐个列入 `filelist`，把头文件搜索目录列入 `include_dirs`。单文件且无需额外头文件时可省略这两项。

登记配方后调用 `BuildToffeeDUT()`，不要再传覆盖参数。也可通过 `runtime_options.ut_simulator` 单独选择仿真器，再向 `BuildToffeeDUT` 提供输入。复用已编译包时，将 `runtime_options.ut_dut_package` 设为包目录的工作区相对路径；显式配置的仿真器须与包一致。切换仿真器或修改 RTL、构建输入后，用新工作区或先归档原包再重新编译；工具不覆盖已有包。

从 [Web Master](07_web_master.md) 启动时，导入 RTL 和规格，在 **Picker Simulator** 选择后端并编译，再用 **UT** 启动。后端置灰时检查 Master 进程的 `PATH`，然后点击 **Refresh**。编译、运行和查看可能在不同环境中执行；在相应环境中准备工具、动态库和许可证。

## GSim

将 `gsim` 加入 `PATH`。提供一个完整 `.fir`，顶层使用 FIRRTL `circuit` 名；Web Master 将该文件标为 **Main RTL**。构建使用 `mem_direct`，不传 SystemVerilog 文件列表、include 或宏。

[GSim 自身的 `--trace-fst`](https://github.com/OpenXiangShan/gsim/blob/a0ccf4beecaf6e059ad696df8a6b276b3478609e/src/main.cpp#L149-L154) 为生成的 C++ 模型启用 FST 支持。[Picker v3.1.1 的 GSim wrapper](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/dut_base.cpp#L512-L514) 尚未接通 `SetWaveform`，仅传入 `.fst` 文件名不能让导出的 DUT 包录制。此链接指向审校时的实现版本，不要求安装该版本；其他发布版的录制能力可能不同。要让 `RunToffee` 发布逐例 FST 录制，DUT 包必须实现 `SetWaveform`、通过 `GetWaveFormat()` 返回 `fst`，并实际写出文件。录制可供 `WaveInfo` 和 Surfer 查看。缺少波形时，仍保留用例结果和功能覆盖；需要波形证据时，使用有录制接口的构建复验。

## UVS

Picker v3.1.1 的 [UVS 编译配置](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/cmake/uvs.cmake)使用 `UVS_HOME`、`UVD_HOME`；已安装的其他版本请查看对应配置。还需将 `uvs` 加入 `PATH`，并按站点要求配置许可证。收集原生覆盖率时运行环境需有 `uvcov`（可在 `$UVS_HOME/bin`）。查询 USDB 需要 `UVD_HOME`，并从 `UVD_HOME`、`UVS_HOME` 的 `bin` 下查找 `dap`、`usdbaccess`。实数变量不参与数字信号分析。浏览器中的 UVD 由 CMD 服务启动，需在那里安装 `uvd`、`usdbaccess` 和 [Xpra](09_web_xpra.md)；设计库有歧义时，可在 `cmd_api.waveform_viewers.usdb.args` 中用 `--dbdir` 指定工作区内包含 `ddb.db` 的设计库目录。

UVS 运行需要编译时写入的原绝对路径下的设计 CDB。应在执行用例的工作区编译，搬移后在新位置重建。Master 不允许以压缩工作区启动 UVS：在 `~/.ucagent/setting.yaml` 中设置 `launch.default_args.use_zip_workspace: false`，并确保子 Agent 能以同一个绝对路径访问共享工作区。

## 找到当前运行的证据

用 `RunToffee()` 获取全量结果（可复用仍适用的完整运行），或用 `targets` 传入精确 pytest 节点定向执行。fixture 在推进仿真前调用 `toffee_register_dut(dut)`，并在收尾时调用 `Finish()`。VCS 的实例构造和覆盖率配置见 [VCS 专页](10_vcs.md)。

| 工程 `results/<run-id>/` 下的工件（默认工程目录为 `ut_project/`） | 内容 |
| --- | --- |
| `cases.json`、`junit.xml`、`stdout.log`、`stderr.log` | 精确节点、结果、阶段和失败诊断 |
| `receipt.json`、`manifest.json` | 执行完整时的运行选择、输入与工件身份 |
| `attempt.json` | 未生成回执的失败尝试；检查状态和日志后重跑 |
| `RunToffee` 返回的 `coverage_reports` | 工程相对路径；包括可用的功能覆盖、Verilator 覆盖率 HTML 或 VCS/UVS 的 `vendor-coverage.html` 和 `native-viewers.html` |
| `waveforms/` | 已完成写入的逐用例录制 |

在当前工作区文件区预览 Markdown，或从 **Open in browser** 打开 HTML。对照本次 run 与精确用例节点查报告；阶段完成并不代表所有 DUT 用例通过。波形筛选和浏览器查看见[波形分析与查看器](../03_develop/10_waveform_analysis.md)。
