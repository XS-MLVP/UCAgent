
# DesignWithPPA 设计与优化

`design-with-ppa` 先确保模块功能正确，再去比较候选实现的性能、功耗、面积和时序（注：PPA 数据为综合阶段的布局前估算值）。根据手头的输入选择对应工作流：

| 任务 | 工作流 | 前提 |
| --- | --- | --- |
| 根据需求设计或重构单元 | `unit-design-tdd` | 只读的 `{DUT}/README.md` 和 `{DUT}/spec/` |
| 优化或新增 Git 仓库中的一个模块 | `repo-module-tdd` | 源仓库 `SOURCE_PATH`、独立工作区和任务 `README.md` |

## 安装与环境

运行环境需要 Python 3.11+、`UCAgent>=2.6.0,<4.0.0`、Picker、Verilator（含 `verilator_coverage`）、Yosys 和 OpenSTA；仓库模块示例还需要 Git。请在 UCAgent 仓库根目录的全新虚拟环境中运行以下命令：

```bash
python3 -m pip install -e . 'vcdvcd>=2.3.5,<3'
ucagent --validate-plugin ./ucagent/applications/DesignWithPPA
command -v verilator
command -v verilator_coverage
```

确认插件校验通过，且后两条命令都打印出了可执行文件路径。示例 Makefile 会通过 `plugin.search_paths` 加载本地应用源码；如果环境里同时安装了 `ucagent-design-with-ppa` 包，同一个应用 ID 匹配到两处来源会报错 `ambiguous across installed and local sources`，换一个只装了上面依赖的干净虚拟环境即可。

下面两个例子任选其一，从仓库根目录开始执行。Make 默认使用 OpenCode，请先[配置模型](../01_start/00_installation.md#3-配置模型后端)。如果启动时出现 `[miss]` 提示，按提示补齐依赖后，在应用目录跑一遍 `make check-deps` 复查。

## 从需求设计矩阵乘法单元

这个 `unit-design-tdd` 示例自带规格文件。命令通过环境变量要求四类可比指标都不能出现退化：

```bash
cd ucagent/applications/DesignWithPPA
DESIGN_WITH_PPA_NO_REGRESSION_METRICS=performance,area,timing,power make run CASE=LowPrecisionMatMul2x2
```

1. 进入 `output/workspace_LowPrecisionMatMul2x2_verilog/task-N@LowPrecisionMatMul2x2@design-with-ppa@unit-design-tdd/` 工作区，先看 `LowPrecisionMatMul2x2/` 下的 `README.md` 和 `spec/`。流程会先写出 Python 参考实现与测试用例，再验证 RTL，最后迭代测量并优化 PPA。
2. 打开工作区的 `uc_test_report/index.html`，确认参考实现和最终 RTL 通过了同一套完整用例，且行覆盖率达标。
3. 对照 `design/<DUT>_ppa_dashboard.html` 与 `design/<DUT>_optimization_log.html`（这里 `<DUT>` 为 `LowPrecisionMatMul2x2`），查看每一轮的测算数据以及最终选出的版本。

遇到测试失败时，先根据 `Check` 返回的 `artifact` 和 `next_action` 排查；调试 RTL 可以让 Agent 调用 `InspectDesignWaveform` 定位第一处不符的波形。如果对照独立需求发现参考实现本身写错了，修正它并重建基线即可，不要削弱原有测试的断言。

## 优化仓库中的单个模块

`repo-module-tdd` 示例会先建一个包含字节加一模块的 Git 仓库，再在独立副本里做优化：

```bash
cd ucagent/applications/DesignWithPPA
make prepare-repo-demo-source
make run-repo CASE=repo_byte_increment SOURCE_PATH="$PWD/output/repo_demo_source"
```

1. 在 `output/workspace_repo_byte_increment_repo/task-N@repo_byte_increment@design-with-ppa@repo-module-tdd/` 中核对 `source_snapshot/`。换成自己的仓库时，注意 `SOURCE_PATH` 和工作区目录不能互相嵌套。
2. 建立基线前先确认任务目标、PPA 约定、参考实现和工作负载这四项——基线一旦冻结，修改它们就需要重新建工作区。随后的 `module_test_cases` 阶段会编写 pytest 用例，检查通过后测试集也会锁定。
3. 打开 `design/repo/delivery/summary.md`，核对源提交、基线数据和交付版本。顺着页面里的链接可以查看逐轮测量结果，再对照同目录下的 `interface_changes.md` 和 `changes.patch` 审查接口与代码改动。注意这里只验证了这一个模块，正式合入前仍需另行评审和集成补丁。

如果看到 `failed_unmeasured`，说明这次没拿到有效测量数据，并不是性能退化。按 `RunRepoValidation` 给出的诊断信息修好问题后，再重新测一遍即可。

[应用安装与其他示例](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/DesignWithPPA/README.md) · [仓库模块配置与交付](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/DesignWithPPA/docs/repo-module-tdd.md) · [返回应用中心](applications.md)
