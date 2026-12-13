
# Template Files and Generated Artifacts

Templates and `guide_doc` are inputs to stage tasks. They instruct the Agent on what to generate, the format to use, and which conditions the `Checker` will verify; they themselves are not test results and cannot replace the `Checker` or test evidence.

## Relevant Directories in the Workspace

With `output/` as the workspace, `ut_project/` is the default project for `toffee-ut:ut`. This tree shows typical directories after setup and execution:

```text
output/
├── <DUT>/                  # DUT source code, README, and input materials
├── guide_doc/              # Runtime-copied guidance documents
├── ut_project/             # Toffee verification project
│   ├── docs/               # Design and verification specs, Bug cases, and delivery summary
│   ├── dut/                # Native Picker DUT
│   ├── env/                # DUT environment
│   ├── tests/              # pytest/Toffee cases
│   └── results/            # Reports and evidence from managed RunToffee runs
└── .ucagent/               # Runtime configuration snapshots, history, and state
```

Use `--output` to choose the workflow artifact directory under the workspace. The selected workflow and task determine which files are created. Existing projects retain their registered layout.

## Differences Between guide_doc and Templates

### guide_doc

Files in `guide_doc/` are runtime references contributed by active applications and plugins or supplied through `--guide-doc-path`. The last directory argument supplies the base document set, and file arguments join it by filename. Plugin documents are merged according to the [document copy policies](09_plugins.md#guide-doc-copy-policies). A stage uses `reference_files` to declare files to read through `ReadTextFile`.

`guide_doc` should clearly specify:

- The objective of the current stage, available inputs, and allowed write paths;
- The complete format, field order, tags, and evidence requirements of the artifacts;
- A complete reference example from title to end;
- How to check inputs, fix artifacts, and re-call `Check` upon failure.

Runtime paths are always relative to the workspace. When referencing a file in a prompt, use a workspace path such as `guide_doc/ut_environment.md`.

### Generation Templates

A workflow that declares a workspace template renders filenames and text content at startup. A custom workflow can set `template: report` and use `--template-dir ./templates`; the renderer looks for `./templates/report/`. If an application workflow declares its own template directory, `--template-dir` cannot redirect it to a different one.

Rendering is skipped by default when the destination directory already exists. `--template-overwrite` renders it again. With `template_target`, only files supplied by the template are overwritten. Without a target, the renderer uses the template directory's name and replaces the entire destination directory. Pass a YAML mapping to `--template-cfg-override <yaml-file>` to override values for file rendering. Stage configuration and Checker rules are unaffected.

The `toffee-ut:ut` workflow declares `template: null`. For a new project, `UTProject(action="scaffold")` uses Toffee to initialize the layout and adds the application's specification templates and runner settings. It preserves existing project files.

## Common Artifacts

Unit testing projects keep specifications in `docs/spec/design/` and `docs/spec/verification/`, per-case bug, reproduction, and candidate-fix records in `docs/bugs/`, and artifacts such as coverage reviews in `docs/reviews/`. An existing Toffee project can organize environments and tests under `testbenches/<testbench>/` as registered in `workspace.json`; the testbench name need not match the DUT name. `RunToffee` writes new reports, coverage data, and available waveforms to `results/<run-id>/`. See [Unit Testing: Simulators and Run Results](../02_usage/15_simulators.md).

## How to Add a Custom guide_doc

Create files in the workflow directory, for example:

```text
MyWorkflow/
├── guide_doc/
│   └── project_analysis_guide.md
└── config.yaml
```

This framework-only example defines the stage directly in `config.yaml`:

```yaml
applications: []
stage:
  - name: analyze_project
    desc: "Analyze project"
    reference_files:
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{DUT}_analysis.md"
    task:
      - "Use ReadTextFile to read guide_doc/project_analysis_guide.md"
      - "Write analysis results to {OUT}/{DUT}_analysis.md"
```

With project inputs in `MyWorkflow/workspace/Calculator/`, run this from `MyWorkflow/`:

```bash
ucagent ./workspace Calculator --config ./config.yaml --guide-doc-path ./guide_doc
```

Stage paths are relative to the workspace, and variables such as `{DUT}` and `{OUT}` are rendered during configuration resolution. The stage check reports matched references without a recorded read and output patterns that match no files. Confirm that the guide was copied into the workspace: an unmatched `reference_files` pattern does not fail the check.

## Tips for Writing Templates

1. Define the structure the machine needs to check first, then add explanatory text. Field names, heading levels, and tags must be unique and stable.
2. Show the true end state in a complete example; do not provide only fragments and let the Agent infer missing sections.
3. Clearly specify when optional branches are used, avoiding normal results like "no bugs" or "no coverage data" being mistakenly written as failures.
4. Templates describe only the current contract. When formats change, update `guide_doc`, task prompts, `Checker`, skill assets, and tests in sync.
5. Do not place API keys, access tokens, or other secrets in templates; runtime snapshots should only store non-sensitive configurations.

## MiniWorkflow Example

The minimal runnable example is located in the repository's [`examples/MiniWorkflow`](https://github.com/XS-MLVP/UCAgent/tree/main/examples/MiniWorkflow). It includes:

- `guide_doc/`: stage reference documents;
- `mini.yaml`: definition of two stages, tools, and `Checker`;
- `my_tools.py` and `my_checkers.py`: extended implementations;
- `Makefile`: prepares `output/` and launches UCAgent.

Read [Custom Development Quick Start](01_quick_start.md) first, then run the [Mini Example](08_mini_example.md). For modifying tools or `Checker`, refer to [Customizing Tools](05_customize.md) and [Checkers](07_checkers.md) respectively.
