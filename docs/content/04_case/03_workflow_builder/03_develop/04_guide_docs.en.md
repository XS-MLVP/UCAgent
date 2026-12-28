# GuideDoc and Document Generation Secondary Development for Parent Workflows

This guide is for developers maintaining the parent workflow's `guide_doc/` and `tools/workflow_guidedoc_generator/`. It covers modifying stage guidance contracts, shared FAQs, user document generation, and registration logic.

## Secondary Development Goals

Typical tasks include adding parent stage GuideDocs, updating semantic section rules, adding user document types, tuning effective prose length checks, controlling reference read budgets, updating shared FAQs, or changing `guide_docs` registration. After editing, confirm that parent Agents load the updated guidance and that human-facing user docs never leak into stage registrations.

## Parent Workflow Modification Entry Points

- Root `guide_doc/`: shared and stage-specific guidance loaded by the parent workflow.
- Root `config.yaml`, evaluation/incremental YAMLs: GuideDoc registration and stage references.
- `tools/workflow_guidedoc_generator/contract.py`: stable section IDs and operation markers.
- `tools/workflow_guidedoc_generator/core.py`: spec validation, rendering, writing, and registration.
- `tools/workflow_builder/core.py`: fixed user document templates.
- `regression/`: GuideDoc, delivery document, and prose-detail regressions.

## Directory Structure and Generation Methods

Shared parent guidance lives directly under `guide_doc/`, stage docs live under `guide_doc/stages/`, and FAQs live in the shared directory for stages to cite as needed. The generator for business GuideDocs lives in `tools/workflow_guidedoc_generator/`, writing registration entries into the generated workflow config.

## What a Stage Document Should Contain

- Stage goals and what is explicitly deferred out of this stage.
- Concrete reference files to read and their reading order.
- Tool names, parameter sources, outputs, and failure handling.
- Concrete files created or updated by the stage.
- Checker names, parameters, and what each check verifies.
- A minimal passing example using stable placeholders instead of business-specific filenames.
- A realistic common example.
- Frequent failures, how to verify them, and fix order.
- The stage's append format for the implementation plan.

Minimal examples remove ambiguity around YAML, JSON, Markdown markers, and registration syntax. Whenever prose-length rules apply, state right below the example that it shows structure only and full deliverables must still meet detail requirements.

## FAQ Positioning

Stage FAQs capture battle-tested lessons across runs and ship in shared `guide_doc/` with Workflow Builder rather than being rewritten per business run. Add an entry only once the issue is confirmed to be general and both its root cause and fix are verified.

Each FAQ entry should list symptoms, root cause, common mistakes, the right fix, and affected stages. Keep business-specific filenames inside the "example" slot only—for example, generating `diag_checker.py` in one run never justifies requiring every future workflow to create it.

## Read Cost Control

Each stage should point directly to its own short guide instead of stuffing hundreds of lines of shared rules into every config stage. Agents start from indexes, summaries, and minimal examples, pulling FAQs or developer docs only when hitting a specific issue. Evaluation and incremental runs likewise budget reads, building a navigable index instead of scanning every doc upfront.

## Modification Methods

1. Confirm the issue comes from missing guidance rather than a Checker bug.
2. Update the shared source documents and matching stage references.
3. If a format contract changed, sync minimal examples, schemas, and Checkers.
4. Check for business-specific coupling, future file references, or conflicting steps.
5. Run GuideDoc generation regressions and config reference checks.

## Document Quality Checks

Repeating "must be detailed" adds no value; clear guidance spells out field names, data flows, tool arguments, pass/fail criteria, and recovery steps. A good stage guide lets a fresh Agent execute the stage without guessing filenames, template names, or output paths.

## GuideDoc Spec and Document Types

The GuideDoc generator handles both stage operation guides and end-user documentation, with different rules for each:
- Stage GuideDocs focus on `purpose`, `inputs`, `outputs`, `usage`, `execution`, `checks`, and `failure_recovery`.
- User docs focus on effective prose length, startup commands, inputs/outputs, and maintenance notes.

When adding a document type, decide first whether it targets Agents or human readers and tailor section rules accordingly instead of forcing one heading template onto every document.

