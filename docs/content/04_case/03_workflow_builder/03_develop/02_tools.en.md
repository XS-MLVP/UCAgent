# Mother Workflow Tool Generation Subsystem Secondary Development

This guide covers modifying the mother workflow's Tool generation subsystem—`tools/workflow_tool_generator/`, its UCTool wrapper, mother config registration, and related regressions—so future generated business workflows gain new tool templates, spec fields, write policies, or registration capabilities.

Tools serve both as deterministic capabilities exposed by the mother workflow to UCAgent and as deliverable artifacts generated for sub-workflows. You need to understand both the generator's own UCTool and the business Tools it outputs, though most code changes belong in the generator's source, spec rules, and templates.

## Secondary Development Goals

This subsystem owns shared tool templates, the tool spec schema, existing-file policies, path checks, config registration, test baselines, and generation state. Describe business-specific algorithms in the tool spec and implement them in the generated Python scaffold; `from_spec` does not consume inline business source.

## Mother Workflow Modification Entry Points

- `tools/workflow_tool_generator/core.py`: spec validation, generation state, file writes, and registration.
- `tools/workflow_tool_generator/templates.py`: built-in tools and generic source code renderer.
- `tools/workflow_tool_generator/uc_tools.py`: Pydantic argument model and UCTool exposed to the mother Agent.
- Root `config.yaml`: which mother stage invokes the generator and which specs it passes.
- `guide_doc/stages/`: instructions telling the mother Agent how to prepare specs and run batch generation.
- `regression/`: tool descriptions, delivery contracts, and stability regressions.

The DOCX tool examples below show how to verify that an extension to the parent generator supports a real use case—not that DOCX-specific logic belongs inside `WorkflowToolGenerator`.

## Real Generation Pipeline

Tool generation starts in `tools/workflow_tool_generator/`. The central design and requirements manifest outline tool responsibilities, and each `.workflow/tool_specs/<name>.yaml` defines the tool name, inputs, outputs, errors, and tests. The generator writes Python scaffolds under `tools/` and updates registrations, while `tools/workflow_builder/core.py` handles the shared environment, README, and project skeleton.

Search the tool contract from `examples/workflow_builder/`:

```bash
grep -RnE 'tool_spec|GeneratedTools|tools\.' tools/workflow_builder tools/workflow_tool_generator regression
```

Do not patch generated files in a single `workspace_x/workspace/workflow/tools/` directory—that only fixes one workspace and leaves future builds unchanged.

## Interface Structure

Every tool should have a stable name, clear docstring, serializable parameters, and a structured return payload:

```python
{
    "ok": True,
    "data": {"output_path": "output/example/document.docx"},
    "errors": [],
    "warnings": [],
    "meta": {"tool": "BuildDocument", "version": 1},
}
```

On failure, set `ok` to `False` and populate `errors` with stable error codes, actionable messages, and the offending field or path. Never swallow an exception and return success, and never print plain terminal text that forces the Agent to guess the outcome.

## Key Business Code Analysis Requirements

The generated `docs/04开发者文档-tools.md` must cite real source snippets for every tool rather than pseudocode. For each tool, explain at least:

1. How the entry function or class accepts inputs and runs type, path, and business precondition checks.
2. How the core algorithm or third-party library turns inputs into business artifacts.
3. How file writes stay inside allowed directories, use temp files, and handle partial failures.
4. How exceptions map to structured errors and which errors are retryable.
5. How registration exposes the tool to UCAgent and aligns config arguments with the Python signature.
6. Which branches are covered by positive, boundary, and failure tests.

Include relative paths and symbol names with each snippet, and walk through key variables and control flow afterward instead of pasting entire files. If a tool starts from a template, note the template source and what changed after generation.

## Write and Command Boundaries

Tools may write only inside directories permitted by the business workflow. Put build-time scratch data in the workspace `tmp/` directory rather than scattering debug scripts in `wfgen/`. When running batch jobs or external binaries, use command allowlists, argument arrays, timeouts, and exit-code checks—never interpolate user input into a shell string.

Resolve and normalize paths before checking ownership to block `..`, symlinks, and absolute path escapes. Having an output directory present is not enough; tools should also check file size, format, or re-parseability.

