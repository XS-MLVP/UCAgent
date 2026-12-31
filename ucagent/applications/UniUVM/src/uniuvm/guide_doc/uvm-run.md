# run.yaml 编写规范

`run.yaml` 与 `testbench.yaml`、`testplan.yaml` 位于同一目录。它描述一套仿真器环境和本次回归的运行参数。直接编辑此文件。编译和运行工具只读取配置，`runs/` 下的快照用于复现，不能代替项目配置。

## 基本配置

新建时显式写出以下六项。示例选用 Verilator，实际填写当前项目选定的后端。更新时保留仍然适用的设置和注释。

```yaml
simulator: verilator
cases: all
seeds: [1]
jobs: auto
compile_timeout_seconds: 600
timeout_seconds: 60
```

| 字段 | 取值与含义 |
| --- | --- |
| `simulator` | `vcs` 或 `verilator`。已有文件中的设置优先。新建时按用户指定的后端或当前任务提示填写。未指定时启动器读取 `UCAGENT_UVM_SIMULATOR`，默认 `vcs`。 |
| `cases` | `all` 或非空且不重复的 `testpoints[].cases[].id` 列表，例如 `[adder_smoke, wrap_to_zero]`。不要填写 testpoint ID、中文名或带 `_test` 后缀的 UVM 类名。 |
| `seeds` | 非空且不重复的整数列表，每项在 1 至 2147483647 之间。每条用例分别执行所有 Seed。 |
| `jobs` | 运行必填。`auto` 根据可用 CPU、`UCAGENT_UVM_MAX_JOBS` 和任务数确定并发，正整数指定并发上限，1 表示串行。 |
| `compile_timeout_seconds` | 单次编译超时，单位秒，正整数。 |
| `timeout_seconds` | 每个用例与 Seed 组合的仿真超时，单位秒，正整数。 |

## 本机环境

先核对所选后端、已有配置和启动时的工具路径。VCS 使用 `vcs` 和 `urg`，Verilator 使用 `verilator` 和 `verilator_coverage`。两者均使用项目提供的 UVM 1.2。工具已在当前环境可用时，省略 `environment`。

以下示例展示可选字段。只填写经确认的路径，不要照抄示例目录。

```yaml
simulator: vcs
environment:
  setup: ./scripts/vcs-env.sh
  executable: /opt/eda/vcs/bin/vcs
  coverage_executable: /opt/eda/vcs/bin/urg
jobs: auto
```

- `setup` 指向可信的 Bash 脚本。编译、每次仿真和覆盖率分析分别在子进程中加载脚本。脚本已将工具加入 `PATH` 时，只需填写这一项。
- `executable` 指定编译器，`coverage_executable` 指定覆盖率工具。可填写命令名或路径。路径相对 `run.yaml` 解析，也可用绝对路径。不要把参数、`source` 或多条命令写入这些字段。
- 启动提示只反映加载项目脚本之前的 `PATH`。未找到工具时，核实用户提供的脚本、项目文档和编译日志。无法确认时说明缺少的工具及所需路径，不要猜测安装位置、写入密钥或擅自切换后端。
- 切换后端时核对以上字段和自定义命令，重新编译并建立回归基线。定向补测与最终回归沿用基线配置。

## 自定义命令

通常省略 `compile_command` 和 `run_command`，由后端提供完整参数。仅在默认命令无法满足项目要求时覆盖。每个字段都是非空字符串列表，每个元素对应一个参数，不经过 Shell 拼接。

| 字段 | 约束 |
| --- | --- |
| `compile_command` | 优先于 `environment.executable`。必须单独放置一次 `"{compile_args}"`，由 Runner 传入本次构建的 `-f <构建目录>/tb/filelist.f`、波形宏及后端参数。无需重复列出 UVM 库和测试平台源码。将可执行文件输出到 `"{simv}"`。 |
| `run_command` | 必须包含 `{test_name}` 和 `{seed}`，可用 `{simv}`、`{case_id}`、`{coverage_dir}`、`{coverage_test_name}`。按后端传递测试类名和随机种子。 |

编译与仿真命令应配套启用覆盖率。VCS 的 `{coverage_dir}` 指向 VDB 目录，Verilator 的同名占位符指向 `coverage.dat` 文件。每次仿真须输出非空 `wave.vcd` 和 UVM 结果摘要。常规日志默认使用 `UVM_MEDIUM`。
