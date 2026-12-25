
# DesignWithPPA

`DesignWithPPA` 是独立安装的 UCAgent 应用，提供：

- `AnalyzePPA`：基于 Verilog RTL 和多份 VCD/FST 波形生成面积、时序与功耗报告；
- `RunDesignConsistency`：复验同一套单元测试在 Python reference 和 RTL 上的独立结果，以及测试与 PPA 报告的一致性；
- `unit-design-tdd`：从 README 和设计 Spec 开始，生成并验证 Verilog 或 Chisel 单元模块，并执行 PPA 优化；
- [`repo-module-tdd`](docs/repo-module-tdd.md)：使用已有仓库提供的源码和依赖，在独立副本中优化或新增模块，完成单元测试、PPA 和补丁交付。入口为 `make run-repo SOURCE_PATH=... CASE=...`。

两个工作流的逐轮优化方向、改动和实测结果可通过自动生成的 [PPA 优化日志](docs/ppa-optimization-log.md)查看。

Python 发行包名为 `ucagent-design-with-ppa`，插件 ID 为 `design-with-ppa`。独立安装需要 Python 3.11 及以上和 `UCAgent>=2.6.0,<4.0.0`，以使用配套的 ToffeeUT 测试运行和波形查询接口。

## 构建与安装

使用同一检出的配套源码时，从 UCAgent 仓库根目录安装和验证。核心已声明 `uc-toffee[runner]` 和 `pylibfst`，另装 `vcdvcd`。若源码的核心版本号尚未达到应用声明的下限，这里的 `--no-deps` 可避免 pip 换成另一份核心：

```bash
python3 -m pip install -e . 'vcdvcd>=2.3.5,<3'
python3 -m pip install --no-deps -e ./ucagent/applications/DesignWithPPA
make -C ucagent/applications/DesignWithPPA validate
```

在同一 Python 环境安装和启动 `ucagent`。安装包通过 `ucagent.plugins` 注册应用；
启动时使用 `--application design-with-ppa:unit-design-tdd` 或 `--application design-with-ppa:repo-module-tdd`。

若环境中已安装符合 `UCAgent>=2.6.0,<4.0.0` 的核心，也可从仓库根目录构建并安装独立 wheel：

```bash
cd ucagent/applications/DesignWithPPA
python3 -m pip install build
python3 -m build .
python3 -m pip install dist/ucagent_design_with_ppa-*.whl
ucagent --list-apps
ucagent --validate-plugin design-with-ppa
```

设计工作流使用 Picker 和 Verilator 构建 RTL 仿真，使用 Yosys 做综合检查或模块接口提取。Verilog 模式的行覆盖率还需要 `verilator_coverage`；Chisel 模式使用锁定的 Chisel 7.15.0（Scala 2.13.18）、JDK 17 及 Mill 0.4.2。
默认 PPA 分析使用 Yosys 和 OpenSTA（`sta` 或 `opensta`）；分析后端与工艺的配置见 [PPA 后端与 PDK 接入](docs/ppa-backends.md)。`--backend` 选择的是 UCAgent 的模型执行后端，例如 `opencode`。

### 安装工具链

在 UCAgent 源码检出的 `ucagent/applications/DesignWithPPA` 目录，可以使用脚本在 Ubuntu/Debian 或 macOS 上安装下列依赖（已满足版本要求的组件会自动跳过，安装位置与可用选项见 `bash scripts/install_env.sh --help`）：

```bash
bash scripts/install_env.sh                 # yosys v0.68、OpenSTA >= 3.1.0、JDK 17、Mill 0.4.2，并预取 Chisel 7.15.0（Scala 2.13.18）依赖
bash scripts/install_env.sh --with-picker   # 额外从源码安装 picker 与 Verilator >= 5.020
```

只运行 Verilog 案例时可加 `--skip-chisel`。安装后将安装前缀的 `bin/` 和 `~/.local/bin` 加入 `PATH`。

手动安装如下：