## Parallelism and Performance

Agents can prepare or test independent tools in parallel, while writes to shared registration files and central specs must be serialized. Avoid blanket rules like "call only one tool per reply"; the real rule is avoiding concurrent edits to the same file and running one combined check suite after batch generation.

## Modification Checklist

- Update the central tool spec and requirements manifest.
- Update generator templates or shared logic rather than patching single outputs.
- Update registration, GuideDoc, and developer documentation rules together.
- Add positive, negative, boundary, and path-escape tests.
- Run tool generator regressions and the full `make regression` suite.

## Complete Data Flow from Tool Spec to Source Code

Stage 00 establishes tool responsibilities in the requirements manifest and implementation plan, and design stages write the individual specs. The generator validates each spec, creates the scaffold, saves generation state, and updates `config.yaml` when requested. Build stages fill in the real business logic in the generated files. At startup, `tools/mcp_adapters.py` reads the specs to build UCTool adapters and exposes them to UCAgent via `--ex-tools`.

A maintainable spec defines the tool's name, description, `entry.file`, `entry.class_name`, `entry.method`, `inputs`, `outputs`, errors, and tests. Calling stages and business algorithms trace back to the design, while `existing_policy` is passed as a generator argument. Document each input's type, required status, and meaning, and keep output fields stable for downstream Agents and Checkers.

## Path Safety Code Analysis

Source location: `tools/workflow_tool_generator/core.py`, symbol `_safe_resolve()`.

```python
def _safe_resolve(root: Path, rel_path: str) -> Path:
    path = Path(rel_path)
    if path.is_absolute() or ".." in path.parts or not rel_path:
        raise ToolGenerationError("TOOL-GEN-PATH-001", f"unsafe relative path: {rel_path}")
    resolved_root = root.resolve()
    target = (resolved_root / path).resolve()
    if target != resolved_root and not str(target).startswith(str(resolved_root) + "/"):
        raise ToolGenerationError("TOOL-GEN-PATH-002", f"path outside workflow root: {rel_path}")
    return target
```

This helper rejects empty paths, absolute paths, and explicit `..` segments. After resolving symlinks, it checks the root prefix with a trailing `/` so `/root/workflow-old` is never mistaken for a child of `/root/workflow`. `_resolve_existing_under_root()` also permits absolute `spec_paths` entries if they resolve inside the workflow root.

Keep in mind that this check only protects where the generator writes files—it does not make the generated business tool safe at runtime. Each runtime tool must still re-normalize user-supplied paths against its business workspace and enforce allowed read/write roots.

## Generation State and Overwrite Strategy

Source location: `tools/workflow_tool_generator/core.py`, symbols `_load_generation_state()`, `_write_generated_file()`, and `_normalize_existing_policy()`.

The generator stores each file's `generated_sha256` and frozen test baselines by test name in `.workflow/tool_generation_state.yaml`. Existing-file policies work as follows:
- `create_only` (default): keeps existing files and skips writing.
- `refresh_scaffold`: replaces only tracked files whose hash still matches, refusing to overwrite modified or untracked files.
- `force_replace`: explicitly overwrites existing files.

Use `create_only` during build stages to protect implemented business code, and append new test cases without deleting or rewriting frozen ones.

The following is pseudocode omitting implementation details; see the source above for the full implementation.

```text
policy = _normalize_existing_policy(existing_policy, overwrite)
if target exists and policy is create_only: record skipped_files
if target exists and policy is refresh_scaffold: require matching generated_sha256
write generated source
record files[rel_path]["generated_sha256"]
```

When adding a new policy, define behavior and reporting for absent, unchanged, modified, and explicitly replaced targets. The in-memory hash updates only after the source write succeeds; a batch writes state before updating config. Because these steps are not atomic as a single transaction, inspect files and state on disk before retrying a failed batch.

## Spec Validation Code Analysis

Source location: `tools/workflow_tool_generator/core.py`, symbol `_validate_tool_spec()`.

`_load_tool_spec()` checks the top-level mapping, and `_validate_tool_spec()` checks the name, `entry`, entry path under `tools/`, `inputs` list, `outputs.required_keys`, and nonempty `tests`. Passing core validation only shows the spec can drive generation; description quality, field docs, and business test coverage still depend on the generated workflow's spec checks and tests.