Specify `title`, `output`, `document_type`, and each section's `id`, `heading`, and `content`. `id` carries semantic identity while `heading` can be localized; declare stage references in workflow config, not inside the document spec.

## Semantic Chapter Contract Code Analysis

Source location: `tools/workflow_guidedoc_generator/contract.py`, symbols `REQUIRED_SECTION_IDS`, `LEGACY_HEADING_IDS`, and `section_id()`.

```python
REQUIRED_SECTION_IDS = (
    "purpose", "inputs", "outputs", "usage",
    "execution", "checks", "failure_recovery",
)

def section_id(section):
    value = section.get("id")
    if isinstance(value, str) and value.strip():
        return value.strip()
    heading = section.get("heading")
    return LEGACY_HEADING_IDS.get(heading, "") if isinstance(heading, str) else ""
```

Explicit `id` values take precedence so localized or edited display headings do not break validation. Legacy sections without IDs still resolve through `LEGACY_HEADING_IDS`, though new specs should always set explicit IDs. Update the schema, examples, generator, and Checker tests together whenever required sections change.

`operation_contract` defaults to enabled for `guide_doc`. `REQUIRED_OPERATION_MARKERS` checks `inputs`, `outputs`, and `usage` for required paths and commands such as `input/<TARGET>/`, `input/example`, `output/`, `make check_example`, and `make run`. Disabling it skips those markers while keeping the seven required sections mandatory; real guides should still document command outcomes and recovery steps.

## Spec Validation Code Analysis

Source location: `tools/workflow_guidedoc_generator/core.py`, symbol `validate_guidedoc_specs()`.

Validation proceeds in five steps:
1. Confine the spec path with `_safe()` and load a YAML mapping.
2. Check that `output`'s directory prefix and extension match `document_type`.
3. For `guide_doc`, verify required sections and reject duplicates or empty content.
4. For designated `user_doc` outputs, verify marker text and effective prose length—`_effective_prose_length()` strips fenced code blocks and counts Latin letters, CJK characters, and digits.
5. Re-resolve the final output path with `_safe()` before writing.

This sequence blocks unsafe paths before reading or writing, stops malformed specs before Markdown rendering, and measures genuine prose rather than YAML syntax or code fences. If adding a "source analysis" doc check later, validate real source paths, code fences, and analysis sections directly instead of inflating word counts with code blocks.

The validator returns checked specs for generation; the generator also hashes raw spec bytes for provenance while rendering from the validated objects.

## Document Generation and Registration Code Analysis

Source location: `tools/workflow_guidedoc_generator/core.py`, symbol `generate_guidedocs()`.

The following is pseudocode omitting implementation details; see the source above for the full implementation.

```text
specs = validate_guidedoc_specs(workflow_root, spec_paths)
for spec_path, spec in zip(spec_paths, specs):
    render title, GENERATED-FROM, SPEC-SHA256, and sections
    output = _safe(root, spec["output"])
    _write_text(root, output, rendered_markdown)
if update_config: append guide_doc outputs to config.yaml runtime_options.guide_docs
```

The generator embeds `GENERATED-FROM` and `SPEC-SHA256` headers so Checkers can verify document provenance. With `update_config=True`, it appends only workflow-relative `guide_doc` paths to `runtime_options.guide_docs` in main `config.yaml`, leaving `user_doc` unregistered; stage references are still verified separately.

Batches validate all specs first, write outputs sequentially, and update config last. Because `_write_text()` writes directly without a cross-file transaction, a path, write, or registration failure can leave partial files on disk—inspect existing outputs before retrying.

## Operation Guide Spec Example

This example includes all seven required sections and the default operation markers. Delivered documents must also satisfy the stage's content and detail checks.

