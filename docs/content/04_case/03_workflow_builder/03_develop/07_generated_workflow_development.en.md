
# Secondary Development Guide for Generated Workflow Artifacts

This guide targets two types of developers: those who need to enhance a specific business sub-workflow after generation in Workflow Builder, and those who need to determine whether a change should be reflected back into the parent workflow in Workflow Builder. In this document, "Artifact Root" refers to the `workflow/` directory under the business build workspace, and "Parent Root" refers to `examples/workflow_builder/`.

Generated workflows are deliverables that can be used, checked, and migrated independently; they are not immutable black boxes. However, when performing secondary development on them, you must maintain consistency across input/output contracts, Tool/Checker registration, GuideDoc guidance, Make targets, and evaluation/incremental capabilities. Modifying only a single Python file without updating its spec, tests, and documentation may make the manual run succeed this time, but subsequent incremental maintenance will become incomprehensible.

## Secondary Development Goals

The goal of artifact secondary development is to add or adjust capabilities for a specific business that has already been generated, while preserving runnability, checkability, evaluability, rollback capability, and migratability. Typical tasks include adding new business Tools, adding formats or algorithms to existing Tools, adding new stages or adjusting stage input/output, adding Checkers that can prove new requirements, expanding the business knowledge base, GuideDoc, or user documentation, and configuring external dependencies for the new system.

Tasks that do not belong to artifact secondary development include: modifying the UCAgent core to bypass a business config error; manually forging reports to make a Checker pass; directly overwriting structured `eval/*.json` files; scattering temporary scripts in `wfgen/`, the artifact root, or the source directory; and writing all business-specific edge cases back into the parent generator.

## Parent Workflow Modification Entry Points

If errors in the artifacts recur across multiple unrelated businesses, or if the root cause lies in the Workflow Builder's generic templates, schemas, path rules, generation state, evaluation control, or stage guidance, you should modify the Parent Root. The corresponding entry points are `tools/workflow_builder/core.py`, `tools/workflow_tool_generator/core.py`, `tools/workflow_checker_generator/core.py`, `tools/workflow_config_generator/core.py`, `tools/workflow_guidedoc_generator/core.py`, `tools/workflow_evaluation_control/`, and `guide_doc/`.

If changes belong only to a business's algorithms, fields, knowledge, style, website visual rules, audio processing strategies, or dedicated external tools, they should remain in the Artifact Root. To enable reuse of similar businesses in the future, prioritize expressing generic capabilities as templates/specs that the parent workflow spec can accept, only moving the implementation up to the parent template once the protocols and algorithms of multiple businesses are stable.

## Component Ownership and Data Ownership in Artifact Root

Different businesses can add directories, but standard artifacts typically include the following responsibility areas. Read the artifact README and `docs/02输入输出.md` before secondary development, as specific sub-workflows can further subdivide `input/<TARGET>/` into requirements, source data, domain knowledge, and optional resources.

