
# 使用 VCS 验证与查看结果

本文用 `Adder` 演示 VCS 环境配置、Web Master 启动、VDB 覆盖率和 FSDB 查看。先完成[前置依赖安装](../01_start/00_installation.md)，准备 RTL、规格和模型后端。命令行任务选择 `--application toffee-ut:ut`，按[仿真器指南](15_simulators.md#选择和构建-dut)在构建配方中指定 `simulator: vcs`。

## 仿真器环境配置（VCS）

本节假定 VCS、Verdi 和许可证已按站点要求配置好，当前终端已激活 UCAgent Python 环境，并能找到 `picker`、`vcs` 和 `verdi`。Picker 编译还需要 `VCS_HOME` 和 `VERDI_HOME` 指向实际安装目录。

FSDB 分析使用 wavekit，并依赖 Verdi 的 NPI 库 `libNPI.so`。在启动 UCAgent 的同一 Bash 终端中，按实际安装路径配置：

```bash
export VCS_HOME=/path/to/vcs/version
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

以上是常见的安装布局，路径不同时按实际的 `libNPI.so` 位置调整即可；如果已有环境已经能通过 `VERDI_HOME` 找到 NPI，也不必重复显式指定。更多配置说明见[波形分析文档](../03_develop/10_waveform_analysis.md)。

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

## 从 Web Master 启动 VCS

### 同机运行时使用共享工作区

Master 与子 Agent 同机、同用户运行且需要在线查看时，将以下配置合并到 `~/.ucagent/setting.yaml`，保留已有的 `launch` 配置：

```yaml
launch:
  default_args:
    use_zip_workspace: false
```

子 Agent 会直接使用 Master 编译出的工作区，录制、覆盖率数据库和签名查看元数据保留在实际运行路径。然后从已配置的终端启动：

```bash
ucagent --as-master-persist --as-master
```

打开 `http://localhost:8800`。远程部署与认证配置见 [Web Master 使用指南](07_web_master.md)。注意，在另一个终端执行 `export` 不会影响已经启动的进程；需要更新环境变量时，请先妥善处理运行中的任务再重启服务。

### 在 Launch 页面编译并启动

按 [Master 模式](../01_start/04_master_mode.md) 导入 RTL 和规格，标记 **Verification Needs** 并选择顶层模块。编译前在 **Picker Simulator** 中选择 **VCS**；编译完成后用 **UT** 启动。切换仿真器后需要重新编译。

Launch 自动生成并执行 Picker 命令，使用 `--sim vcs`、DPI 访问（`--rw dpi`）、`-c` 和 FSDB 输出。下面是命令预览示意，无需手动执行：

```bash
picker export /path/to/Adder.v --sim vcs --rw dpi \
  --sname Adder --tname Adder --tdir /path/to/workspace/ \
  -c -w /path/to/workspace/task-1@Adder@toffee-ut@ut/Adder.fsdb
```

![Launch 页面中选择 VCS、编译 DUT 和启动任务](resource/vcs_launch.png)

图中编译已完成，尚未点击 **Launch Task**；截图使用了压缩工作区。同机共享工作区的启动命令指向本地目录。

如果使用 Verdi 2024.09 或更新版本，且默认 PLI 方式与站点安装不兼容，可按 [Picker 的 VCS 编译配置](https://github.com/XS-MLVP/picker/blob/v3.1.1/template/lib/cmake/vcs.cmake)在 **Picker Arguments** 中加 `--verdi-mode modern` 后重新编译。

## 查看进度和报告

在 **Task** 页面可以查看任务状态和运行输出。Agent 注册后，从 **Dashboard** 打开对应 Agent 页面，即可查看阶段进度、产物和控制台输出。阶段检查通过说明该阶段门禁已经满足，具体 DUT 用例是否全部通过仍需以当前运行的 `cases.json` 和用例诊断为准。

![Agent 页面中的阶段、工作区文件和控制台](resource/vcs_task_progress.png)

上图展示了页面的主要区域布局。单元测试结果默认存放在 `ut_project/results/` 下：在工作区文件区点击 **View** 可预览 Markdown，点击 **Open in browser** 可打开 HTML。完整的报告与日志路径说明见[当前运行证据](../04_case/toffee_ut/project.md#run-files)。按用例记录的问题默认位于 `ut_project/docs/bugs/`，可根据报告里的 run 和精确用例节点查找对应的波形录制。

## 查看 VDB 覆盖率

测试 fixture 使用 `DUTClass(*toffee_ut_sim_args(DUTClass, *sim_args))` 构造实例，在 reset 前调用 `toffee_register_dut(dut)`，并在结束时调用 `Finish()`，将各实例的 VDB 写入当前运行目录。测试完成后，如果需要合并多份数据库，运行器会自动调用 `urg`，再通过 DUT 包内的 `coverage/coverage` 工具查询累计指标和可定位到源码行的行覆盖缺口（分支和翻转未命中以累计计数汇总）。

要在线浏览 VDB，可打开 `RunToffee` 返回的 `vendor-coverage.html`，点击其中的原生查看器链接在 Verdi 中打开。注意该链接使用报告里写入的绝对路径；即使归档回传保留了数据库，打开查看器的 CMD 服务仍需能访问该原始路径。

在任务过程中，可用 `CoverageInfo` 查询覆盖率指标和缺口；补充用例后可按精确节点定向复跑，最后再调用 `RunToffee()` 获取全量覆盖率，并结合本轮证据和排除说明逐项审阅。

## 查看 FSDB 波形

1. 从 CASE 报告或 `cases.json` 找到对应的 run 和精确用例节点。`cases.json` 中的 `waveforms[].path` 以及 `WaveInfo` 返回的 `waveform` 都是相对于测试工程的路径。在文件区从工作区根目录进入 `ut_project/`（或实际的 `--output` 目录），顺着路径找到 `.fsdb` 文件后点击 **Wave**。
2. 默认查看器会在 Xpra 中启动服务端 Verdi；若页面弹出登录提示，使用当前 CMD 或 Master 的认证凭据登录。
3. 查看波形时，结合真实时钟边沿和事务上下文对比输入、输出与预期结果。注意波形时间戳与测试日志中的周期数并不相同。

请等测试写完波形再打开，并保留同一次构建生成的 `*.daidir/simv.kdb` 及相关源码：

- Picker v3.1.1 会自动给 VCS 传入 `-kdb`；如果直接使用 VCS 构建或使用其他 Picker 版本，请检查实际编译命令并按需添加 `-kdb`。
- 即使没有设计数据库，查看器也可以加载已关联的 Verilog/SystemVerilog 源码。如果工作区内存在多份匹配的数据库，可在 `cmd_api.waveform_viewers.fsdb.args` 的 `"--"` 参数前加入 `"--dbdir", "Adder/libDPIAdder.so.daidir"` 来指定正确的库目录。

如果查看元数据中记录了窗口和游标位置，启动器会按 FSDB 的原生时间单位恢复视图。遇到时间单位或 Tcl 启动报错时，可在 Xpra 诊断中查看应用输出与退出码。

![Verdi 在浏览器中显示 RTL 和 FSDB 波形](resource/vcs_waveform_result.png)

`.fsdb.json` 由查看工具生成并签名，请将它与录制文件及关联工件一起保留。如果搬移工作区导致原有元数据失效，可按[波形分析与查看器](../03_develop/10_waveform_analysis.md)的方法从原录制新建普通查看入口。任务退出后，需要从能够访问该工作区的 CMD 服务打开查看器。

## 常见问题

| 现象 | 优先检查 |
| --- | --- |
| Launch 中 VCS 置灰 | Master 的 `PATH` 中是否有 `picker`、`vcs`；修复后刷新检测。 |
| 编译或运行报许可证错误 | 核对站点许可证配置、服务连通性和原始错误。 |
| 没有原生覆盖率 | 核对 `RunToffee` 的诊断和本轮日志，确认 Picker 构建启用 `-c`、生成了 `coverage/coverage`，且 fixture 调用了 `Finish()`；合并多份 VDB 还需 `urg`。 |
| WaveInfo 无法读 FSDB | 检查当前 Python 的 wavekit、NPI 及动态库依赖；更新环境后重启。 |
| 能读 FSDB，但浏览器打不开 Verdi | 检查 `verdi`、许可证和 [Xpra 会话诊断](09_web_xpra.md)。 |
| 设计数据库不匹配或有多份 | 使用同一次构建的 FSDB、数据库和源码，按诊断选择数据库或重新编译。 |
| 找不到报告或波形 | 确认当前工作区和运行 ID，测试是否完成、波形是否启用，以及归档或同步是否保留了运行目录。 |
