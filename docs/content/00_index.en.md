
<div class="uc-home-hero" markdown="1">

<div class="uc-home-eyebrow">UCAGENT / DOCUMENTATION</div>

# UCAgent Documentation

UCAgent is an AI verification agent for digital circuit unit testing. It reads the DUT and verification requirements, generates documents, tests, and coverage models in stages, runs tests, and saves reports for review. The workflow validates artifacts and evidence against each stage's configured requirements. You can intervene manually or connect an external coding agent through MCP.

<div class="uc-home-actions" markdown="1">

[Start unit testing](./02_usage/13_global_agent.md){ .md-button .md-button--primary }
[Installation and prerequisites](./01_start/00_installation.md){ .md-button }

</div>
</div>

## Complete Your First Run

If you are new to UCAgent, start with unit testing:

<div class="uc-start-steps" markdown="1">

1. [Prerequisites and installation](./01_start/00_installation.md): install UCAgent, Picker, the simulator tools, and OpenCode.
2. [Global Agent](./02_usage/13_global_agent.md): start UCAgent, then request unit testing in one sentence.
3. If you already know the workspace and DUT, start the task directly in [normal mode](./01_start/02_normal_mode.md). See the [unit testing workflow guide (Chinese)](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ToffeeUT/docs/user-guide.md) for workflow selection and existing projects. For other entry points, see [run modes](./01_start/01_modes_overview.md) and [MCP integration](./01_start/03_mcp_mode.md).
4. [Results and workflow summary](./01_start/06_summary.md): understand the workspace and verification artifacts.

</div>

Read [Master mode](./01_start/04_master_mode.md) when you need to manage multiple tasks centrally.

## Responsibilities

- Picker uses the selected simulator to build a DUT package that Python can drive; UCAgent manages verification workflows and their artifacts.
- UCAgent does not define the DUT specification for you. Prepare the README, RTL, and other references first. A failed test must be checked against the specification to distinguish a test problem from a DUT defect.
- Run modes share workflows and Checkers, but use different model connections, process arrangements, and interaction interfaces.

## Documentation Map

### Getting Started

1. **[Prerequisites and installation](./01_start/00_installation.md)**: environment setup and preparation for model configuration.
2. **[Run modes](./01_start/01_modes_overview.md)**: normal and Master modes, backends, and interaction interfaces.
3. **[Normal mode](./01_start/02_normal_mode.md)**: prepare a DUT, configure a model, and run verification in the terminal.
4. **[MCP integration](./01_start/03_mcp_mode.md)**: connect an external coding agent using OpenCode as an example.
5. **[Master mode](./01_start/04_master_mode.md)**: manage multiple tasks through the web interface.
6. **[Tasks, workspaces, and workflows](./01_start/05_architecture.md)**: inputs, artifacts, and acceptance criteria.
7. **[Results and workflow summary](./01_start/06_summary.md)**: read results and review a completed run.

> Replace example values such as `<workspace>` and `<DUT>` in commands. In configuration files, `{WORKSPACE}`, `{DUT}`, and `{OUT}` are template variables. `{OUT}` is the selected workflow's output directory; the default unit testing workflow uses `ut_project`.

### User Guide

- **[Project Workspaces](./02_usage/15_workspaces.md)**: Choose independent project roots and use the same single/multi layouts from CLI and Web.

- **[Direct use](./02_usage/01_direct.md)**: run locally with the LangChain backend.
- **[Human–agent collaboration](./02_usage/02_assit.md)**: pause, inspect, repair, and resume verification.
- **[CLI options](./02_usage/03_option.md)**: command-line arguments and environment variables.
- **[TUI](./02_usage/04_tui.md)**: terminal interface and shortcuts.
- **[FAQ](./02_usage/05_faq.md)**: common questions.
- **[LLM Check and Refinement](./02_usage/06_llm_check.md)**: optional stage reviews and repair suggestions.
- **[Web Master guide](./02_usage/07_web_master.md)**: web interface reference.
- **[Simulators and run results](./02_usage/15_simulators.md)**: select a simulator and inspect run evidence.
- **[Docker Swarm deployment](./02_usage/11_docker_swarm.md)**: build a 2- or 3-node cluster and start Swarm Master Web.
- **[Skills](./02_usage/08_skill.md)**: optional task guidance and scripts.
- **[Graphical applications with Xpra](./02_usage/09_web_xpra.md)**: graphical applications in the browser.

### Development

- **[Overview](./03_develop/00_index.md)**: development learning path.
- **[Development quick start](./03_develop/01_quick_start.md)**: create a custom workflow.
- **[Architecture](./03_develop/02_architecture.md)**: components and execution.
- **[Workflow configuration](./03_develop/03_workflow.md)**: stages, configuration layers, and template variables.
- **[Templates and generated artifacts](./03_develop/04_template.md)**: runtime guidance and output files.
- **[Custom tools](./03_develop/05_customize.md)**: implement and register tools.
- **[Tool reference](./03_develop/06_tool_list.md)**: built-in tools.
- **[Waveform inspection and viewers](./03_develop/10_waveform_analysis.md)**: configure viewers and extend waveform analysis.
- **[Checkers](./03_develop/07_checkers.md)**: implement deterministic acceptance rules.
- **[Mini example](./03_develop/08_mini_example.md)**: a two-stage workflow for generating documentation.
- **[Plugin development and distribution](./03_develop/09_plugins.md)**: package and publish extensions.

### Examples

- **[RTL2Spec documentation generation](./04_case/00_rtl2spec.md)**: generate a design specification and verification plan from generic RTL or XiangShan source.
- **[Concurrent instances](./04_case/01_multirun.md)**: verify multiple DUTs concurrently.
- **[Batch execution](./04_case/02_batchrun.md)**: run a series of verification tasks.
- **[Workflow Builder](./04_case/03_workflow_builder/00_index.md)**: build, evaluate, and iterate on custom workflows.