After generation, run `make check_tools` to check classes and source, and `make test_tools` to run spec cases directly, catching syntax, interface, and behavioral issues at each layer.

## Generic Template Rendering Code Analysis

Source location: `tools/workflow_tool_generator/templates.py`, symbols `_schema_from_inputs()`, `_output_schema_from_spec()`, and `_render_generic_tool()`.

```python
def render_tool_from_spec(spec):
    return _render_generic_tool(spec)
```

`_render_generic_tool()` writes `input_schema` and `output_schema` onto a plain Python class, while the MCP adapter builds the Pydantic argument model at runtime. Business calls return `ok/data/errors/warnings/meta`. Built-in tools come from `BUILTIN_TOOLS` via `generate_tools()` and bypass this path.

The generated scaffold handles basic path checks, text reads, and default values. If core business outputs still fall back to `_default_value()`, the build stage must finish the real logic and pass positive and negative tests via the direct runner. When extending built-ins, update `BUILTIN_TOOLS`, fixtures, requirement mappings, and developer docs together.

## Registration Process Code Analysis

Source location: `tools/workflow_tool_generator/core.py`, symbols `_tool_record_from_spec()` and `_register_tool_records()`.

Each registration entry contains `name`, `spec`, `file`, and `enabled`, typically under `tools.GeneratedTools` in the main `config.yaml`, without duplicating descriptions or argument schemas. The generator collects all records in the batch before updating config, and `mcp_adapters.py` reads the spec's entry file, class, and method to build the runtime adapter.

Check spec, implementation, and registration together: the entry file and class must import cleanly, and adapter parameters must match `inputs`. The generated Makefile passes adapter classes to UCAgent via `--ex-tools`; an entry in `tools.GeneratedTools` alone does not prove the tool is callable over MCP.

Batch registration also has to handle duplicate tool names: update the existing record or fail explicitly rather than silently emitting two colliding records. Whenever registration changes, inspect `tools/mcp_adapters.py`, the tool spec checker, the static runner, and the evaluation tool registration audit.

## UCTool Wrapping Layer Code Analysis

Source location: `tools/workflow_tool_generator/uc_tools.py`, symbols `WorkflowToolGeneratorArgs` and `WorkflowToolGenerator`.

The argument model validates JSON inputs from the Agent. `WorkflowToolGenerator._run()` normalizes arguments and dispatches to the core in `mode='base'` or `mode='from_spec'`, returning text counters or a coded error (whereas the structured `ok/data/errors/warnings/meta` payload above is for generated business tools). The CLI, regressions, and UCTool all share the same core.

Because the wrapper docstring becomes the tool description UCAgent sees, spell out output paths, spec requirements, overwrite policies, and return values clearly. Be conservative with defaults: defaulting `overwrite=True` makes it far too easy for an Agent to wipe out hand-edited code unintentionally.

## Structured Error Design

Example failure payload from a generated business tool (illustrative error code):

```python
{
    "ok": False,
    "data": {},
    "errors": [{
        "code": "DOCX-INPUT-001",
        "message": "Required source document is missing",
        "location": "input/example/source.md",
    }],
    "warnings": [],
    "meta": {"generated": [], "skipped": []},
}
```

Error codes give FAQs, Checkers, and Agent recovery prompts a stable key; `message` states what happened and how to fix it; `location` points to the offending field or path. Never dump full sensitive inputs or massive stderr blobs into errors—truncate external command output into `tmp/` logs and return only a summary and log path.

## Secondary Development Case: Enabling the Parent Generator to Support New Business Tools

Take `DocumentStructurePlanner` in a DOCX workflow: its tool spec defines `content_path`, `requirements_path`, and `assets_index_path`, and outputs `plan_path`, chapter counts, and warnings. Generate and register the scaffold with the generic generator, then implement the chapter-planning algorithm in that file. Only move an algorithm into the shared generator once multiple workflows need the exact same stable logic; right now `from_spec` does not dispatch renderers by a `template` field.

