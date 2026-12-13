
# GuideDoc and Document Generation Secondary Development for Parent Workflows

This guide is for developers maintaining the parent workflow `guide_doc/` and `tools/workflow_guidedoc_generator/`, explaining how to modify stage guidance contracts, common FAQs, user document generation, and registration logic. The actual readers of GuideDoc are the Agents executing the stage, but the purpose of this guide is not to teach Agents how to perform tasks, but to instruct developers on how to design and implement this guidance system.

## Secondary Development Goals

Typical tasks include adding new parent stage GuideDocs, adjusting semantic chapter contracts, adding user document types, fixing detail algorithms, controlling reference document read volumes, updating common FAQs, or changing `guide_docs` registration. After modifications, it must be proven that the parent Agent reads the correct guidance, and that user documents generated for the workflow are not erroneously injected into each stage.

## Parent Workflow Modification Entry Points

- Root `guide_doc/`: Public and stage guidance actually loaded by the parent workflow.
- Root `config.yaml`, evaluation/incremental YAML: GuideDoc registration and stage references.
- `tools/workflow_guidedoc_generator/contract.py`: Stable section IDs and operation markers.
- `tools/workflow_guidedoc_generator/core.py`: Spec validation, rendering, writing, and registration.
- `tools/workflow_builder/core.py`: Fixed user document templates.
- `regression/`: GuideDoc, delivery document, and detail regression.

## Directory Structure and Generation Methods

Parent workflow public guidance is located in the root `guide_doc/`. Stage-specific documents are typically located in `guide_doc/stages/`, while common issues are located in the same public directory and referenced by each stage. The implementation for generating business GuideDocs is located in `tools/workflow_guidedoc_generator/`, with registration information entering the business configuration.

## What a Stage Document Should Contain

- Stage objectives and content not handled in this stage.
- Specific reference files that must be read and their read order.
- Tool names, parameter sources, outputs, and failure handling.
- Specific files that need to be generated or updated.
- Checker names, parameters, and the meaning of each check.
- Minimum passing version, using stable placeholders rather than specific business filenames.
- A realistic common example.
- Common failures, confirmation methods, and fix order.
- The format for appending records in this stage within the implementation plan.

The purpose of the minimum example is to eliminate ambiguities in YAML, JSON, Markdown markers, or registration formats; it does not represent an encouragement for Agents to generate only minimal content. When there are requirements for body text length, it should be explicitly stated after the example that "this snippet only demonstrates structure, and formal content must meet detail requirements."

## FAQ Positioning

Stage FAQs are stable experiences summarized after predecessors run, placed in the public `guide_doc/` along with the Workflow Builder, and are not automatically rewritten on every business run. Only update the FAQ after confirming the issue is general, with causes and fix methods verified.

FAQ entries should include symptoms, true causes, incorrect practices, correct handling, and applicable stages. Business-specific filenames should only be placed in the "example" field and should not become universal mandatory artifacts. For example, if a business generates `diag_checker.py` once, it should not be required in general rules for all workflows to create it.

## Read Cost Control

Stage tasks should directly reference short documents of this stage; do not stuff hundreds of lines of public contracts into each config stage. Agents should first read directories, summaries, and minimum examples, then direct-read FAQs or development documents when encountering specific problems. Evaluation and incremental cognitive stages also adopt budgeted reading; establishing a preliminary understanding does not mean scanning all docs in full.

## Modification Methods

1. First confirm the problem stems from missing guidance, not Checker implementation errors.
2. Update public source documents and corresponding stage references.
3. If format contracts change, synchronize updates to minimum examples, schemas, and Checkers.
4. Check that text contains no business coupling, future file references, or contradictory steps.
5. Run GuideDoc generation regression and configuration reference checks.

## Document Quality Checks

