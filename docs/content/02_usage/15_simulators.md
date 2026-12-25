
# ToffeeUT 仿真器与构建配方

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

登记构建配方后直接调用 `BuildToffeeDUT()` 即可，常见用法有三种：

- **使用配方构建**：已配置 `ut_native_build_recipe` 时，直接调用 `BuildToffeeDUT()`，无需再传覆盖参数。
- **仅指定仿真器**：通过 `runtime_options.ut_simulator` 指定后端，再把源码等参数传给 `BuildToffeeDUT`。
- **复用已编译包**：将 `runtime_options.ut_dut_package` 设为包目录相对工作区的路径（若同时显式配置了仿真器，需与包保持一致）。

由于工具不会自动覆盖已有的编译包，切换仿真器或修改 RTL、构建输入后，请换用新工作区或先归档旧包再重新编译。

登记配方后，输入盘点会核对主文件、依赖文件和包含目录。显式设置 `ut_rtl_dirs` 时，`outside_review_count` 和 `outside_review_files` 给出审阅范围外的构建源文件数和样例。真实编译仍在 DUT 构建阶段进行。若报告 `UT_BUILD_TIMING_REQUIRED`，请先确认延时语义，再按需为 Verilator 配方配置 `timing: true`，保留日志并归档残留包后重建。

在 [Web Master](07_web_master.md) 的 **Launch** 页选择 `toffee-ut:ut`，勾选 RTL、需求和依赖文件。在 **Config Path** 指定含 `runtime_options.ut_simulator` 或 `runtime_options.ut_native_build_recipe` 的业务配置。来源目录内的配置文件需勾选并标记为 **Config**。点击 **Launch Task** 后，由工作流调用 `BuildToffeeDUT` 构建。请在编译、运行和查看各自的执行环境中配置好所需工具、动态库和许可证。

## GSim

将 `gsim` 加入 `PATH`，并准备一个完整的 `.fir` 文件（顶层名使用 FIRRTL `circuit` 名；在 Web Master 中将该文件标为 **Main RTL**）。构建采用 `mem_direct` 模式，不需要 SystemVerilog 文件列表、include 目录或宏定义。

关于波形录制，[GSim 自身的 `--trace-fst`](https://github.com/OpenXiangShan/gsim/blob/a0ccf4beecaf6e059ad696df8a6b276b3478609e/src/main.cpp#L149-L154) 支持为生成的 C++ 模型开启 FST，但 [Picker v3.1.1 的 GSim wrapper](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/dut_base.cpp#L512-L514) 尚未接通 `SetWaveform`（其他版本的录制支持情况可能不同），因此仅传入 `.fst` 文件名还无法让导出的 DUT 包自动录制。

如果希望 `RunToffee` 为每个用例生成可供 `WaveInfo` 和 Surfer 查看的 FST 波形，需要 DUT 包实现 `SetWaveform`、通过 `GetWaveFormat()` 返回 `fst` 并实际写出文件。即便没有波形，用例结果和功能覆盖仍会正常保留；确实需要波形证据时，请改用支持录制的构建版本复验。

## UVS

- **编译与基本环境**：Picker v3.1.1 的 [UVS 编译配置](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/cmake/uvs.cmake)使用 `UVS_HOME` 和 `UVD_HOME`（其他版本请参考对应安装目录中的配置），同时需要将 `uvs` 加入 `PATH` 并按站点要求配置好许可证。
- **覆盖率与波形查询**：收集原生覆盖率需在运行环境中提供 `uvcov`（通常位于 `$UVS_HOME/bin`）。查询 USDB 需要 `UVD_HOME`，并从 `UVD_HOME` 与 `UVS_HOME` 的 `bin` 目录查找 `dap` 和 `usdbaccess`（实数变量不参与数字信号分析）。
- **浏览器查看**：在浏览器中使用 UVD 时，CMD 服务所在环境需安装 `uvd`、`usdbaccess` 并配置 [Xpra](09_web_xpra.md)。如果存在多个匹配的设计库，可在 `cmd_api.waveform_viewers.usdb.args` 中用 `--dbdir` 指定工作区内包含 `ddb.db` 的目录。

注意，UVS 运行时依赖编译期写入的原绝对路径下的设计 CDB，因此应在执行用例的工作区直接编译，搬移目录后需在新路径重建。同时 Master 不支持用压缩工作区启动 UVS：请在 `~/.ucagent/setting.yaml` 中设置 `launch.default_args.use_zip_workspace: false`，并保证子 Agent 能够通过同一绝对路径访问共享工作区。

## 核对仿真器产物 {#找到当前运行的证据}

用 `RunToffee()` 获取全量结果（可复用仍适用的完整运行），或用 `targets` 传入精确 pytest 节点定向执行。fixture 在推进仿真前调用 `toffee_register_dut(dut)`，并在收尾时调用 `Finish()`。VCS 的实例构造和覆盖率配置见 [VCS 专页](10_vcs.md)。

从 `RunToffee` 返回的 `coverage_reports` 取实际生成的报告路径，路径相对工程根目录。除功能覆盖外，Verilator 可生成原生覆盖率 HTML；VCS 和 UVS 可生成 `vendor-coverage.html` 和 `native-viewers.html`。在 Web 工作区中点击 **Open in browser** 打开 HTML。

用[本轮回执和日志](../04_case/toffee_ut/project.md#run-files)确认执行范围及输入版本。要检查某次输出，按[用例名查看波形](../04_case/toffee_ut/waveforms.md)。
