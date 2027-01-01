# RCA v1 · RTL root cause analysis

[简体中文](README.md)

`rca:review` evaluates one allegation against a supplied text packet. The Master schedules three independent file tasks in one stage. The design, test and counterexample reviewers each evaluate all four axes. The parent checker validates citations and reports disagreements.

For a complete investigation, run [`rca:analyze`](docs/workflows.en.md) on [indexed reports](examples/analysis/analysis.json). One native Master task splits reports, runs independent reviews, collects evidence, reassesses claims and compares causes. A registered experiment can also test two competing interventions. Each round has its own workspace. The default is one round.

## Run

Use a checkout with isolated stage contracts and your usual managed multi-agent settings. RCA is an independent application distribution. From the repository root run

```bash
python -m pip install . ./ucagent/applications/RCA
ucagent run ucagent/applications/RCA/examples/ready \
  --dut Ready --app rca:review --multi --root ./reviews
ucagent tasks --root ./reviews
```

Use `--max-subs` to limit simultaneous reviewers. Master owns admission, retries, pause and resume. Use `ucagent resume` to continue an existing task. Start a fresh task when the inputs change. Consume `rca_output/summary.json` only after Master reports success and accepts the evidence.

## Inputs and boundaries

Supply [case.json](examples/ready/case.json) with a DUT name, one falsifiable claim and a mapping of evidence paths to source kinds. Use distinct, nonempty UTF-8 files under `evidence/`, including at least one RTL source. The operator supplies independent requirements. Documentation derived from the implementation cannot establish its intent.

|Axis|Source kind|Supports the allegation|Counters it|
|---|---|---|---|
|`driver`|`rtl`|`explains`|`rules_out`|
|`obligation`|`requirement`|`forbids` the behavior|`permits` the behavior|
|`trigger`|`observation`|`shown`|`excluded`|
|`consumer`|`consumer`|`reachable`|`blocked`|

Use `unknown` with a specific gap for missing evidence. Always cite at least one RTL line to identify the reviewed scope. The example omits the consumer deliberately.

The public `PluginWorkflow.prepare_workspace` hook copies only the case and its listed sources via `WorkspacePreparation.copy`. It creates `packet.json` with content digests. `multi.super.delegation.isolated_stages` gives each file task its own view before any reviewer runs. An unrestricted search of that view cannot see a peer's output. The isolation applies to file views. OS sandboxing is configured separately. The caller configures execution. RCA relies on Master's accepted artifacts and does not attest model identity or tool use.

## Opinion format

Write one file per role under `rca_output/`, named `design.json`, `test.json` or `counter.json`. Replace the packet placeholder with the actual digest. Quotes must match the entire one-based source line after trimming outer whitespace.

```json
{
  "packet": "copy the packet field from packet.json",
  "role": "design",
  "findings": {
    "driver": {"state": "explains", "basis": "The register samples valid alone.", "refs": [
      {"path": "evidence/Ready.sv", "line": 4, "quote": "else response <= valid;"}
    ]},
    "obligation": {"state": "forbids", "basis": "A stalled request is not accepted.", "refs": [
      {"path": "evidence/contract.md", "line": 1, "quote": "A request is accepted at a rising edge when reset is low and both valid and ready are high."},
      {"path": "evidence/contract.md", "line": 2, "quote": "The following cycle must show a response exactly when the request was accepted."}
    ]},
    "trigger": {"state": "shown", "basis": "The supplied trace shows the stall and response.", "refs": [
      {"path": "evidence/stimulus.txt", "line": 3, "quote": "Edge 2: reset=0 valid=1 ready=0"},
      {"path": "evidence/stimulus.txt", "line": 4, "quote": "Cycle after edge 2: response=1"}
    ]},
    "consumer": {"state": "unknown", "basis": "No consumer supplied.", "refs": []}
  },
  "counterexample": "Check whether downstream logic masks the response before use."
}
```

The checker rehashes the packet, validates each role's evidence and records opinion digests. A different existing summary cannot be overwritten. Non-unanimous axes are `disputed`. A unanimous negative axis yields `counterevidence`. Unanimous support on all axes yields `candidate_for_engineering_review`. Other cases remain `unresolved`.

Exact citations cannot prove the reasoning. This workflow does not run simulations, authenticate builds or verify repairs. It always reports `reproduction=not_verified` and `repair=not_tested`.

## When more evidence is needed

A standard review runs one panel. Request a repeatability study explicitly with `--override runtime_options.rca_rounds=3`. Each panel has its own three roles. Use a fresh task for each of the following workflows.

|Purpose|Workflow|New artifacts|
|---|---|---|
|Investigate from original reports|`rca:analyze`|One or three complete rounds, optional RTL probes and per-round evidence|
|Recompute archived decisions|`rca:audit`|Independently pinned ballots, follow-ups, partitions and stability|
|Compare indexed reports|`rca:group`|Agreed candidate partitions with shared RTL anchors and unresolved members|
|Investigate before grouping|`rca:investigate`|Rechecked provider evidence followed by independent analysis and challenge|
|Inspect implementation facts|`rca:extract`|An RTL2Spec source map and port inventory|
|Reproduce and regress|`rca:trial`|Build receipts, full and targeted results and measured waveform observations|
|Propose minimal interventions|`rca:propose`|Two frozen predictions and independent editor outputs|
|Challenge the causal explanation|`rca:challenge`|Per-node recovery, regression, first failure changes and symptom masking|

See the [investigation, handoff and replay guide](docs/workflows.en.md) for the full sequence, historical aggregate replay and closure reports. Probes leave the original project untouched. An engineer decides whether a defect or repair is justified.
