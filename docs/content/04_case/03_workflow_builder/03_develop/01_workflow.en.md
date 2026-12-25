# Mother Workflow Execution Architecture and Phase Secondary Development

This guide covers how to modify the stage structure and end-to-end call chain of the Workflow Builder mother workflow. Workflow Builder generates business workflows in four phases—requirement extraction, central design, component generation, and integration acceptance—with the central design in `wfgen/` and the final published workflow in `workflow/`. Knowing what each stage produces lets you adjust the mother configuration, stage Checkers, and generation order safely.

## Secondary Development Goals

Typical tasks include adding or merging mother phases, changing stage inputs and outputs, updating the central workflow spec, wiring in new generators, tuning evaluation blocking behavior, cutting redundant context reads, or fixing incremental termination conditions. For any change, trace the full path from mother config through UCTool and core logic down to generated files and Checkers.

## Mother Workflow Modification Entry Points

- **Main Build Phase**: Root `config.yaml` and `guide_doc/stages/`.
- **Incremental Phase**: Root `inc.yaml`, incremental GuideDoc, and `tools/workflow_evaluation_control/`.
- **Evaluation Phase**: `eval_tools.yaml`, `eval_checkers.yaml`, `eval_flow.yaml`, `eval_env.yaml`, `eval_run.yaml`.
- **Build Execution**: `tools/workflow_builder/core.py` and its `uc_tools.py` wrapper.
- **Orchestration Startup**: Root Makefile.

Before changing a stage, map out its existing references, outputs, tools, and Checkers, then sketch the new layout. Dropping a stage into YAML without updating plan markers, GuideDocs, variables, Checkers, and regressions leaves a workflow that loads on paper but stalls at runtime.

## Build Data Flow

```text
input/guide.md + input/test_input/
  -> requirements manifest, input example manifest, and implementation plan in wfgen/
  -> wfgen/workflow_build.yaml
  -> workflow/ tools, Checkers, GuideDoc, configuration, documentation, and environment facilities
  -> make check / make check_example
```

`requirements_manifest.yaml` holds the normalized requirements, and `workflow_build.yaml` holds the central build design—declaring phases, files, tools, Checkers, GuideDocs, and execution rules upfront. The implementation plan carries context across stages: later stages append questions and resolutions in their own marked blocks without overwriting earlier decisions.

## Phase Execution

The root `config.yaml` defines the parent workflow stages and registers tools under top-level `ex_tools`. Each stage declares its task, reference files, output files, and `checker` entries. The Agent fetches its assignment via `RoleInfo`, reads the references, creates or updates artifacts, validates with `Check`, and requests completion with `Complete`. When a Checker rejects the output, fix the issue reported in its evidence and re-run `Check`.

Each `reference_files` entry points to a concrete file available when the stage runs: a fixed deliverable, a file declared by the runtime input contract, or an output from a strictly earlier stage. `output_files` lists concrete files as well. Directory inputs can appear in `runtime_contract.required_input`, but never directly as stage file references.

## Evaluation Data Flow

Static evaluation splits into four domains: tools, checkers, flow, and env. Each evaluation Agent reads the compact execution guide, current report index, relevant user resources, and target source files, then appends checks and findings through the structured store. `aggregate_summary()` rolls up the latest run status and open findings for each report, while the console loads approval decisions separately.

`eval_run` is a heavier runtime evaluation kept separate from static checks. Static review checks source and config without launching a full child workflow, and runtime evaluation runs either default mode or inc mode per pass, not both together.

## Incremental Data Flow

```text
current approvals (findings or user suggestions)
  -> start-inc-run  assign run id
  -> read target summary and related source code
  -> tmp/inc_runs/<id>/batches/<batch_id>/attempts/<attempt_id>/candidate/
  -> validate candidate and authorization, archive old versions, deploy, write eval/applied_changes.json
  -> run static audit, make check, and relevant tests on the deployed files
  -> eval/incremental_report.json
  -> re-evaluate
```

