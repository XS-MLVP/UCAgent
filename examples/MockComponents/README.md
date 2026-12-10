
# Mock依赖组件 (Mock Component)

在数字电路领域，有很大一部分组件功能不是独立的，需要依赖多个组件才能工作，例如Cache，总线等。
在验证这些模块时，需要给DUT接上这些依赖才能工作，而这些依赖模块有些还没有实现，或者为了隔离测试，需要使用模拟的组件。
因此需要在测试时，对这些依赖组件进行模拟，我们称为Mock组件。

## 以 Sbuffer 为例

Sbuffer 的测试需要模拟总线握手，分别提供发送端和接收端行为。在仓库根目录启动 ToffeeUT：

```bash
make test_Sbuffer ARGS='--override runtime_options.ut_mock_components=True'
```

也可将 `runtime_options.ut_mock_components: true` 写入任务 YAML，用 `CFG=<配置文件>` 加载。

1. 在 ToffeeUT 环境中实现最小的 producer/consumer 替身，按接口合同约束合法握手与时序。
2. 在 `ut_project/conftest.py` 注册使用的夹具，每个用例隔离替身状态并正确清理。
3. 用 `@pytest.mark.selftest` 和 `@pytest.mark.mockcheck` 标记替身自检；用 `RunToffee` 运行并核对真实行为。自检覆盖合法控制以及应被拒绝的错误控制，自检通过不计作 DUT 功能通过。

工程结构、运行选项和证据目录见 [ToffeeUT 用户指南](../../ucagent/applications/ToffeeUT/docs/user-guide.md)。
