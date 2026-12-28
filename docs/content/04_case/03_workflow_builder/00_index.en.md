
# Workflow Builder Documentation Center

Workflow Builder turns requirements and sample inputs into a standalone UCAgent workflow. It is useful when a team has an established process and acceptance criteria to share with others.

To **generate or maintain a workflow**, use Workflow Builder in the repository. To **process new inputs with the generated workflow**, use the Makefile and configuration in the delivered directory. Run each set of commands in its own directory.

![Workflow Builder Actual Runtime Interface](resource/workflow_builder_running.png)

## Documentation Sections

| Section | Target Audience | Main Content |
| --- | --- | --- |
| [QuickStart](01_quickstart/00_overview.md) | First-time users | Complete generation, evaluation, incremental repair, and console approval using a DOCX workflow case |
| [Usage](02_usage/00_overview.md) | Daily users and project leads | Input/output conventions, full commands, approvals, version management, and collaboration prompts |
| [Develop](03_develop/00_overview.md) | Workflow Builder developers | The 24 build stages, tools, Checkers, guides, evaluation and incremental maintenance, the console, regression tests, and extending generated workflows |
| [Q&A and Experience](04_q_and_experience/00_overview.md) | Operators troubleshooting or maintaining workflows | Common problems, how to confirm and fix them, and design lessons |
| `resource/` | Documentation maintainers | Workspace, TUI, evaluation, incremental, and console screenshots |

## Recommended Reading Path

Start with the [QuickStart Overview](01_quickstart/00_overview.md) to set up your environment and run through building, evaluating, approving changes, and applying incremental updates. For day-to-day operation, read the [Usage Overview](02_usage/00_overview.md) and its input/output conventions. If you plan to modify the generator, tool contracts, or Checkers, begin with the [Developer Documentation Overview](03_develop/00_overview.md) instead of guessing Builder rules from a single generated artifact.

If a run keeps failing, stalls with no file changes, or repeatedly compacts context, look up the symptoms in [Q&A & Experience](04_q_and_experience/00_overview.md) first. From there, decide whether to keep monitoring, take over the current stage, or adjust Workflow Builder—don't patch UCAgent's core source code just because a business artifact has errors.

## Three Types of Workflows

1. **Build Workflow**: Reads `<business_root_dir>/input/guide.md` and `test_input/`, generating the business workflow in `<business_root_dir>/workspace/workflow/`. The entry point is `make WS=... run`.
2. **Evaluation Workflow**: `make WS=... run_eval` reviews the tools, Checkers, workflow configurations, and environment in sequence and writes reports to `eval/` in the workspace. Full execution of a business workflow uses a separate [runtime evaluation](01_quickstart/02_evaluate_workflow.md#running-evaluation) target.
3. **Incremental Workflow**: Reads approved findings and suggestions, stages the fixes in a candidate directory, deploys them with version backups, and runs deterministic checks on the deployed `workflow/`. The entry point is `make WS=... run_inc`.

Use the Workflow Build and Evaluation Console to review evaluations and approvals, build designs, incremental reports, and version history. `make WS=... eval-ui` listens on `127.0.0.1:8765` by default.

## Directory Hierarchy Terminology

This document uses `~/work/UCAgent` as the source directory and `~/work/ucagent_tasks/docx` as the example business root. Adjust these paths for your environment and verify the source, Python, and workspace settings in `setup.py`.

This document uses the following fixed terminology:

- **Workflow Builder Directory**: `examples/workflow_builder/` in the source checkout. Its Makefile starts build, evaluation, and incremental runs.
- **Business Root Directory**: For example `~/work/ucagent_tasks/docx/`, containing `input/` and `workspace/`.
- **Build Workspace**: The `workspace/` under the business root directory, which is the location where UCAgent build, evaluation, and incremental processes run.
- **Generated Workflow Root Directory**: The `workflow/` under the build workspace, which is the independent workflow delivered to the business user.
- **Business Execution Target**: `input/<TARGET>/` inside the generated workflow—not to be confused with the `input/` directory in the build workspace.

![Common Structure of Business Directory](resource/business_directory_structure.png)

## Environment Entry

For first-time use, run:

```bash
cd ~/work/UCAgent/examples/workflow_builder
export UCAGENT_HOME="$HOME/work/UCAgent"
make configure
make configure-check
```

Settings are saved to `.workflow_builder/local.mk`, which is machine-local and git-ignored. You can still override defaults on the command line:

```bash
make WS="$HOME/work/ucagent_tasks/docx/workspace" run
```

Never write agent credentials, model tokens, or other secrets into this configuration file; inject them through your current shell or a trusted secret manager.

## Documentation Maintenance Rules

- Keep commands in sync with current Makefile targets and remove deleted ones.
- Specify which directory each path example is relative to, avoiding an ambiguous standalone `workspace/`.
- Give screenshots alt text and context; never rely on images alone to convey critical steps.
- In Q&A entries, separate log-confirmed causes from unverified hypotheses.
- Document tools and Checkers by referencing real source entry points and explaining the core logic rather than just listing class names.
- Whenever workflow conventions change, check whether QuickStart, Usage, Develop, and Q&A need updates.