The incremental flow tracks the mapping from each approved item to modified files and check evidence. If a post-deployment check fails within the approved scope, start a new attempt for that batch, fix, redeploy, and recheck; if a failure falls outside scope or hits an external blocker, keep the failed or blocked report. See [Evaluation and Incremental Control](05_evaluation_and_incremental_control.md).

## Console

The console runs as a local HTTP service from `tools/workflow_evaluation_control/review_server.py`. Its pages display structured JSON, design YAML/Markdown, the workflow file tree, and UCAgent status. Every write goes through server-side validation; the browser never edits raw files directly.

## Extension Principles

Before adding a new stage, check whether the work belongs in an existing core stage. Extra specs, checklists, and verification steps burn context without improving workflow quality. Focus first on getting tools, Checkers, GuideDocs, config, and user docs right, and split out a stage only when it removes real ambiguity or enables deterministic checks.

## Build Design Loading and Basic Validation

Source location: `tools/workflow_builder/core.py`, symbols `load_yaml_config()`, `get_nested()`, and `validate_build_config()`.

```python
def validate_build_config(data: dict[str, Any]) -> None:
    for key, expected_type in REQUIRED_FIELDS.items():
        value = get_nested(data, key)
        if not isinstance(value, expected_type):
            raise WorkflowBuildError("BUILD-CFG-003", ...)
    if "tmp" not in data["directories"]["public"]:
        raise WorkflowBuildError("BUILD-CFG-007", ...)
    validate_workflow_spec_contract(data)
```

The loader accepts only YAML mappings so downstream code never fails with cryptic attribute errors on lists or scalars. `get_nested()` resolves dot-separated keys, pointing errors directly to `workflow.name` or `runtime_contract`. `validate_build_config()` checks outer shape first, then semantic constraints, and finally the central workflow spec. Keep `REQUIRED_FIELDS` limited to fields the Builder actually needs to run.

The root `tmp` requirement enforces a single shared temporary directory across all components, preventing `.workflow/temp` from creeping back in. Catching cross-component invariants here at central validation is far more reliable than relying on doc reminders later.

## Central Workflow Spec Validation

`validate_workflow_spec_contract()` checks that Checkers and stages are planned completely before building. It gathers all shape errors and reports them in one batch before checking names, source entry points, fixtures, tests, and stage references. Reporting all structural gaps at once avoids multi-turn retry loops where an Agent fixes one field per attempt.

The core checks cover four things:
- building unique sets of Checker names, files, classes, and fixtures;
- verifying every stage's Checker references exist in the central definition;
- ensuring `reference` and `output` entries are concrete files with no forward references;
- confirming stage registration parameters trace back to their definitions.

When adding a new Checker field, add validation here and update the checker generator, schema, minimal examples, and console structure views together.

This step verifies design consistency and buildability rather than full business behavior. Whether a Chapter Consistency Checker truly covers user requirements, for instance, is settled by fixtures and downstream evaluation.

## Materialized Main Call Chain Code Analysis

Source location: `tools/workflow_builder/core.py`, symbol `build_workflow()`. Report initialization and error handling are omitted below:

```python
data = load_yaml_config(config_path)
validate_build_config(data)
root = check_path_safety(data, base_dir)
create_directories(root, data, report)
for group_name in ("public", "internal"):
    for item in data["files"][group_name]:
        rel_path = item["path"]
        if rel_path == ".workflow/build_report.md":
            continue
        content = render_file_by_template(rel_path, item.get("template", "empty"), data, report)
        write_file(root, rel_path, content, overwrite, report)
ensure_runtime_example(root, data, overwrite, report)
generate_internal_checkers(root, overwrite, report)
generate_planned_business_checkers(root, data, overwrite, report)
write_file(root, ".workflow/build_report.md", generate_build_report(report), True, report)
```

