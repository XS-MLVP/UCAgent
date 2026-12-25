
# UCAgent engineering guidelines

These instructions apply throughout the repository. UCAgent is a Python 3.11+
hardware verification agent. Its acceptance gates must reject incomplete DUT
specifications, invalid results and fabricated evidence. Apply the specialized
rules below to the behavior each change affects, including indirect callers.

## Protect verification integrity

- Check claims against current inputs, generated artifacts, configuration and
  recorded execution. A progress marker or report alone cannot prove tool use.
  Persist and validate a receipt or replay the operation when proof is required.
- Keep static candidates distinct from failures reproduced on the DUT. Fix
  failures in tests, fixtures, reference models, mocks, timing and infrastructure.
  Preserve a valid failing assertion that exposes a DUT defect and record it.
- Support a genuine no-Bug outcome. Keep unresolved failures visible when
  evidence is missing. Never invent evidence or weaken acceptance criteria.
- Preserve original recordings. Attribute observations to the exact run, test
  and transaction. Align cycles using actual clock transitions and confirm
  root cause against an independent design requirement.

## Work safely and exercise judgment

- Inspect `git status --short` and relevant diffs before editing. Preserve other
  work, local style and line endings. Ask if changes cannot be separated safely.
- Leave generated output, DUT workspaces, waveforms, checkpoints and stage
  history untouched unless explicitly targeted. Broad Make targets such as
  `clean`, `reset_%` and `clean_%` require explicit authorization.
- Commit or push only on request. Group requested commits by feature and use
  clear English messages. Keep secrets out of logs, prompts, snapshots, tool
  results, fixtures and documentation. Never dump the full configuration.
- Trace the actual execution path and related entry points. Resolve discrepancies
  among requirements, source, tests and docs before relying on an example.
  Distinguish confirmed causes from hypotheses and revise plans as evidence changes.
- Decide reversible details independently. Ask about unresolved choices affecting
  public behavior, data semantics or authorization. Preserve APIs, formats and
  defaults outside the approved change. Keep unrelated cleanup separate.
- Fix the rule at its owner. Prefer existing parsers and clear responsibilities.
  Extract helpers when they clarify complex logic, isolate effects or improve
  testing. Document public contracts, non-obvious invariants and side effects.

## Respect ownership and import boundaries

- `ucagent/util/` contains shared foundations and cannot import higher layers.
  `ucagent/core/` owns agent execution, task contracts, orchestration policy,
  stages, checkers, tools and plugins. Keep it independent of launcher, runtime
  and interfaces.
- `ucagent/launcher/` assembles launches and services. `ucagent/runtime/` owns
  sessions, task lifetime, scheduling, cancellation and control. Interfaces
  supply CLI, terminal and server adapters. Keep concrete UI out of runtime.
- Applications own workflows, domain tools, checkers, assets and tests under
  `ucagent/applications/`. Keep shared mechanisms in the framework and domain
  acceptance policy in the owning application.
- Framework code imports from owning modules. Preserve lazy root exports,
  object identity, shared locks and exception types. Plugins and copied scripts
  use public exports and the specialized interfaces in
  `docs/content/03_develop/09_plugins.md`. Check generated imports too.
  See `tests/test_dependency_boundaries.py` and `tests/test_plugin_import_boundaries.py`.
- Declare dependencies at the owning layer. Reconcile affected package metadata
  and requirements, including `pyproject.toml`, `requirements-core.txt`, the root
  `requirements.txt` and application manifests. Verify affected installation paths.

## Evolve contracts deliberately

- Trace producers and consumers across configuration, runtime, persistence,
  tools, prompts, guides, templates, Skills, validators, tests and maintained
  examples. Update each affected layer whose contract changes.
- Maintain one current contract. When authorized to replace it, remove obsolete
  readers, writers, aliases, conversions and tests specific to retired formats.
  Add compatibility or migration only on explicit request. Search nested data,
  Make targets and docs for stale references. Leave existing user data intact.
- Validate current inputs at trust boundaries. Reject unknown fields, missing
  requirements and malformed records with an actionable error. Test invalid
  current inputs. Never substitute defaults for invalid selections.
- Preserve workspace and task identity, path restrictions, locks and recovery.
  Check cancellation, concurrent updates and interrupted writes where relevant.
  Release resources and retry only recoverable operations without duplicating effects.

## Configuration and runtime state

- Bind project configuration to the original caller's `config.yaml` or explicit
  `--config` before changing directories. Resolve includes and task files from
  their declaring file. Check precedence in `ucagent/core/configuration/` and
  `ucagent/util/config.py` for the affected scope. Preserve omitted vs explicit false.
- Lists replace whole lists. An explicit workflow replaces the default baseline.
  Reading another application's configuration does not activate it. Keep YAML
  environment expansion distinct from later task template rendering.
- Use resolved `agent.cfg` at runtime. External consumers use `load_runtime_config`
  for `.ucagent/runtime_config.json`. Validate option types and keep snapshot
  sections non-secret and collision-free. Test both states of boolean options.
- Derive `ucagent_python_path` from the loaded package. Verify the absolute root
  contains `ucagent/__init__.py`. Put it first in child `PYTHONPATH`, followed by
  validated `plugin_python_paths` including declared sibling roots. Deduplicate
  and preserve remaining entries. Fail on missing required or stale roots with
  instructions to restart UCAgent and regenerate the snapshot.

## Stages, checkers and batches

