# Secondary Development Guide for Generated Workflow Artifacts

This guide serves two audiences: developers extending a specific business sub-workflow after Workflow Builder generates it, and developers deciding whether a change belongs back in the Workflow Builder parent workflow. Here, "Artifact Root" means `workflow/` under the build workspace, and "Parent Root" means `examples/workflow_builder/`.

Generated workflows are standalone, checkable, and migratable deliverables—not locked black boxes. When extending one, keep input/output contracts, Tool/Checker registrations, GuideDocs, Make targets, and evaluation/incremental support aligned. Editing a single Python file without updating its spec, tests, and docs may pass a manual run once, but leaves future incremental maintenance broken.

## Secondary Development Goals

Artifact development aims to add or adjust capabilities for a generated business workflow while keeping it runnable, checkable, evaluable, recoverable, and portable. Typical work includes adding business Tools, supporting new formats or algorithms in existing Tools, adding or adjusting stages, adding Checkers for new requirements, expanding knowledge bases, GuideDocs, or user docs, and wiring external system dependencies.

Avoid anti-patterns such as patching UCAgent core to work around a business config bug, forging reports to satisfy a Checker, overwriting `eval/*.json` directly, leaving scratch scripts in `wfgen/`, the artifact root, or source folders, or pushing one-off business quirks back into parent generators.

## Parent Workflow Modification Entry Points

If an issue recurs across unrelated business workflows—or traces back to Workflow Builder's shared templates, schemas, path rules, generation state, evaluation control, or stage guidance—fix it in the Parent Root. Key entry points are `tools/workflow_builder/core.py`, `tools/workflow_tool_generator/core.py`, `tools/workflow_checker_generator/core.py`, `tools/workflow_config_generator/core.py`, `tools/workflow_guidedoc_generator/core.py`, `tools/workflow_evaluation_control/`, and `guide_doc/`.

Keep changes specific to one workflow's algorithms, fields, domain knowledge, style, visual rules, audio pipeline, or dedicated external tools inside the Artifact Root. When a capability should be reusable later, express it cleanly in a spec/template the parent workflow accepts, and only promote it into a shared parent template once the protocol and algorithm stabilize across multiple workflows.

## Component Ownership and Data Ownership in Artifact Root

Workflows can add custom folders, though standard artifacts follow the layout below. Read the artifact README and `docs/02输入输出.md` before making changes, as individual sub-workflows may split `input/<TARGET>/` further into requirements, source data, domain knowledge, and optional resources.

| Artifact Component | Ownership and Role | Primary Coupling on Modification |
| --- | --- | --- |
| `config.yaml` | Main execution stages, tasks, reference/output, Tool, Checker, and GuideDoc registration | Keep `applications: []` to avoid loading the default unit test workflow. Check stage order, paths, argument signatures, and runtime checks. |
| `config/inc.yaml` or equivalent incremental config | Business content extension/update process, distinct from Workflow Builder's outer `inc.yaml` | Business state, version, input contract, Checker, and user documentation. |
| `tools/` | Python business Tools, shared libraries, and `tools/mcp_adapters.py` | Tool spec, `tools.GeneratedTools` in `config.yaml`, Makefile `--ex-tools`, fixtures/tests, requirements, GuideDoc, and `docs/04开发者文档-tools.md`. |
| `checkers/` | Business invariants, output integrity, and stage acceptance | Checker spec, `stage[].checker` in config, args, fixtures/tests, GuideDoc, and `docs/05开发者文档-checkers.md`. |
| `.workflow/` | Generator specs, fixtures, generation state, and deterministic test support; maintainable metadata | Sync central specs and state policies when editing real source so future generator runs don't overwrite or skip changes. |
| `guide_doc/` | Sub-agent stage operation guidance, business constraints, and failure recovery | `template_overwrite.guide_docs`, real Tool/Checker signatures, inputs/outputs, and business knowledge index. |
| `docs/` | Documentation for human users and downstream developers | README directory, quick start, inputs/outputs, stage checks, and real source code analysis for Tools/Checkers. |
| `knowledge_base/` or business knowledge directory | General business knowledge delivered by the workflow, read by Agents via index | Index, source/license, version, GuideDoc read strategy, and related Checkers; avoid injecting the full database into every stage. |
| `Makefile`, `setup.py`, `ucagent_setup.sh`, `requirements.txt` | Runtime entry, cross-system configuration, controlled environment updates, and dependency installation | Environment schema, variable precedence, Make help/check/test/migration, non-Python installation notes, and eval_env. |
| `input/<TARGET>/` | Data, requirements, and optional domain knowledge supplied for a run | `TARGET` must be nonempty and use ASCII letters, digits, and underscores. The bundled target is `input/example/`. Tools must preserve user inputs. |
| `output/` | Business run results and structured intermediate artifacts | Output contract, atomic writes, hash/parsable verification, Checker, and cleanup strategy. |
| `tmp/` | Temporary scripts, diagnostics, and caches in the generated workflow | Persistent fixtures go in `.workflow/*_tests/cases/`; outer incremental candidates and archives go in the build workspace's `tmp/`. |

