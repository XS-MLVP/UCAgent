
# RTL2Spec Documentation Generation

RTL2Spec is a separately installable UCAgent application in `ucagent/applications/RTL2Spec/`. It produces a Chinese design document, functional checkpoints, a test plan, and a quality report from either XiangShan Chisel/Scala source and RTL generated at the same commit and configuration, or user-supplied Verilog/SystemVerilog.

The default documentation workflow has four stages:

1. **Collect evidence**: Check the inputs, generate or capture RTL, and record the ports and input baseline.
2. **Write the document**: Use the template to describe module behavior, interfaces, and verification plans. Record unresolved questions as `OPEN-*`.
3. **Review against source**: Check each behavior, source reference, and test plan entry against the source, and record findings and evidence gaps.
4. **Finalize**: Check that the document structure, evidence, and references agree, and record the current deliverables. Mermaid diagrams stay in Markdown.

RTL2Spec requires Python 3.11+ and UCAgent `>=2.0.0,<3.0.0`. Install UCAgent first, then install the application from the repository root in the same Python environment. FM-Agent is optional for documentation generation:

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent --validate-plugin rtl2spec
```

Use `rtl2spec --init generic` or `rtl2spec --init xiangshan` to write a task YAML. Prepare the inputs and edit the configuration, then run `rtl2spec --config rtl2spec.yaml`.

See the [RTL2Spec README](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md) for input preparation, the GenericBlock and Sbuffer examples, optional FM-Agent setup, and output paths. Document acceptance still calls for human review of design intent; it does not establish successful simulation, SVA compilation, or formal proof. For an optional unit testing handoff, set `toffee_ut.enabled: true` in the launch YAML. RTL2Spec prepares and starts the independent `toffee-ut:ut` workflow. Select `formal:formal` separately for formal verification.

For extending the application, see [Plugin Development and Release](../03_develop/09_plugins.md).
