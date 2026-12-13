
# 工作流接力

三层 `multi` 中，跨工作流编排由 Global 负责。Super 完成当前工作流并返回经过验收的结果；Global 根据原始目标、最新指令和可用产物决定是否启动后续 Super。

## 执行流程

```mermaid
flowchart LR
    G[Global 接收任务] --> A[Super A 执行工作流]
    A --> V[验收阶段与产物摘要]
    V --> D[Global 判断下一步]
    D -->|目标已满足| R[汇总结果]
    D -->|需要后续工作| B[启动 Super B 并传入已验收产物]
    B --> V
```

无需用户提交 DAG。独立工作流可在并发与资源配额允许时并行执行；依赖上游产物的工作流只能在上游验收成功后启动。所有启动都受工作流目录、启动 profile 和请求预算约束，配置见 [Global Agent](13_global_agent.md)。

## 产物交接

Global 调用 `StartSuper` 时，用 `workflow` 选择目标工作流，用 `inputs` 将目标声明的输入路径映射到上游验收快照中的文件。下例使用测试插件 `relay-sink:consume` 说明参数；它不是内置工作流。实际调用时从 `ListWorkflows` 读取输入声明，从 `AgentStatus` 或 `AgentHistory` 取得已验收执行的 `task_id`、`client_id` 和产物相对路径。

```json
{
  "workflow": "relay-sink:consume",
  "dut_name": "Relay",
  "source_workspace": "rtl/Relay",
  "instruction": "Increment the validated value and check the result.",
  "inputs": {
    "inputs/payload.json": {
      "task_id": "task-000001",
      "client_id": "example-accepted-client",
      "path": "result_a/payload.json"
    }
  }
}
```

映射的键必须与目标工作流声明的 `inputs/` 下的文件路径完全一致。`source_workspace` 仍用于选择 DUT 的来源目录；上游文件从已验收快照复制到新任务工作区，复制时重新校验 SHA-256，目标使用只读副本。上游业务目录里的后续修改不影响已验收版本；快照缺失或摘要不匹配时拒绝交接。新任务被 `StartSuper` 接受只表示已入队，成功以 [Master 验收结果](13_global_agent.md#验收与历史) 为准。

公开 `multi` 入口拒绝启用 `runtime_options.workflow_handoff_enabled`。同一进程内替换 Super 的内部接力引擎是另一条执行路径，见 [2026-11-13 内部接力引擎验证记录](../03_develop/11_workflow_handoff_validation.md)。