Call order matters here. Path safety runs before any write so a bad root cannot leave half-built directories behind. Directories are created before files, and both public and internal files share `render_file_by_template()` and `write_file()` for uniform overwrite handling, reporting, and path checks. Business Checkers are generated after the skeleton and config exist because the checker generator writes source files and fixtures and may inspect registered structures.

`render_file_by_template()` is the central dispatch point for fixed deliverables. When adding templates, define how unknown template names behave: right now, unknown names emit an empty file and append a warning. For required business artifacts, a warning alone won't stop an empty stub, so acceptance checks must still catch it. Also avoid generating different semantic content at the same path across branches, or path rules will hide template mistakes.

## Configuration Generation and Phase Injection

Source location: `tools/workflow_config_generator/core.py`, symbols `validate_config_spec()`, `_inject_planned_stage_contracts()`, and `generate_config()`.

Before rendering, the config generator checks placeholders, scope leaks, parent-workspace path leaks, body detail, and reference/output file rules. `_planned_stages()` indexes the central workflow spec by stage name, and `_inject_planned_stage_contracts()` injects Checker, reference, and output constraints into the config spec so the config stays derived from one source of truth.

After rendering, `_validate_generated_config()` inspects the final YAML instead of assuming a valid spec always renders cleanly. Keep both pre-generation analysis and post-generation checks in mind when changing template overrides or placeholder syntax. Common pitfalls include undefined variables, leftover double braces, cyclic substitutions, absolute parent paths, directories in file lists, and references to files not yet created in the current stage.

## Evaluation State Machine Code Analysis

Source location: `tools/workflow_evaluation_control/core.py`, symbol `evaluation_stage_decision()`. `EvaluationControl` uses this decision logic, though none of the five current evaluation YAMLs register it—each evaluation entry point currently runs a single stage whose YAML defines its report and acceptance checks.

```python
if is_report:
    decision = "run"
elif stage_name in state.get("skipped_stages", []):
    decision = "skip"
elif state.get("status") in {"blocked", "terminated", "completed"}:
    decision = "skip"
else:
    decision = "run"
```

Report stages always run so failure reasons and recommendations still get persisted when earlier steps block, preventing silent exits. Explicit skips override normal execution, `blocked` and `terminated` halt expensive downstream work, and `completed` prevents duplicate runs. `evaluation_control_action()` logs an event on every state transition so skip reasons remain auditable.

When modifying the state machine, watch out for both extremes: running expensive stages after a blocker, or skipping the report stage after a failure. Keep the evaluation state machine separate from the incremental deployment state machine—do not apply evaluation pending/blocked semantics to an incremental flow that has already replaced formal files.

## Incremental Deployment Call Chain

Source location: `tools/workflow_evaluation_control/incremental.py`, symbol `deploy_incremental_changes()`.

Before deploying, the deployer verifies the workflow root, change ID, active run/batch/attempt, approval freshness, mapping fields, candidate paths, target paths, and approval coverage. Resolved target paths in a batch must be unique; combine multiple edits to the same file into a single candidate first.

```python
backup = _archive_target(workspace, history_root, target_root, target)
_atomic_copy(source, target)
...
_rollback_targets(workspace, target_root, archived)
```

Next, the deployer runs a projected semantic audit, archives each target's previous version, replaces targets atomically via same-directory temp files, and writes `applied_changes.json`—rolling back in reverse order if anything fails mid-way. Because `_atomic_copy()` uses `os.replace()`, the old file itself does not need write permission as long as the target directory allows creation and replacement, which is why read-only config and Makefile targets still deploy cleanly. Backups record existence, path, hash, and timestamp so rollback can restore modified files and delete newly created ones.

## File Producer and Consumer Matrix