| Artifact Component | Ownership and Role | Primary Coupling on Modification |
| --- | --- | --- |
| `config.yaml` | Main execution stages, tasks, reference/output, Tool, Checker, and GuideDoc registration | Keep `applications: []` to avoid loading the default unit test workflow. Check stage order, paths, argument signatures, and runtime checks. |
| `config/inc.yaml` or equivalent incremental config | Business content extension/update process, not the Workflow Builder's outer `inc.yaml` | Business state, version, input contract, Checker, and user documentation. |
| `tools/` | Python business Tools, shared libraries, and `tools/mcp_adapters.py` | Tool spec, `tools.GeneratedTools` in `config.yaml`, Makefile `--ex-tools`, fixtures/tests, requirements, GuideDoc, and `docs/04开发者文档-tools.md`. |
| `checkers/` | Business invariants, output integrity, and stage acceptance | Checker spec, `stage[].checker` in the config, args, fixtures/tests, GuideDoc, and `docs/05开发者文档-checkers.md`. |
| `.workflow/` | Generator spec, fixtures, generation state, and deterministic test support; belongs to maintainable metadata | Sync central spec and state strategy when modifying real source code to avoid generator overwriting or skipping next run. |
| `guide_doc/` | Sub-agent stage operation guidance, business constraints, and failure recovery | `runtime_options.guide_docs`, real Tool/Checker signatures, input/output and business knowledge indexing. |
| `docs/` | Documentation for human users and subsequent developers | README directory, quick start, input/output, stage checks, and real source code analysis for Tools/Checkers. |
| `knowledge_base/` or business knowledge directory | General business knowledge delivered by the workflow, readable by Agent via index | Index, source/license, version, GuideDoc read strategy, and related Checkers; do not inject the full database into every stage. |
| `Makefile`, `setup.py`, `ucagent_setup.sh`, `requirements.txt` | Runtime entry, cross-system configuration, controlled environment updates, and dependency installation | Environment schema, variable precedence, Make help/check/test/migration, non-Python installation notes, and eval_env. |
| `input/<TARGET>/` | Data, requirements, and optional domain knowledge supplied for a run | `TARGET` must be nonempty and use ASCII letters, digits, and underscores. The bundled target is `input/example/`. Tools must preserve user inputs. |
| `output/` | Business run results and structured intermediate artifacts | Output contract, atomic writes, hash/parsable verification, Checker, and cleanup strategy. |
| `tmp/` | Temporary scripts, diagnostics, and caches in the generated workflow | Persistent fixtures go in `.workflow/*_tests/cases/`; outer incremental candidates and archives go in the build workspace's `tmp/`. |

## Code Analysis of Builder Generation Boundaries

The parent workflow's `tools/workflow_builder/core.py` uses `BuildReport` to record materialized operations and restricts artifact targets via safe path functions. Secondary developers should not copy these internal parent classes into sub-workflows, but must understand why generation state distinguishes created/skipped/warnings:

```python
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

The Builder uses `root.overwrite` to decide whether to skip existing files. The tool generator uses `existing_policy`; see [Generation State and Overwrite Strategy](02_tools.md#generation-state-and-overwrite-strategy). After changing a spec, compare the current source with generation state and save the old version before editing or deploying through incremental maintenance. Deleting `.workflow/` removes specs, fixtures, and generation baselines.

## Tool Artifact Extension Steps

Find the tool's interface and cases in `.workflow/tool_specs/`; its business implementation is in `entry.file`. `WorkflowToolGenerator` lives in the parent source, and `from_spec` generates a scaffold. For an existing tool, update the spec, implementation, and tests together, using a staged candidate if working through the outer incremental workflow. For a new tool, generate a scaffold from the spec, then complete the business logic and registration.

Each Tool's stable return should allow subsequent stages to avoid parsing terminal text:

```python
return {
    "ok": True,
    "data": {"artifact": "output/result.json", "records": record_count},
    "errors": [],
    "warnings": warnings,
    "meta": {"tool": self.__class__.__name__, "schema_version": 1},
}
```

When adding parameters, update the Python method, `inputs`, derived MCP arguments, config registration, GuideDoc examples, and positive and negative fixtures. For new outputs, update schemas, downstream references, Checkers, and docs. List third-party libraries in `requirements.txt`. For non-Python tools such as Verilator, FFmpeg, or LibreOffice, use requirements comments to document installation on supported platforms, version checks, and behavior when unavailable.

Tool writes must be restricted to explicit `output/state/tmp` roots, with paths normalized using `resolve()` and ownership checked before writing. When involving network resource acquisition, place domain whitelists, protocols, response sizes, MIME types, redirects, license records, and caches in the checkable contract; do not implement "searchable online" as an arbitrary URL downloader.

## Checker Artifact Extension Steps

A new Checker should establish observable conditions: for example, the output JSON parses, every required record has a stable ID, and the total error count matches the summary. Describe the object and pass conditions in the `do_check()` docstring. Match `stage[].checker`'s `clss` and `args` to the actual entry point and signature, and use workspace-relative paths for file arguments.

Check methods are recommended to return `(passed, evidence)`, where evidence includes error codes, target paths, failed fields/rules, and limited context. File not found, unparsable, structural errors, business semantic errors, and Checker self-exceptions should be distinguishable. Each rule must have at least one positive fixture and one negative fixture that breaks only that rule. Placeholder implementations using unconditional `return True` must not pass all tests.

After modifying a Checker, also verify the artifact timing of the stage it resides in. A file generated in subsequent stages cannot be used as a required input by the current Checker. Path comparisons must be completed after normalization; do not misjudge due to string differences between `.//workflow/a` and `workflow/a`. In reference/output, list specific files; directories can only be passed if the Checker explicitly supports directory traversal in its construction parameters, which does not change the stage file contract.

