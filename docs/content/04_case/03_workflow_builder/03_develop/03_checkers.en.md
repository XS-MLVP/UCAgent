# Secondary Development of the Parent Workflow Checker Generation Subsystem

This guide covers modifying Checker planning, generation, templates, fixtures, and registration in the parent workflow so future generated business workflows get accurate acceptance checks. It is written for developers maintaining `tools/workflow_checker_generator/`, the central Builder spec, and parent stage acceptance.

Checkers verify whether a parent stage or generated business stage meets its acceptance criteria. Keep the two categories distinct:
- Parent Checkers registered in the root config check `wfgen/` and build progress.
- Business Checkers planned in `workflow_build.yaml` are generated into `workflow/`.

Both follow the UCAgent Checker protocol, but they live in different source trees and deliver to different targets.

## Secondary Development Goals

Typical tasks include adding generic rule types, strengthening AST and docstring checks, improving auto-generated fixtures, fixing registration arguments, tightening path normalization, or improving the Checker direct runner. Keep business-specific rules in inline `source` inside the central spec; only promote a rule to a shared template once it is stable across multiple workflows.

## Parent Workflow Modification Entry Points

- `tools/workflow_checker_generator/core.py`: spec validation, source generation, fixtures, registration, and reporting.
- `tools/workflow_checker_generator/templates.py`: generic rule renderers.
- `tools/workflow_builder/core.py`: generates business Checkers directly from the central workflow spec.
- Root `config.yaml` and parent Checker modules: parent stage acceptance.
- `guide_doc/stage_check_guide.md` and stage GuideDocs: failure explanations and fix guidance.
- `regression/run_checker_description_regression.py` and delivery contract tests: protocol regressions.

## Real Generation Pipeline

Checkers are planned under `workflow_spec` in `workflow_build.yaml`. The Builder generates the source and fixtures from that design, and the config generator injects stage registrations when writing runtime configs. Search the implementation from `examples/workflow_builder/`:

```bash
grep -RnE 'Checker|checker_spec|workflow_spec' tools/workflow_builder tools/workflow_checker_generator tools/workflow_evaluation_control regression
```

## Docstring and Construction Parameters

UCAgent reads the `do_check()` docstring via `Checker.__str__()` when rendering stage prompts; a class-level `description` cannot fill in for a missing method docstring. Document what is checked, what passes, and what a failure means in `do_check()`, and also supply a concrete `description` in the generated workflow's checker spec.

Parameter names, requiredness, and defaults in config registration must match the Python constructor exactly. Extra arguments fail at instantiation, and missing required arguments keep the stage from running. Pass a directory argument only when the Checker explicitly walks directories; stage `reference_files` still accept concrete files only.

## Judgment Semantics

A Checker should distinguish five outcomes clearly:

- The file is missing or unparseable.
- Structural fields are missing or have the wrong type.
- The structure is valid, but business semantics are not met.
- A dependency condition is not ready yet, such as a future chapter or optional output.
- The Checker itself raised an unexpected exception.

Do not treat optional inputs as required in early stages. Version or progress checks should reflect the stage's real state—for example, "versions must match when the latest snapshot chapter equals the current chapter"—rather than enforcing a global equality that fails mid-workflow.

## Key Business Code Analysis Requirements

The generated `docs/05开发者文档-checkers.md` must include real source snippets and analysis for every Checker:

1. Class definition, constructor, and `do_check()` entry point.
2. Input paths, inspected fields, and normalization rules.
3. Main conditional branches and error code mappings.
4. Why these checks prove user requirements rather than mere file structure.
5. Positive fixtures, single-fault negative fixtures, and boundary fixtures.
6. Config registration snippets and argument mappings.
7. Stages and tests that must be updated together when thresholds, fields, or dependencies change.

Pull snippets from the final generated files with relative paths and nearby symbol names. Identify where each business rule comes from; if user requirements leave it unspecified, note that it is a design choice recorded in the stage-00 plan.

## Preventing False Positives and Negatives

Keep minimal fixtures focused on one condition at a time so failures point straight to the rule under test—a negative fixture that breaks five fields at once cannot show which check fired. Avoid depending on wall-clock time, random iteration order, or absolute paths, and normalize paths before comparing so `.//workflow/x` and `workflow/x` never trigger false mismatches.

Reserve high severity for issues that block UCAgent startup, cause infinite retry loops, corrupt formal files, or falsely report completion. Wording tweaks, minor hints, and optional improvements should not block a stage.

