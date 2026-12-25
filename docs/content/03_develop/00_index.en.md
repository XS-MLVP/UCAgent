
# UCAgent Developer Guide

Use this guide to develop workflows, applications and plugins for UCAgent. Define the work, output files and acceptance criteria for each stage. If existing tools meet your needs, start with workflow configuration and instructions. [Extend the tools or checkers](#extensions) when you need new capabilities.

## Write your first workflow

[Install UCAgent from source](../01_start/00_installation.md#path-b-source-installation) and [connect a model](../01_start/00_installation.md#3-configure-the-model-backend). The first example works with Markdown and needs no simulator.

1. [Write a single stage](01_quick_start.md). Have the agent read a project description, produce an analysis and check its length, section order and line breaks.
2. [Pass files between stages](08_mini_example.md). The repository's two-stage example uses the analysis as input for a second stage that writes a user guide.
3. [Configure your own workflow](03_workflow.md). Define inputs, outputs and stages, then put reusable formatting rules into [guides and templates](04_template.md).

## Where to extend UCAgent {#extensions}

| What you want to do | Development entry point |
| --- | --- |
| Give the model a new operation, such as querying an internal service | [Develop a tool](05_customize.md), define inputs and outputs and test both local and MCP calls |
| Reject incomplete or incorrect artifacts automatically | [Build a checker](07_checkers.md) with validation rules and actionable diagnostics |
| Reuse a method or script on demand | [Write a skill](../02_usage/08_skill.md) and specify resources and runtime requirements |
| Distribute a workflow or extension to other teams | [Package applications and plugins](09_plugins.md), declare dependencies and check registration |
| Generate a workflow from requirements and sample inputs | Use the [Workflow Builder documentation center](../04_case/03_workflow_builder/00_index.md) for generation, evaluation and incremental updates |

## Contribute to the framework

Read [Architecture](02_architecture.md) for stage progression and acceptance. To change multi-agent scheduling, authorization or recovery, see [Multi-agent architecture](12_multi_agent_architecture.md). For the website and PDFs, see [Documentation builds and contributions](13_documentation.md).

To run, resume or troubleshoot an existing task, use the [User Guide](../user.md).
