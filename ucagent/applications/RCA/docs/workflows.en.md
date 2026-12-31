# RCA v1 investigation, handoff and replay

[简体中文](workflows.md) · [Review one claim](../README.en.md)

## Choose the evidence you need

Use the normal UCAgent operator configuration. The examples assume a checkout and a configured model with native tool access. Use the matching framework and application revisions. Install the applications you need in a dedicated environment.

```sh
python -m pip install . ./ucagent/applications/RCA
# Needed for generic RTL extraction and active group investigation
python -m pip install ./ucagent/applications/RTL2Spec
# Needed for native regression, in addition to Picker, a simulator and the compiler toolchain
python -m pip install -r ucagent/applications/ToffeeUT/requirements.txt
```

The framework bundles ToffeeUT and DVSpec. Select one qualified workflow and add the required provider applications. Only execute testbenches from trusted projects. Master owns scheduling, resource limits, recovery and retries. Use `--max-subs` to bound parallel review tasks. Set the model and backend at launch.

Each invocation creates a new task. Check `ucagent tasks --root ./jobs` for success before using the **task directory** printed by the run. Keep original inputs, workspaces, native packages and recordings at their original paths. Choose new export destinations outside them. A failed or cancelled task remains available for diagnosis. Its files alone cannot prove successful execution.

|Question|Input and action|
|---|---|
|Does the supplied evidence support a claim?|Use `rca:review` with a [case packet](../examples/ready/case.json).|
|Run the full investigation once or three times|Use `rca:analyze` and optionally add `--override runtime_options.rca_rounds=3`.|
|Recompute archived decisions|Use `rca:audit` with an independently retained manifest digest.|
|Which reports could share a cause?|Use `rca:group` on indexed text or `rca:investigate` for additional evidence.|
|What did a real testbench observe?|Use `rca:trial` and preserve the measured baseline.|
|Can a change explain the observation?|Use `rca:propose`, two new trials, then `rca:challenge`.|

## Run an investigation under one Master task

```sh
ucagent run ucagent/applications/RCA/examples/analysis \
  --root ./jobs --dut Ready --multi --app rca:analyze \
  --app toffee-ut --app rtl2spec --plugin dvspec
ucagent tasks --root ./jobs
```

Declare the DUT, original Markdown files under `reports/` and typed sources under `evidence/` in [analysis.json](../examples/analysis/analysis.json). Register each distinct file once. All reports can cite all sources by default. To narrow attribution, map every report ID to a list of eligible paths in `evidence_by_report`. Each selection must include RTL and together they must cover the sources. Roles look up evidence with native file tools. Supply independent requirements.

Master advances the following stages each round. On `Complete` the application checks the current roles, inputs, citations and results and prepares isolated views for the next stage. No manual handoff is needed.

1. A splitter turns report ranges into falsifiable claims. Every nonblank line must be covered.
2. Design, test and counterexample reviewers assess every claim independently. Only evidence, an index and gaps go to the collector.
3. The collector probes alternatives using RTL2Spec or a registered ToffeeUT regression as needed. The providers verify their own artifacts.
4. A reviewer and a challenger independently reconsider all claims. Only a claim's own `measurements.txt` line can supply its measured trigger.
5. An analyst and a skeptic compare drivers, obligations, triggers and consumers. Retain gaps, counterexamples and unresolved members.

For measurements, supply the `trial.json` described below. Set `"nodes": {"D1":"tests/test_block.py::test_stall"}` in `analysis.json` to link a report to a registered failure node. Claims inherit their source report's association. Use separate reports for distinct nodes. Top RTL content must match.

Set `"probe": true` to require a measured baseline and a linked target. With a reproduced failure and passing controls, Master proceeds through prediction, independent editing, A regression, B regression and independent challenge. Each variant starts from the original with its own build, full and targeted runs and waveforms. A measured pass with passing controls records `not_reproduced` and skips that round's probes. Missing measurements or failing controls block acceptance. If specified, set `"handshake": ["valid","ready"]` to compare settled responses with pre-edge transfers.

One round is the default. Add `--override runtime_options.rca_rounds=3` to repeat the entire registered plan in the same Master task, including fresh splitting, collection and grouping. `rounds/N/` keeps the input views, panels, supplement and partitions separate. Completed probes leave two patches and `closure.json` in `final/`. `rca_output/summary.json` compares initial and reassessed support, candidate groups, unresolved reports and evidence kinds by pairwise Jaccard overlap. It uses original report IDs across rounds. For registered interventions, `probe_effects` compares physical node, recovery status and disposition independently of A/B labels. The three-round option on `rca:review` only repeats the single-claim panel.