## config and Stage Extension Steps

Before adding a new stage, map out input files, output files, called tools, passed Checkers, guidance documents, and failure recovery. Descriptive content in tasks should be in Chinese; class names, fields, commands, and file paths must remain in their original form. New stages should not just be "run cognition again," "write another spec," or "check again"; if it does not produce new state, new artifacts, or independent acceptance evidence, merge it into an existing stage.

Perform closure audits on stage references: reference files must come from user input or be explicitly output by previous stages; outputs must be specific files, not directories representing unknown results; Tool and Checker registration classes must be importable with consistent args; GuideDoc files must exist and inject only necessary documentation; any `{NAME}` placeholders must have clear definitions, defaults, or startup parameter sources.

After modifying config, complete YAML parsing, unknown placeholder checks, reference accessibility, directory file contracts, Tool/Checker imports, and Make dry-run checks. Then execute the relevant stage with a minimal business input, rather than waiting to discover the first missing reference after running the full long process for dozens of minutes.

## GuideDoc, docs, and Knowledge Base Extension Steps

GuideDoc is for Agents executing sub-workflows and should specify the phase objectives, specific inputs and outputs, tool parameters, verification conditions, minimum passing structures, common complete examples, and failure recovery. User docs are for humans and should cover quick start, inputs and outputs, each phase, and the Checker. Developer docs should reference real business source code for every Tool and Checker, explaining parameters, core algorithms, writes, errors, registration, and testing.

The Knowledge Base stores general professional knowledge required by sub-workflows itself. Project-specific knowledge added by users each time should remain in inputs or agreed-upon resources directories. The Knowledge Base must have an index, annotating topics, scope, source, license, version, and related files. The Agent first queries the index, then reads direct entries according to the current task; do not read the entire knowledge base at the start of each stage, otherwise long workflows may repeat reading after compression and spin uselessly.

## Environment, Makefile, and setup Extension Steps

Run `make configure` and `make configure-check` in the generated workflow root. Its `setup.py` reads `config/environment.schema.yaml`, takes overrides with `--config` or `--set`, saves non-secret values to `.workflow/local/environment.yaml`, and updates marked regions in the Makefile and `ucagent_setup.sh`. Generated Make variables use `?=`, so command-line assignments or pre-existing environment variables can override them. `.workflow_builder/local.mk` configures the parent Builder only.

When adding external commands, synchronize environment schema, setup prompts and verification, requirements comments, Make variables/targets, Tool whitelist, Checker installation probe, QuickStart, and eval_env. External commands must be executed with parameter arrays, setting cwd, timeout, and output limits, never concatenating user input into a shell. When a business needs to generate multiple independent products in parallel, disjoint write sets can be executed in parallel; config, registration, shared state, and aggregated reports must be submitted serially.

## Compatibility of Evaluation and Incremental Delivery

After extending a generated workflow, run `make check` and `make check_example` in its root. `make check` includes `make test_tools`, which can also be run separately. Run `make test_mcp` when verifying actual MCP calls. If the artifact is still under `workflow/` at the build workspace root, run the corresponding `make run_eval_tools`, `make run_eval_checkers`, `make run_eval_flow`, or `make run_eval_env` from the outer Builder root with the same `WS`. Approve findings or suggestions before running `make run_inc`. `IncrementalChangeDeployer` deploys within the approved scope, and final checks run against the deployed `workflow/`.