- [yosys](https://github.com/YosysHQ/yosys) >= 0.68
- [OpenSTA](https://github.com/The-OpenROAD-Project/OpenSTA.git) >= 3.1.0

```bash
# yosys（Ubuntu 20.04 及以上，需启用 universe 源）
sudo apt-get update
sudo apt-get install -y yosys

# OpenSTA：universe 源中有 opensta 包（Focal/Jammy 版本为 2019 年快照，较旧）
sudo apt-get install -y opensta
```

universe 源中的 OpenSTA 版本较旧或所在发行版未收录时，可从源码构建当前版本：

```bash
sudo apt-get install -y git cmake tcl-dev swig bison flex libeigen3-dev zlib1g-dev
git clone https://github.com/The-OpenROAD-Project/OpenSTA.git
cd OpenSTA
cmake -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j "$(nproc)"
sudo cmake --install build
```

安装后确认 `yosys -V` 正常输出、`sta` 命令在 `PATH` 中（插件对 `sta`/`opensta` 两种命令名都能识别）。Ubuntu 仓库中的 yosys 版本较旧时，也可以改用 [oss-cad-suite](https://github.com/YosysHQ/oss-cad-suite-build) 预编译包或从 [yosys 源码](https://github.com/YosysHQ/yosys) 编译。也可以用 `make check-deps` 一次性检查 picker、yosys、OpenSTA 与 backend 是否就绪。

## 运行设计案例

从安装包运行时，将案例目录复制到一个新工作区，作为与 DUT 同名的子目录。安装包的案例位于
Python 环境数据目录的 `share/ucagent-design-with-ppa/cases/`：

```bash
data_dir=$(python3 -c 'import sysconfig; print(sysconfig.get_path("data"))')
mkdir -p workspace
cp -R "$data_dir/share/ucagent-design-with-ppa/cases/LowPrecisionMatMul2x2" workspace/
DESIGN_WITH_PPA_NO_REGRESSION_METRICS=performance,area,timing,power \
ucagent workspace LowPrecisionMatMul2x2 --application design-with-ppa:unit-design-tdd \
  --output design --backend opencode --mcp-server-no-file-tools --tui --loop
```

该案例要求所有可比指标不退化，所以上述命令保护四类指标。同一套单元测试分别验证 Python
reference 和 RTL；通过 `RunDesignTests` 调试已有 Python 用例，通过 `Check` / `Complete` 运行阶段门禁。

### Make 命令

在 `ucagent/applications/DesignWithPPA` 目录运行：

| 命令 | 用途 |
| :--- | :--- |
| `make help` | 显示所有快捷命令、默认 workspace 和可覆盖变量。 |
| `make validate` | 验证本地插件描述、资源和 Python 依赖。 |
| `make check-deps` | 检查 Picker、Yosys、OpenSTA 和 `BACKEND` 命令。 |
| `make test` | 运行 DesignWithPPA 插件回归测试。 |
| `make package` | 构建 sdist 和 wheel。 |
| `make run` | 以 Verilog 模式运行 `CASE` 指定的内置案例。 |
| `make chisel-toolchain` | 检查 JDK 17 及 Mill 0.4.2。 |
| `make run-chisel` | 以 Chisel 7 模式运行 `CASE` 指定的内置案例。 |
| `make run-repo` | 运行 [仓库模块开发](docs/repo-module-tdd.md)，需指定 `SOURCE_PATH`。 |
| `make dashboard` | 通过本地 HTTP 服务打开生成的 PPA 看板资源。 |
| `make clean` | 删除插件目录下的 `output/`、`log/`、构建产物、覆盖率报告和 Python 缓存。请先停止任务。外部 `WORKSPACE_ROOT` 保留。 |

常用示例：

```bash
make validate
make test
DESIGN_WITH_PPA_NO_REGRESSION_METRICS=performance,area,timing,power make run
CASE=modular_alu_with_ex_verilog make run
DESIGN_WITH_PPA_NO_REGRESSION_METRICS=performance,area,timing,power make run-chisel
make dashboard DASHBOARD_WORKSPACE=output/workspace_LowPrecisionMatMul2x2_verilog/task-1@LowPrecisionMatMul2x2@design-with-ppa@unit-design-tdd
```

`make run` 和 `make run-chisel` 会优先使用同一仓库中的 UCAgent 源码入口；源码入口不存在时才使用 `PATH` 中已安装的 `ucagent`。默认运行 `LowPrecisionMatMul2x2`，生成内容位于：

```text
output/workspace_LowPrecisionMatMul2x2_verilog/task-N@LowPrecisionMatMul2x2@design-with-ppa@unit-design-tdd
output/workspace_LowPrecisionMatMul2x2_chisel/task-N@LowPrecisionMatMul2x2@design-with-ppa@unit-design-tdd
```

Web Launch 可直接选择案例目录中的 `README.md` 和 `spec/` 下的 Markdown 文件，也可从上一级目录选中 `<DUT>/README.md` 和对应的规格。仓库模式的规格可选，源仓库需另行配置。多个任务共存或查看 Chisel 结果时，请用 `DASHBOARD_WORKSPACE` 指定对应的编号任务目录。

主要覆盖变量如下：

| 变量 | 默认值 | 用途 |
| :--- | :--- | :--- |
| `CASE` | `LowPrecisionMatMul2x2` | 选择 `cases/` 下的案例。 |
| `CASE_SOURCE_ROOT` | `cases` | 指定案例输入根目录。 |
| `WORKSPACE_ROOT` | `output` | 指定生成 workspace 的根目录。 |
| `DASHBOARD_WORKSPACE` | 唯一的 Verilog 编号任务 | 指定生成看板的编号任务目录，将示例中的 `task-1` 换成实际分配的任务号。 |
| `OUTPUT` | `design` | 指定 workspace 内的设计输出目录；直接运行 `ucagent` 时用 `--output`。 |
| `BACKEND` | `opencode` | 指定 UCAgent 的模型执行后端。 |
| `ARGS` | 空 | 向 `ucagent` 追加参数。 |
| `PORT` | `8000` | 指定 `make dashboard` 的 HTTP 端口。 |
| `CHISEL_JAVA_HOME` | 用户级 JDK 17 路径 | 指定 Chisel 模式使用的 JDK。 |

例如：

```bash
CASE=LowPrecisionMatMul2x2 BACKEND=opencode DESIGN_WITH_PPA_NO_REGRESSION_METRICS=performance,area,timing,power \
  ARGS='--override design_with_ppa.min_optimization_iterations=3' make run
PORT=8080 make dashboard DASHBOARD_WORKSPACE=output/workspace_LowPrecisionMatMul2x2_verilog/task-1@LowPrecisionMatMul2x2@design-with-ppa@unit-design-tdd
```

## 最终交付报告

`unit-design-tdd` 最终门禁和 `RunDesignConsistency` 核对 Python reference 与 RTL 的完整节点集，
要求所有节点通过。打开工作区根目录下的 `uc_test_report/index.html` 查看最终 RTL 用例及各阶段状态；
同次运行的机器报告为 `uc_test_report/toffee_report.json`。
