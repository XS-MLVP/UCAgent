
# Formal Verification

Formal (`formal:formal`) verifies RTL properties using SVA and FormalMC; choose `toffee-ut:ut` when you want simulation-based unit tests. See [Choose an application](applications.md) and [Install and check the environment](../01_start/00_installation.md).

## 1. Setup

- **Input**: Supply `<DUT>.v` or `<DUT>.sv` with all dependencies. The top module name must match the filename stem and use ANSI port declarations. Include a separate `README.md` describing the expected behavior if available. The CLI copies `<DUT>_Doc/` to `<DUT>/Doc/` when present.
- **ROM initialization files**: When creating a task with `ucagent run SOURCE`, use filenames for `$readmemh` and `$readmemb` that resolve uniquely inside the original RTL tree. For example, if the directory containing `Adder.sv` also contains `logic/rom.hex`, write `$readmemh("logic/rom.hex", rom)`. Paths that resolve only from the task’s `formal_test/tests/` directory fail during preparation. In Web Launch, preserve the directory structure and label ROM files **Other Source**.
- **Dependencies**: Source mode discovers Formal automatically. For development outside the checkout, install [matched development wheels](../01_start/00_installation.md#local-wheels). The standalone package requires Python ≥ 3.11 and `UCAgent>=2.6.0,<4.0.0`.

```bash
python -m pip install ./ucagent/applications/Formal
ucagent plugin validate formal
```

Actual formal proofs require Huada Empyrean `FormalMC` on `PATH` with an active license; neither the Python package nor the Docker image includes it.

## 2. Verify Adder Properties

Run from the repository root:

```bash
make formal_Adder
```

This prepares `workspace/task-N@Adder@formal@formal/` from `examples/Formal/Adder` and opens the TUI; enter `loop` to begin. Adder's `sum` is intentionally one bit too narrow, so expect a counterexample to diagnose. For your own DUT, run:

```bash
ucagent run /path/to/Adder --root ./formal-workspace --app formal --ui tui
```

## 3. Checkpoints

Each new run gets a numbered task directory under the selected root. The default output is `formal_test`. Use `--output` to choose another task-relative directory. The workflow tracks state in `formal_test/.formal_records.yaml` and renders documents, SV, and TCL files from it. At each step, the agent runs `Check` to verify results, logs a stage journal, and advances with `Complete`. Handle any separate counterexample tests or static analysis files as directed by the active stage.

1. **Basic info**: Populate `basic_info` to generate `02_{DUT}_basic_info.md`. Keep `FG-API` and `FG-COVERAGE` in the spec, and fill `sva_body` for each checkpoint (CK).
2. **Script and log**: Run FormalMC. Make sure `avis.log` yields parseable results with zero blackboxes; defer `FALSE` outcomes to the next analysis step.
3. **Environment analysis**: Document `TRIVIALLY_TRUE` cases with `<TT>` and `FALSE` or failed Cover cases with `<FA>`; resolve any `ENV_PENDING` issues and rerun. Passing this stage generates `07_{DUT}_env_analysis.md`.
4. **Coverage and summary**: Bring Nets COI to ≥ 90% by adding assertions guided by `tests/avis/fanin.rep`, then fill `summary` to generate `05_{DUT}_formal_summary.md`.

## 4. Results and Limits

Start by inspecting `formal_test/.formal_records.yaml` inside your workspace (`workspace/task-N@Adder@formal@formal/` for the Make target, or `formal-workspace/task-N@Adder@formal@formal/` for the custom command above).

- Cross-check the specification, environment analysis, and summary in documents `01`, `02`, `03`, `05`, and `07` alongside the YAML records. Check `04_{DUT}_bug_report.md` if an `RTL_BUG` was confirmed; otherwise `bugs: []` stays empty and no bug report is needed.
- Review the generated `{DUT}_checker.sv`, `{DUT}_wrapper.sv`, `{DUT}_formal.tcl`, `avis.log`, and `avis/fanin.rep` under `formal_test/tests/`.

Keep these boundaries in mind when reading results: `TRUE` holds only for the exact RTL, parameters, and `assume` constraints used in the run, whereas `TRIVIALLY_TRUE` signals vacuity or over-constraining and does not count as a pass. Log a `FALSE` result as an RTL defect only after ruling out environment or property mistakes. Finally, COI ≥ 90% measures structural cone-of-influence coverage, which is distinct from functional coverage.

## 5. Failure Handling

- **Missing command or load failure**: Confirm UCAgent and Formal share the same Python environment; in source mode, run `python -m ucagent` from the repository root.
- **A dependency reports `cannot resolve`**: Check the reference at the reported file and line. Supply the missing file or remove conflicting copies. If an included file or ROM image in the task changes, rerun the proof.
- **Rendering fails or module header missing**: Check the top-level file, module name, and ANSI ports. If a record is incorrect, fix `.formal_records.yaml` and rerun `Check`.
- **FormalMC fails, times out, or blackboxes are nonzero**: Check `PATH`, license availability, and whether the script includes every RTL file. Missing tool results indicate an environment problem, not an `RTL_BUG`.
- **Unclear TRIVIALLY_TRUE or FALSE**: Use `guide_doc/env_analysis.md` together with the counterexample, assumptions, and independent spec to pinpoint the cause. If COI is below 90%, add assertions covering the missed signals.

See the [Formal application guide](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/Formal/README.md), [workflow configuration](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/Formal/src/formal/workflows/formal.yaml), and [examples and artifacts](https://github.com/XS-MLVP/UCAgent/blob/main/examples/Formal/README.md) for all stages, fields, and rules.