| File | Producer | Primary Consumer | Allowed Update Timing |
| --- | --- | --- | --- |
| `requirements_manifest.yaml` | Initial requirement extraction | Planner, design builder, console | Append sync when requirement decision changes |
| `workflow_implementation_plan.md` | All build stages | Subsequent stages, developers | Write own marker zone per stage |
| `workflow_build.yaml` | Design stage | Builder, generators, console | Complete central closure before generation |
| `config.yaml` | config generator | UCAgent default business process | During build or approval of incremental |
| `eval/*.json` | Structured storage | Console, aggregation, incremental | Via controlled CRUD |
| `eval/applied_changes.json` | Deployer, version management API | Acceptance, version management | Deployment, restore, or controlled history operations |

Use this matrix to decide which file owns a fix. If tool source and the workflow build spec disagree, patching the registered config directly treats only the symptom; decide first whether the central design should change, then regenerate or record the deviation in an incremental report.

## Decision Methods for Extended Stages

Add a new stage only if it meets at least one of these criteria:
- it produces an independent, verifiable artifact consumed downstream;
- it requires distinct write permissions;
- it isolates a high-cost or high-risk action.

A long task description alone is not enough reason to split a stage, especially once you factor in extra references, Checkers, GuideDocs, and per-turn context reads.

Conversely, batching tool generation and testing in one stage works well: generate tools one by one, then update registration and run combined checks together. Splitting each tool into separate generate, read-back, check, and re-read stages multiplies model round-trips without adding deterministic assurance.

## Failure Paths and Partial Write Analysis

The main build chain can fail during config loading, path checks, directory creation, template rendering, file writes, Checker generation, or example copying. Verify that every layer raises an error code scoped to its domain and that the build report accurately records whatever was written before the failure. Because the Builder is not an all-or-nothing database transaction across files, mid-run failures can leave partial files behind; retries rely on overwrite settings and generator idempotency.

Accordingly, new generation steps cannot assume an empty workflow root. Validate existing targets, use safe overwrite policies, and avoid clobbering user edits before an error occurs. For shared files that need whole-file consistency—such as config registration—build and validate the complete candidate in memory before writing atomically, rather than appending in a loop that might fail on the last item.

`WorkflowBuilder._run()` returns a text summary: known `WorkflowBuildError` exceptions preserve their original code and message, while unexpected exceptions return `WORKFLOW-BUILD-TOOL-001`. Only a successful run reports `completed` alongside created, skipped, and copied counts. When debugging failures, inspect the workspace files alongside `.workflow/build_report.md` (if written) rather than treating partial writes as a completed build.

## Runtime Contract and Example Targets

`runtime_contract` links the build design to the generated Makefile by defining inputs, outputs, the example target, and required input paths. `build_workflow()` seeds the initial example; when the build stage provides `input_example_manifest_path`, `WorkflowBuilder` follows the `copy_tree` manifest to copy real samples into `input/example/`. `make check_example` checks required paths and JSON inputs without running the full business workflow.

When adding a new input type, update the runtime contract and input example manifest first, let the Builder copy real samples, and then point the Makefile and Checkers at that same list. Make sure example targets represent realistic minimal inputs rather than empty JSON files that give false passes.

## Observability and Stage Duration

Write workflow progress into the build report or implementation plan rather than only printing to the TUI. Debugging long stages requires knowing which spec is currently running, what was just written, check exit codes, and what remains in the queue. During batch generation, log the queue total and completed IDs upfront so execution can resume cleanly from structured state after context compaction without re-reading the entire workflow.

Performance tuning should never drop the final comprehensive check. Cut redundant full checks, trim unrelated file reads, and parallelize tasks with disjoint writes instead. Benchmark changes across multiple business cases by comparing stage failure counts, tool call counts, context compactions, and output quality.

## Main Workflow 24 Stages Step-by-Step Explanation

The stage sequence below comes from root `config.yaml`. Stage 00 creates the implementation plan, and each later stage appends one entry with `WorkflowPlanAppender`; all 24 stages register `living_plan_update_check`. When modifying a stage, review the YAML, its `guide_doc/stages/` file, plan markers, reference/output lists, and Checker parameters together.

