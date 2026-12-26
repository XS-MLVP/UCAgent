
# Start Evaluation Workflow

The examples use task-1 for the build and task-2 for incremental work. Substitute the directories printed by Master. Select the stopped build task for evaluation.

Evaluation independently reviews a generated business workflow. Static evaluations read `workflow/` and can run allowlisted deterministic checks. To launch the full generated workflow, explicitly select a runtime evaluation.

## Evaluation Prerequisites

Before the first evaluation, complete [Builder setup](00_overview.md#environment-configuration) and [generated workflow setup](01_build_workflow.md#6-post-build-verification). The Builder stores paths in `.workflow_builder/local.mk`; the generated project uses its own `.workflow/local/environment.yaml`. In a new shell, set your local paths first. These commands retain existing exports:

```bash
export UCAGENT_HOME="${UCAGENT_HOME:-$HOME/work/UCAgent}"
export UCAGENT_VENV="${UCAGENT_VENV:-$UCAGENT_HOME/.venv}"
source "$UCAGENT_VENV/bin/activate" || exit 1
cd "$UCAGENT_HOME/examples/workflow_builder" || exit 1
make configure-check
make -C "$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml/workflow" configure-check
```

Make sure the Builder check passes first. If generated project setup fails, retain its log and exit code for environment evaluation. Static evaluation runs only allowlisted checks; runtime evaluation starts the generated project's `run_tui` or `run_inc_tui` target according to the selected mode.

Evaluation uses an isolated copy. It appends validated reports in the selected task.

## Component Execution

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_tools
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_checkers
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_flow
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_env
```

The four responsibilities are:

- `eval_tools`: Existence, UCAgent registration syntax, callability, error structure, and business requirement coverage.
- `eval_checkers`: Source code, `do_check` docstrings, constructor arguments, registration, real producer-to-Checker behavior, and positive and negative fixtures.
- `eval_flow`: Workflow configurations such as `config.yaml` and `config/inc.yaml`, stage handoffs, references and outputs, guides, and user documentation.
- `eval_env`: The generated workflow's Makefile, `setup.py`, shell setup, dependencies, paths, ports, and migration support.

Alternatively, run them sequentially and aggregate:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval
```

## Running Evaluation

Run this only when static checks cannot tell you whether the live pipeline hangs or produces usable output:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" run_eval_runtime_default
```

Use `run_eval_runtime_inc` for incremental runtime evaluation. These targets use `input/example/` in the generated workflow and select `default` or `inc`, respectively. Both append to `eval/run_report.json`. They execute the selected workflow and may write runtime state and business outputs there. Use the Builder's `run_inc` target to repair the generated workflow itself.

## Reading Results

Reports are located in the `eval/` directory of the build workspace. Aggregation commands are:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" aggregate_eval
make WS="$HOME/work/ucagent_tasks/docx/workspace/task-1@workflow@ucagent@yaml" eval-list
```

A valid finding has a stable ID, severity, affected component, evidence, impact, and recommendation, and is stored under its evaluation run. Prioritize problems that prevent startup, hang the workflow, cause a bad deployment, or damage live files. Reporting unmet requirements as successful is also a serious problem.

![Evaluation Workflow Running Interface](../resource/evaluation_workflow_running.png)

## Failure Judgment

Consecutive failures in the evaluation Agent do not automatically mean the evaluated workflow is broken. Check first whether you are hitting report-tool parameter errors, context bloat from loading too many reference files, dropped network streams, conflicting evaluation guidance, or an actual bug in the target workflow. Only findings backed by source code or deterministic command output should go to approval.

## Minimum Evidence per Component

| Component | Minimum Evidence Required |
| --- | --- |
| tools | spec, source entry, registration record, one successful call and one failed call |
| checkers | spec, class and `do_check` docstring, constructor arguments, stage binding, real producer artifact, and reachable negative case |
| flow | variable definitions and usage, stage input/output mapping, specific reference files, GuideDoc |
| env | Make variable passing, setup check, dependency declaration, path and port checks |

Do not settle for grepping class names just because a source file is long, and do not load every component at once in the name of completeness. Inspect one target at a time: read the index and direct dependencies first, write evidence into the report, and then move on.

## Report Status Judgment

`passed` means all mandatory checks passed and there are no outstanding defects; `info` observations can still be present. `passed_with_findings` indicates only outstanding `medium` or `low` findings. `failed` indicates a failed or skipped mandatory check, or an outstanding `critical` or `high` finding. A blocked check takes precedence and produces `blocked`, for example when a target, dependency, or domain decision is missing. An interruption or tool error in the evaluation Agent does not itself establish a `high` finding in the evaluated workflow.

Scope every finding's recommendation to a concrete fix. Writing "block unknown placeholders in the config generator and add a negative fixture" is much easier to approve and implement incrementally than "optimize config".

## Post-Aggregation Human Review

Start with critical and high findings to catch startup failures, hangs, file corruption, or false-success risks. Next, check whether multiple components are reporting the same root cause. Finally, spot-check the evidence behind a few passed checks—good evaluation also means not marking unverified items as passed.

If the report misses an obvious bug, check whether the evaluation rules cover the general data flow instead of hardcoding one specific string from this case. Update the rules, re-run that component, and keep the old run for comparison.
