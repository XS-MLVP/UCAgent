
# UnitTest 迁移说明

UnitTest 已退役；本目录只保存历史资料。当前 UCAgent 的 DUT 单元测试入口是 [ToffeeUT](../ToffeeUT/README.md)，默认工作流为 `toffee-ut:ut`。通过 `ucagent --list-apps` 查看当前安装可用的应用。

- 迁移旧工程时，用原始 RTL、规格与需求文件准备新的工作区，执行 `ucagent toffee-ut <workspace> <DUT>`。
- 将需要保留的测试移植为 Toffee 的 fixture、覆盖组和 pytest 用例，用 `RunToffee` 重新执行。逐例结果及实际采集的覆盖率、波形证据位于新工程的 `results/<run-id>/`（默认 `ut_project/` 下）。
- 构建后端通过 `runtime_options.ut_native_build_recipe.simulator` 或 `runtime_options.ut_simulator` 选择。各后端的输入要求与可采集证据见[仿真器配置和覆盖率](../../../docs/content/02_usage/15_simulators.md)。
- 增量任务可采用已有 Toffee 工程，保留未受影响的规格、环境与测试，并按当前变更范围重新验证。旧检查点和报告可用于查阅。

历史档案见 [`docs/guides/`](docs/guides/) 和 [`docs/examples/`](docs/examples/)，其中的命令、格式和结果路径仅适用于当时的实现。原实现及用法见 [v2.3.2 的 UnitTest](https://github.com/XS-MLVP/UCAgent/tree/v2.3.2/ucagent/applications/UnitTest)；现行操作见 [ToffeeUT 用户指南](../ToffeeUT/docs/user-guide.md)。

历史用例源码（归档对应提交）：[Adder](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/Adder/unity_test/tests)、[Mux](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/Mux/unity_test/tests)、[FSM](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/FSM/unity_test/tests)、[ALU754](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/ALU754/unity_test/tests)、[uart_tx](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/uart_tx/unity_test/tests)。另存有 [UART 测试模板实现报告](docs/examples/uart_tx/.TEST_TEMPLATE_IMP_REPORT.json)。当前可运行的[定向示例](../../../examples/ToffeeUT/README.md)只覆盖部分场景。