### First Group: Requirements and Central Design

| Step | Primary Purpose | Key Artifacts and Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `00 extract_requirements_and_plan` | Turn user `guide.md` and sample inputs into normalized requirements, an input example manifest, and a full implementation plan that drives downstream tools, Checkers, docs, environment, and migration targets at finer granularity than the raw user text. | Outputs `requirements_manifest.yaml`, `input_example_manifest.yaml`, and `workflow_implementation_plan.md`; verified by requirements, input example, implementation plan, and living plan Checkers. | Sync manifest schema, minimal examples, stage-00 GuideDoc, Checkers, and console parsing when adding requirement fields. Keep downstream implementation details out of user requirements. |
| `01 design_workflow_build_config` | Produce the central `workflow_build.yaml` organizing directories, public/internal files, runtime contract, tools, business Checkers, GuideDocs, environment, and acceptance into a buildable design. | Outputs the central build config and stage plan record; `WorkflowBuildConfigChecker` checks structure and initial requirement coverage. | Changing the central schema is high-impact: sync Builder, all four generators, the design editor, and the delivery contract. List only existing concrete files in `reference`. |

Stage 00 establishes the single source of truth that later stages build on without redesigning from scratch. Define new delivery contracts—such as knowledge bases, licenses, or new config types—here first. Stage 01 translates requirements into fields generators consume; before adding top-level keys, check whether `workflow_spec`, `runtime_contract`, or `acceptance` already covers the need.

### Second Group: Initial Skeleton and Tool Smoke Loop

| Step | Primary Purpose | Key Tools and Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `02 build_initial_template` | Use `WorkflowBuilder` to create the workflow skeleton, environment facilities, internal Checkers, central business Checker specs/fixtures, and minimal public files in one pass. | `WorkflowBuildOutputChecker` checks 21 initial outputs; requirement coverage ensures no required user deliverable is missed. | Update this stage's output list and build regressions when changing Builder template dispatch, fixed directories, or environment files. Do not defer skeleton-owned files to later stages. |
| `03 verify_tool_generation_loop` | Verify generation, registration, testing, and generation state using the built-in `run_command_tool` before building business tools. | Uses `WorkflowToolGenerator`; `WorkflowToolGenerationChecker` checks spec, source, registration, and tests. | Test new templates or overwrite policies with small fixtures here. Update shared registration and generation state serially. |
| `04 design_smoke_business_tool_spec` | Pick a small, representative smoke Tool from the business tools and specify real arguments, outputs, errors, and tests. | Outputs the smoke tool spec and plan record; `WorkflowGeneratedToolChecker` checks spec quality here. | Cover key libraries or input formats without picking a tool complex enough to stall the parent flow. Update smoke baseline semantics if selection rules change. |
| `05 implement_smoke_business_tool` | Generate and register the scaffold with `WorkflowToolGenerator`, then fill in business logic in the generated file. | `WorkflowGeneratedToolChecker` checks source, registration, `basic_test`, and Make checks. | Generate before implementing logic. Verify new renderers against both generated files and actual calls. |
| `06 strengthen_smoke_business_tool_tests` | Add a second boundary fixture and `edge_case_test` while keeping `basic_test` intact. | Updates the spec, fixtures, and generation state; `workflow_generated_tool_strengthened_check` verifies both tests and fixtures. | Regenerate with `create_only` to preserve completed code. Add new cases without altering frozen tests. |
| `07 initialize_smoke_workflow` | Wire together minimal workflow config, setup, Makefile, and run targets, run environment preflight, and stand up a runnable smoke workflow. | Uses `WorkflowEnvironmentPreflight`, required Tool generation, and `ChildWorkflowSupervisor`; checked by minimal init and environment setup Checkers. | Bridges generation and runtime. Keep Builder templates, schema, GuideDocs, and environment regressions in sync when adding Make targets, env vars, or proxy rules. |
| `08 verify_generated_tools_through_mcp` | Invoke generated tools across the actual UCAgent MCP/adapter boundary. | Run `make test_mcp` and `make check`, write `wfgen/mcp_baseline_evidence.yaml`, append the plan, and run `Check`. | `WorkflowMCPToolIntegrationChecker` reruns the MCP suite. Refresh call evidence after changing adapters, `--ex-tools`, or MCP flags. |
| `09 freeze_smoke_baseline` | Record the verified minimal tool, config, tests, and environment as the baseline for remaining generation. | Updates `wfgen/requirements_manifest.yaml` and the plan; `smoke_manifest_check` verifies the baseline. | Record only verified facts; leave unverified business tools out of the baseline. |

