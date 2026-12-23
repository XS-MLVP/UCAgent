
# RTL2Spec Documentation Generation

RTL2Spec is a separately installable UCAgent application in `ucagent/applications/RTL2Spec/`. It generates a Chinese design document, functional checkpoints, a test plan, and a quality report from either of two inputs: XiangShan Chisel/Scala source paired with RTL built at the same commit and configuration, or user-supplied Verilog/SystemVerilog.

## Choose a source

| Source | Workflow | Create configuration |
| --- | --- | --- |
| Generic RTL | `rtl2spec:generic-design-document` | `rtl2spec --init generic` |
| XiangShan source and matching RTL | `rtl2spec:xiangshan-design-document` | `rtl2spec --init xiangshan` |

Both documentation paths have four stages:

1. **Collect evidence**: Check inputs, generate or collect the RTL, and record the port list and input baseline.
2. **Write the document**: Use the template to describe module behavior, interfaces, and verification plans, marking unresolved questions as `OPEN-*`.
3. **Review against source**: Verify each behavior, source reference, and test plan entry against the source code, noting any discrepancies or evidence gaps.
4. **Finalize**: Check that document structure, evidence, and source references agree, and summarize the current deliverables (Mermaid diagrams stay inline in Markdown).

## Generate and check the documents

For development, install [matched development wheels](../01_start/00_installation.md#local-wheels) and run the validation command below. For standalone installation, use Python 3.11+ and `UCAgent>=2.6.0,<4.0.0` in the same virtual environment. FM-Agent is optional for document generation.

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent --validate-plugin rtl2spec
```

1. In a new task directory, run one of the initialization commands above to create `rtl2spec.yaml` (existing files are not overwritten).
2. Prepare the inputs for that template and verify `rtl2spec.workspace`, `module`, `output`, and the model backend. Relative workspace paths resolve from the YAML directory. Because the generic template reads `generic-spec-workspace/inputs/GenericBlock/` and uses Codex by default, install and authorize Codex—or switch to a configured backend—before starting.
3. Run `rtl2spec --config rtl2spec.yaml`. Each new task gets a `task-N@<DUT>@rtl2spec@<workflow>/` directory under the input root. Look for results in its `outputs/` subdirectory. To resume an unfinished task without FM-Agent, set `rtl2spec.workspace` in the original YAML to the numbered directory and repeat the command. Keep the module, workflow and output unchanged. Any existing evidence must match the current inputs.
4. In the output directory, compare `evidence/ports.md` against the RTL ports. For the generic example, review `GenericBlock_design_document_zh.md` and `GenericBlock_document_quality_review.md`. Inspect the status and impact of every `OPEN-*` item, then check `validation.json` for the final validation result.

By default, the workflow also exports the design document and specifications to `<module>_Doc/` in the workspace. If a later run tries to write changed content to an existing filename there, it triggers `Document target conflict`. Keep the old directory and prepare inputs in a fresh workspace, or set `rtl2spec.export_docs: false` when you only want the new run's outputs.

In Web Master Launch, choose `rtl2spec:generic-design-document` and select the module's RTL, dependencies and `rtl2spec.json` if present. You can also keep the `inputs/<DUT>/` layout. If you tag a **Main RTL** file, it must declare the selected top module. For the `-fmagent` workflow, set `fmagent.enabled: true` in the configuration selected under **Config Path**. Use the dedicated CLI for XiangShan to preserve the Git checkout and its submodules.

See the [RTL2Spec README](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md) for input preparation, the GenericBlock and Sbuffer examples, optional FM-Agent setup, and output paths. Document acceptance confirms only that the text aligns with source evidence; you still need human review of design intent, plus separate simulation, SVA compilation, or formal verification to validate hardware behavior.

For an optional unit testing handoff, [install and check](../01_start/00_installation.md) the ToffeeUT dependencies first and confirm that `picker` and your simulator (`verilator` by default) are on `PATH`. Set `toffee_ut.enabled: true` in the launch YAML and point `toffee_ut.workspace` to a fresh directory (default `verification/`) separate from inputs and outputs. Once documentation completes, RTL2Spec prepares and launches an independent [ToffeeUT workflow](toffee_ut/ut.md). By default, check the results under `verification/task-N@<DUT>@toffee-ut@ut/`. Choose [Formal](formal.md) separately for formal verification.

For extending the application, see [Plugin Development and Release](../03_develop/09_plugins.md).
