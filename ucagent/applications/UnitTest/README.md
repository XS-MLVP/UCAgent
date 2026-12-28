
# UnitTest 迁移说明

UnitTest 已退役；本目录只保存历史资料。当前 UCAgent 的 DUT 单元测试入口是 [ToffeeUT](../ToffeeUT/README.md)，默认工作流为 `toffee-ut:ut`。通过 `ucagent --list-apps` 查看当前安装可用的应用。

迁移时，将原始 RTL、头文件、规格与需求整理到单独的来源目录，保留相对路径。不要把旧工作区整体传给 `--source`。旧 `.ucagent/`、运行结果和报告留在原处查阅，不能作为新工作流的进度或验收证据。

```bash
ucagent prepare-workspace --application toffee-ut:ut --source <来源目录> --workspace <新工作区> --dut <DUT>
ucagent toffee-ut <新工作区> <DUT> --backend opencode --no-embed-tools --tui --loop
```

- 将上述占位符替换为实际路径和设计名，完整示例见[普通模式](../../../docs/content/01_start/02_normal_mode.md)。使用仓库 Makefile 时选择 `APPLICATION=toffee-ut:ut`。
- 省略旧 `PREPARE_OPTIONS`（如 `simulator` 或 `blackbox`）。在启动配置中用 `runtime_options.ut_simulator` 选择仿真器，或在 `runtime_options.ut_native_build_recipe` 中登记 `source_file`、`simulator` 等构建输入，见[仿真器配置和覆盖率](../../../docs/content/02_usage/15_simulators.md)。
- 从 ToffeeUT 默认阶段开始，按[规格与验证合同](../ToffeeUT/src/toffee_ut/guide_doc/ut_contracts.md)重新登记需求和场景，不复制旧阶段、Checker、FG/FC/CK 标签、`unit_test.*` 配置或进度标记。需要参考模型或 Mock 时，在新配置中分别启用 `runtime_options.ut_reference_model` 或 `runtime_options.ut_mock_components`。
- 将需要保留的测试移植为 Toffee 的 fixture、覆盖组和 pytest 用例，用 `RunToffee` 重新执行。逐例结果及实际采集的覆盖率、波形证据位于新工程的 `results/<run-id>/`（默认 `ut_project/` 下）。
- 增量任务可采用已有 Toffee 工程，保留未受影响的规格、环境与测试，并按当前变更范围重新验证。

历史档案见 [`docs/guides/`](docs/guides/) 和 [`docs/examples/`](docs/examples/)，其中的命令、格式和结果路径仅适用于当时的实现。原实现及用法见 [v2.3.2 的 UnitTest](https://github.com/XS-MLVP/UCAgent/tree/v2.3.2/ucagent/applications/UnitTest)；现行操作见 [ToffeeUT 用户指南](../ToffeeUT/docs/user-guide.md)。

历史用例源码（归档对应提交）：[Adder](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/Adder/unity_test/tests)、[Mux](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/Mux/unity_test/tests)、[FSM](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/FSM/unity_test/tests)、[ALU754](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/ALU754/unity_test/tests)、[uart_tx](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/uart_tx/unity_test/tests)。另存有 [UART 测试模板实现报告](docs/examples/uart_tx/.TEST_TEMPLATE_IMP_REPORT.json)。当前可运行的[定向示例](../../../examples/ToffeeUT/README.md)只覆盖部分场景。
