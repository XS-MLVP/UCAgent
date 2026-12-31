# Cross-Module Audit (`cross-verify:audit`) and Deterministic Reconciliation

## 1. Inputs

- `inputs/topology.json` (optional): Accepted topology from an upstream SoC/module decomposition workflow. When omitted, Stage 1 elaborates the top RTL internally with `pyslang` as a fallback and publishes `output/topology.json`.
- `inputs/peer_a/` and `inputs/peer_b/` (read-only bundles): Accepted `ut_project` bundles for the two connected instances (`docs/`, `env/`, `tests/`, `results/`). Mount order is auto-matched against `output/topology.json` regardless of alphabetical instance order, and standard accepted `toffee-ut:ut` archives work even without `docs/cross-evidence.json`.

## 2. Two Stages

### Stage 1: `prepare_topology`
- Run `Check` so `CrossVerifyChecker` validates optional `inputs/topology.json` (or runs internal `pyslang` elaboration), publishes `output/topology.json`, resolves `pair_id` (explicit or uniquely inferred from mounted peer bundles), and checks peer `results/input_snapshot/` RTL alignment against the current top RTL.
- Inspect `output/topology.json` (`instances`, `constant_ties`, `glue_logic`, `links`, `intermediary_paths`, `instance_pairs`, `clock_domain_status`, `risk_flags`) and note any `rtl_drift_detected` warning.
- Record your structural summary with `SetCurrentStageJournal` and call `Complete`.

### Stage 2: `audit_pair`
- Use `InspectCrossWaveform` on accepted FST captures in `inputs/peer_a` or `inputs/peer_b`:
  - `action="list_signals"`: Discover exact signal paths and capture time range.
  - `action="value_profile"`: Check whether a control/config/status signal stayed constant or varied dynamically in a peer's UT.
  - `action="predicate_stats"`: Measure exact counts and longest consecutive runs of any boolean/comparison expression over signals and `prev(signal)` across clock edges (for example `busy == 1 and LCR != prev(LCR)` or `valid == 1 and ready == 0`).
  - `action="window_sample"`: Inspect bounded clock-aligned signal values around an event of interest.
- Every `waveform_citations` entry in `output/review.json` is deterministically replayed by `CrossVerifyChecker` against the raw FST.

### Required `output/review.json` schema

```json
{
  "pair_id": "inst_a__inst_b",
  "summary": "Concise synthesis of both peers' assumptions, env/mock logic, and observed dynamic behavior.",
  "findings": [
    {
      "title": "Dynamic config mutation during active transfer",
      "category": "config_or_param_mismatch",
      "target_side": "peer_b",
      "hypothesis": "Peer B's UT holds config_reg static across transactions, whereas Peer A writes config_reg dynamically while Peer B is busy.",
      "objective": "Verify Peer B's behavior when config_reg changes mid-transaction under legal register-write timing.",
      "stimulus_plan": "Start an active transfer in Peer B's UT and toggle config_reg bits before completion.",
      "expected_oracle": "Active transfer must finish cleanly or follow independent requirement REQ-04 without corrupting output.",
      "cited_requirements": ["REQ-04"],
      "link_citations": [
        {
          "source_instance": "Top.inst_a",
          "source_port": "cfg_out",
          "target_instance": "Top.inst_b",
          "target_port": "cfg_in"
        }
      ],
      "source_citations": [
        {
          "side": "peer_b",
          "path": "env/driver.py",
          "line": 12,
          "excerpt": "self.dut.cfg_in.value = 0x03"
        }
      ],
      "waveform_citations": [
        {
          "query": {
            "side": "peer_a",
            "nodeid": "tests/test_cfg.py::test_dynamic_writes",
            "action": "value_profile",
            "clock": "clk",
            "clock_edge": "posedge",
            "signals": ["cfg_out"]
          },
          "expected_metrics": {"total_edges": 40}
        }
      ],
      "recommended_action": "dispatch_incremental_ut"
    }
  ]
}
```

### Three-Pillar Prioritization & Action Rules

1. **Pillar 1 — Missed Blind-Spot Discovery (HIGHEST PRIORITY for `dispatch_incremental_ut`)**
   - Categories: `env_assumption_gap`, `config_or_param_mismatch`, `protocol_or_spec_conflict`.
   - Focus incremental UT budget on behaviors where the target module's isolated UT **PASSED** (or never tested the interaction) because of idealized mocks, static configuration values, or simplified drivers, yet real peer RTL/env/waveforms drive conflicting sequences.
   - **Characterize even when the spec is silent**: If peer behavior may break/corrupt target operation (e.g., mid-transfer configuration mutation) and the authoritative spec is silent or ambiguous, **still choose `dispatch_incremental_ut`** so `toffee-ut:incremental` runs the real DUT and captures FST evidence (delivering `confirmed_rtl_defect` if backed by a confirmed requirement, or `spec_ambiguity` with exact FST proof). Use `clarify_spec` only when no meaningful stimulus/observation can be constructed.
   - Publishes per-target `verification_supplement` Markdown files `output/supplements/peer_a.md` and `output/supplements/peer_b.md` (each containing ONLY findings targeting that side). Pass the target side's supplement into generic `toffee-ut:incremental`'s `optional_inputs["inputs/extra_spec.md"]`.

2. **Pillar 2 — Top-Level Structural / Wiring / Glue Defects (`category="top_structural_defect"`)**
   - Use `category="top_structural_defect"` + `recommended_action="defer_to_it"` + `integration_item` + at least one `side="top"` `source_citations` entry (or verified `link_citations`) whenever `output/topology.json` and top RTL directly reveal a high-confidence integration defect invisible to isolated UT (e.g., miswired combinational glue cutting off a path, missing control/flush connection, conflicting port polarity or width truncation).
   - These are surfaced separately in `output/audit.json` (`top_structural_defects`) and ranked first (`priority="high_structural_defect"`) in `minimal_it_checklist`, distinct from ordinary timing/CDC/arbitration `integration_only` items (`priority="standard_it"`).

3. **Pillar 3 — Baseline Failure Triage / False-Positive Filtering (`category="failure_reachability"`)**
   - Do **not** spend `dispatch_incremental_ut` budget merely re-reproducing clearly internal baseline FAILs that already fail regardless of peer interaction.
   - Use `static_config_exclude` **only** when `output/topology.json` proves `static_tie_port` is statically tied constant on the target instance (`root_cause_closed: false`).
   - Use `dispatch_single_formal` when a peer strong invariant could prove a baseline failure unreachable in this configuration.
   - Use `dispatch_incremental_ut` for `failure_reachability` **only** when the baseline failure may have been caused by an unrealistic peer mock/driver assumption and replaying real peer timing could flip the verdict or isolate a different root cause.

- Empty `findings: []` is valid when no real cross-module gap exists.

## 3. Deterministic Post-Incremental Reconciliation (Zero LLM Cost)

After `toffee-ut:incremental` (and/or `formal:formal`) finishes, reconcile deterministically without launching another LLM task:

```bash
python -m cross_verify.reconcile \
  --audit path/to/output/audit.json \
  --incremental path/to/incremental/ut_project \
  --output path/to/reconciliation.json
```

`reconcile_audit` verifies `extra_spec_sha256` against `audit.json`'s per-target supplement digest, audits archived full+replay runs when present, enforces strict Formal RQ2 anti-over-constraint rules (rejecting `TRIVIALLY_TRUE`, vacuous, non-`PROVEN`, and unverified external assumptions), keeps `local_defect_status` separate from `configuration_reachability`, and emits the prioritized `minimal_it_checklist`.