Detail does not mean repeatedly saying "must be detailed." High-quality guidance provides fields, data flows, tool parameters, judgment conditions, and failure recovery. Stage descriptions should at least allow an Agent not involved in this conversation to execute, without guessing filenames, template names, or output locations.

## GuideDoc Spec and Document Types

The GuideDoc generator handles both stage operation guidance and final user documents, but the two document types use different contracts. Stage GuideDocs emphasize purpose, inputs, outputs, usage, execution, checks, and failure recovery; user documents emphasize effective body text length, commands, input/output, and development/maintenance information. When developers add new document types, they should first determine if it is executed by the Agent or read by humans; the same set of headers should not mechanically validate all documents.

Set `title`, `output`, `document_type`, and each section's `id`, `heading`, and `content`. The `id` identifies the section's purpose; the display heading can be localized. Declare stage references in the workflow configuration rather than in the document spec.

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

An explicit `id` takes priority, so changing the display heading does not affect validation. The implementation has a fixed heading lookup for sections without an ID; use explicit IDs in new specs. When adding required sections, update the schema, examples, generator, and Checker tests together.

`operation_contract` is enabled by default for `guide_doc`. `REQUIRED_OPERATION_MARKERS` checks the `inputs`, `outputs`, and `usage` sections for paths and commands such as `input/<TARGET>/`, `input/example`, `output/`, `make check_example`, and `make run`. Turning it off skips the marker check; the seven required sections still apply. Explain the commands' results and failure recovery in the actual guidance.

## Spec Validation Code Analysis

Source location: `tools/workflow_guidedoc_generator/core.py`, symbol `validate_guidedoc_specs()`.

The validator uses `_safe()` on the spec path, reads a YAML mapping, and checks the output directory prefix and extension against the document type. It checks GuideDocs for required, duplicate, or empty sections. For designated `user_doc` outputs it also checks marker text and prose length. `_effective_prose_length()` removes fenced code from section content and counts Latin letters, CJK characters, and digits. The actual output path is resolved with `_safe()` before writing it.

This order is critical: path safety must fail before reading or writing; do not continue building Markdown if the structure is illegal; length checks should be based on actual descriptions, not YAML serialization length. If a new "source analysis" document requirement is added, check real source paths, code fences, and analysis chapters, rather than counting code characters to meet length.

The validator returns the checked specs. The generator also reads the original spec bytes to compute a provenance hash; rendering still uses the validated fields.

## Document Generation and Registration Code Analysis

Source location: `tools/workflow_guidedoc_generator/core.py`, symbol `generate_guidedocs()`.

The following is pseudo-code omitting implementation details; see the source above for the full implementation.

```text
specs = validate_guidedoc_specs(workflow_root, spec_paths)
for spec_path, spec in zip(spec_paths, specs):
    render title, GENERATED-FROM, SPEC-SHA256, and sections
    output = _safe(root, spec["output"])
    _write_text(root, output, rendered_markdown)
if update_config: append guide_doc outputs to config.yaml guide_docs
```

The generator writes `GENERATED-FROM` and `SPEC-SHA256` so Checkers can verify document provenance. With `update_config=True`, it appends only workflow-relative `guide_doc` paths to `guide_docs` or `guide_docs.GeneratedGuideDocs` in the main `config.yaml`. It does not register `user_doc` files. Check stage references separately.

A batch validates specs, writes the files in order, and then updates config. `_write_text()` writes files directly; there is no transaction across outputs. A path, write, or registration error may leave some files written, so inspect them before retrying.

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

In a real GuideDoc, provide the workflow's specific files, tool arguments, and Checker conditions, then use the stage Checker to verify content and registration.

## FAQ Maintenance Linkage

After stage failures are evidenced, first record the business scene in this stage's "Issues and Handling" in the implementation plan. After the process completes, categorize: if it is a business-specific constraint, keep it in the business plan or business GuideDoc; if it is a generator defect, modify the code and regress; if it is a cross-business stable misconception, then write it to the public FAQ.

