
# Output and Workspace Structure

The `workspace/` directory under the business root saves design, final workflow, evaluation, incremental history, and UCAgent state. Each directory serves a different purpose and has distinct cleanup and version management strategies.

![Workspace Structure](../resource/build_workspace_structure.png)

## Primary Directories

| Path | Content | Modifiable by Hand |
| --- | --- | --- |
| `input/` | Snapshot of input for this build | Usually not modified during runtime |
| `wfgen/` | requirements, build design, example manifest, implementation plan | Written during build phase; console only exposes specific structure fields |
| `guide_doc/` | Workspace copy of the Builder's stage guides | Not modified as a business artifact |
| `workflow/` | Final generated independent business workflow | Modified during build or controlled incremental deployment |
| `eval/` | Component evaluation, approval, incremental, and deployment reports | Modified via structured tools or console |
| `res/` | User-provided domain knowledge | Maintained by the user |
| `tmp/` | Temporary files, evaluation cases, incremental candidates, and historical versions | Can be cleaned according to rules |
| `.ucagent/` | Current UCAgent history and runtime state | Should not be manually rewritten |

## Key Files in wfgen

- `requirements_manifest.yaml`: Normalized user requirements and deliverables.
- `workflow_implementation_plan.md`: Cross-stage design, tools, Checker, documentation, and "issues and handling".
- `input_example_manifest.yaml`: File mapping and sources for example targets.
- `workflow_build.yaml`: Central workflow spec, files, tools, Checker, GuideDoc, and environment design.

Each stage reads the plan and updates only its own marked section without overwriting earlier content. When the central design changes, sync the manifests and final artifacts instead of editing only one file.

## workflow Deliverables

Typical outputs include `config.yaml`, `config/inc.yaml`, `tools/`, `checkers/`, `guide_doc/`, `docs/`, `input/example/`, `setup.py`, `requirements.txt`, `ucagent_setup.sh`, and `Makefile`.

![Common Output Structure](../resource/generated_workflow_structure.png)

The generated workflow includes an `output/` directory. A complete business run writes its results to `output/<TARGET>/` by default. Tool and MCP checks during the build do not constitute the results of a full run.

## eval and tmp

`eval/` stores per-run reports, approvals, and deployment records. `eval/summary.json` aggregates the latest report of each type. Evaluation Agent work goes to `tmp/eval_agent_outputs/` and evaluation CLI logs go to `tmp/eval_logs/` by default. Keep `tmp/inc_runs/` and `tmp/change_history/`, which contain files needed for restoration.

Before an incremental run starts, `run_inc` clears `tmp/ui_validation/`, a temporary directory for browser validation.

## File Permissions

The Builder's `run` restores user write permissions on `.ucagent/history/` during the run and on exit. The incremental targets restore user write permissions on `workflow/` at startup and exit. The incremental deployer backs up old contents and replaces live files atomically. Avoid editing the same files while a workflow is running.

## Public and Internal Files

Public files of the generated workflow include the README, docs, configs, Makefile, setup, requirements, tools, and business Checkers. `.workflow/` contains specs, internal Checkers, unit tests, and the list of required deliverables in `.workflow/acceptance_rules.yaml`.

`reference_files` and `output_files` define each stage's file-level handoff and must list concrete filenames. References must exist before the stage begins, while outputs are created or updated by that stage. Put directory trees in docs or manifests—don't list a directory path as a file reference.

## Key JSON Ownership

| File | Writer | User Action |
| --- | --- | --- |
| `eval/{tools,checkers,flow,env,run}_report.json` | Structured evaluation tool | Read, approve findings |
| `eval/user_suggestions.json` | CLI or console | Create; withdraw or delete in the console |
| `eval/approvals.json` | Approval API | Approve, reject, defer |
| `eval/incremental_report.json` | Incremental workflow | Read repair status |
| `eval/applied_changes.json` | Deployer | Read and version operations |

Manual edits can break revisions, fingerprints, and audit trails. Stop the Builder and its tasks first. In the Builder directory, `make clean` uses `flock` to check for active users and rejects symlinked workspace or `tmp/` paths. It removes the build workspace's `.ucagent/`, generated `workflow/`, and disposable temporary contents. It preserves `input/`, `wfgen/`, `eval/`, `res/`, `tmp/inc_runs/`, and `tmp/change_history/`. The generated workflow has its own `make clean` target.
