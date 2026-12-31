
# UCAgent User Guide

Use this guide to run tasks with existing applications. Choose an application for your goal, then prepare the project files and tools it needs. You can monitor progress, add instructions and find the resulting files and reports in the task workspace.

## Where should I start?

- **New to UCAgent?** [Install UCAgent and connect a large language model](01_start/00_installation.md). The [quick start](01_start/first_verification.md) uses the built-in ToffeeUT application for a unit verification task. It supplies the input files and shows how to [check the report](01_start/first_verification.md#read-delivery).
- **Have a specific goal?** [Choose an application](04_case/applications.md) and check its inputs, tools and launch instructions. You can start with your own project.
- **Returning to a task?** Open the [original workspace](02_usage/15_workspaces.md), find the task and [resume it](02_usage/00_lifecycle.md).

## Run and manage tasks

| What you need to do | Where to start |
| --- | --- |
| Decide how to start | [Choose a run mode](01_start/01_modes_overview.md) · [Submit a request in plain language](02_usage/13_global_agent.md) · [Connect an external agent](01_start/03_mcp_mode.md) |
| Check progress, add instructions or resume interrupted work | [Task lifecycle](02_usage/00_lifecycle.md) · [Terminal UI](02_usage/04_tui.md) · [Human intervention](02_usage/02_assit.md) |
| Pass results to another task or process several projects | [Workflow handoff](02_usage/12_workflow_handoff.md) · [Concurrent runs](04_case/01_multirun.md) · [Batch runs](04_case/02_batchrun.md) |
| Manage projects and execution environments | [Start Web Master](01_start/04_master_mode.md) · [Deploy a cluster](02_usage/11_docker_swarm.md) |
| Look up an option or available tool | [CLI options](02_usage/03_option.md) · [Tools](03_develop/06_tool_list.md) |
| Investigate a missing reply, stalled task or failed check | [Troubleshoot by symptom](02_usage/14_troubleshooting.md) · [FAQ](02_usage/05_faq.md) |

## Application guides

- Design and documentation: [Document a design from source](04_case/00_rtl2spec.md) · [Implement and optimize a design](04_case/design_with_ppa.md)
- [ToffeeUT unit verification](04_case/toffee_ut/overview.md): [Verify your circuit](01_start/02_normal_mode.md) · [Take over a project](04_case/toffee_ut/adopt.md) · [Check the delivery report](01_start/06_summary.md) · [Investigate a failure](04_case/toffee_ut/failures.md)
- [UniUVM functional verification](04_case/uniuvm.md) · Plan tests, generate a UVM testbench, run regressions, and target coverage gaps.
- Other tests and analysis: [Formal verification](04_case/formal.md) · [RISC-V architecture tests](04_case/act4.md)

See [Discover UCAgent](01_start/05_architecture.md) for how the platform, applications and workflows fit together. To define your own workflow, open the [Developer Guide](03_develop/00_index.md).
