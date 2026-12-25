
# Input Contract

By default, the user maintains the source `input/` directory next to `WS`. At the start of a build, evaluation, or incremental run, the Makefile copies it to `input/` inside the build workspace. The copy overwrites matching files but leaves files that were removed from the source. Rebuild in a fresh workspace after deleting or renaming source inputs.

## Required Structure

```text
<business-root>/
└── input/
    ├── guide.md
    └── test_input/
```

`guide.md` is the fixed requirements entry point. `test_input/` must be a directory and may contain multiple files and subdirectories. Include a minimal but complete business example. If inputs are stored elsewhere, set Make's `INPUT_DIR` to the directory containing these two entries.

## Contents of guide.md

1. Workflow objectives and explicitly excluded actions.
2. Paths, formats, required or optional status, and constraints for each user input.
3. Paths, formats, and acceptance criteria for each public output.
4. Expected stages, parameters, results, exceptions, and examples for tools.
5. Expected check objects, evidence, pass/fail conditions for the Checker.
6. Runtime environment, Python dependencies, and system dependencies.
7. Requirements for user documentation and developer documentation.
8. Whether independent evaluation workflows, incremental workflows, and a knowledge base directory are required.

Requirements should not ask users to prepare testbenches, configs, Checker code, or tool source code upfront—the workflow generates those capabilities. Instead, provide business code, descriptions, verification criteria, sample assets, and domain knowledge.

## test_input Design

Keep the sample small enough for repeated tests. Match file names, extensions and subdirectories to the expected layout under `input/<TARGET>/`. For optional files, specify what happens when they are missing so the generated Checkers do not treat them as required.

`<TARGET>` names one input directory in the generated workflow. Its Makefile requires a nonempty name containing only ASCII letters, digits and underscores. For example, put the files in `input/docx_demo/` and run `make check_input TARGET=docx_demo` from the generated project. Using `docx-demo` triggers `unsafe or empty TARGET`.

Binary assets should be small, publicly shareable files; text should use UTF-8. Do not include tokens, private certificates, customer data, oversized media, or links that require external network access to resolve.

## res Knowledge Base

Evaluation and incremental maintenance use domain knowledge from `res/` in the build workspace. Initialization creates `res/common.json` and a JSON file for each evaluation type. Shared domain rules, tool limitations, or organizational standards can go in `res/common.json`. The user maintains these files; the evaluation and incremental Agents read them. The build requirements and examples still belong in the source `input/guide.md` and `input/test_input/`.

## Input Changes

Editing `guide.md` mid-build creates mismatches across the requirements manifest, implementation plan, and generated specs. For major changes, stop the run, save any needed reports, and rebuild in a clean workspace. Once the workflow is generated, handle minor fixes through user suggestions and the incremental workflow.

## Input Self-Check

```bash
BUSINESS_ROOT="$HOME/work/ucagent_tasks/docx"
test -f "$BUSINESS_ROOT/input/guide.md"
test -d "$BUSINESS_ROOT/input/test_input"
find "$BUSINESS_ROOT/input" -type l -print
```

Avoid symlinks pointing outside the business root. Keep example paths in requirements relative to the business directory rather than hardcoding machine-specific absolute paths.

## Recommended Requirements Template

```markdown

# <Business Name> Workflow Requirements

## User Goals and Exclusions

## Input File Contract

## Public Output Contract

## Processing Stages and Data Flow

## Tool Requirements

## Checker and Acceptance Evidence

## Environment and Dependencies

## User Documentation and Developer Documentation

## Evaluation, Incremental, and Knowledge Base

```

For each file rule, specify the relative path, format version, encoding, top-level structure, required fields, size limits, and error handling. For directory inputs, specify recursion, allowed extensions, sort order, and empty-directory handling. For binary inputs, name the parsing library and explain how to handle corrupted files.

Tool requirements describe business capabilities rather than asking the user to write source code. Checker requirements should state what evidence determines pass or fail, not just "check results." The first stage of the parent workflow turns these into an implementation-level plan—any conservative assumptions must be logged as design decisions, never passed off as explicit user requirements.

Domain rules in `res/` should state their scope and source. The evaluation Agent may read them, never modify them to bias its own results. Once a run starts, record the revisions of `guide.md` and the sample tree; if inputs change mid-build, stop and choose between rebuilding or handling the change incrementally later.
