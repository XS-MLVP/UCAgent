
# Formal 形式化验证

Formal（`formal:formal`）使用 SVA 和 FormalMC 对 RTL 做形式化验证；如果需要做仿真单元测试，请选择 `toffee-ut:ut`。应用总览见[按任务选择应用](applications.md)，基础环境见[安装与环境自检](../01_start/00_installation.md)。

## 1. 准备

- **输入**：准备一份独立的 `README.md`，以及顶层 `<DUT>.v`/`.sv`（要求顶层模块名与文件名一致、采用 ANSI 端口声明，且全部依赖文件完整）。如果有 `<DUT>_Doc/` 目录，会自动复制到 `<DUT>/Doc/`。
- **依赖**：需要 Python ≥ 3.11 和 UCAgent（框架 wheel 包不含 Formal）。源码模式下会自动发现该应用，也可以在同一环境中手动安装并校验：

```bash
python -m pip install ./ucagent/applications/Formal
ucagent --validate-plugin formal
```

要执行真正的形式化证明，环境里必须在 `PATH` 上找到华大九天 `FormalMC` 并配好有效授权（Python 安装包和 Docker 镜像里都不自带该工具）。

## 2. 用 Adder 检查属性

在仓库根目录执行：

```bash
make formal_Adder
```

这条命令会用 `examples/Formal/Adder` 准备好 `workspace/formal_Adder/` 并打开 TUI，进入后输入 `loop` 即可启动。示例里的 Adder 把 `sum` 故意少写了一位，跑完预期会出现反例供分析。如果要验证自己的 DUT，按下面方式启动：

```bash
ucagent prepare-workspace --application formal:formal \
  --source /path/to/Adder --workspace ./formal-workspace --dut Adder
ucagent formal ./formal-workspace Adder --output formal_test --tui
```

## 3. 检查点

请保持 `--output formal_test`。主流程会在 `formal_test/.formal_records.yaml` 中维护所有状态和记录，并由此渲染出文档、SV 和 TCL 脚本。Agent 每次先调用 `Check` 校验结果，写好阶段日志后再用 `Complete` 推进。如果有额外的反例测试或静态分析文件，按当前阶段的提示处理即可。

1. **基本信息**：填写 `basic_info` 生成 `02_{DUT}_basic_info.md`；规格中保留 `FG-API` 和 `FG-COVERAGE`，并为每个检测点（CK）补全 `sva_body`。
2. **脚本与日志**：运行 FormalMC。`avis.log` 需要能正常解析出结果且 blackbox 数量为 0；跑出的 `FALSE` 留到下一步集中分析。
3. **环境分析**：对 `TRIVIALLY_TRUE` 填写 `<TT>` 说明，对 `FALSE` 或失败的 Cover 填写 `<FA>` 分析；遇到 `ENV_PENDING` 先修好环境问题再重跑。全部通过后会生成 `07_{DUT}_env_analysis.md`。
4. **覆盖率与总结**：要求 Nets COI 达到 90% 以上，不足时对照 `tests/avis/fanin.rep` 补充断言；最后填写 `summary`，生成 `05_{DUT}_formal_summary.md`。

## 4. 结果与边界

验收时从当前工作区的 `formal_test/.formal_records.yaml` 看起（Make 示例对应 `workspace/formal_Adder/`，上面的自定义命令对应 `formal-workspace/`）。

- 对照同目录生成的 `01`、`02`、`03`、`05`、`07` 文档核对规格、环境分析和总结。只有在确认存在 `RTL_BUG` 时才需要查看 `04_{DUT}_bug_report.md`；没有确认缺陷时保留 `bugs: []` 即可。
- 实际跑工具的脚本和日志放在 `formal_test/tests/` 下，可以核对 `{DUT}_checker.sv`、`{DUT}_wrapper.sv`、`{DUT}_formal.tcl`、`avis.log` 和 `avis/fanin.rep`。

看结果时有几点边界需要注意：`TRUE` 只在当前的 RTL 代码、参数和 `assume` 约束下成立，而 `TRIVIALLY_TRUE` 说明条件退化或约束过强，不算有效通过；遇到 `FALSE` 时，先排除环境配置和属性编写错误，再记为 RTL 缺陷；COI ≥ 90% 衡量的是电路结构影响范围，和功能覆盖率是两回事。

## 5. 失败处理

- **命令缺失或加载失败**：确认 UCAgent 和 Formal 装在同一个 Python 环境中；源码模式下请切到仓库根目录用 `python -m ucagent` 启动。
- **渲染失败或找不到模块头**：核对顶层文件、模块名、ANSI 端口格式与依赖文件是否齐全。修复时只需修改 `.formal_records.yaml`，改完再跑 `Check`。
- **FormalMC 失败、超时或 blackbox 非 0**：排查 `PATH`、授权以及脚本是否包含全部 RTL。只要工具没能给出有效结果，就属于环境问题，不要记成 `RTL_BUG`。
- **TRIVIALLY_TRUE 或 FALSE 难以归因**：结合 `guide_doc/env_analysis.md`，对照反例、`assume` 约束和独立规格来定位问题。如果 COI 低于 90%，针对未覆盖到的信号补充断言。

全部阶段、字段和规则见[Formal 应用说明](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/Formal/README.md)、[工作流配置](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/Formal/src/formal/workflows/formal.yaml)和[示例与产物](https://github.com/XS-MLVP/UCAgent/blob/main/examples/Formal/README.md)。
