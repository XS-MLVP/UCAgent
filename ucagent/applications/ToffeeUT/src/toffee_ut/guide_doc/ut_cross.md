
# Generic Diff-Driven Incremental UT (`toffee-ut:incremental`)

`toffee-ut:incremental` is a standalone, upstream-agnostic incremental verification workflow for any ToffeeUT module. Whether the change comes from an RTL edit, an updated specification/ECO, or an additional verification supplement (such as a review checklist or CrossVerify `output/supplements/peer_*.md`), it follows one unified Diff-Driven lifecycle.

## 1. Unified Inputs and Dual-Tree Workspace

- **`inputs/baseline`** (`input_bundles`, required, read-only `0o444`): Accepted `ut_project` snapshot from a prior `toffee-ut:ut` or `toffee-ut:incremental` execution (including `results/input_snapshot/`).
- **`source_workspace`** (required, read-only `{DUT}/`): Current/latest DUT RTL and authoritative specification documents.
- **`inputs/extra_spec.md`** (`optional_inputs`, optional, read-only `0o444`): Additional Markdown specification or verification supplement from any upstream workflow.
- **`<OUT>/`** (default `ut_project/`, customizable via `--output`, writable working copy): Materialized from `inputs/baseline/` via blacklist exclusion (preserving `coverage.py`, `model/`, `agent/`, `env/`, `tests/`, `testbenches/`, `docs/spec/`, etc. while omitting `dut/` and historical `results/`).

## 2. Document Authority (`doc_role`)

By default every Markdown/text/PDF document is treated as an `authoritative_spec` (compatible with existing ToffeeUT projects). A non-authoritative verification request or cross-module audit supplement declares YAML frontmatter:

```yaml
---
doc_role: verification_supplement
---
```

A `verification_supplement` may add new `scenarios`, `hazards`, `channels`, or `epistemic: unknown / impl-fact-pending` entries, but cannot by itself back a `basis: confirmed, epistemic: requirement` obligation.

## 3. Four Stages

### Stage 1: `diff_and_impact`

1. Run `Check` to materialize `ut_project/` from `inputs/baseline/` and publish `ut_project/docs/diff-report.json`.
2. Inspect `diff-report.json` (`rtl_diffs`, `doc_diffs`, `interface_diffs`, `protection_policy`) and write `ut_project/docs/impact-plan.json` citing `diff_report_sha256` and every planned requirement, scenario, env, and test change.
3. Re-run `Check` and call `Complete`.

### Stage 2: `update_contracts`

1. Incrementally update `ut_project/docs/spec/design/<DUT>.md` and `ut_project/docs/spec/verification/<DUT>.md` based on `diff-report.json`.
2. Never delete or weaken `confirmed` requirements whose authoritative source document did not change.
3. Run `Check` to audit contract diffs against `inputs/baseline/docs/spec/`, then `Complete`.

### Stage 3: `implement_and_verify`

1. Call `BuildToffeeDUT` on current `{DUT}/` RTL (matching `baseline_simulator` in `diff-report.json` unless overridden, and passing any `rtl_defines`; note `BuildToffeeDUT` accepts preprocessor `rtl_defines` macros rather than direct Verilog parameter overrides).
2. Update verification infrastructure (`env/`, `coverage.py`, `model/`, etc.) and tests strictly within `impact-plan.json` (declare any modified/removed infrastructure files in `planned_env_changes`). When neither RTL nor authoritative specs changed, do not alter `conftest.py`, existing test helpers, or existing baseline `PASS` test functions (including `class Test*` methods).
3. Run full regression (`RunToffee(refresh=true, seed=BASELINE_SEED)`) and exact targeted replay of all added/modified nodes (`RunToffee(targets=[...], seed=BASELINE_SEED)`). When RTL changed and native line coverage is collected, newly added/modified RTL lines must meet `changed_rtl_line_coverage_min_pct` (default `80%`).
4. Run `Check` to pass infrastructure diff, AST/helper test, changed-RTL line coverage, regression, and weak-assertion soundness checks, then `Complete`.

### Stage 4: `triage_and_publish`

1. Inspect any failing target or regressed test with `WaveInfo` and write `<OUT>/docs/incremental-assessment.json` (`confirmed_rtl_defect`, `candidate_rtl_fix`, `incremental_env_or_stimulus_issue`, `spec_ambiguity`, `no_violation_observed`, `no_change`, or `inconclusive`). `spec_ambiguity` is also permitted on passing characterization tests when `remaining_questions` (or `item_verdicts[].summary`) documents the observed ambiguity. When one run covers multiple independent items/scenarios/findings, also populate `item_verdicts` (`[{"ref": "...", "nodes": [...], "verdict": "...", "summary": "..."}]`) so passing and failing items keep distinct verdicts.
2. Run `Check` to audit confirmed authoritative requirements and FST `first_deviation`, publish `<OUT>/docs/incremental-result.json`, and refresh `results/input_snapshot/` (and `cross-evidence.json`) as a self-contained next baseline.
