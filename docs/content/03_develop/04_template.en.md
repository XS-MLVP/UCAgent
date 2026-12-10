
# Template Files and Generated Artifacts

Templates and `guide_doc` are inputs to stage tasks. They instruct the Agent on what to generate, the format to use, and which conditions the `Checker` will verify; they themselves are not test results and cannot replace the `Checker` or test evidence.

## Relevant Directories in the Workspace

Using `output/` as the workspace and the default unit testing project `ut_project/` as an example:

```text
output/
├── <DUT>/                  # DUT source code, README, and input materials
├── guide_doc/              # Runtime-copied guidance documents
├── ut_project/             # Toffee verification project
│   ├── docs/               # Design and verification specs, Bug cases, and delivery summary
│   ├── dut/                # Native Picker DUT
│   ├── env/                # DUT environment
│   ├── tests/              # pytest/Toffee cases
│   └── results/            # Reports and evidence from managed runs
└── .ucagent/               # Runtime configuration snapshots, history, and state
```

The `--output` flag can change the directory name of `ut_project/`. The stages, templates, and Checkers of the selected workflow determine its artifacts.

## Differences Between guide_doc and Templates

### guide_doc

Files in `guide_doc/` are runtime reference materials, typically sourced from the selected workflow plugin or a custom `--guide-doc-path`. A stage can declare required files via `reference_files`; before the `Complete` state is reached, the stage's reference files and output files must satisfy the gate. A `--guide-doc-path` directory supplies the base document set (the last directory takes effect); file arguments append by filename. Plugin documents are composed with that set under the configured copy policy.

`guide_doc` should clearly specify:

- The objective of the current stage, available inputs, and allowed write paths;
- The complete format, field order, tags, and evidence requirements of the artifacts;
- A complete reference example from title to end;
- How to check inputs, fix artifacts, and re-call `Check` upon failure.

Runtime paths are always relative to the workspace. When referencing a file in a prompt, use a workspace path such as `guide_doc/ut_environment.md`.

### Generation Templates

Templates are initial files copied or rendered into the workspace. The selected workflow supplies its template directory; custom templates can use `--template-dir`, and existing targets can be overwritten using `--template-overwrite`. Template override configuration is passed via `--template-cfg-override <yaml>`; it handles only template variables and does not alter the stage `Checker`'s judgment rules.

## Common Artifacts

In a unit test project, specs are in `docs/spec/`, reviews are in `docs/reviews/`, and per-case bug reports are in `docs/bugs/`. Existing Toffee projects may organize environments and tests under `testbenches/<DUT>/`. `RunToffee` writes reports, coverage, and available waveforms to `results/<run-id>/`. See [Unit Testing: Simulators and Run Results](../02_usage/15_simulators.md).

## How to Add a Custom guide_doc

Create files in the workflow directory, for example:

```text
MyWorkflow/
├── guide_doc/
│   └── project_analysis_guide.md
└── config.yaml
```

Declare it in the stage:

```yaml
stage:
  - name: analyze_project
    desc: "Analyze project"
    reference_files:
      - "guide_doc/project_analysis_guide.md"
    output_files:
      - "{OUT}/{DUT}_analysis.md"
    task:
      - "Read guide_doc/project_analysis_guide.md"
      - "Write analysis results to {OUT}/{DUT}_analysis.md"
```

Paths in stage configuration are relative to the workspace; template variables such as `{DUT}` and `{OUT}` are replaced after configuration parsing. If a referenced file does not exist, is not read, or an output file is not generated, the stage check will fail and return the paths that need fixing.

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
