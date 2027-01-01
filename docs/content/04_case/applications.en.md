
# Choose an application by task

Pick an application based on the deliverable you need, then follow its guide to choose a workflow. You can run different workflows against the same source files independently—for example, generating design docs in one task and running verification tests in another.

| Goal | Inputs | Start here |
| --- | --- | --- |
| Test a real DUT or take over tests and failures | RTL and independent requirements, an existing Toffee project or a CASE | [ToffeeUT unit verification](toffee_ut/overview.md) |
| Generate a UVM testbench, run regressions, and target coverage gaps | RTL, design specification, and VCS or Verilator | [UniUVM functional verification](uniuvm.md) |
| Check SVA properties and inspect counterexamples | Standalone RTL, clocks, reset and environment constraints | [Formal verification](formal.md) |
| Derive interfaces, behavior and a verification plan | Generic RTL or XiangShan sources with matching RTL | [RTL2Spec documentation](00_rtl2spec.md) |
| Review an RTL allegation independently | `case.json` and the declared text evidence | [RCA v1 review](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RCA/README.en.md) |
| Investigate, compare reports and test RTL interventions | `analysis.json`, reports and sources, optional `trial.json` | [RCA investigation and replay](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/RCA/docs/workflows.en.md) |
| Implement a module or compare performance, power, area and timing | Unit requirements and specifications, or a target repository and brief | [DesignWithPPA optimization](design_with_ppa.md) |
| Generate RISC-V tests or prepare a XiangShan handoff | Test suite ID or target module, run configuration | [ACT4 architecture tests](act4.md) |

To turn your own requirements and sample inputs into a new workflow, check out [Workflow Builder](03_workflow_builder/00_index.md), a development example in the repository with its own [Make entry point](03_workflow_builder/01_quickstart/00_overview.md).

## Check availability

Verify the application in the Python environment you plan to run (using ToffeeUT as an example):

```bash
ucagent apps
ucagent plugin validate toffee-ut
```

The first command lists installed application IDs. Replace `toffee-ut` in the second command with your target ID to inspect its `default_workflow` and available `workflows`. ToffeeUT ships with the framework wheel; the other applications require the source tree or a separate install. Before launching, verify model access and prepare the external tools listed in your application guide.

## Select a workflow for one task

When launching directly, `ucagent run <SOURCE> --app toffee-ut` picks the application's default workflow, while `ucagent run <SOURCE> --app toffee-ut:ut` selects it explicitly. Replace the angle-bracket placeholders with your path and DUT name; `{WORKSPACE}`, `{DUT}`, and `{OUT}` inside configuration files expand automatically at runtime.

Passing an explicit workflow overrides the default. To feed outputs from one workflow into another, check the downstream workflow's expected inputs and follow [workflow handoff](../02_usage/12_workflow_handoff.md). To pick up where an interrupted run left off, [resume the original task](../02_usage/00_lifecycle.md).