After generation, check that:
- missing body content returns a stable error code;
- unknown heading levels emit warnings;
- asset references cannot escape paths;
- identical inputs produce deterministic plans;
- the registered class imports cleanly;
- positive fixtures cover headings, lists, and images, while negative fixtures drop one required file at a time.

Document call order and error recovery in `GuideDoc`, and cite the real planning code in `docs/04开发者文档-tools.md`. If you later add table support, update capability requirements, the spec output schema, test fixtures, `GuideDoc`, user input docs, and developer code analysis together—and sync any Checkers or DOCX renderers that read changed output fields.

## Correct Boundaries for Parallel Generation

Independent tool implementations and fixtures write to separate files, so Agents can prepare them in parallel. Central tool specs, generation state, config registrations, and combined reports are shared files and need a single serialized commit step. Prepare candidates in parallel, invoke the generator serially to write and register, and run tool static/direct/MCP checks once at the end.

Avoid global "one tool call per turn" rules that artificially serialize independent work, as well as unconstrained parallel calls that overwrite the same config. Base concurrency on whether write sets overlap, not on tool count.

## Extension Points, Modification Impact, and Regression Matrix

| Modification | Must Check |
| --- | --- |
| New spec field | schema, validation, templates, console view, defaults for optional fields |
| Path rule modification | safe resolve, symbolic links, absolute paths, Windows/Posix expressions, write boundary regression |
| Return structure modification | UCTool, Agent guidance, direct runner, evaluation tool availability check |
| Existing-file policy | generation state, hashes, manual edits, repeated runs, and incremental workflows |
| New template | renderer, requirements, positive/negative fixtures, registration and developer documentation |
| Registration modification | import test, MCP adapter, config generator, and eval_tools |

Once targeted tests pass, run the full regression suite. To validate the parent workflow, confirm it invokes the generator and completes the business source afterward; to validate a child workflow, let it run its generated tools and produce outputs itself—dropping finished files into the workspace proves nothing about the pipeline.

## Parent Workflow UCTool Complete List

The table below lists classes that inherit from `UCTool` in the current source. "Registration Context" shows which YAML exposes each tool to the Agent, not that every stage uses all of them. When changing class names, argument models, or return shapes, grep `ex_tools` across `config.yaml`, `inc.yaml`, and `eval_*.yaml` and sync `GuideDoc` and regressions.