Use the following component workflows for individual checks. Use `rca:analyze` above for the complete investigation.

## Indexed collection and grouping

Place `group.json` at the source root. Each member names a distinct child directory containing a regular `case.json` and the declared `evidence/` files. Supply at least two reports for the same DUT. For example, `{"dut":"Block","members":["D1","S1"]}` selects `D1/case.json` and `S1/case.json`. Prior opinions are excluded. The new catalog stores each distinct evidence file once, indexed by content. Shared text cannot acquire a different source kind. Set `"shared_evidence": true` to resolve all member file names against one `evidence/` directory at the report root. Each member retains its own `case.json`. Use the `context` source kind for supplementary excerpts or test code. A context file alone cannot satisfy any required citation kind.

```sh
ucagent run ./reports --root ./jobs --dut Block --app rca:group --multi
ucagent run ./reports --root ./jobs --dut Block --app rca:investigate \
  --app toffee-ut --app rtl2spec --plugin dvspec --multi
ucagent run ./reports/D1 --root ./jobs --dut Block --app rca:extract --app rtl2spec --single
```

For active investigation, supply generic Verilog or SystemVerilog compilation units. Mark the top `.v` or `.sv` file as `rtl`. Mark instantiated modules, wrappers and headers as `dependency`. These support files cannot independently establish a driver or a requirement. Both workflows preserve distinct basenames. They compile `.v` and `.sv` units and stage `.vh` and `.svh` headers only for inclusion. The simple compilation views use no extra defines, parameter overrides or include directories. If a dependency is missing, preserve the failed task and select a complete input set for a new task.

For example, one member can declare the following `case.json`.

```json
{
  "dut": "Block",
  "claim": "A stalled request can trigger a response.",
  "sources": {
    "evidence/Block.sv": "rtl",
    "evidence/Adapter.sv": "dependency",
    "evidence/Constants.svh": "dependency",
    "evidence/protocol.md": "requirement"
  }
}
```

The collector can use RTL2Spec to inspect source locations and ports. An optional trial packet at the same root enables native simulation. Its top RTL must be one of the indexed inputs. The collector may consult specifications, coverage or a compatible CASE when available. Source maps and native runs are checked by the provider that owns them. The checker requires at least one of these forms of evidence. A catalog lookup alone cannot pass.

For `rca:investigate`, the optional `nodes` mapping in `group.json` associates member IDs with registered trial nodes. A measured member can cite its own exact line in `measurements.txt` as trigger evidence. Without the mapping the measurements remain contextual.

The native Master then sends the verified `supplement.json` and original files to independent analyst and skeptic views. Both return a complete partition, reasons, alternative explanations and exact citations for each member. A candidate group requires identical membership, agreement on the driver, obligation, trigger and consumer, and a shared RTL line cited by both roles. The checker never infers a transitive merge. A missing consumer, split vote or missing requirement remains unresolved. Implementation evidence cannot supply the independent design obligation.

## Controlled regression

Create `trial.json` at the source root. List the relative paths of **every** selected input, including dependencies, fixtures, environment, tests, design and verification documents. Use the real project layout. This abbreviated example illustrates the format.

```json
{
  "dut": "Block",
  "question": "Does a stalled request produce a response?",
  "source": "Block_RTL/Block.sv",
  "dependencies": [],
  "files": [
    "Block_RTL/Block.sv", "specification.md", "ut_project/workspace.json",
    "ut_project/conftest.py", "ut_project/toffee.toml", "ut_project/pytest.ini",
    "ut_project/env/__init__.py", "ut_project/tests/test_block.py",
    "ut_project/docs/spec/design/Block.md", "ut_project/docs/spec/verification/Block.md"
  ],
  "seed": 7,
  "target": "tests/test_block.py::test_stall",
  "related": [],
  "controls": ["tests/test_block.py::test_idle"],
  "scope": "TOP.Block_top.Block",
  "clock": "clk",
  "cycle": 4,
  "signal": "response",
  "witness": "pending"
}
```

Use exact node IDs and a single top scope with recorded input/output directions. `cycle` is a zero-based observed rising edge. An optional integer `cursor` must equal the measured timestamp of that edge. Select a one-bit input clock, one-bit output and a distinct internal bit. Include every other failing node in `related` and at least one passing control. The default probe tests a spurious or missing output with an expected internal state reversal.

```sh
ucagent run ./source --root ./jobs --dut Block --single --app rca:trial --app toffee-ut
```

The workflow requires `waveforms=true` for both runs. If the full run lacks a recording, acquire a new full run, then repeat the targeted selection and WaveInfo. Earlier runs remain in place.