FAQ entries must provide symptoms, impact, confirmation steps, root cause, correct fix, and incorrect practices. For example, the universal root cause of "Checker reports unread `.//workflow/x`" is that the path is not normalized; `.//` should not be treated as the correct format that future Agents must mimic. After FAQ updates, check which stages need to reference them, ensuring not all stages default to reading all FAQs.

## Reading Budget and Context Design

The goal of GuideDoc is to reduce Agent decision costs, not add reading rituals. A stage should directly reference short, complete documents of this stage; shared long contracts should be consulted on-demand via indexes and rule ids. Evaluation and incremental processes should first read directories, manifest summaries, and target object indexes, then read source code by finding.

Instructions like "fully understand the entire process" in task descriptions can lead to full scans of tools, checkers, docs, and reports, which then compress and repeat reading. More reliable instructions specify which indexes to read in the first round, what cognitive summary to output, and which direct dependencies are allowed to be appended when processing a specific object.

## Secondary Development Case: Adding Stage Guidance to Parent Workflow

To add a material-license audit stage to a business workflow, declare the material list input, license report output, license metadata Tool, and license status Checker in the central workflow spec. Explain allowed sources, unknown licenses, network failure recovery, and report evidence in the GuideDoc. For a new parent stage, bind a specific `guide_doc/stages/` file in the parent's `config.yaml`.

Adding only the GuideDoc without the central stage and Checker means the document will not be executed; adding only the config stage without a GuideDoc means the Agent will guess tool parameters; registering the entire `docs/` directory causes stage context explosion. The correct approach modifies and covers the spec, tool, Checker, GuideDoc registration, minimal fixture, and regression simultaneously.

## Extension Points and Testing

Testing explicit IDs, old heading mappings, missing sections, duplicate sections, and unknown IDs when adding new chapter semantics. Testing code blocks, tables, links, Chinese and English body text when modifying the length algorithm. Testing that user documents are not injected into the Agent, GuideDocs are readable, paths do not escape, and repeated generation is idempotent when modifying registration.

Real-world business acceptance requires reading the generated documents, not just checking the checker return code. A structure that is correct but inconsistent with the actual tool signatures in the steps remains a serious document defect.

## Cross-Cutting Complete GuideDoc Index

All files in the table below are located in the parent workflow `guide_doc/`. They represent the execution contract of the parent Agent, not the content of the developer's documents. Before modifying, query referenced stages in YAML to avoid unintentionally injecting a long document into all stage contexts.