After direct edits to deployed files, compare generation state, specs, regression results, and recorded hashes. Preserve the recorded hashes as evidence of drift. In the outer workspace, deployment archives are under `tmp/inc_runs/<run_id>/history/`, and backups from restores are under `tmp/change_history/`. Use Git or another independent system for long-term source history.

## Complete Order of Secondary Development on One Product

1. Activate the UCAgent virtual environment and enter the generated `workflow/` directory. The first time you use this project on this machine, run `make configure` and confirm the local paths. Once `make configure-check` passes, run `make check` and record the baseline. Read the README, the input/output docs, the target stage's GuideDoc, and the relevant Tool and Checker developer docs.
2. Clearly define requirement id, current behavior, expected behavior, inputs/outputs, invariants, affected components, minimal positive/negative examples, and acceptance commands.
3. Decide if the change belongs only to the current product or exposes a generic defect in the parent template/generator; if both are needed, fix the parent mechanism first with regression, then use incremental flow to fix historical products.
4. Fix the central spec/manifest first, then Tools, Checkers, config, GuideDoc, docs, and requirements. Temporary test data goes only to `tmp/`; formal fixtures go to test directories specified by the contract.
5. Verify in order: syntax, unit/fixture, Tool direct/MCP, Checker positive/negative, config closure, documentation, and `make check`; fix the layer if it fails at any point, without re-running the same long command without state changes.
6. Run corresponding evaluations and review reports; high-risk issues must have concrete evidence. When deploying via incremental flow, confirm each approval has change mapping, old version backup, new hash, and formal regression results.
7. Update the product's version, change notes, and migration package; execute configuration and checks in the new temporary root, confirming no dependencies on developer machine absolute paths.

## Failure, Rollback, and Regression Strategies

Record concrete evidence of syntax, direct-call, Checker negative-case, or reference failures. If the deployed workflow fails `make check` within scope, start a new attempt from the deployed files and redeploy after repair. If the failure requires work outside scope or an unavailable external dependency, record the failed or blocked result and command receipt. That termination branch does not automatically restore old files; see [Evaluation and Incremental Control](05_evaluation_and_incremental_control.md#restore-and-delete-history) for explicit restores.

Product-level regression must include: full Python source compilation; YAML/JSON parseable and schema-valid; each Tool's normal, boundary, failure, path, and repeated runs; each Checker's import, args, positive examples, and single-error negative examples; stage reference closure; GuideDoc with real signatures; Make dry-run/check; setup first, repeated, invalid values, and command-line override; minimum run after migrating to new root. External dependencies that do not exist must be clearly marked skip/unavailable, not disguised as business success.

## Completion Definition

Secondary development on a generated workflow is considered complete only when all the following conditions are met simultaneously: user requirements have stable ids and tracking mappings; spec/source code/config/GuideDoc/docs are consistent; Tools are truly callable and passable via UCAgent; Checker positive/negative evidence is valid; `make check` returns 0 for formal products; old versions are recoverable; evaluations have no unresolved blocking issues; migration to new directories does not depend on original absolute paths.

If a modification fixes a generic parent mechanism defect, also add deterministic regression in the Workflow Builder parent root, update corresponding `guide_doc/`, and update this group's developer docs. Only then will the fix automatically take effect in the next unrelated business, rather than existing only in the current historical workspace.

## Continue Reading

When needing to modify specific components in the parent workflow, locate the phase from [Workflow Introduction](01_workflow.md), then read [Tool Introduction](02_tools.md), [Checker Introduction](03_checkers.md), [GuideDoc Introduction](04_guide_docs.md), [Evaluation and Incremental Control](05_evaluation_and_incremental_control.md), and [Testing and Regression](06_testing.md).