The task stages a fresh testbench without previous results or build products. The registered recipe defaults to Verilator and one build job. Set `jobs` in `trial.json` to select between 1 and 32 build jobs for both the original and the candidates. The agent uses UTProject inspection, BuildToffeeDUT, a full RunToffee followed by the exact targeted selection, then a WaveInfo window with `at_time`. ToffeeUT verifies the current build and runtime, seed, package identity, phases, first assertion, registered waveform and selected cursor. Overlapping nodes must agree on full and targeted outcomes and rising-edge traces. Self-tests can expose regressions but cannot supply a target or control. Supported evidence requires digital recordings with explicit port directions and an unambiguous DUT instance. A successfully recorded failing assertion is a valid observation.

Merge these optional fields into `trial.json` using real signal names, recording times and requirements. List include files in both `headers` and `files`. With `stimulus` and `cursor` the workspace provides `window.json` for the exact target selection and WaveInfo query.

```json
{
  "cursor": 9,
  "stimulus": ["reset", "valid", "ready"],
  "protocol": {
    "witness_policy": "restore",
    "additional_pins": ["response_ok"],
    "protected": [{"signal": "response_ok", "cycle": 2, "phase": "post_edge", "value": 1}],
    "allow_extension": true,
    "focused": true,
    "clear_guard": false
  }
}
```

- `restore` requires an internal bit reversal at the failing edge. `preserve` requires that bit to remain unchanged. `contrast` only compares and cannot support a repair.
- `protected` preserves normal behavior at zero-based rising edges, using `pre_edge` or `post_edge`. Register additional single-bit signals in `additional_pins`. Missing samples block acceptance.
- `allow_extension` permits a longer test after recovery. Input and other output signatures still cover the original prefix edge by edge. `focused` limits the targeted selection to the target and controls. The full suite still covers all related failures. Registered full-only timeout and missing-key diagnostics remain separate. Changes retain uncertainty.
- `clear_guard` requires protected behavior. It permits inserting one clear inside an existing non-reset condition in the witness register's rising-edge block. Tests, clocks, resets and pass criteria stay fixed.

For a whole-suite waveform comparison, add `"survey": {}` to `trial.json`. Optionally set `"survey": {"reset":"reset", "qualifiers":{"payload":"payload_valid"}}` with actual names. Each native full-run case needs its own recording. The report separates static recordings, changed input signatures, output changes confined to active-high reset or invalid payloads, and other differences. Qualifiers aid diagnosis only. They cannot erase a raw mismatch. The extra verification cost grows with the number and length of traces.

### Distinguish response events from payload bits

By default `signal` is the response event bit. A settled transition from 1 to 0 can indicate a lost response. For a payload bit such as an exception flag, register the associated output valid pin in `survey.qualifiers` before the run. Merge these fields into `trial.json` with actual signal names.

```json
{
  "signal": "response_error",
  "survey": {"qualifiers": {"response_error": "response_valid"}}
}
```

The original valid pin must be high after the target edge. The checker adds it to the sampling window and compares the settled values at each edge. A payload difference with both valid pins low appears in `payload.inactive`. Suppressing valid drops a response. Other active payload changes and uncertain qualification retain uncertainty. Independent `protected` obligations stay binding. The payload rule and `handshake` describe separate obligations and cannot apply to the same target.

With a survey, `first_failures` distinguishes location changes from changed failure details at the same location. Both block local support. Inactive payload classification also retains the original non-target differences.

## Freeze, intervene and challenge

Set `BASE`, `PLAN`, `A`, `B` and `CHALLENGE` to the actual successful task directories as they become available. The handoff command checks public artifacts and exports files only. It never launches jobs or executes model-generated commands.

```sh
python -m rca.handoff "$BASE" ./planning
ucagent run ./planning --root ./jobs --dut Block --multi --app rca:propose
python -m rca.handoff "$BASE" ./variants --proposal "$PLAN"
ucagent run ./variants/A --root ./jobs --dut Block --single --app rca:trial --app toffee-ut
ucagent run ./variants/B --root ./jobs --dut Block --single --app rca:trial --app toffee-ut
python -m rca.handoff "$BASE" ./comparison --proposal "$PLAN" --after "$A" "$B"
ucagent run ./comparison --root ./jobs --dut Block --multi --app rca:challenge
python -m rca.handoff "$BASE" ./final --proposal "$PLAN" --after "$A" "$B" --challenge "$CHALLENGE"
```

When the independent specification requires the settled output to reflect the immediately preceding valid/ready handshake, add `--handshake valid ready` to the **first** handoff using the exact signal names. The provider samples the pins before every rising edge. The choice is frozen and reused. The final `transactions` table shows transfer counts, responses and unfulfilled cycles for each variant. Remaining extra responses, missing responses or unknown samples prevent local support. Without it, changes outside the target cycle receive conservative treatment.

