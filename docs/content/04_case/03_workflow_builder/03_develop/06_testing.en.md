# Second-Development Testing and Regression for Parent Workflows

This guide covers writing, selecting, and running tests for the Workflow Builder parent workflow. Because full LLM-driven runs take a long time, catch protocol and logic regressions with fast deterministic tests first, then use a small number of real business runs to verify parent Agent behavior and generated artifacts—never treat a full workflow build as a basic unit test.

## Second-Development Goals

Pick the narrowest regressions matching your change, add fixtures that fail before the fix and pass afterward, wire new scripts into the regression Makefile, and document any pre-existing failures outside your scope. Tests should verify module inputs, outputs, boundaries, and contracts directly without manual workspace patching.

## Parent Workflow Modification Entry Points

The test entry points are the root `make regression` target and `regression/Makefile`. Scripts invoke parent generators or evaluation control cores directly and inspect artifacts inside temporary workspaces. Tests that import UCAgent must run under the project virtualenv; for end-to-end process checks, create a separate business root and observe whether the parent workflow produces valid outputs on its own.

## Regression Entry

From the UCAgent source checkout, enter the example directory and use a Python environment with project dependencies installed. See [Installation and Environment](../04_q_and_experience/01_installation_and_environment.md) for path setup.

```bash
cd examples/workflow_builder
make configure-check
make regression
```

Scripts in `regression/` cover build design, delivery contracts, write boundaries, evaluation split, incremental control, the console, and generator behavior. Run the scripts closest to your change first, then run the full suite.

## Layered Testing

1. **Syntax Tests**: Python compilation, YAML/JSON parsing, and Makefile dry-runs.
2. **Unit Tests**: pure functions, schema validation, path handling, state transitions, and serialization.
3. **Component Regression**: run a single generator against fixed `test_data` and inspect outputs.
4. **Protocol Regression**: consistency across tools, Checkers, GuideDocs, config, and environment setup.
5. **Real Workspace Validation**: run key stages on a small business case and monitor retries, latency, and final artifacts.

## Test Data Principles

Keep fixtures small, deterministic, and single-fault, with no dependence on network access, random model output, current username, or local absolute paths. Each negative fixture should break one rule only. When external commands are required, use allowlists and explicit skip checks, distinguishing "not installed" from "test failed" in reports.

## Documentation Regression

`run_documentation_regression.py` checks required files, relative links, images, and selected content. It compares a fixed `DOCUMENTED_MAKE_TARGETS` list against the Makefile rather than scraping every command from the quick-start guides. When adding examples, check working directories and arguments in both languages, verify target expansion with `make -n`, and update the list if needed.

## Minimum Test Set After Modifications

| Modified Area | Minimum Validation |
| --- | --- |
| Makefile or setup.py | Config dry run, environment check, variable overrides, Make help |
| Tool Generator | Tool component regression, registration test, total regression |
| Checker Generator | Instantiation, positive/negative fixtures, stage registration, total regression |
| GuideDoc/config | YAML parsing, reference existence, stage check regression |
| Evaluation Control | Report CRUD, aggregation, approval status, permission boundaries |
| Incremental Deployment | Run isolation, candidate copy, backup, atomic replacement, recovery |
| Console | API test, structure edit, filter, delete, port conflict |

## Real-Run Acceptance

During real runs, log stage start and end times, retry counts, Checker messages, and artifact changes. If a stage slows down, check whether it is still emitting valid tool calls before blaming or changing parent rules. Supervisors should observe and diagnose without hand-writing child artifacts, or the run proves nothing about generation.

Before committing, inspect `git diff` to ensure workspace outputs, `.ucagent` history, `tmp/`, local configs, or browser profiles are not tracked in the parent repo.

## Regression Makefile Code Analysis and Structure

`regression/Makefile` defines each protocol suite as an independent target and collects them under `all`. The root `regression` target passes its effective `PYTHON`, which defaults to `$(UCAGENT_VENV)/bin/python` and can be overridden via local config or Make arguments.

```make
all: contract stability checker_descriptions requirement_templates \
     living_plan write_boundaries evaluation_split review_ui \
     documentation environment_setup

contract:
	cd $(ROOT) && PYTHONPATH="..." $(PYTHON) regression/run_delivery_contract_regression.py
```

Every target runs from the Workflow Builder root so relative `test_data` and module paths stay consistent. Add new regression scripts to `.PHONY` and `all` so `make regression` runs them automatically. Scripts that import UCAgent modules must use the configured venv Python; pure doc checks can use the same interpreter for consistency.