## Modification Checklist

- Update the central checker spec, generation templates, registration, and stage arguments together.
- Verify docstrings explain what the Checker actually validates.
- Add instantiation tests and argument-to-registration consistency tests.
- Provide both positive and negative evidence for each business rule.
- Ensure internal Checker exceptions never masquerade as business failures.
- Run Checker generator regressions and the related full-flow checks.

## Central Role of Checker Spec

The Checker spec is the shared source for check code, fixtures, tests, and stage registration. Every Checker in `workflow_build.yaml` should specify its name, description, entry, rule or source, fixtures, tests, and registration. The Builder writes each central definition to `.workflow/checker_specs/<name>.yaml` and invokes the checker generator so stage configs, Python modules, and tests never drift apart.

Write Checker descriptions around what evidence proves what business condition. "Check report" says nothing about target, fields, or failure meaning; "Read `status`, `missing_assets`, and `output_sha256` from `validation_report.json` to confirm the DOCX parses cleanly with no missing required assets" gives Agents and evaluators something actionable.

## Spec Validation

Source location: `tools/workflow_checker_generator/core.py`, symbol `_validate_spec()`.

`_load_yaml()` checks the top-level mapping, and `_validate_spec()` checks the name, entry, rules or source, tests, and fixtures for inline source. The Builder's `validate_workflow_spec_contract()` and generated `.workflow/checkers/checker_spec_checker.py` then check descriptions, arguments, and test shapes. Passing the generator's checks only shows the spec can drive generation; stage registration and direct tests still need to pass on their own.

Providing inline `source` never exempts a spec from structural checks: `source` and `entry` must still agree, tests are still required, and registration arguments still get checked. Rule templates and inline source are held to the same quality bar.

## AST and Docstring Validation

Source location: `tools/workflow_checker_generator/core.py`, symbol `_validate_inline_source()`.

The following is pseudocode omitting implementation details; see the source above for the full implementation.

```text
tree = ast.parse(source)
class_node = next(
    node for node in tree.body
    if isinstance(node, ast.ClassDef) and node.name == entry["class_name"]
)
if not any(base.id == "Checker" ... for base in class_node.bases):
    raise CheckerGenerationError(...)
method = next(node for node in class_node.body if node.name == entry["method"])
if method is None or not ast.get_docstring(method):
    raise CheckerGenerationError(...)
```

AST validation requires the top-level entry class to inherit directly from `Checker` or an attribute ending in `.Checker`, and checks that the entry method has a docstring. Because AST checks cannot verify imports, constructor arguments, or check logic, follow generation with `make check_checkers` and `make test_checkers`.

The business `description` states which requirement is verified, while the `do_check()` docstring supplies the description UCAgent displays in stage info—make both concrete.

## Automatic Fixture Generation Analysis

Source location: `tools/workflow_checker_generator/core.py`, symbol `_materialize_auto_tests()`.

The following is pseudocode omitting implementation details; see the source above for the full implementation.

```text
if rule_type == "json_required_keys":
    fixtures[valid_path] = json.dumps({key: 0 for key in keys})
    fixtures[invalid_path] = json.dumps({key: 0 for key in keys[:-1]})
    tests = [
        {"expected_pass": True, ...},
        {"expected_pass": False, ...},
    ]
```

Setting `auto_tests: true` generates minimal positive and negative cases for rule templates and writes `tests` back to the spec:
- `required_keys` drops the last key for its negative case;
- `numeric_range` tests the minimum and maximum plus one;
- `file_exists` compares a present path against a missing one;
- `command_exit_code` runs the first `allowed_commands` entry with a Python `-c` snippet and assumes exit code `0` (provide explicit tests for other commands or exit codes).

Inline source always requires explicit fixtures and both passing and failing cases. Auto-generated fixtures confirm basic template behavior, not business semantics—if a "field exists" Checker also needs cross-field validation, add explicit fixtures or write an inline Checker instead of piling business-specific edge cases into shared templates.

## Template Code Analysis: JSON Required Fields

Source location: `tools/workflow_checker_generator/templates.py`, symbol `_render_json_required_keys()`. This excerpt shows the rendered check body.

```python
target = self._resolve()
if not target.is_file():
    return False, {"error": "CHECKER-DATA-001: JSON result file not found", "path": self.path}
data = json.loads(target.read_text(encoding="utf-8"))
if not isinstance(data, dict):
    return False, {"error": "CHECKER-DATA-002: JSON top-level must be mapping", "path": self.path}
missing = [key for key in self.required_keys if key not in data]
```

