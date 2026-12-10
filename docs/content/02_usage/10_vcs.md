
# ToffeeUT 仿真器与结果查看

ToffeeUT 通过 Picker 导出原生 DUT，再由 Toffee 托管的 pytest 执行用例。先安装[前置工具](../01_start/00_installation.md)和所选仿真器；Picker、UCAgent 与生成的 Python 包应使用匹配的 Python 环境和原生库。

| 后端 | 主输入 | Picker 访问模式 | 原生波形 | 原生代码覆盖 |
| --- | --- | --- | --- | --- |
| Verilator | Verilog/SystemVerilog | `mem_direct` | FST | DAT，支持物理行审阅与精确计数对比 |
| VCS | Verilog/SystemVerilog | `dpi` | FSDB | VDB，使用 Picker/UCAPI 查询累计指标及可定位未命中项；多实例使用 `urg` 合并 |
| GSim | 一个完整的 FIRRTL `.fir` circuit | `mem_direct` | 不支持 | 不支持 |
| UVS | Verilog/SystemVerilog | `dpi` | USDB | 每实例 CDB，由 `uvcov` 生成原生指标摘要 |

四种后端均保留 pytest 精确结果与 Toffee 功能覆盖。Verilator 和 VCS 默认执行物理行覆盖审阅。VCS 不提供精确点计数差分，补测后用新全量验证覆盖变化。UVS 保留原生语句、条件、翻转和 FSM 指标，不将其当作物理行计数。

## 在 ToffeeUT 工程选择仿真器

准备 RTL 和规格后选择 `--application toffee-ut:ut`。若要登记可复用构建配方，通过 `--config` 传入以下 YAML：

```yaml
runtime_options:
  ut_native_build_recipe:
    simulator: vcs
    source_file: Adder/Adder.v
    top: Adder
```

路径相对于工作区。未登记配方时，可用 `runtime_options.ut_simulator` 选择后端，并在 `BuildToffeeDUT` 调用中提供实际输入。复用已有 Picker 包时，通过 `runtime_options.ut_dut_package` 指定工作区内的相对目录，包声明的仿真器和导出的 DUT 接口须与工作流一致。GSim 的顶层是 FIRRTL `circuit`，使用单一 `.fir` 输入，无需 Verilog 文件列表、include 或宏。

## 仿真器环境配置（VCS）

本节假定 VCS、Verdi 和许可证已按站点要求配置好，当前终端已激活 UCAgent Python 环境，并能找到 `picker`、`vcs` 和 `verdi`。

FSDB 分析使用 wavekit，并依赖 Verdi 的 NPI 库 `libNPI.so`。在启动 UCAgent 的同一 Bash 终端中，按实际安装路径配置：

```bash
export VERDI_HOME=/path/to/verdi/version
export WAVEKIT_NPI_LIB="$VERDI_HOME/share/NPI/lib/linux64/libNPI.so"
export LD_LIBRARY_PATH="$(dirname "$WAVEKIT_NPI_LIB")${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export GLIBC_TUNABLES=glibc.rtld.optional_static_tls=262144
```

| 配置 | 用途 |
| --- | --- |
| `VERDI_HOME` | Verdi 安装根目录，已有 EDA 环境正确设置时直接沿用。 |
| `WAVEKIT_NPI_LIB` | 显式指定 `libNPI.so` 的完整路径。 |
| `LD_LIBRARY_PATH` | 为 NPI 及其依赖提供动态库搜索路径，保留已有内容。 |
| `GLIBC_TUNABLES` | 为 VCS 动态库预留静态 TLS 空间，须在启动 Master/UCAgent 前设置。 |

以上是常见安装布局；路径不同时使用实际的 `libNPI.so`。已有环境能通过 `VERDI_HOME` 找到 NPI 时，不必重复设置显式路径。更多配置说明见[波形分析文档](../03_develop/10_waveform_analysis.md)。

用以下命令查看配置值：

```sh
echo "WAVEKIT_NPI_LIB=$WAVEKIT_NPI_LIB"
echo "LD_LIBRARY_PATH=$LD_LIBRARY_PATH"
echo "GLIBC_TUNABLES=$GLIBC_TUNABLES"
```

确认路径与实际安装位置一致。

终端输出示例：

```text
WAVEKIT_NPI_LIB=/path/to/verdi/version/share/NPI/lib/linux64/libNPI.so
LD_LIBRARY_PATH=/path/to/verdi/version/share/NPI/lib/linux64
GLIBC_TUNABLES=glibc.rtld.optional_static_tls=262144
```

通过浏览器查看 Verdi 前，请按 [Xpra 图形应用](09_web_xpra.md) 完成服务端安装与配置。

## 配置其他后端

- **Verilator**：确认 `verilator`、`verilator_coverage` 和 Picker 所需原生编译工具均可用。
- **GSim**：将 `gsim` 加入 `PATH`；使用实际用例结果和功能覆盖。GSim 下的失败无法提供波形根因证据；保留失败结果，要求波形取证时用支持波形的构建复验。
- **UVS**：将 `uvs`、`uvcov` 加入 `PATH`，或在 `$UVS_HOME/bin` 提供 `uvcov`。设置 `UVS_HOME`、`UVD_HOME`，以便用 `usdbaccess` 和 `dap` 查询 USDB。UVS 运行时需要访问编译阶段写入的原绝对路径下的设计 CDB。应在执行用例的工作区构建；搬移后，先在目标环境重新构建再收集覆盖。

## 从 Web Master 启动

按 [Master 模式](../01_start/04_master_mode.md) 导入源文件和规格，在 **Picker Simulator** 选择后端，完成编译后选择 **UT** 启动。GSim 将 `.fir` 标为 **Main RTL**，顶层选择可使用解析出的 circuit 名。后端置灰时检查 Master 的 `PATH` 和 Picker，点击 **Refresh** 重新检测。

本机 UVS 任务应在同一工作区完成编译和仿真。在 Master 配置中设置 `launch.default_args.use_zip_workspace: false`；下载并解压工作区无法保持 UVS 原编译目录。共享工作区和浏览器设置见 [Web Master](07_web_master.md)。

## 查看运行证据

使用 `RunToffee()` 执行登记的全量用例，或按精确 pytest 节点定向复跑。fixture 在 reset 或事务前调用 `toffee_register_dut(dut)`，最后调用 `Finish()`。构造 VCS DUT 时，先通过 `toffee_ut_sim_args(DUTClass, *sim_args)` 获取参数，使每个实例使用独立 VDB；其他后端可用同一 fixture 原样传递参数。

| `ut_project/results/<run-id>/` 下的路径 | 证据 |
| --- | --- |
| `cases.json`、`junit.xml`、`stdout.log`、`stderr.log` | 精确用例结果及诊断 |
| `receipt.json`、`manifest.json` | 本轮运行选择与工件身份 |
| `RunToffee` 返回的覆盖报告链接 | Toffee 功能覆盖及 Verilator 覆盖；VCS/UVS 的 `vendor-coverage.html` 提供原生查看器链接 |
| `waveforms/` | `WaveInfo` 可按精确用例节点和运行 ID 查询的录制文件 |

在 UCAgent 工作区浏览器打开报告或波形。Verdi/UVS 覆盖率按钮使用 [Xpra 服务](09_web_xpra.md)。信号、时间窗和浏览器波形入口见[波形分析与查看器](../03_develop/10_waveform_analysis.md)。