| Tool | Source | Registration Context | Core Responsibilities and Side Effects |
| --- | --- | --- | --- |
| `WorkflowBuilder` | `tools/workflow_builder/uc_tools.py` | Main `config.yaml` | Reads the central build design and generates sub-workflow skeletons, fixed support files, and reports; controlled entry point to the build core. |
| `WorkflowCommandRunner` | `tools/workflow_builder/uc_tools.py` | Main `config.yaml` | Runs allowlisted commands in the build workspace with bounded cwd, timeout, args, and output; never used as an arbitrary shell. |
| `WorkflowArtifactInspector` | `tools/workflow_builder/uc_tools.py` | Main `config.yaml` | Read-only `yaml_summary`, `release_tree`, and `migration_manifest` actions providing structured evidence on configs, release trees, and migration packages. |
| `WorkflowEnvironmentPreflight` | `tools/workflow_builder/uc_tools.py` | Main `config.yaml` | Reports the active Python, UCAgent source/venv paths, missing setup files, and proxy issues; can inspect the global tmux proxy environment. |
| `WorkflowPlanAppender` | `tools/workflow_builder/uc_tools.py` | Main `config.yaml` | Appends implementation plan entries with stage markers while preserving prior blocks, enforcing the living plan's append-only rule. |
| `WorkflowToolGenerator` | `tools/workflow_tool_generator/uc_tools.py` | Main workflow and `inc.yaml` | Generates named built-ins or scaffolds from specs, optionally registers tools, and maintains existing-file policies and test baselines. Build stages write business fixtures and tests. |
| `WorkflowCheckerGenerator` | `tools/workflow_checker_generator/uc_tools.py` | `inc.yaml` | Generates Checker source and fixtures from specs and optionally registers them. The main Builder calls the checker generator core directly. |
| `WorkflowConfigGenerator` | `tools/workflow_config_generator/uc_tools.py` | Main workflow and `inc.yaml` | Generates `config.yaml`, `config/inc.yaml`, etc. from config specs, injecting stage file and Checker rules from the central workflow spec. |
| `WorkflowGuideDocGenerator` | `tools/workflow_guidedoc_generator/uc_tools.py` | Main process and `inc.yaml` | Validates document specs, generates `GuideDoc` and user/developer docs, and registers only Agent-facing guidance. |
| `ChildWorkflowSupervisor` | `tools/workflow_child_supervisor/uc_tools.py` | Main process limited validation and `eval_run.yaml` | Starts, queries, captures, or stops sub-workflows in separate tmux sessions, returning run IDs and observable state; never registered in static eval_tools/checkers/flow/env. |
| `IncrementalContextInventory` | `tools/workflow_evaluation_control/uc_tools.py` | `inc.yaml` | Builds a compact index of the generated workflow, reports, approvals, and resources for the current run under a strict reading budget. |
| `StructuredJsonStore` | `tools/workflow_evaluation_control/uc_tools.py` | All evaluation and `inc.yaml` | Reads allowlisted `eval/` and `res/` JSON and performs schema-, revision-, and audit-aware CRUD on designated `eval/` collections. |
| `EvaluationCommandRunner` | `tools/workflow_evaluation_control/uc_tools.py` | All static evaluation and `inc.yaml` | Runs allowlisted evaluation/regression commands and stores exit codes and truncated evidence; static evaluation cannot use it to launch child workflows. |
| `StaticEvaluationAudit` | `tools/workflow_evaluation_control/uc_tools.py` | All static evaluation and `inc.yaml` | Statically checks configs, references, and Python source rules, returning rule IDs and evidence without importing generated code or launching child workflows. |
| `EvaluationControl` | `tools/workflow_evaluation_control/uc_tools.py` | Unregistered in the seven current YAMLs | Manages run/skip/block/terminate state in a separate control YAML; approvals, suggestions, and aggregation use other structured interfaces. |
| `IncrementalCandidateStager` | `tools/workflow_evaluation_control/uc_tools.py` | `inc.yaml` | Copies selected `workflow/` files into the current run/batch/attempt candidate tree and records source hashes; per-file authorization is checked at deployment. |
| `IncrementalChangeDeployer` | `tools/workflow_evaluation_control/uc_tools.py` | `inc.yaml` | Validates candidate mappings against current approvals, archives prior versions, atomically replaces deployed files, and records changes in `eval/applied_changes.json`; rolls back on mid-run failure. |

## Secondary Development of Control Tools

`WorkflowBuilder` accepts `build_config_path` plus optional `base_dir` and `input_example_manifest_path`; `root.overwrite` in the build design controls overwriting, and `tools/workflow_builder/core.py` handles file generation. When adding fixed deliverables, update the skeleton, BuildReport, requirement coverage, delivery regressions, and artifact docs together.

`WorkflowCommandRunner` and `EvaluationCommandRunner` look alike by name but have distinct permissions: the former runs generation and check commands in the build workspace, while the latter gathers evaluation evidence and runs incremental regressions. When expanding an allowlist, add exact argument rules instead of opening arbitrary `make <target>` commands just because one spot needs `make check`. Regressions must cover disallowed commands, timeouts, out-of-bounds cwds, nonzero exit codes, and truncated outputs.

`WorkflowArtifactInspector` returns structured summaries instead of full-text dumps; bound the output of any new query. `WorkflowEnvironmentPreflight` is read-only and never probes business binary versions or installs dependencies—separate required from optional items when extending it.

`WorkflowPlanAppender` protects earlier entries with stage begin/end markers and a prefix SHA-256 chain. When updating plan formatting, test same-stage retries, tamper attempts on prior blocks, and matching `WorkflowLivingPlanChecker` rules.

## Secondary Development of Four Generator Tools

`WorkflowToolGenerator`, `WorkflowCheckerGenerator`, `WorkflowConfigGenerator`, and `WorkflowGuideDocGenerator` share one wrapper pattern: Pydantic Args validate inputs, the core normalizes paths and validates specs, and the UCTool returns a completion summary or coded error text. Update both Args and the core call when adding parameters.

