# CrossVerify

`CrossVerify` is a protocol-agnostic pre-integration cross-module audit plugin for UCAgent. Before an integration testbench exists, it audits adjacent modules' accepted unit-verification (UT) baselines against the real multi-module top RTL along three pillars:

1. **Missed Blind-Spot Discovery** — find assumptions that passed (or went untested) in isolated UT yet break under real peer behavior, and emit per-target `verification_supplement` Markdown files to drive generic `toffee-ut:incremental`.
2. **Top-Level Structural Defect Detection** — directly surface high-confidence top-level wiring, combinational glue, and missing control/flush path defects invisible to isolated UT (`top_structural_defects`), ranked first in `minimal_it_checklist`.
3. **Baseline Failure Triage** — filter false positives via proven static constant ties or Formal strong-invariant checks without wasting incremental UT budget re-running clearly internal baseline failures.

## Workflow

- **`cross-verify:audit`** (2 stages: `prepare_topology` -> `audit_pair`)
  - Consumes read-only `input_bundles` (`inputs/peer_a`, `inputs/peer_b`) from accepted `toffee-ut:ut` (or `toffee-ut:incremental`) runs plus optional `inputs/topology.json` from an upstream SoC/module decomposition workflow (automatically falling back to internal `pyslang` elaboration when omitted).
  - Audits peer `results/input_snapshot/` RTL alignment against the current top RTL, inspects specs, `env/` mocks/drivers, tests, failures, and raw FST captures via `InspectCrossWaveform`, and deterministically replays every waveform citation.
  - Emits `output/topology.json`, `output/audit.json` (including `pillar_summary`, `top_structural_defects`, and prioritized `minimal_it_checklist`), and per-target `verification_supplement` files (`output/supplements/peer_a.md`, `output/supplements/peer_b.md`) ready for generic `toffee-ut:incremental`'s `optional_inputs["inputs/extra_spec.md"]`.

## Deterministic Reconciliation & Multi-Pair Merge

After `toffee-ut:incremental` (and/or `formal:formal`) completes, use the zero-LLM deterministic reconciler (`cross_verify.reconcile`) to verify `extra_spec_sha256` supplement binding, enforce Formal RQ2 anti-over-constraint rules, keep local verdicts separate from configuration reachability, and assemble the final prioritized `minimal_it_checklist`:

```bash
python -m cross_verify.reconcile --audit output/audit.json --incremental path/to/ut_project --output reconciliation.json
```

See [guide_doc/audit.md](src/cross_verify/guide_doc/audit.md).
