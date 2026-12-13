
## 在单元测试中复跑随机测试

在有随机场景的单元测试工程中，用 `@pytest.mark.random` 分类测试，并确认测试夹具实际使用请求种子。随机用例的事务次数由用例或工程配置决定。

在 UCAgent 控制台执行，例如用同一个种子重跑随机用例：

```bash
tool_invoke RunToffee {"markers":"random","seed":19}
```

如果任务通过 `runtime_options.ut_run_seed` 固定了种子，调用时应使用该值或省略 `seed`。排查单个失败时，从本轮 `ut_project/results/<run-id>/cases.json` 复制精确 node ID，放入 `targets` 数组并保留种子。

需要并行运行时，在同一 Python 环境安装 `pytest-xdist` 并将 `runtime_options.ut_workers` 设为大于 1 的 worker 数。定向结果用于复现；阶段要求全量证据时调用 `RunToffee`，省略筛选参数。
