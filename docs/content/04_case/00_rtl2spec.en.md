
# RTL2Spec Documentation Generation

RTL2Spec is an optional UCAgent application. It accepts existing Verilog/SystemVerilog or generates RTL from XiangShan Chisel/Scala sources at a specified commit and configuration. It produces two Chinese documents: a design specification explaining how the module behaves, and a verification plan that refers to those behaviors by ID. They share the same evidence and quality report.

The workflow has four stages:

1. **Capture evidence**: Capture the supplied RTL or generate the target XiangShan RTL. Record the source baseline and exact ports.
2. **Draft the documents**: Once evidence is available, create missing drafts from templates without overwriting existing edits. Fill in the design specification, verification plan, and quality report; record unresolved claims as `OPEN-*`.
3. **Review against source**: Check each documented behavior against the implementation and the corresponding checks in the verification plan.
4. **Validate and package**: Check the documents, evidence, and references together and publish the expert review archive.

The `generic` and `xiangshan` templates use FM-Agent to prepare module specifications before evidence capture by default. Set `fmagent.enabled: false` to run without FM-Agent. The separate `xiangshan-fmagent-analysis` workflow analyzes module hierarchy and ports after evidence capture. Optional Skills help identify interface transactions and derive checks; the same acceptance criteria apply without them.

RTL2Spec requires Python 3.11+ and UCAgent `>=2.0.0,<3.0.0`. Install UCAgent first, then install the application from the repository root in the same Python environment. FM-Agent is optional for documentation generation:

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent --validate-plugin rtl2spec
```

Use `rtl2spec --init generic` or `rtl2spec --init xiangshan` to write a task YAML. Prepare the inputs and edit the configuration, then run `rtl2spec --config rtl2spec.yaml`.

See the [RTL2Spec README](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md) for input preparation, the GenericBlock and Sbuffer examples, optional FM-Agent setup, and output paths. Document acceptance still calls for human review of design intent; it does not establish successful simulation, SVA compilation, or formal proof. For an optional unit testing handoff, set `toffee_ut.enabled: true` in the launch YAML. RTL2Spec prepares and starts the independent `toffee-ut:ut` workflow. Select `formal:formal` separately for formal verification.

For extending the application, see [Plugin Development and Release](../03_develop/09_plugins.md).