Each generator enforces different guarantees:
- the Tool generator tracks tool source files and generation hashes;
- the Checker generator also writes positive and negative fixtures;
- the Config generator audits cross-file reference closure, placeholders, and stage wiring;
- the GuideDoc generator separates Agent GuideDocs from human-facing documentation.

Do not collapse them into one generic "read spec, write file" generator—that would strip away each subsystem's semantic checks.

## Secondary Development of Evaluation and Incremental Tools

`IncrementalContextInventory` should produce a navigable index—configuration stages, tool/checker lists, target findings, direct dependencies, and an on-demand reading order—instead of dumping `docs/`, full source trees, and old reports into one giant file. Set per-file and total byte caps when adding inventory items, and preserve `truncated` flags so evaluation and incremental Agents do not re-read everything after context compaction.

Use `StructuredJsonStore(action="get_document", document="eval/summary.json")` to read an entire allowlisted document. `list`, `get`, `create`, `update`, `upsert`, and `delete` apply only to documents with defined record collections. When adding a structured document, update the `json_store.py` allowlist, initial documents, collection/ID rules, CLI, console, and tests together.

`StaticEvaluationAudit` outputs `checks` and `findings`; give new rules a stable `rule_id`, severity, file location, and actionable fix hint, backed by minimal positive and negative fixtures. `EvaluationControl` handles stage run decisions rather than approvals; if you register it later, specify which stages read and update that state.

Keep `IncrementalCandidateStager` and `IncrementalChangeDeployer` separate: the Stager copies formal files to the candidate tree and records hashes, while the Deployer validates approvals, creates backups, and performs atomic replacement. Merging them risks letting unverified edits touch deployed files. When changing the mapping schema, update incremental reports, applied changes, history indexes, the console, and rollback tests together.

`ChildWorkflowSupervisor` implements `start/status/capture/list/stop` in `tools/workflow_child_supervisor/core.py`, restricting targets to explicit Make targets such as `run_tui`, `run`, `run_inc`, and `run_inc_tui`. Before adding a target, confirm it cannot bypass evaluation cost gates, and add tests for session naming, run metadata, launch failures, timeouts, stops, and leftover tmux cleanup. Keep line limits on `capture` so long TUI logs never flood the Agent context.

## MCP Adapters in Generated Workflows

`MCP_TOOL_ADAPTERS` in `tools/workflow_builder/mcp_templates.py` is the active template for `tools/mcp_adapters.py`. It generates one `<ToolToken>MCPTool` class per spec, loading the business class and method from `entry.file`, `class_name`, and `method`, while `ADAPTER_CLASS_NAMES` exports class names for `--ex-tools`. The embedded `ReadTextFileMCPTool`, `WriteTextFileMCPTool`, and `RunCommandMCPTool` definitions in `core.py` are legacy stubs superseded by this template.

After editing the adapter template, run `make test_tools` in a generated workflow for direct cases and `make test_mcp` to exercise real UCAgent MCP calls. `make test_mcp` picks one `expected.ok: true` case per spec; keep negative and path-boundary tests in the direct suite.

## Standard Steps for Adding or Modifying UCTool

1. Locate the tool in the table above (parent build, generator, evaluation/incremental, or sub-artifact) and define its readable root, writable root, and callers.
2. Add or update the Args model and Tool class in the matching `uc_tools.py`, keeping docstring, defaults, core parameters, and structured returns aligned.
3. Put path validation, business logic, and safe writes in the core, keeping the UCTool `_run()` wrapper thin.
4. Register the tool only in YAML `ex_tools` entries that need it, then update parameter sources, outputs, failure recovery, and Checker evidence in that stage's GuideDoc.
5. Add regressions for Args validation, direct calls, out-of-bounds paths, repeated runs, partial failures, and config registration, then run component and full regression suites.

## Continue Reading

To see how stage Checkers judge tool outputs, continue to [Checker Introduction](03_checkers.md). When modifying tools inside a generated sub-workflow, also read [Secondary Development Guide for Workflow Artifacts](07_generated_workflow_development.md) to decide whether changes belong in the parent generator or only in that workflow.