The first proposal stage records two distinct hypotheses, exact assignment sites, opposite internal forecasts, predicted effects on other failures and falsifiers. The next stage gives each editor a separate view of the original and the frozen plan. Each submits a single statement. By default only a simple assignment to the selected signal or witness is eligible. Expressions use existing names and bitwise operators on up to ten Boolean inputs. The checker rejects constants, equivalent rewrites, feedback and removed functional dependencies in this subset. The export produces `A.patch`, `B.patch` and two independent inputs. Review the patches as experiments.

The final handoff rechecks the original and both builds, proposal, exact input bytes, comparison and independent critiques. It writes `closure.json`. Input drift invalidates the contrast. New failures block support. Changed first failures, controls or other outputs retain uncertainty. Apparent recovery with the wrong witness or lost responses can expose masking. Both reviewers must independently support the explanation with requirement citations before even local mechanism support is recorded. No result authorizes an engineering release.

To relate evidence to prior reports, add `--group "$GROUP" --mapping report-nodes.json` to the final handoff. Use a completed group task. Each report ID maps to a measured failing node or `null`. Two aliases of the same node receive one physical observation. A divergent effect calls for re-examination. Matching effects alone cannot prove a shared cause. The original group is never rewritten.

## Audit an archived study under Master

`rca:audit` consumes a neutral per-item ledger. Reconcile the source artifacts and export at the producer and retain the SHA-256 of `archive.json` independently. Set `MANIFEST_SHA256` to that digest. After success, set `AUDIT` to the task directory and use a separately retained digest of `rca_output/summary.json` for `SUMMARY_SHA256`.

```sh
ucagent run ./ledger --root ./jobs --dut Archive --multi --app rca:audit \
  --override runtime_options.rca_archive_sha256="$MANIFEST_SHA256"
ucagent tasks --root ./jobs
python -m rca.replay "$AUDIT" --kind audit --expect "$SUMMARY_SHA256" --output ./audit/verified.json
```

In `archive.json` use `format` equal to `rca-ledger-v1`, the source digest in `anchor`, 1 or 3 in `rounds` and a list of DUTs in `units`. Map each `round/DUT` in `batches` to the digest of `records/<SHA256>.json`. Each batch carries source identities, three ballots per claim, citation states, gaps, evidence actions, paired reassessments, a group partition and family assignments. See [Manifest and Batch](../src/rca/ledger.py) for the exact fields and [synthetic examples](../tests/test_ledger.py).

The checker derives quorum, triggers, reassessments and scope decisions from records, rejecting missing batches, duplicate assignments and mismatches. Skipped comparisons and citation gaps remain visible. This verifies the supplied decision evidence. Source-specific formats and original attestations remain with their producer. Execution identity, original simulation authenticity and resource use need separate evidence.

## Replay and stability

```sh
python -m rca.replay "$ANALYSIS" --kind analyze --rounds 1 --output ./audit/analysis.json
python -m rca.replay "$REVIEW" --rounds 1 --output ./audit/review.json
python -m rca.replay "$BASE" --kind trial --expect "$SUMMARY_SHA256"
python -m rca.replay ./series.json --kind history --rounds 3 --expect "$SERIES_SHA256"
```

The replay kind is the workflow name and defaults to `review`. Pin a previously retained summary hash with `--expect` when external integrity matters. Otherwise replay checks internal consistency. Native evidence needs the original runtime, recordings and build artifacts. Replay does not authenticate the identity of a model or a human.

The ordinary review runs one panel. The three-panel option creates nine isolated opinions on identical input bytes. It compares changed axes and the Jaccard overlap of supported axes for each pair. An empty union has no score.

For an external historical study, first validate it with the producer and retain an independent digest of this neutral export. `history` requires that digest. Each round uses the same source identities and family-to-section assignments. Claim IDs are local to a round. Replace the placeholder digest below with 64 lowercase hex digits.

```json
{
  "format": "rca-series-v1",
  "rounds": [{
    "number": 1,
    "sections": {"D1": {"source": "SOURCE_SHA256", "claims": {"1": "rtl", "2": "open"}}},
    "families": {"F1": {"D1": ["1", "2"]}}
  }]
}
```

Supply one or three ordered rounds. Labels are `rtl`, `test`, `open` or `refuted`. A section or family is RTL-positive if any mapped claim has that label. The report preserves missing families and unallocated claims, rejects duplicate ownership and compares positive sections and families separately. This recomputes the exported statistics only.