- Call `super().__init__()` before registering callbacks or creating `BatchTask`.
  Keep construction lightweight. Workspace and stage are injected later, and
  the stage manager may be absent during initial binding. Prepare live state in
  `on_init()` before calling `super().on_init()`.
- Keep `get_template_data()` a read-only projection of cached state. Every
  `do_check()` override needs a meaningful docstring for stage rendering.
  Validate live inputs and return success plus a result identifying any failing
  artifact, item, location and next action.
- Checkers own diagnosis. For deterministic repairs provide bounded `error_code`,
  `error` and `next_action` fields, nested under `diagnostic` when retaining raw
  output. Stage summaries preserve all diagnostic fields and never infer them
  from logs. Return the full result without a complete diagnostic or when
  `stage_args.full_output` is true. Consume that boolean before checker dispatch.
- Use `BatchTask` with `batch_size` set before construction. Reconcile source and
  generated tasks via `sync_source_task()` and `sync_gen_task()`. Recompute pending
  and completed work from current artifacts. Invalidate stale progress and reject
  forged, duplicate or unknown entries and invalid empty input selections.
- Use `BatchTask.do_complete()` for transitions. Check may advance a batch.
  Complete requires all work, final validation and applicable evidence gates.

## Tools and optional Skills

- Prefer `UCTool` with a unique name, precise description and documented Pydantic
  `BaseModel` arguments. Verify local invocation and MCP conversion. Enforce
  workspace read/write boundaries, timeouts and re-entry rules. Report progress
  during long calls. Register only declared manager tools and fail early on
  missing required configuration.
- Workflows must remain executable and verifiable with Skills disabled and the
  Skill directory absent. Provide a usable non-Skill path with identical evidence
  standards. Test both modes through rendered guidance, actions and completion.
- Gate only Complete, only with Skills enabled and a nonempty stage `skill_list`.
  Stage Skills are required by default unless `force_use_skill: false`.
  General Skills are optional. With no stage list, omit Skill status and gating.
- For required Skills, `SetSkillUsage` needs actual listing and reading, then
  observed use or a specific no-applicable-work reason after a passing current
  Check. Never downgrade observed use. Report each missing Skill's listed/read/used
  state and the exact next call.
- Give each `SKILL.md` valid name and description frontmatter. Run scripts from
  the DUT workspace. Use `RunSkillScript` for Python scripts importing `ucagent`
  and follow the snapshot import rules above. Keep hooks idempotent. Refresh
  copied assets in a fresh test workspace before validating source changes.

## Runtime guidance and application contracts

- Write prompts, tool help, diagnostics and guides for the current stage. Specify
  inputs, public actions, paths, required formats, evidence and the next step.
  Keep internals, dependency setup and stack traces in developer logs or docs.
  For environment failures give a retry or operator escalation.
- Keep generic diagnostics language-neutral. Put Chinese text for generic
  Python code in `ucagent/core/locales/`. Bound output with ranges and excerpts.
  Qualify guide section references with the runtime-relative file path.
- Treat machine-readable Markdown as an API. Preserve parser-required spacing,
  markers and fences in generated output. Provide a complete, validated example
  for each complex artifact in its authoritative guide and reference it elsewhere.
- **ToffeeUT** follows `guide_doc/ut_environment.md`, `guide_doc/ut_results.md`,
  `guide_doc/ut_waveform.md` and `guide_doc/ut_bug_review.md`. Preserve exact pytest
  node IDs including parameters in CASE evidence and `WaveInfo.test_case_name`.
  Teach `WaveInfo` with run, signals and time window. Keep storage and reader
  details in operator docs. Use `ReviewUTCase` for managed reproduction and
  authorized fixes. Preserve the original run.
- **DesignWithPPA** line mapping uses the stage's `file_list`, excluding guides.
  Cover every nonblank physical line with FG/FC/CK or a reasoned IGNORE within
  the block limit (100 lines by default). Validate actual mappings. Keep failing
  placeholders in empty test templates and replace them with real assertions
  in implemented tests. Follow each application's own tags and evidence schema.

## Documentation and delivery

- Review the full diff for documentation impact before each PR or update.
  For material user-visible changes, update authoritative guides and examples
  in both languages where applicable. Verify commands, defaults and results.
  State what was checked in the PR or explain why docs need no change.
- Keep READMEs focused on onboarding and CLI references on syntax and purpose.
  Put mode-specific details in dedicated guides. Master console behavior,
  child backend separation and command limits belong in
  `docs/content/02_usage/07_web_master.md` and its English counterpart.
- Start with focused tests, then broaden by risk. Reproduce defects before
  fixing when feasible. Cover related paths, valid boundaries, failures and
  recovery using independent expectations. Use temporary workspaces.
- Verify the project interpreter and current checkout. For installed CLI tests,
  install the current tree and run outside it. Check the executable, loaded
  `ucagent.__file__` and relevant worker and plugin roots. Versions alone cannot
  identify the code under test.
- Select framework tests under `tests/` and affected application suites explicitly.
  Bare pytest can collect examples and unrendered templates. Compile changed
  Python, load changed YAML with defaults, overrides and interacting options,
  and instantiate affected checkers. For site docs run
  `mkdocs build -f mkdocs.yml --strict` when dependencies are available.
- Inspect the final diff, including documentation separately. Run `git diff --check`.
  Report changes, verification results, skipped checks and residual risks.
  Distinguish baseline failures from regressions using evidence.
