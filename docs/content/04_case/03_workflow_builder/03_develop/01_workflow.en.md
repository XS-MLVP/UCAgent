
# Mother Workflow Execution Architecture and Phase Secondary Development

This document guides developers in modifying the stage structure and end-to-end call chain of the current Workflow Builder mother workflow. The Workflow Builder generates business workflows using the "Requirement Extraction, Central Design, Component Generation, Integration Acceptance" structure; the Central Design resides in `wfgen/`, and the final published artifacts are located in `workflow/`. Understanding these execution results is necessary for safely adjusting the mother configuration, phase Checkers, and generation call order, not for readers to manually execute a specific sub-phase.

## Secondary Development Goals

Typical tasks include adding or merging mother phases, adjusting phase inputs and outputs, modifying the central workflow spec, integrating new generators, changing evaluation blocking strategies, optimizing context reading, or fixing incremental termination conditions. Every modification must enter from the mother configuration, traverse UCTool to core, then reach generated files and Checkers, forming a closed impact analysis.

## Mother Workflow Modification Entry Points

- **Main Build Phase**: Root `config.yaml` and `guide_doc/stages/`.
- **Incremental Phase**: Root `inc.yaml`, incremental GuideDoc, and `tools/workflow_evaluation_control/`.
- **Evaluation Phase**: `eval_tools.yaml`, `eval_checkers.yaml`, `eval_flow.yaml`, `eval_env.yaml`, `eval_run.yaml`.
- **Build Execution**: `tools/workflow_builder/core.py` and its `uc_tools.py` wrapper.
- **Orchestration Startup**: Root Makefile.

When modifying phases, first draw the reference, output, tools, and Checker of the old phase, then design the new structure. Inserting a stage directly into YAML without updating plan markers, GuideDoc, variables, Checkers, and regression tests will result in a formally existing process that cannot execute stably.

## Build Data Flow

```text
input/guide.md + input/test_input/
  -> requirements manifest, input example manifest, and implementation plan in wfgen/
  -> wfgen/workflow_build.yaml
  -> workflow/ tools, Checkers, GuideDoc, configuration, documentation, and environment facilities
  -> make check / make check_example
```

`requirements_manifest.yaml` is the normalized requirement list; `workflow_build.yaml` is the central build design, which must declare phases, files, tools, Checkers, GuideDoc, and execution contracts in advance. The implementation plan facilitates cross-phase communication; subsequent phases can only append questions and handling within their own marked areas and cannot override prior decisions.

## Phase Execution

The root `config.yaml` defines the parent workflow stages and registers tools in top-level `ex_tools`. Each stage declares its task, reference and output files, and `checker` entries. The Agent gets the current task with `RoleInfo`, reads the references, and creates or updates artifacts. `Check` validates the stage and `Complete` requests completion. If a Checker rejects the result, repair the issue described in its evidence and check again.

Each `reference_files` entry must be a specific file available when the stage runs: an existing fixed deliverable, a file declared by the runtime input contract, or an output of a strictly earlier stage. `output_files` also lists specific files. A directory can be a runtime input under `runtime_contract.required_input`, but cannot itself be a stage file reference.

## Evaluation Data Flow

Static evaluation is divided into tools, checkers, flow, and env. Each evaluation Agent reads the execution guide, report index, relevant user resources, and source files, then appends checks and findings through the structured store. `aggregate_summary()` summarizes each report's latest run and open findings; the console loads approval decisions separately.

`eval_run` is an optional expensive runtime evaluation, separate from static evaluation. Static review must not secretly launch the full sub-workflow, and runtime evaluation should not simultaneously run both default and inc modes.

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

The incremental process maps each approved item to the files changed and the evidence. If a post-deployment check fails within scope, create a new attempt for the batch, repair, deploy, and check again. For an out-of-scope failure or external blocker, record the failed or blocked outcome. See [Evaluation and Incremental Control](05_evaluation_and_incremental_control.md).

## Console

The console is provided by `tools/workflow_evaluation_control/review_server.py` as a local HTTP service. Pages read structured JSON, construct design YAML/Markdown, workflow file trees, and UCAgent status. Write operations must pass server-side validation; browsers cannot directly write raw files.

## Extension Principles

