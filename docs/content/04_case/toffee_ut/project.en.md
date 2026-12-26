
# Inside a ToffeeUT verification project

When you inherit a directory, look for `workspace.json`—its parent directory is the **Toffee project**, which holds tests, specifications, and run results. Master allocates a **task workspace** for each new task. It holds the raw inputs, runtime guides, and task progress alongside the project. By default, the Toffee project lives at `ut_project/` inside the workspace.

## Find the task workspace {#workspace}

| How you started | Where to look |
| --- | --- |
| [Direct single launch](../../01_start/02_normal_mode.md) | The numbered directory allocated under the management root, e.g. `workspace/task-1@Adder@toffee-ut@ut/` |
| [Request in Global](../../01_start/first_verification.md) | Follow the task ID to the numbered Single or Super task directory under the project (the default example uses `workspace/task-1@Adder@toffee-ut@ut/`). |
| Web Master | Look up the directory in **Tasks**. `.ucagent/workspace.json` identifies the task and `ut_project/workspace.json` describes the Toffee project. |

Here is a single-mode Adder task. Right after preparing inputs, you may see only `Adder/`; initialization, builds, tests, and delivery fill in the rest:

```text
workspace/task-1@Adder@toffee-ut@ut/             # Task workspace
├── Adder/                   # RTL and independent requirements
├── guide_doc/               # Runtime guides for the agent
├── README.md                # Workspace entry point and key paths
├── .ucagent/                # Progress, history and runtime settings
└── ut_project/              # Toffee project
    ├── workspace.json       # Registered spec, environment and test paths
    ├── dut/Adder/           # Compiled DUT package
    ├── tests/               # Test directory in this example
    ├── docs/                # Specifications, CASEs, Report.md and machine summary
    └── results/             # Input inventory, build and simulation records
```

Older or custom projects may store tests outside `tests/`, so always check `workspace.json`. The agent reads `guide_doc/`, scripts read non-sensitive settings from `.ucagent/runtime_config.json`, and verification outputs live inside the Toffee project.

To resume an unfinished task, keep `.ucagent/` and the original `--output` flag and [reopen the original task](../../02_usage/00_lifecycle.md). If you are not sure which existing tests can be reused, [take inventory first](adopt.md).

## Resolve relative paths {#paths}

To resume an existing, stopped Adder task, substitute its actual task directory in this command.

`ucagent resume --path workspace/task-1@Adder@toffee-ut@ut --dut Adder --output ut_project`

| Where the path appears | Relative to | Example |
| --- | --- | --- |
| Workspace argument and `--config` in the shell | Launch directory | `workspace/task-1@Adder@toffee-ut@ut` is the workspace; `--dut Adder` is the DUT name. |
| `--output`, `ut_documents`, `ut_rtl_dirs`, and build recipe inputs | Task workspace | `Adder/README.md` points to the prepared requirements file. |
| File references in `workspace.json`, `run` in reports, and waveform paths | Toffee project | `results/<run-id>` sits under `ut_project/`. |

When launched with `--output .`, the workspace and Toffee project share the same root, so drop the `ut_project/` prefix from project-relative paths. If you used a custom directory name, substitute it for `ut_project/`.

## PDF specifications

For selected PDFs, make Poppler’s `pdftotext` available on the UCAgent host. Inspection uses `-layout -enc UTF-8` and stores text and page indexes under the project’s `results/documents/`. In `results/input_inventory.json`, `pdf_text` associates each original with workspace-relative `text` and `pages` paths. Inspection reuses a selected same-stem TXT in the same directory only if its contents match. Cite the PDF for requirements and use the text path for line mapping.

Check figures, formulas and layout manually. Image-only scans require OCR. If extraction is unavailable or the PDF is unreadable, select only the verified text version in `ut_documents`, restart and inspect again.

## Find files for a specific run {#run-files}

The workspace-root `README.md` lists the project, specifications, tests, issue reports and run artifacts. If the root README was supplied as input, scaffolding preserves it and does not insert generated navigation into source material. The project's `docs/Report.md` is the delivery entry point, and `docs/delivery-summary.json` stores its machine-readable summary. Projects often contain many runs. Follow the current run link in `docs/Report.md` or the `run` field in `docs/delivery-summary.json`; for intermediate results, use the run ID returned by `RunToffee` rather than guessing from file timestamps.

`results/<DUT>-runs.json` tracks the current full and targeted results. Each successful publication binds the receipt digest and case information. If the index is damaged, preserve the original results. Ask the operator to restore the matching index or rerun in a fresh workspace.

| What to verify | Where to look in the project |
| --- | --- |
| Inputs, specifications, and build | `results/input_inventory.json`, `docs/spec/`, and recipes/logs under `results/build-*/` |
| Which tests ran | `results/<run-id>/receipt.json` for inputs and selection; `cases.json` for exact node IDs and outcomes |
| Coverage and waveforms | The run's `manifest.json` lists coverage files, and `waveforms` in `cases.json` points to [per-test recordings](waveforms.md). |
| An interruption or error | `stdout.log`, `stderr.log`, and `junit.xml` in the same run; if only `attempt.json` exists with no receipt, check why it stopped first. |
| A registered failure | `docs/bugs/open/<full CASE directory name>/report.md`, matched to the original run and node |

To verify whether the delivery holds up, [check the delivery report](../../01_start/06_summary.md); to dig into an individual failure, see [From FAIL to CASE](failures.md).

## Review a failure from Global {#from-global}

Ask Global for the task ID, execution ID, and accepted report. **Check original evidence against the accepted snapshot, and use the task workspace when rerunning tests**—editing working files never alters the snapshot. See [check a delivery](../../01_start/first_verification.md#read-delivery) to inspect it.

For `task-1`, go to `~/ucagent-adder/workspace/task-1@Adder@toffee-ut@ut/` and verify that `ut_project/docs/bugs/open/` holds the CASE and its original run matches the accepted report. Check the execution mode selected by Global in the task details. The outer `~/ucagent-adder/workspace/` is the management root.

- **Independent review.** Follow [isolated debugging](bug_review.md) to prepare a handoff from the original task. Use the handoff as the source for a new task. The original run stays with its task.
- **In-place follow-up.** Stop the prepared Single UT instance and run [inventory](adopt.md), [reproduction](review.md) or [patching](fix.md) in that numbered directory. Follow-up work preserves the primary acceptance result.
- **Import a whole project.** Use the completed Super task directory as `SOURCE` for a Single UT under a new management root. In the new task only, move the copied `ut_project/dut/<DUT>` package aside and keep `ut_project/results/build-*/` for reference. Inventory the inputs, rebuild from source using the recorded recipe, and verify the local DUT package before rerunning tests. Obtain any missing recipe or sources first. Leave the original task intact.

See [Task Workspaces](../../02_usage/15_workspaces.md) for management roots and cleanup rules.
