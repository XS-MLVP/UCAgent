
# How to Use the Prompts

Use the [sub-workflow collaboration protocol](07_agent_prompts.md) to operate and maintain an already generated workflow. It defines paths, tmux supervision, MCP intervention, short commands, diagnosis, and repair scope. To run the Builder itself, see the [Workflow Builder usage guide](03_build_workflow.md).

## First-Time Usage

At the start of a session, give the Agent the paths and values used by the protocol, for example:

```text
UCAGENT_ROOT=~/work/UCAgent
WORKSPACE_ROOT=~/work/ucagent_tasks/docx/workspace
CHILD_WORKFLOW=~/work/ucagent_tasks/docx/workspace/workflow
TARGET=example
TMUX_SESSION=child_docx
```

Then provide:

```text
Read the full 07_agent_prompts.en.md protocol in this directory and retain its paths, short commands, supervision and intervention strategies, and repair scope. Then establish understanding.
```

The Agent should first confirm the paths, read the key entry points of UCAgent and the central design of the sub-workflows, and then accept subsequent short commands.

## Common Short Commands

- `Supervise Execution`: Start the generated workflow's auto-loop target, observe at the agreed interval, and investigate repeated failures.
- `Intervene in Execution`: Start a manual TUI, retrieve the role and current task through MCP, and work through it.
- `Continue Supervision`: Maintain the current strategy without restarting or clearing history.
- `View Status`: Report the stage, failure count, latest tool invocation, and changes in artifacts.
- `Check Failure Cause`: Distinguish the root cause from the Checker, logs, references, context, and external errors.
- `Deep Repair`: Fix a substantiated issue in the child workflow and verify the fix.
- `Check Artifacts`: Review the actually generated files, not replacing sub-workflows to supplement artifacts.

Short commands only have stable meaning after the protocol is loaded and environment variables are agreed upon. When a new Agent or one with compressed context loses critical context, the user should re-provide an environment summary and current status rather than assuming it retains memory from the previous session.

## Switching Between Supervision and Intervention

Supervision uses the generated Makefile's auto-loop target, `run` or `run_inc` in the template. To take over the current stage, pause the loop, wait for active work to end, and connect to the same instance. To switch to a new manual process, stop the existing one with `shutdown` and confirm it exited first. The template's manual targets, `run_tui` and `run_inc_tui`, use `--no-history` and are suitable for fresh runs. See the [intervention example](07_agent_prompts.md#83-intervention-startup-example) for enabling MCP.

## Boundaries of Prompt Usage

The protocol limits repairs to the user-selected `CHILD_WORKFLOW`. During supervision, let that workflow produce its business artifacts. During intervention, follow the current stage's tool and Checker contracts.

## State Handoff

Long-process handoffs should record at least: workspace, tmux session, run strategy, current stage, failure count, recent evidence, modified files, tests run, and the next action. This ensures that even if context compression occurs, the Agent will not repeatedly read all documents from scratch.

## First-Time Load Confirmation Template

```text
Protocol loaded. Current UCAGENT_ROOT=..., WORKSPACE_ROOT=...,
CHILD_WORKFLOW=..., TARGET=..., TMUX_SESSION=...
I will only modify within the permitted scope; supervision mode does not write sub-workflow artifacts; upon consecutive failures, collect evidence first.
Next: establish understanding of the UCAgent entry point, child-workflow configuration, central design, and current status.
```

Verify the Agent's `WORKSPACE_ROOT`, `CHILD_WORKFLOW`, and `TARGET`. The child workflow reads `CHILD_WORKFLOW/input/<TARGET>/`, separate from the Builder's source requirements.

## Recovery Prompt After Compression

```text
Restore protocol context: Continue using agreed variables and supervision strategies.
Current stage=<name>, failure count=<n>, recent error=<summary>,
confirmed=<facts>, unconfirmed=<hypotheses>, next action=<one action>.
Do not re-read all documents in full; read directly related files based on the current error.
```

If the Agent loses key conventions, reload the protocol and current values, then focus further reading on the issue at hand.

## Command Priority and Report Quality

The latest user instruction takes priority. `Stop Execution` requests a clean shutdown and confirms exit. `Continue Supervision` does not restart. `Repair and Rerun` includes changes, verification, and restart. `View Status` is read-only.

Status reports must distinguish facts from judgments. "Stage 3 failed 5 times, same error, mtime unchanged" is a fact; "Checker may be too strict" is a hypothesis to be verified. Without evidence, do not directly claim network or model issues.