Before adding a phase, determine if it can be merged into an existing core phase. Excessive specifications, lists, and cognitive verifications consume context without increasing business quality. Prioritize ensuring tools, Checkers, GuideDoc, config, and user documentation are correct; introduce new structures only if they eliminate real ambiguities or support deterministic verification.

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

The loader accepts only YAML mappings. `get_nested()` uses dot paths, so errors identify fields such as `workflow.name` or `runtime_contract`. `validate_build_config()` checks the outer structure and semantic constraints before validating the central workflow spec. Add fields to `REQUIRED_FIELDS` only when the Builder needs them to run.

The root-level `tmp` constraint reflects temporary file governance: all components share a controlled temporary root, prohibiting the re-introduction of `.workflow/temp`. Such cross-component invariants must be blocked in the earliest central validation, rather than relying on late documentation reminders.

## Central Workflow Spec Validation

`validate_workflow_spec_contract()` requires Checkers and phases to fully plan before building. It first collects shape errors and reports multiple structural missing items at once, then checks names, source entry points, fixtures, tests, and phase references. This strategy of "reporting all similar structural issues at once" reduces retries caused by Agents fixing only one field per attempt.

The core logic can be summarized as: establish a unique set of Checker names, files, classes, and fixtures; verify that every stage reference to a Checker can be found in the central definition; verify that references/outputs are specific files with no future references; and verify that stage registration parameters are traceable to definitions. If adding a Checker field, validation must occur here, synchronizing the checker generator, schema, minimal examples, and console structure views.

This stage cannot validate all business semantics. For example, "whether the Chapter Consistency Checker truly covers user requirements" requires fixture and evaluation process judgment. Central validation is responsible for proving design closure and materialization, not for inflating to running the entire business.

## Materialized Main Call Chain Code Analysis

Source location: `tools/workflow_builder/core.py`, symbol `build_workflow()`. The excerpt omits report initialization and error handling:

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

Order is critical. Path safety checks occur before any writes to avoid discovering root boundary violations after partial artifacts are created. Directories are created before files; both public and internal files are dispatched via the same template and `write_file()`, ensuring consistent overwrite, report recording, and path boundaries. Business Checkers are generated after the basic skeleton and config exist, because the checker generator needs to write source code and fixtures and may read the registered structure.

The template dispatch function `render_file_by_template()` is the centralized entry point for fixed deliverables. When adding new templates, the behavior of unknown templates must be explicitly defined. Currently, unknown templates generate empty files and append warnings; for mandatory business artifacts, warnings alone are usually insufficient, and subsequent acceptance must block empty shells from passing. Do not generate different semantic content via the same path in multiple branches, as path rules will mask template errors.

## Configuration Generation and Phase Injection

Source location: `tools/workflow_config_generator/core.py`, symbols `validate_config_spec()`, `_inject_planned_stage_contracts()`, and `generate_config()`.

The configuration generator first validates placeholders, scope leaks, parent workflow path leaks, body detail, and reference/output file contracts. `_planned_stages()` converts the central workflow spec into a structure indexed by phase names, and `_inject_planned_stage_contracts()` injects Checker, reference, and output constraints into the config spec. This ensures the config should not become a second set of manually maintained phase facts.

After generation, `_validate_generated_config()` reviews the final YAML rather than assuming the spec is correct implies the rendered result is correct. Common errors include undefined variables, double-bracket remnants, loop replacements, absolute parent workspace paths, directories written to the file list, and references to files not yet existing in the current phase.

## Evaluation State Machine Code Analysis

Source location: `tools/workflow_evaluation_control/core.py`, symbol `evaluation_stage_decision()`. Its caller, `EvaluationControl`, is not registered in the current evaluation YAMLs. Each of the five current evaluation entry points has one stage whose YAML defines its own report and acceptance checks.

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

Report stages always run to persist failure reasons and suggestions even if preceding stages are blocked, rather than exiting without a report. Explicitly skipped stages take precedence over normal running; blocked and terminated statuses prevent expensive subsequent actions; completed status prevents redundant execution. `evaluation_control_action()` appends an event for each state change, making the reason for skipping auditable.

When modifying the state machine, prevent both extremes: running all expensive stages even after blocking, and skipping the report stage even after failure. The evaluation state machine is not a single state set with the incremental deployment state machine; do not directly apply evaluation pending/blocked semantics to an incremental process that has already replaced formal files.