## Code Analysis of Builder Generation Boundaries

The parent's `tools/workflow_builder/core.py` tracks build operations with `BuildReport` and enforces safe target paths. You do not copy those internal parent classes into child workflows, but knowing why generation state separates `created`, `skipped`, and `warnings` helps avoid clobbering edits:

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

The Builder uses `root.overwrite` to decide whether to skip existing files, while the tool generator uses `existing_policy` (see [Generation State and Overwrite Strategy](02_tools.md#generation-state-and-overwrite-strategy)). After changing a spec, compare the current source against generation state and archive the old version before editing directly or deploying via incremental control. Never delete `.workflow/`, or you lose specs, fixtures, and generation baselines.

## Tool Artifact Extension Steps

Inspect the tool's interface and cases in `.workflow/tool_specs/` before editing; the business code lives in `entry.file`, whereas `WorkflowToolGenerator` in the parent repo runs `from_spec` to emit scaffolds. Update spec, implementation, and tests together for existing tools (using a staged candidate under the outer incremental flow), or generate a scaffold from spec first and then implement logic and registration for new tools.

Keep Tool return payloads structured so later stages never need to scrape terminal text:

```python
return {
    "ok": True,
    "data": {"artifact": "output/result.json", "records": record_count},
    "errors": [],
    "warnings": warnings,
    "meta": {"tool": self.__class__.__name__, "schema_version": 1},
}
```

When adding parameters, update the Python method, `inputs`, derived MCP arguments, config registration, GuideDoc examples, and positive/negative fixtures together. When adding outputs, update schemas, downstream references, Checkers, and docs. List Python libraries in `requirements.txt`, and add comments there for non-Python tools (such as Verilator, FFmpeg, or LibreOffice) covering install commands by platform, version checks, and fallback behavior when missing.

Restrict Tool writes to explicit `output/state/tmp` roots, calling `resolve()` before checking ownership. For network-backed assets, enforce domain allowlists, protocols, response size caps, MIME checks, redirects, license logging, and caching as verifiable rules rather than building an unrestricted URL downloader.

## Checker Artifact Extension Steps

Write new Checkers around concrete, observable checks—such as verifying that output JSON parses, every required record carries a stable ID, and total error counts match the summary. Document the target and pass criteria in `do_check()`'s docstring, align `stage[].checker` `clss` and `args` with the real entry class and signature, and pass file arguments as workspace-relative paths.

Return `(passed, evidence)` with error codes, target paths, failing fields or rules, and brief context so missing files, parse failures, structural bugs, semantic failures, and internal Checker exceptions stay distinct. Give every rule at least one positive fixture and one single-fault negative fixture so an unconditional `return True` stub cannot pass.

After editing a Checker, verify stage artifact timing: a Checker cannot require a file produced three stages later. Normalize paths before comparing so `.//workflow/a` and `workflow/a` never misfire. Keep `reference` and `output` restricted to concrete files; pass directories only when a Checker constructor explicitly walks directories, which leaves the stage file contract unchanged.

## config and Stage Extension Steps

Before adding a stage, list its inputs, outputs, tools, Checkers, GuideDoc, and failure recovery steps. Write descriptive task text in Chinese while keeping class names, fields, commands, and file paths verbatim. Skip adding a stage if it merely repeats cognition, writes another spec, or re-checks existing work—merge it into an existing stage unless it adds new state, new artifacts, or independent acceptance evidence.

Audit stage references for closure:
- `reference` files come from user inputs or explicit outputs of strictly earlier stages;
- `output` entries list concrete files rather than a directory standing in for unknown results;
- registered Tool and Checker classes import cleanly with matching `args`;
- GuideDoc files exist and inject only the guidance needed here;
- every `{NAME}` placeholder has an explicit definition, default, or launch parameter.

After editing config, run YAML parsing, unknown-placeholder checks, reference reachability, directory/file contract checks, Tool/Checker imports, and a Make dry-run. Then test the edited stage on a minimal business input rather than waiting dozens of minutes into a full run to spot a missing reference.

## GuideDoc, docs, and Knowledge Base Extension Steps

Each documentation tier serves a different reader:
- **GuideDocs** serve sub-workflow Agents: state stage goals, concrete inputs/outputs, tool parameters, pass criteria, minimal passing structures, realistic full examples, and recovery steps.
- **User docs** serve human users: cover quick start, inputs/outputs, stage behavior, and Checkers.
- **Developer docs** cite real business source code for every Tool and Checker, explaining arguments, core algorithms, write boundaries, errors, registration, and tests.

Keep general domain knowledge needed by the sub-workflow in the knowledge base, while per-run user materials belong in inputs or agreed resources directories. Index the knowledge base by topic, scope, source, license, version, and linked files so Agents query the index and load only relevant entries instead of re-reading the entire database at every stage and stalling after context compaction.

## Environment, Makefile, and setup Extension Steps

Run `make configure` and `make configure-check` in the generated workflow root. Its `setup.py` reads `config/environment.schema.yaml`, accepts overrides via `--config` or `--set`, writes non-secret values to `.workflow/local/environment.yaml`, and updates managed blocks in the Makefile and `ucagent_setup.sh`. Generated Make variables use `?=` so command-line flags or pre-set environment variables can override them; `.workflow_builder/local.mk` belongs strictly to the outer parent Builder.

When adding external commands, update the environment schema, setup prompts and checks, `requirements.txt` notes, Make variables/targets, Tool allowlists, Checker install probes, QuickStart, and `eval_env` together. Invoke external binaries with argument arrays, explicit `cwd`, timeouts, and output caps—never interpolate user inputs into a shell string. When generating independent outputs in parallel, parallelize disjoint write sets while keeping config, registrations, shared state, and summary reports serialized.

## Compatibility of Evaluation and Incremental Delivery

After extending a generated workflow, run `make check` and `make check_example` in its root (`make check` already includes `make test_tools`, which you can also run standalone when debugging). Run `make test_mcp` to verify live MCP calls.

While the artifact sits under `workflow/` at the build workspace root, you can run `make run_eval_tools`, `make run_eval_checkers`, `make run_eval_flow`, or `make run_eval_env` from the outer Builder root using the same `WS`. To fix items incrementally, approve findings or suggestions first and run `make run_inc`; `IncrementalChangeDeployer` deploys changes within approved scope, and final checks run against the deployed `workflow/`.

After editing deployed files directly, verify that generation state, specs, regressions, and recorded hashes still align—never alter old hashes to hide drift. Deployment backups live in the outer `tmp/inc_runs/<run_id>/history/`, and restore backups live in `tmp/inc_runs/<restore_id>/history/`; use Git or another dedicated VCS for long-term source history.

## Complete Order of Secondary Development on One Product

1. Activate the UCAgent virtualenv and enter the generated `workflow/` root. On first use on a machine, run `make configure` to set local paths, verify with `make configure-check`, then run `make check` to record a baseline. Read the README, input/output docs, target stage GuideDocs, and relevant Tool/Checker developer docs.
2. Write down the requirement ID, current behavior, expected behavior, inputs/outputs, invariants, affected components, minimal positive/negative cases, and acceptance commands.
3. Decide whether the change belongs solely to this artifact or exposes a shared parent template/generator bug; if both, fix the parent mechanism with regressions first, then patch historical artifacts via the incremental flow.
4. Update the central spec/manifest first, then Tools, Checkers, config, GuideDocs, docs, and requirements. Keep scratch test files in `tmp/` and persistent fixtures in the designated test directories.
5. Verify layer by layer: syntax, unit/fixtures, Tool direct/MCP calls, Checker positive/negative cases, config closure, documentation, and `make check`. Fix failures at their own layer before re-running long commands.
6. Run relevant evaluations and inspect reports, backing high-risk items with concrete evidence. When deploying incrementally, confirm each approval has a change mapping, archived backup, new hash, and formal regression result.
7. Update artifact version metadata, changelog, and migration packages, then configure and test in a fresh temporary root to confirm zero reliance on absolute dev-machine paths.

## Failure, Rollback, and Regression Strategies

Collect concrete evidence for syntax, direct-call, Checker negative-case, and reference failures. If the deployed workflow fails `make check` within approved scope, open a new attempt from current deployed files, fix, and redeploy. If the fix falls outside scope or hits an unavailable external dependency, log the failed or blocked outcome with command receipts; this termination branch does not auto-restore prior files, so use explicit restore when needed (see [Evaluation and Incremental Control](05_evaluation_and_incremental_control.md#restore-and-delete-history)).

Artifact-level regressions should cover: compilation of all Python sources; YAML/JSON parsing and schema checks; normal, boundary, failure, path, and repeat runs for every Tool; import, `args`, positive, and single-fault negative checks for every Checker; stage reference closure; GuideDoc-to-signature alignment; Make dry-run and `check`; first-run, repeat, invalid-value, and CLI-override tests for `setup.py`; and a minimal run after migrating to a new root. Mark missing external dependencies as skipped/unavailable rather than faking passes.

## Completion Definition

Artifact secondary development is done only when all of the following hold:
- user requirements have stable IDs and traceable mappings;
- specs, source code, config, GuideDocs, and docs agree;
- Tools work both directly and through UCAgent;
- Checkers pass positive cases and catch negative cases with valid evidence;
- `make check` exits 0 on the deployed artifacts;
- prior versions remain recoverable;
- evaluations have no unresolved blockers;
- migration to a fresh directory works without original absolute paths.

If your fix resolves a general parent-mechanism defect, add deterministic regressions in the Workflow Builder parent root and update `guide_doc/` plus these developer docs so every future workflow inherits the fix automatically.

## Continue Reading

When moving back to modify components in the parent workflow, locate the stage in [Workflow Introduction](01_workflow.md), then read [Tool Introduction](02_tools.md), [Checker Introduction](03_checkers.md), [GuideDoc Introduction](04_guide_docs.md), [Evaluation and Incremental Control](05_evaluation_and_incremental_control.md), and [Testing and Regression](06_testing.md).