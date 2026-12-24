
# Workflow Builder Parent Workflow Secondary Development Overview

This set of guides is for engineers extending or modifying the parent workflow in `examples/workflow_builder/`. It covers changes to parent stages, generators, evaluation control, incremental deployment, the review console, and delivery rules. References to generated workflows, business Tools, business Checkers, and GuideDocs describe what the parent workflow produces so you can trace the downstream impact of a parent change.

## Secondary Development Goals

Use these guides to trace a requirement or defect back to the parent workflow code, keep data schemas consistent, add deterministic regression tests, and validate generation against an independent use case. A generation failure can stem from user requirements, a parent stage description, a GuideDoc, a generator, a Checker, the UCAgent runtime, or an external service. Identify the responsible component before editing parent code, and avoid masking generator bugs with UCAgent core workarounds or manual edits to a single workspace's output.

Daily startup steps live in the Usage docs. Here we focus on what you need to modify the system: which YAML defines each stage, which UCTool exposes each tool, how core functions write files, which schemas and regressions must stay in sync, and how to make fixes apply to every future generated workflow.

## Reading Order

1. [Workflow Introduction](01_workflow.md): Understand the data flow across build, evaluation, incremental runs, and the console.
2. [Tool Introduction](02_tools.md): Understand tool registration, invocation, return structures, and write boundaries.
3. [Checker Introduction](03_checkers.md): Understand stage acceptance, parameter injection, and evidence semantics.
4. [GuideDoc Introduction](04_guide_docs.md): Understand GuideDoc templates, stage FAQs, and minimal examples.
5. [Evaluation and Incremental Control](05_evaluation_and_incremental_control.md): Understand approval, candidates, deployment, and version history.
6. [Testing and Regression](06_testing.md): Determine which deterministic checks to run after a change.
7. [Secondary Development Guide for Workflow Artifacts](07_generated_workflow_development.md): Understand generated sub-workflow components, ownership, extension order, and when to feed changes back into parent generators.

## Parent Workflow Modification Entry Points

Most changes start from one of four places: edit `config.yaml`, `inc.yaml`, `eval_*.yaml`, and `guide_doc/` to adjust workflow behavior; edit `tools/workflow_builder/` and the four generators to change artifact generation; edit `tools/workflow_evaluation_control/` for evaluation, approval, deployment, or UI changes; or edit the root Makefile and setup for startup and environment behavior. Pick the entry point and inspect its source before touching anything—never start by editing a historical `workspace_x/workflow/`.

## Primary Source Code Areas

| Area | Responsibility |
| --- | --- |
| `tools/workflow_builder/` | Read build design, create skeleton, environment facilities, configuration, and inline Checkers |
| `tools/workflow_tool_generator/` | Generate and register tools from tool specs |
| `tools/workflow_checker_generator/` | Generate Checker source code, fixtures, and registration entries |
| `tools/workflow_config_generator/` | Generate main and incremental configs, and inject stage rules |
| `tools/workflow_guidedoc_generator/` | Generate and register GuideDocs |
| `tools/workflow_evaluation_control/` | Structured reports, approval, incremental runs, deployment history, and console |
| `guide_doc/` | Parent workflow stage execution rules, FAQs, and evaluation rules |
| `regression/` | Model-independent protocol, boundary, and regression tests |

## Development Boundaries

- Keep fixes inside the parent workflow under `examples/workflow_builder/` instead of patching UCAgent core to hide generator bugs.
- Keep business-specific filenames out of generic GuideDocs unless they are clearly marked as examples.
- When adding a tool or Checker, update its spec, registration, tests, config, and generated docs together.
- List only concrete files in `reference_files` and `output_files`, never directories; referenced files must exist before the stage runs.
- Place temporary scripts, outer evaluation scratch evidence, and incremental candidates in the workspace `tmp/` directory, formal evaluation reports in `eval/`, and user-maintained domain knowledge in `res/`. Generated workflows manage their own persistent fixtures and test logs.
- Use indexes and on-demand reading for long documents instead of forcing the Agent to re-read everything on every turn.

## Problem Statement Before Modification

