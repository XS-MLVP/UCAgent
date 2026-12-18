
# RTL2Spec Documentation Generation

RTL2Spec is an optional UCAgent application. It accepts existing Verilog/SystemVerilog or generates RTL from XiangShan Chisel/Scala sources at a specified commit and configuration. It produces two Chinese documents: a design specification explaining how the module behaves, and a verification plan that refers to those behaviors by ID. They share the same evidence and quality report.

The workflow has four stages:

1. **Capture evidence**: Capture the supplied RTL or generate the target XiangShan RTL. Record the source baseline and exact ports.
2. **Draft the documents**: Once evidence is available, create missing drafts from templates without overwriting existing edits. Fill in the design specification, verification plan, and quality report; record unresolved claims as `OPEN-*`.
3. **Review against source**: Check each documented behavior against the implementation and the corresponding checks in the verification plan.
4. **Validate and package**: Check the documents, evidence, and references together and publish the expert review archive.

The `generic` and `xiangshan` templates use FM-Agent to prepare module specifications before evidence capture by default. Set `fmagent.enabled: false` to run without FM-Agent. The separate `xiangshan-fmagent-analysis` workflow analyzes module hierarchy and ports after evidence capture. Optional Skills help identify interface transactions and derive checks; the same acceptance criteria apply without them.

## Installation and launch

Use Python 3.11+ and Git. Activate a [virtual environment](../01_start/00_installation.md) and choose one method. The core package does not bundle RTL2Spec.

**pip**: No local checkout is required. Install a standalone wheel with `python -m pip install ./ucagent_rtl2spec-*.whl`, or install directly from the official repository:

```bash
python -m pip install 'UCAgent==2.4.4' 'ucagent-rtl2spec @ git+https://github.com/XS-MLVP/UCAgent.git@main#subdirectory=ucagent/applications/RTL2Spec'
```

**Source**: Install both projects in editable mode from the UCAgent repository root.

```bash
python -m pip install -e . -e ./ucagent/applications/RTL2Spec
```

For either method, check the application and create a configuration in a separate task directory without starting a model:

```bash
ucagent --validate-plugin rtl2spec
rtl2spec --init generic
```

Put generic RTL in `generic-spec-workspace/inputs/<module>/` and set `rtl2spec.module` and the backend in `rtl2spec.yaml`. For XiangShan, use `rtl2spec --init xiangshan` instead and prepare the project. Once FM-Agent is ready or explicitly disabled, run `rtl2spec --config rtl2spec.yaml`.

See the [RTL2Spec README](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md) for input preparation, the GenericBlock and Sbuffer examples, optional FM-Agent setup, and output paths. Document acceptance still calls for human review of design intent; it does not establish successful simulation, SVA compilation, or formal proof. For an optional unit testing handoff, set `toffee_ut.enabled: true` in the launch YAML. RTL2Spec prepares and starts the independent `toffee-ut:ut` workflow. Select `formal:formal` separately for formal verification.

For extending the application, see [Plugin Development and Release](../03_develop/09_plugins.md).
