
# Workflow Handoff

When a second workflow needs files produced by the first, tell Global what you want to accomplish and in which order. Ask it to check the receiving workflow's declared inputs before specifying which files to pass along. For example:

> Check the accepted files from task-1. Which ones can the target workflow use? List each source file and destination path, and wait for my confirmation before starting another task.

Substitute your own task ID and name the target workflow. To continue the original task, see [pause and resume](00_lifecycle.md).

## Execution Flow

```mermaid
flowchart LR
    G[Global receives a task] --> A[Single A executes a workflow]
    A --> V[Accept stages and artifact digests]
    V --> D[Global decides the next step]
    D -->|Goal satisfied| R[Summarize results]
    D -->|More work needed| B[Start Super B with accepted artifacts]
    B --> V
```

You do not need to submit a DAG manually. Independent workflows start in parallel, while downstream workflows wait until upstream artifacts pass acceptance. Global selects workflows and launch profiles from the shared catalog. Master verifies inputs and enforces concurrency and request budgets. See [Global Agent](13_global_agent.md) for configuration. Choose `agent_mode` independently at each step. The example hands off from Single to Multi. Reverse handoffs and joins verify the execution ID of each input in the same way.

## Artifact Handoff

When Global calls `StartWorkflowTask`, it uses `inputs` to map the receiving workflow's declared input paths to their upstream sources. This example assumes `ListWorkflows` includes `example:consume` declaring `inputs/payload.json`, and an upstream task has produced and accepted `result_a/payload.json` (replace the workflow, DUT source, and execution IDs with actual query results):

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

The input mapping must match the target workflow's declared inputs. `task_id` and `client_id` pin accepted files from a specific successful run; digests are verified again during copying, and the downstream task receives read-only copies in its own workspace (unaccepted or modified artifacts are rejected). Note that a `StartWorkflowTask` response only confirms the task was queued—final success depends on the workflow Checkers and run receipt.