## Incremental Deployment Call Chain

Source location: `tools/workflow_evaluation_control/incremental.py`, symbol `deploy_incremental_changes()`.

The deployer validates the workflow root, change ID, current run/batch/attempt, approval freshness, mapped fields, candidate paths, target paths, and approval coverage. Resolved targets must be unique within a deployment; combine edits to the same file into one candidate first. The deployer then audits the projected result, saves each original, replaces files atomically, and writes `applied_changes.json`. If deployment fails midway, rollback proceeds in reverse order.

```python
backup = _archive_target(workspace, history_root, target_root, target)
_atomic_copy(source, target)
...
_rollback_targets(workspace, target_root, archived)
```

`_atomic_copy()` uses `os.replace()`, so it does not require write permissions on the old file itself, only that the target directory allows creation and replacement. This is precisely why read-only config/Makefile files can still be deployed under control. Backup records include whether the original file exists, its path, hash, and timestamp, supporting both recovery of existing files and rollback of newly created files in the current run.

## File Producer and Consumer Matrix

| File | Producer | Primary Consumer | Allowed Update Timing |
| --- | --- | --- | --- |
| `requirements_manifest.yaml` | Initial requirement extraction | Planner, design builder, console | Append sync when requirement decision changes |
| `workflow_implementation_plan.md` | All build stages | Subsequent stages, developers | Write own marker zone per stage |
| `workflow_build.yaml` | Design stage | Builder, generators, console | Complete central closure before materialization |
| `config.yaml` | config generator | UCAgent default business process | During build or approval of incremental |
| `eval/*.json` | Structured storage | Console, aggregation, incremental | Via controlled CRUD |
| `eval/applied_changes.json` | Deployer, version management API | Acceptance, version management | Deployment, restore, or controlled history operations |

This matrix is used to determine "which file should be modified". For example, when tool source code and workflow build spec are inconsistent, editing the registered config alone is insufficient; first decide whether the central design has changed, then rematerialize or fully record deviations with incremental reports.

## Decision Methods for Extended Stages

New stages must satisfy at least one condition: they produce independent, verifiable, subsequently consumed artifacts; they have distinct write permissions; or they isolate high-cost/high-risk actions. Merely because a task description is long is insufficient to split stages. After splitting, calculate the added cost of new references, Checkers, GuideDocs, and context reading.

Conversely, tool generation and tool testing can be batched in the same responsibility stage: first independently generate multiple tools, then update registration and run comprehensive checks. Splitting each tool into "generate, read-back, check, read-back again" four stages amplifies model round-trips without adding deterministic evidence.

## Failure Paths and Partial Write Analysis

Exceptions in the main build chain may occur during central config loading, path checking, directory creation, template rendering, file writing, Checker materialization, or example copying. Developers should confirm whether each layer of error includes a responsibility-domain error code, and whether the report accurately reflects the writes that have already occurred when failure happens. The Builder is currently not a database transaction spanning all files, so mid-run failure may leave created files; retries depend on overwrite and idempotent recovery by each generator.

This means new generation steps cannot assume the workflow root is always empty. They should verify existing targets, adopt safe overwrite strategies, and not destroy user drifted files before failure. For shared files requiring overall consistency, such as config registration, generate and validate complete candidates in memory first, then write atomically, rather than appending in a loop and failing on the last item.

`WorkflowBuilder._run()` returns text: `WorkflowBuildError` includes the original code and message, while other exceptions return `WORKFLOW-BUILD-TOOL-001`. A successful call returns `completed` with counts of created, skipped, and copied files. When diagnosing a failure, inspect the actual files and `.workflow/build_report.md` if it was written; partial writes do not constitute a successful delivery.

## Runtime Contract and Example Targets

`runtime_contract` connects the build design to the generated Makefile: it describes inputs, outputs, the example target, and required input paths. `build_workflow()` creates the initial example. When the build stage supplies `input_example_manifest_path`, the `WorkflowBuilder` tool uses the `copy_tree` manifest to copy the real inputs into `input/example/`. `make check_example` validates required paths and JSON inputs without running the full workflow.

When adding new input types, first update the runtime contract and input example manifest, then let the Builder copy actual samples, and finally have the Makefile and Checker read the same list. Example targets must represent real minimal business, not just empty JSON to provide false passes for structural checks.