| File | Role | Secondary Development Linkage |
| --- | --- | --- |
| `workflow_build_guide.md` | Central design principles for construction, explaining the transition of requirements to sub-workflows | requirements manifest, implementation plan, Builder skeleton, and requirement coverage Checker. |
| `workflow_build_yaml_guide.md` | Fixed structure of `wfgen/workflow_build.yaml`, minimum passing version, common examples, and reference closure | config/checker/tool/guidedoc generator reading the central spec and `WorkflowBuildConfigChecker`. |
| `tool_generation_guide.md` | tool spec, actual implementation, generation status, batch generation, and testing strategy | `tools/workflow_tool_generator/`, Tool generation Checker, `eval_tools`, and sub-workflow `docs/04`. |
| `checker_generation_guide.md` | checker spec, docstring, positive/negative fixtures, args registration, and false positive prevention | `tools/workflow_checker_generator/`, Checker generation Checker, `eval_checkers`, and sub-workflow `docs/05`. |
| `config_generation_guide.md` | config/inc stage structure, specific file reference/output, word count requirements, and self-review | `tools/workflow_config_generator/`, runtime audit, `eval_flow`, and all generation stage contracts. |
| `guide_doc_generation_guide.md` | GuideDoc/user docs spec, section ID, detail level, source code analysis, and registration boundary | `tools/workflow_guidedoc_generator/`, GuideDoc spec/generated/user docs Checker. |
| `stage_check_guide.md` | One-time check before stage end, failure evidence, and repair order | Check command for stage tasks and living plan "Issues and Handling"; avoid re-running the entire check group for every generated file. |
| `makefile_architecture_guide.md` | Parent Makefile variable precedence, run/eval/inc/UI targets, loop/TUI/history, and workspace preparation | Root Makefile, `setup.py`, QuickStart/Usage commands, and environment regression. |
| `evaluation_contract.md` | Shared report schema for the evaluation suite, severity, evidence, write, and contract not to modify evaluated objects | JSON store, Evaluation Checker, report UI, and aggregate. |
| `evaluation_execution.md` | Static evaluation reading budget, deterministic commands, report writing, and anti-loopback steps | EvaluationCommandRunner, StaticEvaluationAudit, and all `eval_*.yaml`. |
| `eval_tools.md` | Tool existence, UCTool protocol, registration, callability, and static evaluation checklist for user requirement coverage | `eval_tools.yaml`, tool audit rule ID, `eval/tools_report.json`. |
| `eval_checkers.md` | Checker existence, protocol/docstring, args registration, positive/negative work, and business sufficiency | `eval_checkers.yaml`, checker audit rule ID, `eval/checkers_report.json`. |
| `eval_flow.md` | config/inc semantics, stage handover, reference reachability, Checker realizability, and GuideDoc rationality | `eval_flow.yaml`, flow audit rule ID, `eval/flow_report.json`. |
| `eval_env.md` | Makefile, setup.py, `ucagent_setup.sh`, requirements, portability, permissions, and ports | `eval_env.yaml`, environment audit rule ID, `eval/env_report.json`. |
| `eval_run.md` | Separate full runtime evaluation: target, timeouts, stall evidence, and termination | `eval_run.yaml`, `ChildWorkflowSupervisor`, and `eval/run_report.json`. Static evaluations do not launch a full child workflow. |
| `incremental_workflow_discovery.md` | Preliminary cognition of inc first stage, index priority, and reading budget | `IncrementalContextInventory`, context report Checker; avoid full-text scanning to prevent continuous compression. |
| `incremental_execution.md` | inc run/batch/attempt, candidate copy, modification, check, deploy, regression, and termination state machine | `inc.yaml`, stager/deployer, incremental report, applied changes, and history. |
| `incremental_evaluation.md` | Approving freshness, fixing scope, acceptance evidence for each suggestion, and closure | approvals/suggestions, IncrementalApproval/Application/Regression Checker. |

## 24 Stage GuideDoc Complete Index

`guide_doc/stages/README.md` is the stage document directory and shared structure description. The following files correspond one-to-one with the 24 stages in the main `config.yaml`; the numbers and stage names in the filenames must remain synchronized.