Missing files, non-mapping JSON roots, and missing keys return `CHECKER-DATA-001`, `CHECKER-DATA-002`, and `CHECKER-DATA-003`, while parse errors and other exceptions return `CHECKER-DATA-999`. `_resolve()` confines paths to the workspace, and `(passed, evidence)` returns details such as the file path and missing keys.

Remember that checking key presence does not check value types or semantics. If the workflow requires `status == completed` or a nonempty hash, pick a stricter rule or write a business Checker instead of promising checks in docs that `required_keys` never performs.

## Template Code Analysis: Numeric Range and Commands

The `numeric range` template explicitly rejects `bool` because `bool` subclasses `int` in Python. Bounds are closed intervals—switching to open intervals changes business semantics and requires updating specs and fixtures together. Missing fields and non-numeric values currently share one error branch; if Agents need to tell them apart when fixing failures, add a distinct error code and a single-fault negative case.

The `command exit code` template requires `self.command[0]` to be in `allowed_commands` and invokes `subprocess.run()` with an argument list, `cwd`, `capture`, `text`, and `timeout`. Without shell interpolation, user values cannot introduce pipes or redirects, and `stdout`/`stderr` are tail-truncated to avoid flooding Agent context.

Program-name allowlists alone do not guard against dangerous flags on an allowed binary. This works well for controlled commands like `python -m py_compile` or `make check`, but anything accepting user-controlled flags needs argument patterns, working-directory limits, and output-path checks.

## Registration Code Analysis

Source location: `tools/workflow_checker_generator/core.py`, symbol `_register_checker()`. This excerpt omits validation and file writes.

```python
expected = {
    "name": spec["name"],
    "clss": f"{Path(spec['entry']['file']).with_suffix('').as_posix().replace('/', '.')}.{spec['entry']['class_name']}",
    "args": args if isinstance(args, dict) else {},
}
existing = next((item for item in checker_list if isinstance(item, dict) and item.get("name") == spec["name"]), None)
```

UCAgent uses `clss` rather than `class`. The generator strips `.py` from the file path, replaces slashes with dots, and appends the class name—a detail easily missed when registering by hand. Existing entries with the same name are updated in place instead of duplicated, keeping stage check order stable.

Registrations land in `stage[].checker` of the main `config.yaml`. The standalone generator defaults to the first stage when `register.stage` is omitted and returns `CHECKER-GEN-CFG-003` if a named stage does not exist. The central workflow should bind stages explicitly, and `args` should be checked with import, signature, and instantiation tests.

## Checker Materialization Main Chain

Source location: `tools/workflow_checker_generator/core.py`, symbol `generate_checkers_from_specs()`.

The main pipeline processes each spec in order: parse, validate structure, generate auto-tests, write explicit fixtures, render from inline source or a rule template, write the Checker source, and optionally register it—updating `CheckerGenerationReport` at every step. Any error should name the active spec so batch failures are easy to pinpoint.

The Builder calls this with `update_config=False` and lets the config generator inject stage rules later, whereas standalone runs can register directly into `config.yaml`. When changing that flag, watch for duplicate or missing registrations.

## Secondary Development Case: Extending Business Checker Generation Capabilities

In a DOCX workflow, `DocumentIntegrityChecker` needs to verify that an output is more than an empty file with a `.docx` extension. Its constructor takes the workflow-relative document path, required chapter list, and minimum image count; `do_check()` parses the archive with `zipfile` or `python-docx` to inspect ZIP integrity, body paragraphs, headings, relationship files, and image references, returning evidence for each.

Use a minimal valid DOCX for the positive fixture, and split negative fixtures across a corrupt ZIP, a missing chapter, a broken image relationship, and an escaped document path. Register the spec on the stage after document generation, pointing `reference` to the concrete DOCX and structured report, and cite the real parsing code in developer docs to explain why size and existence checks fall short.

If a later requirement adds "page headers must include the version," update the requirement reference, Checker constructor or rules, fixtures, stage prompt, developer docs, and `eval_checkers` coverage together—editing the description alone changes nothing.

## False Positive Diagnosis Methods

When a stage keeps failing, rerun its spec cases with `make test_checkers`, then reproduce locally using the stage's registered `args` and current workspace files. Check step by step:
1. whether expected inputs already exist;
2. whether compared paths match after normalization;
3. whether optional files were marked required;
4. whether fixtures match the current schema;
5. whether the error comes from import, parsing, or an actual business rule.

