---
classoption:
  - fontset=none
CJKmainfont: Noto Serif CJK SC
CJKsansfont: Noto Sans CJK SC
---

# Workflow Builder Documentation Center

Workflow Builder generates a UCAgent sub-workflow from your requirements and sample inputs. The resulting workflow can run independently and can be checked, evaluated, and updated incrementally. The Builder and the generated business workflow each have a Makefile, configurations, and stages. They work in different directories, use different inputs and outputs, and write to different locations.

![Workflow Builder Actual Runtime Interface](resource/workflow_builder_running.png)

## Documentation Sections

| Section | Target Audience | Main Content |
| --- | --- | --- |
| [QuickStart](01_quickstart/00_overview.md) | First-time users | Complete generation, evaluation, incremental repair, and console approval using a DOCX workflow case |
| [Usage](02_usage/00_overview.md) | Daily users and project leads | Input/output contracts, full commands, approvals, version management, and collaboration prompts |
| [Develop](03_develop/00_overview.md) | Workflow Builder developers | The 24 build stages, tools, Checkers, guides, evaluation and incremental maintenance, the console, regression tests, and extending generated workflows |
| [Q&A and Experience](04_q_and_experience/00_overview.md) | Operators troubleshooting or maintaining workflows | Common problems, how to confirm and fix them, and design lessons |
| `resource/` | Documentation maintainers | Workspace, TUI, evaluation, incremental, and console screenshots |

## Recommended Reading Path

Start with the [QuickStart Overview](01_quickstart/00_overview.md). Set up the environment, build the example, evaluate it, approve changes, and run incremental maintenance. For ongoing operation, read the [Usage Overview](02_usage/00_overview.md) and its input and output contracts. If you need to change the generator, tool contracts, or Checkers, start with the [Developer Documentation Overview](03_develop/00_overview.md) rather than inferring the Builder's rules from a single generated artifact.

When processes fail continuously, show no artifact changes for extended periods, or exhibit repeated context compression, first locate the issue in [Q&A & Experience](04_q_and_experience/00_overview.md) based on the phenomenon, then decide whether to continue supervision, take over the current stage, or modify Workflow Builder. Do not directly modify the UCAgent core source code simply because a business artifact contains errors.

## Three Types of Workflows

1. **Build Workflow**: Reads `<business_root_dir>/input/guide.md` and `test_input/`, generating the business workflow in `<business_root_dir>/workspace/workflow/`. The entry point is `make WS=... run`.
2. **Evaluation Workflow**: `make WS=... run_eval` reviews the tools, Checkers, workflow configurations, and environment in sequence and writes reports to `eval/` in the workspace. Full execution of a business workflow uses a separate [runtime evaluation](01_quickstart/02_evaluate_workflow.md#running-evaluation) target.
3. **Incremental Workflow**: Reads approved findings and suggestions, stages the fixes in a candidate directory, deploys them with version backups, and runs deterministic checks on the deployed `workflow/`. The entry point is `make WS=... run_inc`.

Use the Workflow Build and Evaluation Console to review evaluations and approvals, build designs, incremental reports, and version history. `make WS=... eval-ui` listens on `127.0.0.1:8765` by default.

## Directory Hierarchy Terminology

This document uses `~/work/UCAgent` as the source directory and `~/work/ucagent_tasks/docx` as the case business root directory. Replace with actual paths as needed and confirm source, Python, and business workspace configurations in `setup.py`.

This document uses the following fixed terminology:

- **Workflow Builder Directory**: `examples/workflow_builder/` in the source checkout. Its Makefile starts build, evaluation, and incremental runs.
- **Business Root Directory**: For example `~/work/ucagent_tasks/docx/`, containing `input/` and `workspace/`.
- **Build Workspace**: The `workspace/` under the business root directory, which is the location where UCAgent build, evaluation, and incremental processes run.
- **Generated Workflow Root Directory**: The `workflow/` under the build workspace, which is the independent workflow delivered to the business user.
- **Business Execution Target**: `input/<TARGET>/` within the generated workflow, which must not be confused with the `input/` in the build workspace.

![Common Structure of Business Directory](resource/business_directory_structure.png)

## Environment Entry

For first-time use, run:

```bash
cd ~/work/UCAgent/examples/workflow_builder
export UCAGENT_HOME="$HOME/work/UCAgent"
python setup.py
make configure-check
```

Configuration is saved in `.workflow_builder/local.mk`, belonging only to the current machine and ignored by Git. Command-line arguments can still override defaults:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run
```

Agent credentials, model tokens, and other secrets must not be written to this configuration file; they should be injected via the current shell or a trusted secret management system.

## Documentation Maintenance Rules

- Commands must match current Makefile targets; do not record deleted targets.
- Path examples must specify the relative directory to avoid ambiguity like just `workspace/`.
- Screenshots must include alternative text and contextual explanations; the main text cannot rely solely on images to convey critical steps.
- Q&A must distinguish between "causes confirmed by logs" and "possible causes yet to be verified".
- Tool and Checker documentation must reference real source code entry points and explain core business logic, not just list class names.
- After modifying workflow contracts, check if QuickStart, Usage, Develop, and Q&A sections need updates.
