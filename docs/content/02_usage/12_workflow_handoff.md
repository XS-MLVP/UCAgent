
# 工作流接力

当第二个工作流需要第一个工作流生成的文件时，可以在 Global 里交代两个目标和它们的先后关系。先请 Global 查一下接收方声明了哪些输入，再指定要交给它的文件。例如：

> 请核对任务 task-1 已验收的文件，看看哪些能作为目标工作流的输入。列出来源文件和接收路径，等我确认后再启动下一项任务。

把示例中的任务编号换成自己的，并写明目标工作流。只想继续原任务时，见[暂停与恢复](00_lifecycle.md)。

## 执行流程

```mermaid
flowchart LR
    G[Global 接收任务] --> A[Single A 执行工作流]
    A --> V[验收阶段与产物摘要]
    V --> D[Global 判断下一步]
    D -->|目标已满足| R[汇总结果]
    D -->|需要后续工作| B[启动 Super B 并传入已验收产物]
    B --> V
```

无需手动编写 DAG：彼此独立的工作流会并行启动，依赖上游产物的工作流会在上游验收通过后再启动。Global 通过共享目录和启动 Profile 选择任务，Master 核验输入、并发数与请求预算，配置方式见 [Global Agent](13_global_agent.md)。 每一段可独立选择 `agent_mode`。下例演示 Single 交给 Multi，反向交付和多条上游汇合也按每份输入的执行编号核验。

## 产物交接

Global 调用 `StartWorkflowTask` 时，通过 `inputs` 指定目标工作流声明的输入路径及其来源。以下示例假设 `ListWorkflows` 中存在声明了 `inputs/payload.json` 的 `example:consume`，且上游任务已产出并验收 `result_a/payload.json`（实际使用时请将工作流、DUT 来源和执行标识替换为真实查询结果）：

```json
{
  "workflow": "example:consume",
  "agent_mode": "multi",
  "dut_name": "DUT",
  "source_workspace": "sources/DUT",
  "instruction": "Increment the validated value and check the result.",
  "inputs": {
    "inputs/payload.json": {
      "task_id": "task-1",
      "client_id": "client-source",
      "path": "result_a/payload.json"
    }
  }
}
```

输入映射需要与目标工作流声明的输入一一对应。每个来源通过 `task_id` 和 `client_id` 锁定某次成功执行后已验收的文件；复制到目标独立工作区时会再次校验摘要，供下游以只读方式使用（未通过验收或校验不匹配的产物无法作为输入）。`StartWorkflowTask` 返回只说明任务已受理，任务最终是否成功仍取决于工作流 Checker 和运行回执。