In the past, raw string comparisons between `.//workflow/x` and `workflow/x` caused false positives—fix those in path generation and normalization rather than forcing Agents to guess formatting quirks. Likewise, asserting "latest snapshot version always equals current version" broke intra-stage batch updates; scope the check to the same chapter or checkpoint instead.

## Extension Points, Modification Impact, and Regression Matrix

| Modification | Sync Scope |
| --- | --- |
| New rule type | spec validation, renderer, auto fixture, documentation, and regression |
| Modified construction parameters | template, register args, config, instantiation test |
| Modified path rules | `_safe_resolve`, template `_resolve`, symbolic links, and out-of-bounds fixtures |
| Modified error codes | FAQ, stage fix hints, evaluation evidence, and negative tests |
| Modified `clss` registration | UCAgent loading, config generation, static import regression |
| Modified business semantics | user requirements, central spec, positive/negative fixtures, stages, and development documentation |

Checker regressions must prove that valid inputs pass and invalid inputs fail—running only positive cases lets a broken `return True` stub pass everything.

## Parent Builder Checker Complete Index

These classes live in `tools/workflow_builder/uc_checkers.py`. Most inherit workspace path handling and evidence helpers from `WorkflowBuildConfigChecker`. `WorkflowGeneratedCheckerChecker`, `WorkflowGeneratedConfigChecker`, and `WorkflowBusinessToolGenerationChecker` are not registered in the current main `config.yaml`; active bindings appear in the alias table below.

| Checker Class | Check Object | Primary Failure Meaning | Secondary Dev Note |
| --- | --- | --- | --- |
| `WorkflowBuildConfigChecker` | Basic structure, paths, and core contract of `workflow_build.yaml` | Central design is unparseable or cannot drive generation | Shared base class; changes to path or read behavior affect nearly all parent Checkers. |
| `WorkflowInputExampleManifestChecker` | User sample list, file existence, and categorization in `input_example_manifest.yaml` | Input contract does not accurately cover real samples | Keep unknown/optional categories expressible for new sample types; avoid hardcoding business-specific extensions. |
| `WorkflowBuildOutputChecker` | Builder initial products, directories, and reports | Builder returned success while fixed deliverables are missing | Keep BuildReport and delivery regressions in sync when adding deliverables. |
| `WorkflowMinimalInitChecker` | Minimal runnable skeleton of the smoke workflow | Generation loop cannot run before full implementation | Minimal means runnable, not an empty shell; check only files promised by this stage. |
| `WorkflowEnvironmentSetupChecker` | Generated Makefile, `ucagent_setup.sh`, `setup.py`, schema, and requirements | Sub-workflow is not portable or config fails to apply | Separate Python dependencies from non-Python install notes; test dry-runs and repeated runs. |
| `WorkflowMCPToolIntegrationChecker` | Tool source code, config registration, import, parameters, and direct/MCP calls | Tool file exists on disk but fails from UCAgent | Update both direct and MCP evidence when changing return shapes or adapters. |
| `WorkflowGeneratedCheckerChecker` | Generated Checker source code, docstring, fixture, registration, and positive/negative runs | Checker fails to load, has wrong args, or gives invalid judgments | Guard against unconditional passes without firing false positives on future-stage outputs. |
| `WorkflowGeneratedConfigChecker` | Syntax, required fields, and basic registration of generated config/inc | Runtime configuration fails to load | Update the generator and this Checker together when config fields change. |
| `WorkflowRuntimeConfigAuditChecker` | Concrete stage reference/output files, reachability, placeholders, and Tool/Checker/GuideDoc closure | Config parses but stalls at runtime or misses files | Normalize paths before comparing; reject directories in reference/output; never add one-off hacks for `{INPUT}`. |
| `WorkflowGeneratedGuideDocChecker` | Semantic chapters, operation evidence, registration, and detail level of generated GuideDocs | Agent can read the docs but cannot follow steps reliably | Match multilingual headings by stable section IDs rather than hardcoding Chinese titles. |
| `WorkflowMigrationPackageChecker` | Migration package file list, relative paths, hashes, extractability, and post-migration checks | Passes on dev machine but breaks when deployed cleanly | Test in a fresh temporary root so accidental absolute paths cannot cause false passes. |
| `WorkflowToolGenerationChecker` | Tool spec, generation state, and basic source/test structure | Generation loop is not yet working | Base class for tool Checkers; keep business-specific filenames out of generic rules. |
| `WorkflowGeneratedToolChecker` | Single smoke business Tool source code, spec, fixture, and run result | Representative Tool fails, so batch generation cannot be trusted | Pull parameters from the current spec; do not assume incidental files like `diag_checker*.py`. |
| `WorkflowBusinessToolGenerationChecker` | Count, generation, registration, testing, and requirement coverage of all planned business Tools | Only smoke Tools exist; full business capabilities are incomplete | Allow tools added later as long as each links back to manifest/spec and test evidence. |
| `WorkflowGuideDocSpecChecker` | Document spec target path, type, section ID, detail level, and registration plan | Documents generated in bulk without upfront planning | Keep GuideDocs and human docs distinct; block word-count padding via bloated code blocks. |
| `WorkflowRequirementCoverageChecker` | Traceable mapping from requirements manifest items to Tools, Checkers, config, GuideDocs, and docs | Artifacts look complete on paper but miss user needs | Reused across stages via multiple aliases; scale thresholds by stage instead of demanding final outputs upfront. |
| `WorkflowImplementationPlanChecker` | Initial implementation plan stages, Tools, Checkers, GuideDocs, products, and action descriptions | Parent Agent failed to establish an actionable blueprint | Test both class/method docstrings and plan detail; ensure minimal examples clearly fall short of passing word counts. |
| `WorkflowLivingPlanChecker` | Per-stage markers, appended content, and preserved predecessors | Later stages drifted from or overwrote earlier design records | Sync appender, FAQ, UI parsing, and living-plan regressions whenever markers change. |
| `WorkflowUserDocsChecker` | README, 01–05 user/dev docs, directories, word count, and real source analysis | Generated workflow cannot be used or maintained by humans | Keep format checks flexible enough for real prose; pull snippets from actual generated files. |
| `WorkflowDependencyChecker` | Python dependencies in `requirements.txt`, non-Python tool comments, and install steps | Users cannot reproduce the runtime environment | Never invent unverified versions; document fallback behavior for optional system tools. |

