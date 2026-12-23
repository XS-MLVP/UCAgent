
# UnitTest 历史档案

当前 DUT 单元测试使用 [ToffeeUT](../ToffeeUT/README.md)，默认工作流为 `toffee-ut:ut`。启动步骤见[普通模式](../../../docs/content/01_start/02_normal_mode.md)。

历史档案见 [`docs/guides/`](docs/guides/) 和 [`docs/examples/`](docs/examples/)，其中的命令、格式和结果路径仅适用于当时的实现。原实现及用法见 [v2.3.2 的 UnitTest](https://github.com/XS-MLVP/UCAgent/tree/v2.3.2/ucagent/applications/UnitTest)；现行操作见 [ToffeeUT 用户指南](../ToffeeUT/docs/user-guide.md)。

历史用例源码（归档对应提交）：[Adder](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/Adder/unity_test/tests)、[Mux](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/Mux/unity_test/tests)、[FSM](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/FSM/unity_test/tests)、[ALU754](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/ALU754/unity_test/tests)、[uart_tx](https://github.com/XS-MLVP/UCAgent/tree/1fb3fb1fd5226691692ce23df3f03c9c2934b06e/examples/uart_tx/unity_test/tests)。另存有 [UART 测试模板实现报告](docs/examples/uart_tx/.TEST_TEMPLATE_IMP_REPORT.json)。当前可运行的[定向示例](../../../examples/ToffeeUT/README.md)只覆盖部分场景。
