
# Complete Usage Overview

This section covers the full Workflow Builder workflow, from writing requirements to delivery, evaluation, and long-term incremental maintenance. While QuickStart walks you through a first run, these pages explain why each directory and state file exists, who owns it, and how to recover after a failure.

## Usage Lifecycle

1. Create the business root directory and `input/`, then write the requirements and sample inputs.
2. Workflow Builder copies `wfgen/`, `guide_doc/`, and your inputs into the build workspace.
3. The build pipeline generates design files and `workflow/` artifacts, then runs static checks, unit tests, and MCP tool validation.
4. Review the generated workflow's environment, docs, examples, and `make check` results.
5. The evaluation workflow produces findings independently, which you approve or supplement with suggestions in the console.
6. The incremental workflow stages candidates per run ID, deploys fixes, backs up old versions, and runs regression checks.
7. Re-run the affected evaluations to confirm the fixes before deciding what to tackle next.

## Documentation Navigation

- [Input Contract](01_input_contract.md): Build requirements, samples, and domain knowledge.
- [Outputs and Workspace Structure](02_outputs_and_workspace.md): Design, artifacts, reports, temporary files, and history.
- [Complete Workflow Builder Usage](03_build_workflow.md): Supervision and intervention, resuming, and acceptance.
- [Complete Evaluation and Approval Usage](04_evaluation_and_approval.md): Reports, severity levels, and approvals.
- [Incremental Updates and Version Management](05_incremental_updates.md): Candidates, deployment, recovery, and closure.
- [Prompt Usage Guide](06_prompt_usage.md): How to first load the collaboration protocol, then use short commands.
- [Prompts](07_agent_prompts.md): Complete protocols ready for collaboration Agents to read.

## Two-Layer Workflows

`examples/workflow_builder/config.yaml` defines the build; `workflow/config.yaml` in the build workspace defines the generated business workflow. The two Makefiles use `run` for different operations:

```bash
# Build the business workflow (TUI)
cd ~/work/UCAgent/examples/workflow_builder
make WS="$HOME/work/ucagent_tasks/docx/workspace" run

# Run the example in the generated workflow (non-TUI auto-loop)
cd ~/work/ucagent_tasks/docx/workspace/workflow
make run TARGET=example
```

Most path mix-ups, TUI differences, and broken state restorations come from confusing these two layers.

## Permissions and Responsibilities

- The user owns `input/`, `res/`, approvals, and suggestions.
- The Build Agent can write to current task-allowed areas in `wfgen/`, `workflow/`, and `tmp/`.
- Static evaluation leaves source files in `workflow/` alone and writes to `eval/` via structured tools. Deterministic tests can produce files or logs. Runtime evaluation executes a business target within the generated workflow.
- The Incremental Agent handles only approved scopes, modifying `workflow/` through candidates and the deployer.
- The console edits structured fields via the backend API and cannot arbitrarily write files.

Bypassing ownership boundaries just to make a check pass counts as a failure, even if the command exits with 0.

## Lifecycle States and Exit Conditions

Build acceptance checks that the central design, public artifacts, and verification agree. After evaluation, read the report and its evidence. After incremental maintenance, use the final report, approval mappings, regression evidence for the deployed files, and deployment history to determine whether it passed. The TUI can finish a stage even when the report records unresolved findings or a blocker.

When you stop a run manually, keep the workspace, implementation plan, and reports. Before restarting, decide whether to resume from history or start fresh—never wipe `.ucagent`, `wfgen/`, and `eval/` all at once. Each holds distinct state: history restores execution context, design captures business decisions, and evaluation keeps the audit trail.

## Common Command Matrix

| Target | Interaction Mode | Auto Loop | Modifies `workflow/` |
| --- | --- | --- | --- |
| `run` | TUI | Yes | Written during build |
| `run_cli` | CLI | Yes | Written during build |
| `run_eval` and individual static evaluation targets | TUI | Yes | No source edits; checks can produce test output |
| `run_eval_runtime_default`, `run_eval_runtime_inc` | TUI | Yes | A business run can write state and output |
| `run_inc` | TUI | Yes | Modified via deployer |
| `eval-ui` | Browser | N/A | A restore can replace live files; design edits write to `wfgen/` |

## Configuration Priority

With standard GNU Make behavior, precedence is: command-line assignments, assignments in `.workflow_builder/local.mk`, exported environment variables, and Makefile defaults declared with `?=`, in that order. `make configure-show` shows what the setup script reads; `make -n WS=... run` shows the actual Makefile command expansion. A single Builder can manage multiple workspaces.

For long-lived projects, record the business root, input revision, start/end times, and artifact revision for each build; track evaluations by report run ID and incremental updates by inc run/change ID. Rely on structured records to trace key changes, using terminal screenshots only as supporting evidence.
