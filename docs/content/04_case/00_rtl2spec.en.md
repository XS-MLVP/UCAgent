
# RTL2Spec Documentation Generation

RTL2Spec is an optional UCAgent application. It accepts existing Verilog/SystemVerilog or generates RTL from XiangShan Chisel/Scala sources at a specified commit and configuration. It produces two Chinese documents: a design specification explaining how the module behaves, and a verification plan that refers to those behaviors by ID. They share the same evidence and quality report.

The workflow has four stages:

1. **Capture evidence**: Capture the supplied RTL or generate the target XiangShan RTL. Record the source baseline and exact ports.
2. **Draft the documents**: Once evidence is available, create missing drafts from templates without overwriting existing edits. Fill in the design specification, verification plan, and quality report; record unresolved claims as `OPEN-*`.
3. **Review against source**: Check each documented behavior against the implementation and the corresponding checks in the verification plan.
4. **Validate and package**: Check the documents, evidence, and references together and publish the expert review archive.

Enabling FMAgent adds a module-specification preparation stage before these four. Optional Skills help identify interface transactions and derive checks; the same acceptance criteria apply without them.

To begin, install UCAgent, then install the plugin from the repository root directory:

```bash
python -m pip install ./ucagent/applications/RTL2Spec
ucagent --validate-plugin rtl2spec
```

Complete input preparation, Sbuffer execution examples, output paths, and environment requirements are centrally maintained in the [RTL2Spec README](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md). After document acceptance passes, human review of design intent is still required; it does not represent SVA compilation or formal proof success.

For extending the plugin, refer to [Plugin Development and Release](../03_develop/09_plugins.md).