| Stage GuideDoc | Primary Purpose of This Stage |
| --- | --- |
| `stages/00_extract_requirements_and_plan.md` | Read the user guide and examples; produce the requirements and input manifests and a detailed implementation plan with concrete Tool, Checker, and documentation requirements. |
| `stages/01_design_workflow_build_config.md` | Convert requirements to central `workflow_build.yaml`, planning stages, Tools, Checkers, references, GuideDocs, and tests in advance. |
| `stages/02_build_initial_template.md` | Invoke Builder to generate a checkable initial skeleton, not overstepping to replace subsequent business implementation. |
| `stages/03_verify_tool_generation_loop.md` | Prove that the tool generator itself can safely generate from spec, retain/replace, and return evidence. |
| `stages/04_design_smoke_business_tool_spec.md` | Select a representative business Tool from requirements, write a complete spec, real source code scheme, and positive/negative tests. |
| `stages/05_implement_smoke_business_tool.md` | Verify actual implementation and registration through generated materialized smoke Tool, not manually supplemented by the supervisor. |
| `stages/06_strengthen_smoke_business_tool_tests.md` | Add boundary, failure, path, and repeated run fixtures to prevent relying only on lucky positive examples. |
| `stages/07_initialize_smoke_workflow.md` | Assemble the minimum runnable sub-workflow using initial config/Make/GuideDoc for the smoke Tool. |
| `stages/08_verify_generated_tools_through_mcp.md` | Load and call tools from UCAgent/MCP paths, proving it is not limited to direct import. |
| `stages/09_freeze_smoke_baseline.md` | Save the smoke baseline spec, tests, and evidence as a comparable standard for subsequent batch generation. |
| `stages/10_design_complete_runtime_configs.md` | Design full config/inc stage contracts, self-reviewing reference/output reachability, placeholders, and Tool/Checker closure. |
| `stages/11_generate_complete_runtime_configs.md` | Generate full configuration using the config generator, running syntax, path, registration, and execution contract audits. |
| `stages/12_design_all_business_tool_specs.md` | Design tool specs for all requirement capabilities, clarifying real algorithms, dependencies, outputs, and test mappings. |
| `stages/13_generate_all_business_tools.md` | Generate and register tools in dependency order, preserving completed code and implementing the remaining scaffolds. |
| `stages/14_run_full_tool_test_suite.md` | Run syntax, direct, MCP, positive/negative fixtures, and requirement coverage in one go, fixing and re-running. |
| `stages/15_design_all_document_specs.md` | Plan GuideDoc, README, 01–05, requirements, etc., document types, sections, detail levels, and source code analysis evidence. |
| `stages/16_generate_all_documentation_and_dependencies.md` | Materialize documents and dependencies in batch, running the document group check for the last time to avoid repeated per-file checks. |
| `stages/17_generate_all_reusable_templates.md` | Generate templates and cases only for truly reusable business patterns, not forcing all businesses to establish meaningless templates. |
| `stages/18_complete_readme_and_makefile.md` | Complete sub-workflow README, Make targets, environment entry, and user command consistency. |
| `stages/19_mark_feature_complete.md` | Align manifest capability markers with real product evidence, prohibiting marking "complete" without evidence. |
| `stages/20_verify_final_requirement_coverage.md` | Reverse-check from user original requirements whether tools, Checkers, stages, documents, and environments truly cover. |
| `stages/21_clean_release_candidate.md` | Clean non-delivery temporary files, ensuring temporary data exists only in `tmp/`, without deleting user inputs, reports, and required history. |
| `stages/22_prepare_and_verify_migration_packages.md` | Generate migration lists/packages, verifying relative paths, dependencies, environment descriptions, and package integrity. |
| `stages/23_verify_migrated_release.md` | Unpack, configure, and run checks in the new temporary root, confirming no dependency on absolute build machine paths. |

## Standard Process for Adding or Modifying GuideDoc

1. Identify whether this is a cross-cutting contract, an evaluation/incremental contract, or a main phase operation guide, and query the current YAML reference scope.
2. Write steps using specific files, fields, Tool parameters, Checker judgments, and failure evidence; descriptive content should be in Chinese, while class names, fields, commands, and identifiers must remain in their original form.
3. Include a minimal passing structure and a common complete example immediately followed by a reminder: "The minimal example does not meet the depth/length of the main text," to prevent the Agent from copying a brief example verbatim.
4. Write stable, generic failures into the corresponding FAQ, retaining only symptoms, root cause, verification, correct fix, and incorrect practices; do not automatically modify the parent FAQ during every business run.
5. Synchronize stage task, guide_docs registration, corresponding Checker, document generation rules, and document regression, then verify whether a new business observation Agent can execute independently.

## Continue Reading

Beyond evaluation and incremental GuideDoc, there are JSON state, approval freshness, candidate deployment, and rollback contracts. Please continue reading [Evaluation and Incremental Control](05_evaluation_and_incremental_control.md), and do not leave an inconsistent state machine by modifying only natural language guidance.