This group progresses from verifying the generator, to implementing one business tool, to exercising it across real boundaries. Avoid merging stages 03, 05, and 08 into one hard-to-debug block, and do not duplicate the smoke loop for every tool—the rest are handled in batch stages below.

### Group 3: Complete Configuration and All Business Tools

| Step | Primary Purpose | Key Tools & Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `10 design_complete_runtime_configs` | Design final default, incremental, and optional evaluation configs from the central spec, specifying all variables, stages, GuideDocs, and Checker injections. | Outputs config specs and plan records; tracked via living plan appends. | Update requirements and workflow build schema first when adding a config type; do not resurrect deprecated default/empty configs. |
| `11 generate_complete_runtime_configs` | Render YAML with `WorkflowConfigGenerator` and self-audit placeholders, paths, reference ordering, and registrations via `WorkflowArtifactInspector`. | Outputs `config.yaml`, `config/inc.yaml`, etc., and audit logs; `WorkflowRuntimeConfigAuditChecker` blocks unknown variables and invalid references. | Update both pre-generation and post-generation validation in the config generator when changing placeholder rules, stage injections, or file contracts. |
| `12 design_all_business_tool_specs` | Prepare specs and tests for every tool in `requirements_manifest.required_tools`, keeping frozen smoke cases intact. | Outputs `.workflow/tool_specs/<name>.yaml`, fixtures, and the plan record. | Cover normal, boundary, and failure paths matching each tool's contract. Place persistent test inputs in `.workflow/tool_tests/cases/`. |
| `13 generate_all_business_tools` | Generate and register tools sequentially in dependency order using `WorkflowToolGenerator`, then implement the business logic. | Outputs tool source, registration, and generation state. | Use `create_only` to preserve completed implementations. Update shared config and state serially. |
| `14 run_full_tool_test_suite` | Run specs, static import, direct case, and MCP integration tests across all tools and build a summary report. | Outputs tool test summaries; `full_mcp_tool_integration_check` confirms coverage goes beyond the smoke Tool. | Preserve per-tool failure location and overall exit code in the test runner. Avoid re-running the full suite after every single file. |

Stages 10–11 split config design from YAML rendering and self-audit. Stages 12–14 follow the same pattern: prepare all tool specs, generate and implement them sequentially, and then test everything together. Even when a business has only one tool, run it through these stages without inventing extra dummy scaffolds.

### Group 4: Documentation, Dependencies, and Reusable Templates

| Step | Primary Purpose | Key Tools & Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `15 design_all_document_specs` | Plan all GuideDocs, user docs, developer source analyses, and dependency notes into document specs. | Outputs GuideDoc spec sets; `WorkflowGuideDocSpecChecker` checks sections, paths, length, and coverage. | Update guidedoc schema, generator, and doc regressions when adding document types. Put only cross-business verified lessons in FAQs. |
| `16 generate_all_documentation_and_dependencies` | Generate GuideDocs and user docs via `WorkflowGuideDocGenerator` while finalizing requirements/system dependency declarations. | Outputs GuideDocs, docs, and requirements; checked by Generated GuideDoc, User Docs, and Dependency Checkers. | Keep user docs and Agent GuideDocs registered separately. Base developer docs on actual final source code rather than plan templates. |
| `17 generate_all_reusable_templates` | Write user-copyable input templates from `requirements_manifest.required_templates`; if empty, log in the plan that none are needed. | Outputs requested template files and the plan record. | Show only raw user-supplied inputs; omit Builder renderer IDs and runtime-derived fields. |