## Delivery Contract Regression

`run_delivery_contract_regression.py` is the broadest deterministic test: it builds workflow design data, generates a full workflow, and checks fixed deliverables, Make targets, config, environment, docs, tools, Checkers, and runtime contracts. It excels at catching new templates that break overall structure; because it has many assertions, trace failures back to the specific contract rather than blindly updating expected strings.

The script also checks that the initial task uses real tools such as `PathList` and retains the warning against the nonexistent `ListFiles` (preserved in `config.yaml`). When editing task wording, check the intent behind these assertions rather than treating literal strings as proof of tool calls.

## Stability and Living Plan Regression

`run_builder_stability_regression.py` tests repeated builds, existing-file policies, and output stability. For hash-tracked tool generation state, it checks initial creation, `create_only` skipping, and `refresh_scaffold` replacing untouched scaffolds while rejecting edited files.

`run_living_plan_regression.py` checks implementation plan stage markers, idempotent appending, and protection of earlier entries. Add matching fixtures whenever changing stage names or marker syntax so later stages cannot overwrite earlier "Issues and Handling" blocks.

## Checker and Requirements Regression

`run_checker_description_regression.py` generates Checkers, imports the classes, and validates descriptions to catch UCAgent errors like `No description provided`. Run it with Python 3.11+ and project dependencies installed, and resolve interpreter or import errors before debugging Checker rules.

`run_requirement_template_contract_regression.py` checks that requirement templates express reusable templates, tools, Checkers, environments, and documentation needs. When editing guide templates or the manifest schema, add positive cases for new fields and negative cases for missing fields.

## Write Boundary and Evaluation Split Regression

`run_write_boundary_regression.py` checks workspace setup, history permission restoration, `tmp/` cleanup, and out-of-bounds write guards. Any new cleanup rule must leave `eval/`, `res/`, `input/`, active incremental runs, and change history untouched.

`run_evaluation_split_regression.py` covers the five evaluation domains, JSON store, approval freshness, incremental run isolation, staging, deployment, backup/restore, and report aggregation. It verifies control logic directly against fixed workspaces and tool calls without invoking expensive LLM runs.

## Console Regression Code Patterns

`run_review_ui_regression.py` spins up the local server on an ephemeral port and tests meta, state, design files, structured edits, approvals, suggestions, history restore, and deletion over HTTP. It also sends symlinks and `../` traversal paths and expects HTTP 400.

```python
for unsafe_path in ("workflow%2Fconfig-link.yaml", "workflow%2F..%2Feval%2Fsummary.json"):
    try:
        request_json(base_url, f"/api/design-files/{unsafe_path}")
    except HTTPError as exc:
        assert exc.code == 400
    else:
        raise AssertionError(f"unsafe preview unexpectedly passed: {unsafe_path}")
```

The script tests the local API with a Python HTTP client without launching a browser, shutting down the server and worker thread afterward. If you run manual browser checks separately, close the browser before wiping its profile.

## How to Write Single-Variable Fixtures

Build a minimal valid baseline first, then copy it and mutate only the field under test. When testing that `reference` cannot be a directory, for example, use `reports/result.json` in the valid spec and change only that field to `reports/` in the invalid spec—never delete stage names, break templates, and inject absolute paths all at once.

Assert stable error codes or offending field names in negative tests instead of just checking that an exception occurred, and verify actual file contents, registrations, or hashes in positive tests rather than stopping at "no exception raised."

Source pattern: scripts like `regression/run_write_boundary_regression.py` use temporary workspaces, explicit calls, and on-disk assertions:

```python
with tempfile.TemporaryDirectory() as temporary:
    workspace = Path(temporary) / "workspace"
    workspace.mkdir()
    result = operation(workspace)
    assert result["ok"] is True
    assert (workspace / "expected/file.json").is_file()
    assert not (Path(temporary) / "escaped.json").exists()
```

Temporary directories isolate state and clean up automatically; asserting both expected outputs and forbidden escapes proves write boundaries. Keep an opt-in env var if you need to retain artifacts for debugging, but keep default runs clean.

## Tool Test Design

Cover at least spec validation, compile/import, argument models, normal calls, boundary calls, failure payloads, path escapes, and repeated runs for every tool. Use small controlled commands, timeouts, and temporary cwds for external binaries. For networked tools, decouple fetching from parsing and test with local response fixtures instead of hitting live URLs in regressions.

