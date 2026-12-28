
# Mock 依赖组件

被测模块可能依赖总线、缓存等外部组件。当依赖尚未实现，或需要隔离被测模块时，可用 Mock 模拟依赖组件的接口行为。

## 以 Sbuffer 为例

Sbuffer 的测试需要模拟总线握手，分别提供发送端和接收端行为。在仓库根目录启动单元测试：

```bash
make test_Sbuffer ARGS='--override runtime_options.ut_mock_components=True'
```

也可将 `runtime_options.ut_mock_components: true` 写入任务 YAML，用 `CFG=<配置文件>` 加载。

1. 在单元测试环境中实现最小的 producer/consumer 替身，按接口合同约束合法握手与时序。
2. 在 `ut_project/conftest.py` 注册使用的夹具，每个用例隔离替身状态并正确清理。
3. 用 `@pytest.mark.selftest` 和 `@pytest.mark.mockcheck` 标记替身自检；用 `RunToffee` 运行并核对真实行为。自检覆盖合法控制以及应被拒绝的错误控制，自检通过不计作 DUT 功能通过。

工程结构、运行选项和证据目录见 [单元测试用户指南](../../ucagent/applications/ToffeeUT/docs/user-guide.md)。