## Complete Index of Evaluation and Incremental Checkers

These classes live in `tools/workflow_evaluation_control/uc_checkers.py`. Instead of grading business logic directly, they enforce process integrity: whether evaluation and incremental reports gather proper evidence, stay inside approved scope, and finish deployment regressions.

| Checker Class | Purpose | Secondary Development Focus |
| --- | --- | --- |
| `EvaluationJsonReportChecker` | Validates schema, status, checks, findings, metrics, and run identity for an eval report | Update schema, templates, and checks together when report formats change; parsing JSON alone is not enough. |
| `EvaluationGuideCoverageChecker` | Verifies that eval/incremental GuideDocs cover required rules, severities, and execution constraints | Sync GuideDocs and coverage lists when adding check IDs without forcing full long-doc reads every stage. |
| `StaticAuditCoverageChecker` | Confirms static audits ran all required rules for the evaluation domain | Match rule IDs against actual evidence rather than accepting a single "audit passed" boolean. |
| `IncrementalAuditCoverageChecker` | Confirms incremental runs completed approval freshness, candidate, boundary, deployment, and regression audits | Sync audit rules after changing the state machine so formal files are never replaced while waiting for re-approval. |
| `IncrementalContextReportChecker` | Validates the cognitive index, target approvals, inventory, and reading budget of an inc run | Verify navigability rather than turning "initial understanding" into a full-file byte-count gate. |
| `IncrementalApprovalChecker` | Validates source, run, fingerprint, decision, and current status of approvals/suggestions | Block self-approval by Agents, and invalidate old approvals if the source finding changes. |
| `EvaluationStageGateChecker` | Checks that an evaluation stage ran only allowed operations, wrote the right report, and met exit gates | Sync gates when shifting eval responsibilities so `eval_tools` never evaluates env or launches child workflows. |
| `EvaluationEvidenceChecker` | Verifies that finding and check evidence points to real files, symbols, commands, or outputs | Reject unbacked assertions; keep evidence paths traceable and within workspace bounds. |
| `IncrementalApplicationChecker` | Validates approved target-to-candidate mappings, deployment logs, hashes, backups, and unapplied items | Drafting a candidate plan is not a fix; verify the deployed formal files on disk. |
| `IncrementalRegressionChecker` | Checks deployment records, config syntax, and the deployed workflow's `make check` receipt and fingerprint | Accepts a nonzero exit only with a matching receipt, an open finding, and an authorization or external blocker, setting `repair_succeeded: false`. |

