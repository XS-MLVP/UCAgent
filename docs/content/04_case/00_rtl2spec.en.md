
# RTL2Spec Documentation Generation

RTL2Spec is an optional UCAgent application. It accepts existing Verilog/SystemVerilog or generates RTL from XiangShan Chisel/Scala sources at a specified commit and configuration. It produces two Chinese documents: a design specification explaining how the module behaves, and a verification plan that refers to those behaviors by ID. They share the same evidence and quality report.

Document generation has five main stages:

1. **Capture evidence**: Capture the supplied RTL or generate the target XiangShan RTL. Record the source baseline and exact ports.
2. **Build the model**: Describe features, behaviors, verification targets, and coverage goals in DVSpec. Generate the verification plan and trace index from the model.
3. **Write the design specification**: Explain functionality, interfaces, and timing using the evidence. Fill in the quality report and record unresolved claims as `OPEN-*`.
4. **Review against source**: Check each documented behavior against the implementation and the corresponding checks in the verification plan.
5. **Validate and package**: Check the model, documents, evidence, and references together and publish the expert review archive.

The `generic` and `xiangshan` templates use FM-Agent to prepare module specifications before evidence capture by default. Set `fmagent.enabled: false` to run without FM-Agent. The separate `xiangshan-fmagent-analysis` workflow analyzes module hierarchy and ports after evidence capture. Optional Skills help identify interface transactions and derive checks; the same acceptance criteria apply without them.

## Installation and launch

Use Python 3.11+ and Git. Activate a [virtual environment](../01_start/00_installation.md) and choose one method. The core package does not bundle RTL2Spec.

**pip**: No local checkout is required. Replace both instances of `REF` with the same branch or commit containing DVSpec to install matching core and application versions:

```bash
python -m pip install 'UCAgent @ git+https://github.com/XS-MLVP/UCAgent.git@REF' 'ucagent-rtl2spec @ git+https://github.com/XS-MLVP/UCAgent.git@REF#subdirectory=ucagent/applications/RTL2Spec'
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

See the [RTL2Spec README](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RTL2Spec/README.md) for input preparation, the GenericBlock and Sbuffer examples, optional FM-Agent setup, and output paths. Document acceptance still calls for human review of design intent; it does not establish successful simulation, SVA compilation, or formal proof.

## First step in verification

A verification application can call `rtl2spec.launch.generate_documents("rtl2spec.yaml")` first. On success, it reads the design specification, verification plan, DVSpec model, and trace index from the returned directory, which defaults to `<workspace>/<DUT>_Doc/`. RTL2Spec stops after delivery. The caller checks the DUT and configuration, then generates and runs tests.

For extending the application, see [Plugin Development and Release](../03_develop/09_plugins.md).