Before editing code, write down the observable symptoms, a minimal reproduction command, the failing stage, Checker output, affected artifacts, and expected behavior. For performance issues, also record the stage start time, actual tool calls, whether artifact timestamps changed, and whether context compaction occurred—this separates real work from model waiting or idle loops.

## Completion Definition

Before wrapping up a change, make sure the implementation matches the docs, relevant regressions pass, generated artifacts follow the updated spec, and `make check` passes in the generated workflow root. For independent validation, let a child workflow run and produce its own business outputs.

## Entry Map from Command to Source Code

The root Makefile's `run`, `run_eval_*`, and `run_inc` targets launch UCAgent in the build workspace, loading the Builder's `config.yaml`, an evaluation YAML, and `inc.yaml` respectively. These YAML files set `applications: []` and register the example's tools via `ex_tools`. The Makefile prepares the workspace, copies shared inputs, sets `PYTHONPATH`, and passes TUI/loop flags; the main `run` target also starts the history permission guard. By default, the parent uses `OUT=wfgen` to snapshot intermediate specs, leaving the workspace root out of snapshots because it holds the history directory. The initial build creates `workflow/` under the workspace root, which evaluation and incremental runs then target.

Use the table below to trace commands to code:

| User Action | Make Entry | Python Entry | Main Persistence Result |
| --- | --- | --- | --- |
| Generate business workflow | `run` | `workflow_builder.core.build_workflow` and respective UCTools | `wfgen/`, `workflow/` |
| Generate business Tool | Internal call during build stage | `workflow_tool_generator.core.generate_tools_from_specs` | `workflow/tools/`, tool registration |
| Generate business Checker | Internal call during build stage | `workflow_checker_generator.core.generate_checkers_from_specs` | Checker, fixture, stage registration |
| Generate configuration | Internal call during build stage | `workflow_config_generator.core.generate_config` | `workflow/config.yaml`, `workflow/config/inc.yaml` |
| Generate GuideDoc | Internal call during build stage | `workflow_guidedoc_generator.core.generate_guidedocs` | `workflow/guide_doc/`, registration |
| Write evaluation report | `run_eval_*` | `StructuredJsonStore`, `json_store.mutate_document` | `eval/*.json` |
| Incremental deployment | `run_inc` | `incremental.deploy_incremental_changes` | `workflow/`, `eval/applied_changes.json`, `tmp/inc_runs/<run_id>/history/` |
| Console | `eval-ui` | `review_server.serve` | Update approval, suggestions, and structured design via API |

When a bug shows up in a generated artifact, trace backward along this table: find which template or spec rendered the file, which parent stage wrote the spec, and which Checker should have caught it earlier. Patching one line in the final output might unblock the current workspace, but the next build will hit the exact same bug.

## Core Data Object Code Analysis

Source location: `tools/workflow_builder/core.py`, symbols `WorkflowBuildError` and `BuildReport`.

```python
class WorkflowBuildError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message

@dataclass
class BuildReport:
    workflow_name: str = ""
    version: str = ""
    root_path: str = ""
    build_config_path: str = ""
    created_dirs: list[str] = field(default_factory=list)
    created_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
```

`WorkflowBuildError` assigns stable codes to failures such as unparseable configs, unsafe paths, and Checker generation errors, which `WorkflowBuilder` returns as text. When adding a validation rule, pick a code prefix that matches the owning domain and map each code to a single, clear remediation.

`BuildReport` captures the change manifest for a single build run rather than a final business report. `created_files` and `skipped_files` let callers verify overwrite behavior, while `warnings` flag non-blocking issues for follow-up. Any new generation step should append paths to the report only after writing succeeds; otherwise, UCTool will report success while the Agent and regression suite have no record of what changed. Never pre-register a file before its write completes.

## Environment Configuration Invocation Analysis

The root `setup.py` in Workflow Builder generates only `.workflow_builder/local.mk`. The Makefile optionally includes it before default variable definitions so saved values act as local defaults while command-line overrides (`make WS=...`) still win. This file configures how the parent workflow launches: UCAgent source path, virtualenv, default workspace, MCP/console ports, and optional proxies.