## Observability and Stage Duration

The process layer should write key artifacts to the report or plan, not just print in the TUI. Long-stage troubleshooting requires knowing the current spec being processed, recent writes, check return codes, and remaining queue. During batch generation, first record total queue count and completed ids; after context compression, resume from structured progress without re-scanning the entire workflow.

Performance optimization should not eliminate the final comprehensive check. The correct approach is to reduce redundant full checks, limit irrelevant reads, and parallelize non-sharing write tasks. Any optimization should be evaluated by comparing different business scenarios across stage failure counts, tool invocation counts, context compression, and final quality.

## Main Workflow 24 Stages Step-by-Step Explanation

The stage order below comes from the root `config.yaml`. Stage 00 creates the implementation plan, and subsequent stages use `WorkflowPlanAppender` to append one record each. All 24 stages register `living_plan_update_check`. When changing a stage, review the YAML, matching `guide_doc/stages/` file, plan markers, reference/output files, and Checker arguments together.

### First Group: Requirements and Central Design

| Step | Primary Purpose | Key Artifacts and Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `00 extract_requirements_and_plan` | Convert user `guide.md` and sample inputs into normalized requirements, input example manifest, and complete implementation plan. Here decide subsequent tools, Checkers, docs, environment, and migration targets; plan detail must exceed user original text. | Output `requirements_manifest.yaml`, `input_example_manifest.yaml`, `workflow_implementation_plan.md`; jointly checked by requirements, input example, implementation plan, and living plan Checker. | New requirement fields must sync manifest schema, minimal examples, first-stage GuideDoc, Checker, and console parsing. Do not disguise implementation results confirmable in later stages as user requirements. |
| `01 design_workflow_build_config` | Form the unique central `workflow_build.yaml`, organizing directories, public/internal files, runtime contract, tools, business Checkers, GuideDocs, environment, and acceptance into a materializable design. | Output central build config and this stage's plan record; `WorkflowBuildConfigChecker` validates structure and requirement mapping against initial requirements. | Modifying central schema is a high-impact change, requiring sync with Builder, four generator types, design editor, and delivery contract. Reference must be specific existing files. |

The core of stage 00 is not "writing three files," but establishing a source of truth that subsequent stages will not arbitrarily redesign. If knowledge base, license, or new config type needs to be added, define the delivery contract here first. Stage 01 converts requirements into fields generators can consume; before adding top-level fields, first judge if existing `workflow_spec`, `runtime_contract`, or `acceptance` can express them, avoiding spec bloat.

### Second Group: Initial Skeleton and Tool Smoke Loop

| Step | Primary Purpose | Key Tools and Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `02 build_initial_template` | Use `WorkflowBuilder` to create workflow skeleton, environment facilities, internal Checker, central business Checker spec/fixture, and minimal public files in one pass. | `WorkflowBuildOutputChecker` checks 21 initial outputs; requirement coverage prevents skeleton from missing user-required deliverables. | When modifying Builder template dispatch, fixed directories, or environment files, update this stage's output list and build regression. Do not supplement files that should be fixed by the skeleton in later stages. |
| `03 verify_tool_generation_loop` | Use the built-in `run_command_tool` to verify tool generation, registration, tests, and generation state before generating business tools. | Use `WorkflowToolGenerator`; `WorkflowToolGenerationChecker` checks spec, source, registration, and tests. | Verify new templates or overwrite policies with small fixtures. Update shared registration and generation state serially. |
| `04 design_smoke_business_tool_spec` | Select minimal but representative smoke Tools from user business tools, designing real parameters, outputs, errors, and test specs. | Output smoke tool spec and plan record; `WorkflowGeneratedToolChecker` focuses on spec quality at this point. | Selected Tools should cover key libraries or input formats but not be complex enough to block the entire parent process. Update smoke baseline semantics when modifying selection rules. |
| `05 implement_smoke_business_tool` | Generate and register a scaffold with `WorkflowToolGenerator`, then implement the business logic in the generated file. | `WorkflowGeneratedToolChecker` checks source, registration, `basic_test`, and Make checks. | Generate before completing the implementation. New renderers need checks against their generated files and actual calls. |
| `06 strengthen_smoke_business_tool_tests` | Add a second boundary fixture and `edge_case_test`, preserving `basic_test`. | Update the spec, fixtures, and generation state; `workflow_generated_tool_strengthened_check` checks both tests and fixtures. | Regenerate with `create_only` to preserve the implementation. Append tests without altering frozen cases. |
| `07 initialize_smoke_workflow` | Integrate minimal workflow config, setup, Makefile, and run targets, perform environment pre-check, and establish a runnable smoke workflow. | Use `WorkflowEnvironmentPreflight`, necessary Tool generation, and `ChildWorkflowSupervisor`; validate minimal init and environment setup Checker. | This connects generation to the runtime environment. New Make targets, environment variables, or proxy strategies must simultaneously update Builder template, schema, GuideDoc, and environment regression. |
| `08 verify_generated_tools_through_mcp` | Call generated tools through the actual UCAgent MCP adapter. | Run `make test_mcp` and `make check`, write `wfgen/mcp_baseline_evidence.yaml`, and append the stage plan before calling `Check`. | `WorkflowMCPToolIntegrationChecker` reruns the MCP tests. Keep fresh call evidence after changing adapters, `--ex-tools`, or MCP arguments. |
| `09 freeze_smoke_baseline` | Record the verified tools, config, tests, and environment as a baseline for later generation. | Update `wfgen/requirements_manifest.yaml` and the plan; `smoke_manifest_check` verifies the baseline. | Record only verified results; leave tools that have not been verified out of the baseline. |