## Configuration Alias and Implementation Class Mapping

In config, `name` is a stage-specific semantic alias while `clss` points to the Python implementation. One class can appear across several stages with different arguments and aliases. When changing a constructor signature, check every binding below rather than stopping at the first grep hit.

| Implementation Class | Current Primary Configuration Alias |
| --- | --- |
| `WorkflowLivingPlanChecker` | `living_plan_update_check` |
| `WorkflowRequirementCoverageChecker` | `requirements_manifest_check`, `initial_build_requirement_coverage`, `initial_template_requirement_coverage`, `smoke_manifest_check`, `final_requirement_coverage` |
| `WorkflowImplementationPlanChecker` | `workflow_implementation_plan_check` |
| `WorkflowInputExampleManifestChecker` | `input_example_manifest_check` |
| `WorkflowBuildConfigChecker` | `workflow_build_config_check` |
| `WorkflowBuildOutputChecker` | `workflow_builder_output_check` |
| `WorkflowToolGenerationChecker` | `workflow_tool_generation_check` |
| `WorkflowGeneratedToolChecker` | `workflow_business_tool_spec_check`, `workflow_generated_tool_check`, `workflow_generated_tool_strengthened_check` |
| `WorkflowMinimalInitChecker` | `workflow_minimal_init_check` |
| `WorkflowEnvironmentSetupChecker` | `workflow_environment_setup_check` |
| `WorkflowMCPToolIntegrationChecker` | `workflow_mcp_tool_integration_check`, `full_mcp_tool_integration_check` |
| `WorkflowRuntimeConfigAuditChecker` | `runtime_config_reference_audit` |
| `WorkflowGuideDocSpecChecker` | `guidedoc_spec_check` |
| `WorkflowGeneratedGuideDocChecker` | `generated_guidedoc_check` |
| `WorkflowUserDocsChecker` | `generated_user_docs_check` |
| `WorkflowDependencyChecker` | `generated_dependency_check` |
| `WorkflowMigrationPackageChecker` | `generated_migration_package_check`, `final_migration_package_check` |

In `inc.yaml`:
- `generated_workflow_context_complete` -> `IncrementalContextReportChecker`
- `approved_changes_deployed` -> `IncrementalApplicationChecker`
- `applied_changes_have_approval` (deployment) and `all_current_approvals_deployed` (final stage) -> `IncrementalApprovalChecker`
- `incremental_report_complete` -> `EvaluationJsonReportChecker`
- `incremental_guide_complete` -> `EvaluationGuideCoverageChecker`
- `incremental_static_audit_covered` -> `IncrementalAuditCoverageChecker`
- `incremental_make_check_passed` -> `IncrementalRegressionChecker`

Across `eval_*.yaml`:
- Report aliases `tools_report_complete`, `checkers_report_complete`, `flow_report_complete`, `env_report_complete`, and `run_report_complete` -> `EvaluationJsonReportChecker`
- Guide aliases `tools_guide_complete`, `checkers_guide_complete`, `flow_guide_complete`, `env_guide_complete`, and `run_guide_complete` -> `EvaluationGuideCoverageChecker`
- Only `eval_flow.yaml` also registers `evaluation_contract_complete` (`EvaluationGuideCoverageChecker`) and `deterministic_audit_covered` (`StaticAuditCoverageChecker`)
- `EvaluationStageGateChecker` and `EvaluationEvidenceChecker` are not registered in the seven current parent YAMLs.

## Standard Steps for Modifying Checkers

1. Write one provable claim stating what a pass actually guarantees, then classify the Checker as parent build, evaluation/incremental, or generated business.
2. List only concrete files and fields available at that stage; defer future outputs to later checks or mark them explicitly optional, and never pass directories as reference files.
3. Implement clear docstrings, constructor parameters, path normalization, branch error codes, and useful evidence; never catch broad exceptions and report them as business failures.
4. Search all YAML files for the class and its aliases to verify argument names, types, requiredness, and defaults match the constructor.
5. Add minimal positive fixtures, single-fault negative fixtures, boundary fixtures, import/instantiation tests, and config integration tests.

## Continue Reading

Checkers define what counts as done, while GuideDocs tell the Agent how to get there reliably. Continue to [GuideDoc Introduction](04_guide_docs.md) to see how stage guidance, FAQs, minimal examples, and Checker semantics stay aligned.