### Group 5: Release Completeness and Final Requirement Coverage

| Step | Primary Purpose | Key Artifacts & Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `18 complete_readme_and_makefile` | Ensure documented commands, inputs/outputs, environment, test, and tmux targets match the deliverables. | Updates README, `docs/01快速启动.md`, the Makefile, and the plan while preserving the environment block. | Update README, QuickStart, environment schema, and acceptance together when changing generated Make targets. |
| `19 mark_feature_complete` | Mark features complete once all components exist and deterministic checks pass. | Sets `milestones.feature_complete` in `requirements_manifest.yaml` and updates the plan; `release_ready` stays `false`. | Ground completion in real files and test results. Add new deliverable types to coverage checks. |
| `20 verify_final_requirement_coverage` | Map final workflow files, tools, Checkers, configs, and docs back to every user requirement. | After independent preflight passes, set `milestones.release_ready: true` and run `Check`; `WorkflowRequirementCoverageChecker` in `final` mode checks all three milestones. | Proceed to migration validation after `Check` passes; full business runs are evaluated separately. |

### Group 6: Cleanup, Migration, and External Verification

| Step | Primary Purpose | Key Tools & Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `21 clean_release_candidate` | Remove temporary files from the generated workflow while keeping public deliverables and persistent fixtures. | Run `make check`, clean the candidate, inspect with read-only `WorkflowArtifactInspector(action='release_tree')` against `acceptance_rules.yaml`, and log the result in the plan. | If re-running checks creates temporary files, clean them before re-verifying the release tree. Keep outer reports, user inputs, and incremental history intact. |
| `22 prepare_and_verify_migration_packages` | Build full and partial migration packages plus manifests, and verify package paths, dependencies, and contents. | Run `make package` and `make check_package` via `WorkflowCommandRunner`; `WorkflowMigrationPackageChecker` validates the packages. | Partial packages omit Tools and Checkers; full packages include the environment, docs, examples, and installers. |
| `23 verify_migrated_release` | Test full and partial packages in temporary deployment directories: both run `make check_example`, and full also runs `make check`. | `final_migration_package_check` enables deployment tests covering installation, paths, and tests; record final delivery paths. | Test without depending on absolute paths in the original workspace. Go back to stage 22 to fix any package issues. |

## How to Secondary Develop a Phase

1. Confirm the stage's responsibility, position, and `name` in root `config.yaml`, and check its Checker `name` and `clss` bindings.
2. Edit or add `guide_doc/stages/<index>_<name>.md` with the required tools, Checkers, and minimal formats.
3. If the stage introduces new central files, update the wfgen schema, design editor, and implementation plan markers.
4. List only files existing before the stage starts in `reference_files`, and only files written by the stage in `output_files`.
5. Register appropriate Checkers; for new Checkers, follow the generation and regression steps in [Checker Introduction](03_checkers.md).
6. Update living plan rules so the stage appends only to its own block.
7. Add config, GuideDoc, and stage regressions, then verify in a fresh business workspace.

After adding a stage, check whether it duplicates context reads or could fold into an existing stage. When removing a stage, clean up Checker aliases, GuideDocs, plan markers, references, and regressions, and test the updated flow in a fresh workspace.

## Continue Reading

Because stages run deterministic actions through UCTools, continue to [Tool Introduction](02_tools.md) for the full tool inventory, registration context, and cross-component change rules.