This group adopts a progressive design: "first verify the generator, then generate one business Tool, then call from real boundaries." During secondary development, do not merge 03, 05, and 08 into a single undiagnosable large stage; do not replicate the full smoke stage for each Tool. Full tools are handled in the batch stage later.

### Group 3: Complete Configuration and All Business Tools

| Step | Primary Purpose | Key Tools & Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `10 design_complete_runtime_configs` | Design final default flows, incremental flows, and optional evaluation configurations based on the central spec, clarifying all variables, stages, GuideDoc injections, and Checker injections. | Output config specs and plan records; this phase is primarily guaranteed by the living plan to ensure design additions. | When adding a config type, update requirements and the workflow build schema first; prohibit restoring cancelled default/empty configurations. |
| `11 generate_complete_runtime_configs` | Generate real YAML using `WorkflowConfigGenerator` and self-audit placeholders, paths, reference ordering, and registration via `WorkflowArtifactInspector`. | Output `config.yaml`, `config/inc.yaml`, etc., and audit logs; `WorkflowRuntimeConfigAuditChecker` blocks unknown variables and erroneous references. | Modifying placeholder rules, stage injections, or file contracts requires updating both pre-generation and post-generation validation in the config generator. |
| `12 design_all_business_tool_specs` | Prepare specs and tests for every tool in `requirements_manifest.required_tools`, preserving the frozen smoke cases. | Output `.workflow/tool_specs/<name>.yaml`, fixtures, and the plan record. | Cover normal, boundary, and failure behavior for each tool. Store persistent test inputs in `.workflow/tool_tests/cases/`. |
| `13 generate_all_business_tools` | Generate and register tools one at a time in dependency order with `WorkflowToolGenerator`, then complete the scaffold's business logic. | Output tool source, registration, and generation state. | Use `create_only` to preserve completed implementations. Update shared config and state serially. |
| `14 run_full_tool_test_suite` | Run specs, static imports, direct cases, and MCP integration tests for all tools to form a comprehensive test report. | Output tool test summaries; `full_mcp_tool_integration_check` verifies that not only smoke Tools are tested. | When modifying the test runner, retain single-tool location information and the total return code. Do not repeat the full test suite for every generated file. |

Stages 10–11 separate config design from generating and auditing the final YAML. Stages 12–14 likewise finish the tool spec queue, generate and implement tools one at a time, and then run the full checks together. With one tool, verify that tool through the same stages without generating extra scaffolds to meet a count.

### Group 4: Documentation, Dependencies, and Reusable Templates

