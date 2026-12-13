
# Complete Usage Overview

This directory describes the complete methodology of Workflow Builder from preparing business requirements to delivery, evaluation, and long-term incremental maintenance. QuickStart is suitable for first-time execution, while this directory explains why each directory and state file exists, who can modify them, and how to recover after failure.

## Usage Lifecycle

1. The user creates the business root directory and `input/`, writing requirements and examples.
2. Workflow Builder copies public `wfgen/`, `guide_doc/`, and business inputs to the build workspace.
3. The build generates designs and `workflow/` artifacts and runs static checks, unit tests, and MCP tool validation.
4. The user inspects the generated workflow environment, documentation, examples, and `make check`.
5. The workflow evaluation independently produces findings, which the user approves or suggests improvements on in the console.
6. Incremental workflows establish candidates by run id, deploy fixes, save old versions, and perform regression.
7. The user re-runs the affected evaluations to see whether the findings are resolved before deciding on further repairs.

## Documentation Navigation

- [Input Contract](01_input_contract.md): Building requirements, examples, and domain expertise.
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

Most path errors, TUI behavior differences, and error history recovery stem from confusing these two layers.

## Permissions and Responsibilities

- The user owns `input/`, `res/`, approvals, and suggestions.
- The Build Agent can write to current task-allowed areas in `wfgen/`, `workflow/`, and `tmp/`.
- Static evaluation leaves source files in `workflow/` alone and writes to `eval/` via structured tools. Deterministic tests can produce files or logs. Runtime evaluation executes a business target within the generated workflow.
- The Incremental Agent handles only approved scopes, modifying `workflow/` through candidates and the deployer.
- The console edits structured fields via the backend API and cannot arbitrarily write files.

Any behavior attempting to bypass responsibility boundaries "to make checks pass" constitutes failure, even if the final command returns 0.

## Lifecycle States and Exit Conditions

Build acceptance checks that the central design, public artifacts, and verification agree. After evaluation, read the report and its evidence. After incremental maintenance, use the final report, approval mappings, regression evidence for the deployed files, and deployment history to determine whether it passed. The TUI can finish a stage even when the report records unresolved findings or a blocker.

When the user voluntarily stops, the current workspace should be preserved, along with the plan and report. Before restarting, decide whether to continue using history or run anew; do not clear `.ucagent`, `wfgen/`, and `eval/` simultaneously. These directories represent different states: history can reconstruct execution context, design represents business decisions, and evaluation serves as long-term audit.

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

Long-term projects should record the business root, input revision, start/end time, and artifact revision for each build; evaluation uses report run id; incremental uses inc run/change id. Key modifications are tracked through structured records; terminal screenshots serve only as auxiliary evidence.