For generator tests, verify config registration and generation state too: edit an existing file and regenerate to confirm `create_only` keeps edits, `refresh_scaffold` rejects modified files, and `force_replace` overwrites as requested. Check batch generation for missing or duplicate registrations.

## Checker Test Design

Give every Checker rule a positive fixture and a single-fault negative fixture. Verify imports, `Checker` inheritance, `description` and `do_check()` docstrings, and constructor arguments before calling the direct runner; invalid inputs should return `(False, evidence)`.

Cover rule-specific edges as well: command Checkers test allowlist rejections, expected exit codes, unexpected exit codes, and timeouts; file Checkers test relative paths, absolute paths, `..`, symlinks, and missing files; structure Checkers test top-level types, field types, missing fields, and boundary values.

## GuideDoc and config Test Design

GuideDoc tests cover explicit section IDs, legacy heading mappings, missing sections, duplicate sections, operation markers, effective prose length (excluding code blocks in user docs), and registration. Read back the generated Markdown to verify commands and paths match the actual Makefile and config.

Config tests cover unknown placeholders, leftover double braces, loop settings, parent-path leaks, directory file contracts, future references, unknown Checkers, argument mismatches, and stage handoffs. YAML parseability is only the baseline—always run the static config checker afterward.

## Incremental and Version Management Test Design

Seed a temporary workspace with eval files and two deployed files, approve a change, start a run, stage candidates, and deploy. Assert deployed and backup hashes, `applied_changes`, run IDs, and approval mappings. Simulate a failure replacing the second file to confirm the first rolls back, and separately test that restores back up the current file, list hiding preserves backups, and archive deletion preserves metadata.

Test post-deployment regression failures separately from mid-deployment rollback. Simulate fixing in a new attempt with deterministic failing/passing commands, and test out-of-scope or external blockers to verify the report and command receipt record a failed or blocked termination.

## Complete Example from Defect to Regression

Suppose the config generator accepts `reference_files: [docs/]`. Write a minimal invalid spec to reproduce the pass on old code, add concrete-file validation in `_file_contract_errors()` asserting the field path appears in the error, add a valid file path case to guard against false positives, and run config component tests, delivery contract, evaluation split, and `make check` on a generated workflow.

Update the docs alongside the fix to explain why directories cannot be references, how to list existing concrete files, and why future outputs cannot be referenced early. That way regressions lock in the fix, docs guide Agents, and evaluation rules catch historical drift.

## Performance and Authenticity

Keep deterministic regressions model-free so they finish in seconds; use real business runs to check whether Agents understand tasks, avoid retry loops, and produce sound outputs—neither replaces the other. You can speed up real runs with batched post-generation checks, tighter read budgets, and parallel independent tools, but never let a supervisor hand-author deliverables.

Include the command, Python interpreter, exit code, and any known failures in test reports. If a pre-existing failure halts `all` early, run the remaining targets individually and report exact per-target results instead of saying "regressions failed" or "all passed."

## Regression Extension Rules

When adding components, put tests in the closest matching target first; add a new target only for an independent protocol, runtime cost, or dependency boundary. Wire new targets into `all`, use the passed Python interpreter, isolate workspaces, and document what they protect in the README. When removing a feature, delete obsolete assertions at the same time so stale tests don't force dead text into code.

## Complete Directory of Existing Regression Scripts

The table below reflects the actual `regression/run_*regression.py` files. Put fixes in the closest existing script first, creating a new script only when none fits.

