
# HPerfCounter

性能事件选择与组合模块。`io_hpm_event` 配置四路事件选择和三级运算选择，`io_events_sets_*_value` 为 6 位事件输入，组合结果通过 `io_perf_0_value` 输出。

### 验证目标

验证事件选择、事件值组合和流水线输出。当前顶层只有 `clock`，没有复位输入；用确定的输入推进流水线后再采样结果。

### 其他

所有的文档和注释都用中文编写

### bug分析

在 Bug 分析时，请参考 [`HPerfCounter.v`](HPerfCounter.v)。