```yaml
title: Prepare Example Input
output: guide_doc/stages/prepare.md
document_type: guide_doc
sections:
  - id: purpose
    heading: Purpose
    content: Check the user's raw inputs before starting the workflow.
  - id: inputs
    heading: Inputs
    content: Read the required files under input/<TARGET>/ from the runtime contract; input/example is the bundled example.
  - id: outputs
    heading: Outputs
    content: Input validation produces no business artifacts; workflow results are written under output/.
  - id: usage
    heading: Usage
    content: From the workflow root, run make check_example to verify input/example, then make run TARGET=example. Other targets use input/<TARGET>/, with results under output/.
  - id: execution
    heading: Execution Steps
    content: Configure the local environment as described in the README, verify the required paths and JSON, and then run the example.
  - id: checks
    heading: Checks
    content: A zero exit status from make check_example confirms the required sample inputs exist and JSON inputs parse.
  - id: failure_recovery
    heading: Failure Recovery
    content: Use the error to identify the missing file or malformed JSON, then repeat the input check before running.
```

In a real GuideDoc, list the workflow's actual files, tool arguments, and Checker conditions, then verify content and registration with the stage Checker.

## FAQ Maintenance Linkage

When a stage fails with evidence, log the incident in that stage's "Issues and Handling" block in the implementation plan first. After the run finishes, triage it: business-specific constraints stay in the business plan or business GuideDoc, generator bugs go into code and regressions, and only recurring cross-business pitfalls belong in the shared FAQ.

Write each FAQ entry with symptoms, impact, verification steps, root cause, the right fix, and anti-patterns. For example, if a Checker fails on `.//workflow/x`, the fix is normalizing paths in code rather than teaching future Agents to type `.//`. Whenever you update an FAQ, check which stages reference it so every stage doesn't load every FAQ by default.

## Reading Budget and Context Design

GuideDocs exist to cut Agent decision overhead. Each stage cites its own short, self-contained guide, pulling longer shared rules on demand by index and rule ID. Evaluation and incremental runs read directories, manifest summaries, and target indexes first, then read source files tied to specific findings.

Vague instructions like "read and understand the entire workflow" push Agents to scan tools, Checkers, docs, and reports in full—only to trigger context compaction and re-read everything. Better prompts cap initial index reads, specify the summary to emit, and list which direct dependencies can be opened per item.

## Secondary Development Case: Adding Stage Guidance to Parent Workflow

Suppose you add a "material license review" stage to a business workflow: declare the material manifest file as input, license report as output, license metadata parser as Tool, and license status check as Checker in the central workflow spec. Have the stage GuideDoc cover source allowlists, unknown licenses, network-failure recovery, and report evidence; if adding a parent stage, bind a concrete `guide_doc/stages/` file in parent `config.yaml`.

Adding a GuideDoc without a stage or Checker means nothing ever runs it; adding a config stage without a GuideDoc forces the Agent to guess tool parameters; registering the whole `docs/` folder blows up stage context. Ship the spec, tool, Checker, GuideDoc registration, minimal fixture, and regression together.

## Extension Points and Testing

When adding section semantics, test explicit IDs, legacy heading mappings, missing sections, duplicate sections, and unknown IDs. When adjusting length checks, cover code blocks, tables, links, and Chinese and English prose. When changing registration, verify user docs stay out of Agent config, GuideDocs load cleanly, paths cannot escape, and repeated runs are idempotent.

During real acceptance testing, read the generated docs themselves alongside checking Checker exit codes—a well-structured doc whose steps disagree with actual tool signatures is still broken.

## Cross-Cutting Complete GuideDoc Index

All files below live in the parent workflow's `guide_doc/` directory and serve as execution guides for the parent Agent. Check where each file is referenced in YAML before editing so a long guide is never accidentally injected into every stage.

