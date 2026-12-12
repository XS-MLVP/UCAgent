
# Workflow Handoff

In three-tier `multi` mode, Global owns cross-workflow orchestration. A Super completes its current workflow and returns accepted results; Global decides whether to launch another Super based on the original goal, latest instructions, and available artifacts.

## Execution Flow

```mermaid
flowchart LR
    G[Global receives a task] --> A[Super A executes a workflow]
    A --> V[Accept stages and artifact digests]
    V --> D[Global decides the next step]
    D -->|Goal satisfied| R[Summarize results]
    D -->|More work needed| B[Start Super B with accepted artifacts]
    B --> V
```

Users do not need to submit a DAG. Independent workflows may start in parallel; a workflow depending on upstream artifacts may start only after upstream acceptance succeeds. Every workflow is subject to Global's catalog, launch profiles, concurrency limits, and request budgets. See [Global Agent](13_global_agent.md) for configuration.

## Artifact Handoff

When calling `StartSuper`, Global uses `inputs` to specify the target's declared input paths and their sources. This example assumes `ListWorkflows` contains `example:consume` with a declared `inputs/payload.json` input, and an upstream task has produced and accepted `result_a/payload.json`. Replace the workflow, DUT source, and execution identifiers with actual query results:

```json
{
  "workflow": "example:consume",
  "dut_name": "DUT",
  "source_workspace": "sources/DUT",
  "instruction": "Increment the validated value and check the result.",
  "inputs": {
    "inputs/payload.json": {
      "task_id": "task-000001",
      "client_id": "client-source",
      "path": "result_a/payload.json"
    }
  }
}
```

The input mapping must exactly match the target workflow's declarations. The source `task_id` and `client_id` pin accepted files from one successful execution. Digests are rechecked during copying, and the target uses read-only copies in an independent workspace. Invalid or modified artifacts cannot serve as inputs. A `StartSuper` response means only that the task was accepted for execution; final success still depends on workflow Checkers and the run receipt.
