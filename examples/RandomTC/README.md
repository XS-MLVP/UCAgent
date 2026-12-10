
## 在 ToffeeUT 中复跑随机测试

在有随机场景的 ToffeeUT 工程中，用 `@pytest.mark.random` 分类测试，并确认测试夹具实际使用请求种子。随机用例的事务次数由用例或工程配置决定。

在 UCAgent 控制台执行，例如用同一个种子重跑随机用例：

```bash
tool_invoke RunToffee {"markers":"random","seed":19}
```

排查单个失败时，从本轮 `ut_project/results/<run-id>/cases.json` 复制精确 node ID，放入 `targets` 数组并保留种子。需要并行运行时设置 `runtime_options.ut_workers`。定向结果用于复现，阶段要求全量时再调用 `RunToffee`，不传筛选参数。
