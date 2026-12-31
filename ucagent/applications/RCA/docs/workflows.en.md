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
|Do the same three roles agree when repeated?|Use `rca:review --override runtime_options.rca_rounds=3`.|
|Which reports could share a cause?|Use `rca:group` on indexed text or `rca:investigate` for additional evidence.|
|What did a real testbench observe?|Use `rca:trial` and preserve the measured baseline.|
|Can a change explain the observation?|Use `rca:propose`, two new trials, then `rca:challenge`.|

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

Use exact node IDs and a single top scope with recorded input/output directions. `cycle` is a zero-based observed rising edge. An optional integer `cursor` must equal the measured timestamp of that edge. Select a one-bit input clock, one-bit output and a distinct internal bit. Include every other failing node in `related` and at least one passing control. The supported probe class tests a spurious or missing output with an expected internal state reversal. Leave other causal models for engineering investigation.

```sh
ucagent run ./source --root ./jobs --dut Block --single --app rca:trial --app toffee-ut
```

The task stages a fresh testbench without previous results or build products. The registered recipe defaults to Verilator and one build job. Set `jobs` in `trial.json` to select between 1 and 32 build jobs for both the original and the candidates. The agent uses UTProject inspection, BuildToffeeDUT, a full RunToffee followed by the exact targeted selection, then a WaveInfo window with `at_time`. ToffeeUT verifies the current build and runtime, seed, package identity, phases, first assertion, registered waveform and selected cursor. Overlapping nodes must agree on full and targeted outcomes and rising-edge traces. Self-tests can expose regressions but cannot supply a target or control. Supported evidence requires digital recordings with explicit port directions and an unambiguous DUT instance. A successfully recorded failing assertion is a valid observation.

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

The first proposal stage records two distinct hypotheses, exact assignment sites, opposite internal forecasts, predicted effects on other failures and falsifiers. The next stage gives each editor a separate view of the original and the frozen plan. Each submits a single statement. Only a simple assignment to the selected signal or witness is eligible. Expressions use existing names and bitwise operators on up to ten Boolean inputs. The checker rejects constants, equivalent rewrites, feedback and removed functional dependencies in this subset. The export produces `A.patch`, `B.patch` and two independent inputs. Review the patches as experiments.

The final handoff rechecks the original and both builds, proposal, exact input bytes, comparison and independent critiques. It writes `closure.json`. Input drift invalidates the contrast. New failures block support. Changed first failures, controls or other outputs retain uncertainty. Apparent recovery with the wrong witness or lost responses can expose masking. Both reviewers must independently support the explanation with requirement citations before even local mechanism support is recorded. No result authorizes an engineering release.

To relate evidence to prior reports, add `--group "$GROUP" --mapping report-nodes.json` to the final handoff. Use a completed group task. Each report ID maps to a measured failing node or `null`. Two aliases of the same node receive one physical observation. A divergent effect calls for re-examination. Matching effects alone cannot prove a shared cause. The original group is never rewritten.

## Replay and stability

```sh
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