| File | Role | Secondary Development Linkage |
| --- | --- | --- |
| `workflow_build_guide.md` | Central build design principles, explaining requirement-to-sub-workflow responsibility mapping | requirements manifest, implementation plan, Builder skeleton, and requirement coverage Checker. |
| `workflow_build_yaml_guide.md` | Fixed structure of `wfgen/workflow_build.yaml`, minimal passing example, common examples, and reference closure | config/checker/tool/guidedoc generator reading the central spec and `WorkflowBuildConfigChecker`. |
| `tool_generation_guide.md` | Tool specs, real implementations, generation state, batch generation, and testing strategy | `tools/workflow_tool_generator/`, Tool generation Checker, `eval_tools`, and sub-workflow `docs/04`. |
| `checker_generation_guide.md` | Checker specs, docstrings, positive/negative fixtures, args registration, and false-positive prevention | `tools/workflow_checker_generator/`, Checker generation Checker, `eval_checkers`, and sub-workflow `docs/05`. |
| `config_generation_guide.md` | config/inc stage structure, concrete file reference/output, word count rules, and self-review | `tools/workflow_config_generator/`, runtime audit, `eval_flow`, and all generation stage contracts. |
| `guide_doc_generation_guide.md` | GuideDoc/user docs specs, section IDs, detail level, source code analysis, and registration boundary | `tools/workflow_guidedoc_generator/`, GuideDoc spec/generated/user docs Checkers. |
| `stage_check_guide.md` | Single check before stage end, failure evidence, and repair order | Check command for stage tasks and living plan "Issues and Handling"; avoid re-running the whole check suite for every generated file. |
| `makefile_architecture_guide.md` | Parent Makefile variable precedence, run/eval/inc/UI targets, loop/TUI/history, and workspace setup | Root Makefile, `setup.py`, QuickStart/Usage commands, and environment regression. |
| `evaluation_contract.md` | Shared report schema for the evaluation suite, severity, evidence, writes, and read-only guarantees on evaluated objects | JSON store, Evaluation Checkers, report UI, and aggregate. |
| `evaluation_execution.md` | Static evaluation reading budget, deterministic commands, report writing, and anti-spin-loop steps | EvaluationCommandRunner, StaticEvaluationAudit, and all `eval_*.yaml`. |
| `eval_tools.md` | Static evaluation checklist for tool existence, UCTool protocol, registration, callability, and requirement coverage | `eval_tools.yaml`, tool audit rule ID, `eval/tools_report.json`. |
| `eval_checkers.md` | Checker existence, protocol/docstring, args registration, positive/negative checks, and business sufficiency | `eval_checkers.yaml`, checker audit rule ID, `eval/checkers_report.json`. |
| `eval_flow.md` | config/inc semantics, stage handoff, reference reachability, Checker feasibility, and GuideDoc quality | `eval_flow.yaml`, flow audit rule ID, `eval/flow_report.json`. |
| `eval_env.md` | Makefile, setup.py, `ucagent_setup.sh`, requirements, portability, permissions, and ports | `eval_env.yaml`, environment audit rule ID, `eval/env_report.json`. |
| `eval_run.md` | Separate full runtime evaluation: target, timeouts, stall evidence, and termination | `eval_run.yaml`, `ChildWorkflowSupervisor`, and `eval/run_report.json`. Static evaluations never launch a full child workflow. |
| `incremental_workflow_discovery.md` | Preliminary discovery for inc first stage, index priority, and reading budget | `IncrementalContextInventory`, context report Checker; avoid full-text scanning that triggers repeated compaction. |
| `incremental_execution.md` | inc run/batch/attempt, candidate copy, edits, checks, deployment, regression, and termination state machine | `inc.yaml`, stager/deployer, incremental report, applied changes, and history. |
| `incremental_evaluation.md` | Approval freshness, repair scope, acceptance evidence per suggestion, and closure | approvals/suggestions, IncrementalApproval/Application/Regression Checkers. |

## 24 Stage GuideDoc Complete Index

`guide_doc/stages/README.md` indexes the stage docs and describes their shared structure. The files below map one-to-one to the 24 stages in main `config.yaml`; keep the numeric prefixes and stage names in sync.

