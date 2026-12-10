
## 用 ToffeeUT 验证 ALU754 的参考模型

ToffeeUT 默认跳过参考模型阶段。准备好 Picker、Verilator 和模型后端后，在仓库根目录执行：

```bash
make test_ALU754 ARGS='--override runtime_options.ut_reference_model=True'
```

也可以将 `runtime_options.ut_reference_model: true` 写入任务 YAML，用 `CFG=<配置文件>` 加载。参考模型按 ALU754 的规格计算独立预期，用同一份激励比较 DUT 的实际输出。用 `RunToffee` 定向复验相应节点，并在 `ut_project/results/` 查看实际结果。

完整阶段和产物见 [ToffeeUT 用户指南](../../ucagent/applications/ToffeeUT/docs/user-guide.md)。
