
# UnitTest 迁移说明

UnitTest 已停止维护。当前 UCAgent 的 DUT 验证入口是 [ToffeeUT](../ToffeeUT/README.md)。
默认工作流为 `toffee-ut:ut`，原 `unittest`、`incremental` 和 `vibe` 工作流已退出应用列表。

- 迁移旧工程时，用原始 RTL、规格与需求文件准备新的工作区，执行 `ucagent toffee-ut <workspace> <DUT>`。
- 将需要保留的测试移植为 Toffee 的 fixture、覆盖组和 pytest 用例，用 `RunToffee` 重新执行。测试、覆盖率和波形证据位于 `ut_project/results/<run-id>/`。
- 用 `ut_native_build_recipe.simulator` 或 `ut_simulator` 选择构建后端；支持 Verilator、VCS、GSim 和 UVS。输入要求与可用证据见[仿真器配置和覆盖率](../../../docs/content/02_usage/15_simulators.md)。
- 增量任务可采用已有 Toffee 工程，保留未受影响的规格、环境与测试，并按当前变更范围重新验证。旧检查点和报告可用于查阅。

[`docs/`](docs/) 存放历史说明与示例报告。原实现及其历史用法可在 [迁移前版本](https://github.com/XS-MLVP/UCAgent/tree/751c7a0f/ucagent/applications/UnitTest) 查阅。
