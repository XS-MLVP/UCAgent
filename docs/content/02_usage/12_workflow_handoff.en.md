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

Users do not need to submit a DAG. Independent workflows may run in parallel when concurrency and resource limits allow it. A workflow that needs upstream artifacts can start only after upstream acceptance. All launches are subject to the workflow catalog, launch profiles, and request budgets. See [Global Agent](13_global_agent.en.md) for configuration.

## Artifact Handoff

Global calls `StartSuper` with the target `workflow` and maps its declared input paths to files in an accepted upstream snapshot using `inputs`. The example uses the test plugin `relay-sink:consume` to illustrate the arguments; it is not a built-in workflow. In an actual call, get the input declarations from `ListWorkflows`, and the accepted execution's `task_id`, `client_id`, and relative artifact path from `AgentStatus` or `AgentHistory`.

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

The mapping keys must exactly match the file paths the target workflow declares under `inputs/`. `source_workspace` still selects the DUT source directory. The upstream file is copied from the accepted snapshot into the new task workspace, with its SHA-256 verified during copying; the target uses a read-only copy. Later edits in the upstream business workspace do not change the accepted version. Handoff is rejected if the snapshot is missing or its digest no longer matches. `StartSuper` admitting a new task only means it has been queued. Success depends on [Master acceptance](13_global_agent.en.md#acceptance-and-history).

The public `multi` entry rejects `runtime_options.workflow_handoff_enabled: true`. The internal handoff engine that replaces Supers within a single process is a separate execution path; see the [November 13, 2026 validation record](../03_develop/11_workflow_handoff_validation.en.md).