| Stage GuideDoc | Primary Purpose of This Stage |
| --- | --- |
| `stages/00_extract_requirements_and_plan.md` | Read the user guide and examples; produce the requirements and input manifests and a detailed implementation plan with concrete Tool, Checker, and documentation requirements. |
| `stages/01_design_workflow_build_config.md` | Translate requirements into central `workflow_build.yaml`, planning stages, Tools, Checkers, references, GuideDocs, and tests upfront. |
| `stages/02_build_initial_template.md` | Invoke Builder to generate a checkable initial skeleton without stepping into later business implementation. |
| `stages/03_verify_tool_generation_loop.md` | Verify that the tool generator safely generates from spec, honors retain/replace policies, and returns clear evidence. |
| `stages/04_design_smoke_business_tool_spec.md` | Pick one representative business Tool from requirements and write a full spec, real implementation plan, and positive/negative tests. |
| `stages/05_implement_smoke_business_tool.md` | Generate the smoke Tool scaffold and complete its real implementation and registration without bypassing the generator. |
| `stages/06_strengthen_smoke_business_tool_tests.md` | Add boundary, failure, path, and repeat-run fixtures instead of relying on a single happy-path test. |
| `stages/07_initialize_smoke_workflow.md` | Wire the smoke Tool with initial config, Makefile, and GuideDoc into a minimal runnable sub-workflow. |
| `stages/08_verify_generated_tools_through_mcp.md` | Invoke generated tools through the UCAgent/MCP loading path rather than direct imports alone. |
| `stages/09_freeze_smoke_baseline.md` | Freeze the verified smoke spec, tests, and evidence as a baseline for batch generation. |
| `stages/10_design_complete_runtime_configs.md` | Design full config/inc stage contracts and self-audit reference/output reachability, placeholders, and Tool/Checker closure. |
| `stages/11_generate_complete_runtime_configs.md` | Generate full configs with the config generator and run syntax, path, registration, and runtime contract audits. |
| `stages/12_design_all_business_tool_specs.md` | Author tool specs for all required capabilities with real algorithms, dependencies, outputs, and test mappings. |
| `stages/13_generate_all_business_tools.md` | Generate and register tools in dependency order, keeping finished implementations intact and filling in remaining scaffolds. |
| `stages/14_run_full_tool_test_suite.md` | Run syntax, direct, MCP, positive/negative fixtures, and requirement coverage together, fixing and re-running as needed. |
| `stages/15_design_all_document_specs.md` | Plan GuideDoc, README, 01–05, requirements, and other document specs with types, sections, detail levels, and source analysis evidence. |
| `stages/16_generate_all_documentation_and_dependencies.md` | Generate docs and dependencies in batch and run the doc-group check once at the end instead of per file. |
| `stages/17_generate_all_reusable_templates.md` | Generate templates and cases only for truly reusable business patterns instead of inventing boilerplate templates. |
| `stages/18_complete_readme_and_makefile.md` | Align sub-workflow README, Make targets, environment entry points, and user commands. |
| `stages/19_mark_feature_complete.md` | Match manifest capability flags against real artifact evidence before marking features complete. |
| `stages/20_verify_final_requirement_coverage.md` | Trace user requirements back through tools, Checkers, stages, docs, and environment to confirm full coverage. |
| `stages/21_clean_release_candidate.md` | Clean non-deliverable temp files so scratch data lives only in `tmp/`, keeping user inputs, reports, and required history. |
| `stages/22_prepare_and_verify_migration_packages.md` | Build migration manifests/packages and verify relative paths, dependencies, environment docs, and package integrity. |
| `stages/23_verify_migrated_release.md` | Unpack, configure, and test in a fresh temporary root to ensure zero reliance on build-machine absolute paths. |

## Standard Process for Adding or Modifying GuideDoc

1. Identify whether the change belongs in a cross-cutting contract, an evaluation/incremental contract, or a main-stage guide, and check where YAML references it.
2. Write steps using concrete files, fields, Tool parameters, Checker assertions, and failure evidence; keep prose in Chinese while preserving class names, fields, commands, and identifiers verbatim.
3. Pair a minimal passing structure with a realistic full example, and note right beside it that the minimal snippet does not satisfy prose-length or detail requirements.
4. Add only verified, cross-business pitfalls to the matching FAQ with symptoms, root cause, verification steps, right fix, and anti-patterns—never auto-edit the parent FAQ during business runs.
5. Sync stage tasks, `guide_docs` registration, matching Checkers, doc generation rules, and doc regressions, then test on a fresh business run to confirm an Agent can follow it independently.

## Continue Reading

Behind evaluation and incremental GuideDocs sit JSON state, approval freshness, candidate deployment, and rollback rules. Continue to [Evaluation and Incremental Control](05_evaluation_and_incremental_control.md) so natural-language guidance stays aligned with the underlying state machine.