| Step | Primary Purpose | Key Tools & Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `15 design_all_document_specs` | Plan all GuideDocs, user docs, developer source analysis, and dependency descriptions to establish a document spec. | Output GuideDoc spec sets; `WorkflowGuideDocSpecChecker` validates sections, paths, lengths, and coverage. | When adding a new document type, update the guidedoc schema, generator, and document regression. FAQ entries should only record cross-business confirmed experiences. |
| `16 generate_all_documentation_and_dependencies` | Generate GuideDocs and user docs using `WorkflowGuideDocGenerator`, while completing requirements/system dependency declarations. | Output GuideDocs, docs, requirements; Generated GuideDocs, User Docs, and Dependency Checker perform separate checks. | User docs and Agent GuideDocs cannot be mixed in registration. Developer docs must analyze the final real source code; they cannot remain at the plan template level. |
| `17 generate_all_reusable_templates` | Write user-copyable input templates listed in `requirements_manifest.required_templates`; if the list is empty, record that no templates are needed. | Output the requested template files and the plan record. | Show only the raw inputs the user supplies. Builder renderer IDs and derived fields are not user inputs. |

### Group 5: Release Completeness and Final Requirement Coverage

| Step | Primary Purpose | Key Artifacts & Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `18 complete_readme_and_makefile` | Ensure documented commands, inputs/outputs, environment, test, and tmux targets reflect the deliverables. | Update README, `docs/01快速启动.md`, the Makefile, and the plan, preserving the environment block. | Update README, QuickStart, environment schema, and acceptance when changing generated Make targets. |
| `19 mark_feature_complete` | Mark features complete after all components exist and deterministic checks pass. | Set `milestones.feature_complete` in `requirements_manifest.yaml` and update the plan; `release_ready` remains `false`. | Base completion on actual files and tests. Include new deliverable categories in coverage checks. |
| `20 verify_final_requirement_coverage` | Map final workflow files, tools, Checkers, configs, and documents back to user requirements. | After the independent preflight passes, set `milestones.release_ready: true` before calling `Check`. `WorkflowRequirementCoverageChecker` in `final` mode checks all three milestones. | Proceed to migration validation after `Check` passes. Full business runs are evaluated separately. |

### Group 6: Cleanup, Migration, and External Verification

| Step | Primary Purpose | Key Tools & Checks | Secondary Development Notes |
| --- | --- | --- | --- |
| `21 clean_release_candidate` | Clean temporary files inside the generated workflow while preserving deliverables and persistent fixtures. | Run `make check`, clean the candidate, then use the read-only `WorkflowArtifactInspector(action='release_tree')` against `acceptance_rules.yaml` and record the results in the plan. | If another check creates files, clean them before verifying the release tree again. Preserve outer reports, user input, and incremental history. |
| `22 prepare_and_verify_migration_packages` | Build complete or partial migration packages and manifests, verifying package paths, dependencies, and contents. | Run `make package` and `make check_package` through `WorkflowCommandRunner`; `WorkflowMigrationPackageChecker` validates the packages. | Partial packages omit Tools and Checkers; complete packages include the environment, docs, examples, and installers. |
| `23 verify_migrated_release` | Verify full and partial packages in temporary deployments. Both run `make check_example`; full also runs `make check`. | `final_migration_package_check` enables deployment tests to verify installation, paths, and tests; record the final delivery paths. | Check without relying on absolute paths from the original workspace. Return to stage 22 to repair package problems. |

## How to Secondary Develop a Phase

1. Confirm the stage's responsibility, position, and `name` in the root `config.yaml`; verify Checker `name` and `clss` bindings.
2. Modify or add the corresponding `guide_doc/stages/<index>_<name>.md`, providing tools, Checkers, and minimum formats.
3. If the phase produces new central files, update the wfgen schema, design editor, and implementation plan markers.
4. In `reference_files`, list only files existing before the phase; in `output_files`, list only files actually written by this phase.
5. Register suitable Checkers. Follow the generation and regression process in the [Checker guide](03_checkers.md) for new Checkers.
6. Update living plan rules to ensure this phase only appends its own block.
7. Add configuration/GuideDoc/phase regression, and verify in a brand new business workspace.

After adding a stage, check whether it duplicates context or full-document reads and whether an existing stage could own the work. When removing a stage, update Checker aliases, GuideDocs, plan markers, references, and regressions; verify the new stage structure in a fresh workspace.

## Continue Reading

Phases are executed deterministically by UCTool; please continue reading [Tool Introduction](02_tools.md) to view the full tool list, registered context, and modification interactions for the master workflow.
