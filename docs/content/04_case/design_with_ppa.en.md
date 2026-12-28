
# DesignWithPPA Design and Optimization

`design-with-ppa` verifies functional correctness first, then compares candidate implementations across performance, power, area, and timing (PPA numbers are pre-layout synthesis estimates). Pick a workflow based on your inputs:

| Scenario | Workflow | Prerequisite |
| --- | --- | --- |
| Design or refactor a unit from requirements | `unit-design-tdd` | Read-only `{DUT}/README.md` and `{DUT}/spec/` |
| Optimize or add one module in a Git repository | `repo-module-tdd` | Source repository `SOURCE_PATH`, separate workspace and task `README.md` |

## Installation and Environment

You need Python 3.11+, `UCAgent>=2.6.0,<4.0.0`, Picker, Verilator (including `verilator_coverage`), Yosys, and OpenSTA; the repository example also needs Git. Run these commands in a fresh virtual environment at the UCAgent repository root:

```bash
python3 -m pip install -e . 'vcdvcd>=2.3.5,<3'
ucagent --validate-plugin ./ucagent/applications/DesignWithPPA
command -v verilator
command -v verilator_coverage
```

Confirm that plugin validation passes and both `command -v` lookups print executable paths. Because the example Makefile loads the application directly from source via `plugin.search_paths`, also having `ucagent-design-with-ppa` installed causes the same ID to match two sources and fail with `ambiguous across installed and local sources`. If that happens, switch to a clean virtual environment with only the dependencies above.

Pick one of the two examples below and start at the repository root. Make defaults to OpenCode, so [configure the model](../01_start/00_installation.md#3-configure-the-model-backend) first. If startup reports `[miss]`, install the missing tools and recheck with `make check-deps` in the application directory.

## Design a matrix multiplier from requirements

This `unit-design-tdd` example comes with its own specification. The command enforces no regression in any of the four comparable metric categories:

```bash
cd ucagent/applications/DesignWithPPA
DESIGN_WITH_PPA_NO_REGRESSION_METRICS=performance,area,timing,power make run CASE=LowPrecisionMatMul2x2
```

1. In `output/workspace_LowPrecisionMatMul2x2_verilog/task-N@LowPrecisionMatMul2x2@design-with-ppa@unit-design-tdd/`, read `README.md` and `spec/` under `LowPrecisionMatMul2x2/`. The workflow builds a Python reference and test suite first, verifies the RTL, and then measures and optimizes PPA.
2. Open `uc_test_report/index.html` in the workspace and verify that both the reference model and final RTL pass the same full test suite while meeting the line coverage target.
3. Compare `design/<DUT>_ppa_dashboard.html` with `design/<DUT>_optimization_log.html` (where `<DUT>` is `LowPrecisionMatMul2x2`) to review per-round measurements and the chosen implementation.

If a test fails, start from `artifact` and `next_action` returned by `Check`, and ask the agent to pinpoint the first RTL mismatch with `InspectDesignWaveform`. If independent requirements show a bug in the Python reference, fix it and rebuild the baseline without relaxing any test assertions.

## Optimize a single module from a repository

This `repo-module-tdd` example creates a sample Git repository containing a byte incrementer and optimizes it inside an isolated copy:

```bash
cd ucagent/applications/DesignWithPPA
make prepare-repo-demo-source
make run-repo CASE=repo_byte_increment SOURCE_PATH="$PWD/output/repo_demo_source"
```

1. Check `source_snapshot/` inside `output/workspace_repo_byte_increment_repo/task-N@repo_byte_increment@design-with-ppa@repo-module-tdd/`. When pointing at your own repository, keep `SOURCE_PATH` and the workspace completely separate—neither directory may sit inside the other.
2. Confirm the task brief, PPA contract, reference implementation, and workload before locking the baseline; changing any of those four later requires a fresh workspace. Next, `module_test_cases` generates the pytest suite and freezes it once checks pass.
3. Open `design/repo/delivery/summary.md` to verify the source commit, baseline numbers, and delivered variant. Follow its links for round-by-round metrics, and compare `interface_changes.md` with `changes.patch` in the same directory. Keep in mind that only this single module was tested—review and integrate the patch into your repository separately.

A `failed_unmeasured` status means a measurement did not complete rather than a performance regression. Fix the issue using the `RunRepoValidation` diagnostics and rerun the measurement.

[Installation and more examples](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/DesignWithPPA/README.md) · [Repository module configuration and delivery](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/DesignWithPPA/docs/repo-module-tdd.md) · [All applications](applications.md)