| Script | Protected Parent Workflow Contract | Extended Methods |
| --- | --- | --- |
| `run_builder_runtime_directory_regression.py` | `config.common.agent.loop_settings`, rejection of an unscoped setting, and Builder creation of `.workflow/tool_tests/logs` | Verify generated YAML and actual paths in an isolated workspace for directory or loop changes. |
| `run_builder_stability_regression.py` | Command limits, plan appending, GuideDoc contract, Tool generation safety, and repeated build stability | Compare initial runs, reruns, and user-edited source when changing existing-file policies, hashes, paths, or detail checks. |
| `run_checker_description_regression.py` | Generated Checker class descriptions, method docstrings, imports, and basic runtime protocols | When adding new renderers/rule types, generate and import that type to prevent runtime failures like `No description provided`. |
| `run_delivery_contract_regression.py` | Broad delivery contracts from central design to complete sub-workflows: skeleton, config, Tool, Checker, GuideDoc, docs, Make, and migration | Add only true cross-component invariants; keep single-module details in component scripts so stale prompt strings never become pseudo-contracts. |
| `run_documentation_regression.py` | This `docs/` information architecture, links/images, development documentation detail, source analysis, and dynamic component lists | Add new docs to REQUIRED; ensure new stages, UCTools, Checkers, GuideDocs, and regressions appear by class or filename in developer docs. |
| `run_environment_setup_regression.py` | Workflow Builder root `setup.py`, `.workflow_builder/local.mk`, noninteractive config, command-line overrides, and secret boundaries | Test defaults, persistence, show/check, and invalid values for new environment fields. |
| `run_evaluation_split_regression.py` | Five evaluation splits, JSON store, approval freshness, inc run isolation, candidate, deploy, backup recovery, and report aggregation | Add new JSON types, approval actions, state transitions, or deploy mappings here first, asserting persisted state and file hashes. |
| `run_living_plan_regression.py` | `workflow_implementation_plan.md` stage markers, required sections, appending idempotency, and non-overlapping predecessors | Cover normal appends, same-stage retries, missing markers, duplicate markers, and predecessor-overwrite negative cases for new stages or sections. |
| `run_requirement_template_contract_regression.py` | Requirements manifest/input guide templates' expressiveness for Tool, Checker, environment, documentation, templates, and requirement tracking | Add minimal positive mappings and single-field missing negative cases for new requirement categories without hardcoding business-specific names. |
| `run_review_ui_regression.py` | Console HTTP API, report filtering/approval/suggestions/deletion, design reading/editing, workflow tree, progress, history recovery/deletion, and path safety | Don't stop at DOM tests for frontend changes; re-read JSON/YAML/target files after API calls and test revision conflicts plus HTTP 400 path escapes. |
| `run_write_boundary_regression.py` | Parent Agent, evaluation, incremental, history permission guardianship, and `tmp/` cleanup writable scope | Add positive cases and negative cases covering `..`, absolute paths, symlinks, and unrelated directories for any new writable root or cleanup rule. |

## Current Regression Makefile and Explicit Execution

`all` in `regression/Makefile` runs the ten targets listed in the Make snippet above. `run_builder_runtime_directory_regression.py` is not part of `all`; run it directly from the Workflow Builder root using the configured Python environment:

```bash
python regression/run_builder_runtime_directory_regression.py
```

If a script is a required delivery gate, add its target to `all` in `regression/Makefile` and update this table rather than asking users to run an extra manual command forever. Keep expensive, networked/model-backed, or hardware-specific tests as explicit targets and document why they stay out of deterministic `all`.

## New Regression Code Pattern

Each script isolates runs with `tempfile.TemporaryDirectory()`, generates real artifacts through public core/UCTool entry points, and reads files back to assert results. Use the minimal pattern below as a starting point, asserting specific error codes and persisted states in real tests:

```python
with tempfile.TemporaryDirectory() as temporary:
    workspace = Path(temporary)
    create_valid_baseline(workspace)
    report = call_public_core(workspace)
    assert report.ok
    assert (workspace / "expected/file.yaml").is_file()

    break_exactly_one_rule(workspace)
    try:
        call_public_core(workspace)
    except ExpectedContractError as exc:
        assert "STABLE-CODE" in str(exc)
    else:
        raise AssertionError("invalid input unexpectedly passed")
```

`regression/Makefile` executes Python scripts directly, so follow the `assert`/`main()` style. Pass argument arrays, an explicit working directory, and timeouts to subprocesses, check exit codes, bound captured output on failure, and shut down threads, HTTP servers, and browsers before exit.

## Secondary Development Acceptance Order

1. Run `py_compile` and YAML/JSON parsing on changed modules first to catch cheap syntax mistakes.
2. Run one to three closest regression scripts from the table above, confirming new negative cases fail on the old code and pass on the fix.
3. Run `make regression`; if a known issue stops `all` early, record the exact assertion and run remaining targets individually.
4. Generate a fresh, small-scale business workflow and observe retry counts, artifact timestamps, and context compactions under supervision without writing child artifacts by hand.
5. Run `make check` inside the generated sub-workflow, then run matching evaluation and incremental loops to verify the parent change holds end to end.

## Continue Reading

After changing the parent workflow, you also need to know which components inside generated child workflows can be extended and how. Continue to [Secondary Development Guide for Workflow Artifacts](07_generated_workflow_development.md).