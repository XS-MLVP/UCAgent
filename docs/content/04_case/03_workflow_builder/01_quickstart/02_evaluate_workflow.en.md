
# Start Evaluation Workflow

Evaluation independently reviews a generated business workflow. Static evaluations read `workflow/` and can run allowlisted deterministic checks. To launch the full generated workflow, explicitly select a runtime evaluation.

## Evaluation Prerequisites

Before the first evaluation, complete [Builder setup](00_overview.md#environment-configuration) and [generated workflow setup](01_build_workflow.md#6-post-build-verification). The Builder stores paths in `.workflow_builder/local.mk`; the generated project uses its own `.workflow/local/environment.yaml`. In a new shell, set your local paths first. These commands retain existing exports:

```bash
export UCAGENT_HOME="${UCAGENT_HOME:-$HOME/work/UCAgent}"
export UCAGENT_VENV="${UCAGENT_VENV:-$UCAGENT_HOME/.venv}"
source "$UCAGENT_VENV/bin/activate" || exit 1
cd "$UCAGENT_HOME/examples/workflow_builder" || exit 1
make configure-check
make -C "$HOME/work/ucagent_tasks/docx/workspace/workflow" configure-check
```

Make sure the Builder check passes first. If generated project setup fails, retain its log and exit code for environment evaluation. Static evaluation runs only allowlisted checks; runtime evaluation starts the generated project's `run_tui` or `run_inc_tui` target according to the selected mode.

Evaluation targets initialize `eval/`, `res/`, and `tmp/` in the workspace. Supply any domain knowledge in `res/` yourself. They recreate the Builder workspace's `.ucagent/`, so finish any build or incremental run in that workspace first and back up any runtime state or logs you need to keep.

## Component Execution

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_tools
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_checkers
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_flow
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_env
```

The four responsibilities are:

- `eval_tools`: Existence, UCAgent registration syntax, callability, error structure, and business requirement coverage.
- `eval_checkers`: Source code, `do_check` docstrings, constructor arguments, registration, real producer-to-Checker behavior, and positive and negative fixtures.
- `eval_flow`: Workflow configurations such as `config.yaml` and `config/inc.yaml`, stage handoffs, references and outputs, guides, and user documentation.
- `eval_env`: The generated workflow's Makefile, `setup.py`, shell setup, dependencies, paths, ports, and migration support.

Alternatively, run them sequentially and aggregate:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval
```

## Running Evaluation

Only choose the following when static checks cannot answer whether the "actual process is stuck or the output is usable":

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run_eval_runtime_default
```

Use `run_eval_runtime_inc` for incremental runtime evaluation. These targets use `input/example/` in the generated workflow and select `default` or `inc`, respectively. Both append to `eval/run_report.json`. They execute the selected workflow and may write runtime state and business outputs there. Use the Builder's `run_inc` target to repair the generated workflow itself.

## Reading Results

Reports are located in the `eval/` directory of the build workspace. Aggregation commands are:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" aggregate_eval
make WS="$HOME/work/ucagent_tasks/docx/workspace" eval-list
```

A valid finding has a stable ID, severity, affected component, evidence, impact, and recommendation, and is stored under its evaluation run. Prioritize problems that prevent startup, hang the workflow, cause a bad deployment, or damage live files. Reporting unmet requirements as successful is also a serious problem.

![Evaluation Workflow Running Interface](../resource/evaluation_workflow_running.png)

## Failure Judgment

The evaluation Agent's own consecutive failures do not necessarily indicate a problem with the evaluated workflow. First, distinguish between: reporting tool parameter errors, reference files causing context issues, network stream interruptions, conflicting evaluation guidance, or indeed finding the target defect. Only conclusions with source code or deterministic command evidence can enter approval.

## Minimum Evidence per Component

| Component | Minimum Evidence Required |
| --- | --- |
| tools | spec, source entry, registration record, one successful call and one failed call |
| checkers | spec, class and `do_check` docstring, constructor arguments, stage binding, real producer artifact, and reachable negative case |
| flow | variable definitions and usage, stage input/output mapping, specific reference files, GuideDoc |
| env | Make variable passing, setup check, dependency declaration, path and port checks |

Evaluation cannot search only for class names just because source files are long, nor can it read all components in full at once to be "complete". Process one target at a time, read the index and direct dependencies first, write evidence to the report, then proceed to the next target.

## Report Status Judgment

`passed` means all mandatory checks passed and there are no outstanding defects; `info` observations can still be present. `passed_with_findings` indicates only outstanding `medium` or `low` findings. `failed` indicates a failed or skipped mandatory check, or an outstanding `critical` or `high` finding. A blocked check takes precedence and produces `blocked`, for example when a target, dependency, or domain decision is missing. An interruption or tool error in the evaluation Agent does not itself establish a `high` finding in the evaluated workflow.

A finding's recommendation should be scoped to the fix. For example, stating "block and add negative fixture in unknown placeholder validation in config generator" is more suitable for approval and incremental implementation than "optimize config".

## Post-Aggregation Human Review

First, check for startup failures, hangs, file corruption, or false success risks in critical/high findings. Then, verify if different components share the same root cause. Finally, randomly spot-check evidence from passed checks. Evaluation quality is not just about what is found, but also about whether it incorrectly marks unverified items as passed.

If the report omits obvious issues, check whether the evaluation rules cover general data flows rather than hardcoding a specific string as the only rule. After correcting the rules, re-run the corresponding components and retain the old runs for comparison.