Inside a generated business workflow, `workflow/setup.py` comes from the `WORKFLOW_ENVIRONMENT_SETUP` template in `tools/workflow_builder/core.py`. It reads the child workflow's `config/environment.schema.yaml`, saves `.workflow/local/environment.yaml`, and updates managed blocks in the generated Makefile and `ucagent_setup.sh`. Although both files share the name `setup.py`, their state directories, schemas, and targets are completely separate. Always qualify them in docs, tests, and errors as "Workflow Builder root setup" or "generated workflow setup."

Changes to environment setup carry three main risks: altering Make variable precedence, leaking secrets into committable files, and leaving half-written managed blocks on failure. Test every change against first-time writes, repeated runs, dry-runs, invalid inputs, command-line overrides, and atomic replacement.

Source location: root `Makefile`, local configuration load entry.

```make
WORKFLOW_BUILDER_DIR := $(patsubst %/,%,$(dir $(abspath $(lastword $(MAKEFILE_LIST)))))
LOCAL_CONFIG ?= $(WORKFLOW_BUILDER_DIR)/.workflow_builder/local.mk
-include $(LOCAL_CONFIG)

UCAGENT_HOME ?= $(abspath $(WORKFLOW_BUILDER_DIR)/../..)
WS ?= $(WORKFLOW_BUILDER_HOME)/workspace
```

The Makefile resolves its own directory instead of relying on the caller's cwd, so `make -f ...` from any business workspace still locates the local config. `-include` tolerates a missing file on first run; plain assignments in the local config override later `?=` defaults, while GNU Make keeps command-line variables at highest precedence. Changing this order directly affects cross-workspace launches, so verify edits with dry-runs covering no config, saved config, and command-line override.

## Data Ownership and Write Boundaries

Build stages read requirements from `input/` and copy sample inputs. They update design files in `wfgen/` by ownership and append stage entries to the implementation plan. `workflow/` holds the generated business workflow, `eval/` is updated through structured APIs, `res/` holds user-maintained domain knowledge, and `tmp/` stores scratch cases, incremental candidates, and history snapshots. Evaluation never modifies the workflow under review, and incremental deployment updates `workflow/` strictly within the approved scope.

Define read/write boundaries before writing any new tool. Evaluation commands run checks inside `workflow/` and write scratch evidence to the outer `tmp/`, leaving deliverables untouched. The candidate stager copies only designated deliverables into the current attempt, and the deployer verifies approval provenance and per-file mappings before replacing formal files. Merging those responsibilities into one generic file tool would break approval, auditability, and rollback.

## Complete Localization Example for a Single Defect

Suppose a generated `config.yaml` references a nonexistent `{INPUT}` in stage 1. Rather than patching it to an absolute path, trace the bug upward: inspect `wfgen/workflow_build.yaml` in the workspace to see whether the variable was declared in the runtime contract or template overrides; check why `workflow_config_generator.core._find_unknown_runtime_placeholders()` and `_inject_planned_stage_contracts()` did not catch it; check whether the parent stage GuideDoc tells the Agent to audit the generated config; and add a negative fixture with an undefined placeholder to the config generator tests.

With that fixed, any future unknown placeholder will fail during generation with the exact field path, and the current workspace can regenerate a clean config by re-running the stage or applying an incremental fix. Verify the fix across config generator regressions, delivery contract checks, `make check`, and a fresh business build—because the goal is fixing the missing guard, not editing one string in an old workspace.

## Reviewing Contract Changes

When modifying public spec fields, update the schema, minimal examples, generators, console, Checkers, and regression tests together so everything speaks the same format. Give optional fields explicit defaults, and make invalid-input errors name the offending field and how to fix it. Older workspaces should either regenerate from scratch or update via an approved incremental change.

At review time, check the input schema, generated files, config registrations, user and developer docs, error codes, regression fixtures, and the incremental flow. A tiny diff can ripple widely—for instance, changing `reference_files` path rules affects config generation, UCAgent reference tracking, evaluation, and console parsing all at once.

## Extension Points Summary

Extend the system through its central schema, template renderers, UCTool wrappers, structured storage APIs, and console editor schemas. Pick the narrowest fitting extension point: put rendering logic in the relevant generator, cross-component invariants in central validation, and human sign-off in evaluation control rather than piling logic into `tools/workflow_builder/core.py` or ad-hoc shell scripts.
