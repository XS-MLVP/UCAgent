# UniUVM Functional Verification

## 1. Overview

UniUVM is UnityChip's UVM solution for AI verification agents. It integrates verification planning, testbench generation, regression testing, and coverage-driven testing into UCAgent. Agents follow familiar UVM engineering practices and can reuse verification assets from your team.

**Start your review with two files.** In `testplan.yaml`, check which behaviors the tests verify, how they determine correctness, and which scenarios need coverage. In `testbench.yaml`, check which components drive and observe interfaces, how they connect to the DUT, and where the checks run. The agent uses these descriptions to implement the testbench and test cases.

### How the plan connects behaviors, scenarios, and cases

Consider a 32-bit unsigned adder. Once the inputs and combinational logic settle, `sum` must equal the low 32 bits of the mathematical sum. Ordinary addition and overflow follow the same rule, but they require different inputs. UniUVM records these concerns separately.

| Plan entry | Question | Adder example |
| --- | --- | --- |
| Expected behavior `dut_behaviors` | How should the DUT respond? | `sum = (a + b) mod 2^32` |
| Functional coverage `covergroups` | Which scenarios must occur? | Zero-extend both operands to 33 bits before adding them. Distinguish sums below, at, and above 2³². |
| Test cases `testpoints[].cases` | What stimulus should the test apply, and what should it check and when? | Apply `0xFFFF_FFFF` and `1`. Check `sum == 0` after the logic settles. |

A case can check several behaviors and hit multiple coverage bins. Several cases can also target the same behavior or bin. The following example uses the generator's [Adder reference plan](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/packages/ucuvmgen/examples/adder/testplan.yaml) to show how a case references both by ID. The original case title is in Chinese.

```yaml
- id: wrap_to_zero
  name: 加法回绕到零
  stimulus: Apply 0xFFFF_FFFF + 1.
  check: The scoreboard checks that sum is 0 after the logic settles.
  behavior_refs:
    - unsigned_add_modulo
  coverage_refs:
    - addition_cg.sum_range.at_limit
```

You can trace a requirement in either direction. To verify that a case checks the low 32 bits, look up the cases that reference `unsigned_add_modulo`. If `at_limit` has no hits, find the cases that reference `addition_cg.sum_range.at_limit` and check whether their inputs actually reached the boundary.

### A UVM testbench with structural constraints

`testbench.yaml` declares the component hierarchy, instances, and connections. The `ucuvmgen` generator validates the declarations and registers coverage groups and cases from the plan. The agent implements protocol behavior and checks in separate SystemVerilog files. The generator assembles these inputs into compilable UVM source code.

```text
+ - - - - - - - - - +
: testplan.yaml     : - - - - - - +
+ - - - - - - - - - +             v
+-------------------+       +-----------+     +---------------+
| testbench.yaml    |---+-->| ucuvmgen  |---->| UVM Testbench |
+-------------------+   |   +-----------+     +---------------+
+-------------------+   |
| SV fills          |---+
+-------------------+
```

In the [Adder reference testbench](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/packages/ucuvmgen/examples/adder/testbench.yaml), one active agent drives `a` and `b`. Its monitor samples both inputs and `sum`. The scoreboard checks the low 32 bits, while the coverage component classifies the full 33-bit sum. A new wraparound case can reuse the agent and addition sequence without changing the port connections.

## 2. Installation and environment setup

The examples use the `ucagent-uniuvm` distribution. The Python module and application ID are both `uniuvm`. The application requires `UCAgent>=2.10.0,<4.0.0`.

Run the commands below from the **UCAgent repository root** with Python 3.11 or later. If you already have a virtual environment, activate it and skip the first two lines.

If this environment still has the old `uniuvm` distribution installed, run `python -m pip uninstall uniuvm` before installing `ucagent-uniuvm`. Both distributions register the same plugin.

```bash
python3 -m venv .venv
source .venv/bin/activate
app=ucagent/applications/UniUVM
python -m pip install -e . -e "$app/packages/ucuvmgen" -e "$app"
ucagent plugin validate uniuvm
```

`ucuvmgen` includes the UVM 1.2 sources. After validating the plugin, check your model backend and simulator.

- **Model backend.** This guide uses OpenCode. Follow [Installation and environment checks](../01_start/00_installation.md) and confirm that OpenCode can get a response from the model.
- **Verilator.** Check that `verilator`, `verilator_coverage`, Make, and a C++ compiler are available in the current shell.
- **VCS.** If you use VCS, load its environment and check that `vcs` and `urg` are available and licensed.

Tested simulator versions are **Verilator 5.054** and **VCS W-2024.09-SP1**. These are reference versions. The minimum supported versions have not been established. For other Verilator releases, check `verilator --version` and verify support for `--timing`, `--coverage-expr`, and `--coverage-fsm` before running.

You need only one simulator. See section 6 if the tools require a setup script or custom executable paths.

## 3. Quick start

### Run Adder

The [workflow example](https://github.com/XS-MLVP/UCAgent/tree/main/ucagent/applications/UniUVM/examples/adder) contains only the specification and RTL inputs. The agent builds a new plan and testbench. Case names and counts may differ from the reference implementation in section 1.

```bash
export UCAGENT_UVM_SIMULATOR=verilator
ucagent run ucagent/applications/UniUVM/examples/adder \
  --dut Adder --app uniuvm --root ./output \
  --backend opencode --loop --ui tui
```

`--app uniuvm` selects the full `uniuvm:verify` workflow by default. `--ui tui` opens the terminal interface and `--loop` starts execution automatically. To review the plan before the agent builds the testbench, replace `--loop` with `--no-loop` and follow section 4.

UCAgent creates a numbered task directory under `output/`. In the Console, enter `task_status` to check progress or `current_tips` to see the current requirements. When the task finishes, open **`uvm_project/verification_report.md`** in that directory.

### Verify your own DUT

For a top-level module named `MyDut`, prepare a directory containing the design specification, RTL, and dependencies.

```text
MyDut/
├── README.md
└── rtl/
    ├── mydut.f
    ├── MyDut.sv
    └── ...
```

Use `README.md` to document the top-level module, compilation entry point, interface directions and timing, reset behavior, and pass criteria. Specify legal inputs and expected outputs at boundaries. See the [Adder specification](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/examples/adder/README.md) and [file list](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/examples/adder/rtl/adder.f) for examples.

```bash
ucagent run /path/to/MyDut --dut MyDut --app uniuvm \
  --root ./output --backend opencode --loop --ui tui
```

## 4. Verification workflow

```text
Plan  ───>  Sync  ───>  Run  ───>  Targeted  ───>  Report
```

### Plan · Review the verification plan

The agent records the expected behaviors, defines coverage groups, points, and bins, and organizes cases by verification objective. Plan checks flag invalid references and any behaviors or bins with no assigned cases. Compare the plan against an independent specification to catch missing requirements.

To review `testplan.yaml` before Sync, start with `--no-loop`. In the Console, enter `task_status` and find the index of `plan_cases`. If the index is `4`, run these commands in order.

```text
hmcheck_set 4 true
loop
```

Wait for the workflow to request approval, then review the plan. If it checks only the exact wraparound point, ask for a case just above the boundary.

```text
hmcheck_fail The plan needs a directed case with a sum above 2^32
loop Add 0xFFFF_FFFF + 2, check that sum equals 1, and verify the coverage bin reference
```

Review the changes. To approve and proceed, enter `hmcheck_pass_and_continue Wraparound cases reviewed`. See [Manual intervention and stage review](../02_usage/02_assit.md) for details.

### Sync · Review and synchronize the testbench

Start with `env.agents` in `testbench.yaml`. Each independent protocol endpoint has its own instance. Instances with the same protocol and role can share one `agent.yaml`. An instance that drives any protocol input, including `ready` or `grant`, uses `active` mode. An observer uses `passive` mode.

Next, review the connections in `tb.dut.ports` and the checks under `env.scoreboards`. The initial skeleton may have no port mappings yet. Later steps implement interfaces, transactions, drivers, and monitors, then complete the connections, scoreboard, coverage sampling, and test cases. Sync generates and compiles the complete source tree.

### Run · Check what actually ran

The agent compiles and runs cases according to `run.yaml`. If a case fails, it uses logs and waveforms to distinguish compilation, stimulus, sampling, and checking errors from unexpected DUT behavior. After a testbench fix, it repeats the case with the original seed. Suspected DUT defects and supporting evidence go in `bugs.yaml`.

### Targeted · Exercise coverage gaps

The agent uses `coverage_gaps.yaml` to find uncovered functional bins and code coverage points. It adds cases to the plan and implements them as needed, up to three rounds by default. The final regression check looks for results for every planned case and configured seed under the current sampling implementation. It reuses accumulated results when complete and runs the full regression otherwise. See `coverage_gap_review.yaml` for the remaining gaps.

### Report · Decide what to do next

The report summarizes the verification scope, testbench, case results, coverage, and defect evidence. If you find a missing requirement, save the current plan and report before revising the plan in the original task. Choose the earliest stage affected by your changes.

| Change | Where to resume |
| --- | --- |
| Add a case for existing behaviors and bins | `plan_cases` to recheck case assignments before synchronizing the testbench. |
| Change agents or connections after reviewing the plan | `sync_testbench` to recheck the architecture and downstream implementation. |
| Change only the case selection, seeds, or concurrency | `prepare_uvm_run` to keep the existing testbench implementation. |

After the previous execution exits, point `ucagent resume --path` at the **numbered task directory**. The example assumes the desired stage index is `4`. Substitute your own directory and the zero-based index from `task_status`, then confirm the stage in the terminal before proceeding.

```bash
ucagent resume --path ./output/task-1@Adder@uniuvm@verify \
  --from-stage 4 --backend opencode --no-loop --ui tui
```

Enter `current_tips` to confirm the requirements, then enter `loop`. After a YAML edit, the affected implementation and report update when the corresponding stages run again. See the [task lifecycle](../02_usage/00_lifecycle.md).

## 5. Project layout and key files

A typical `uvm_project/` directory looks like this. The hidden `.uniuvm/` directory contains both editable sources and generated previews.

```text
uvm_project/
├── testplan.yaml
├── testbench.yaml
├── run.yaml
├── .uniuvm/
│   ├── agents/
│   ├── fills/
│   └── preview/
├── tb/
│   └── filelist.f
├── runs/
│   └── 001/
│       ├── report.json
│       ├── build/
│       └── cases/
├── bugs.yaml
├── coverage_gap_review.yaml
└── verification_report.md
```

| Goal | Where to look |
| --- | --- |
| Change verification objectives and stimulus requirements | `testplan.yaml` |
| Change components, port mappings, or implementation paths | `testbench.yaml` |
| Edit reusable agents or testbench logic | Agent definitions and implementations in `.uniuvm/agents/` and SV files in `.uniuvm/fills/` |
| Inspect the structure of partially implemented components | `.uniuvm/preview/` |
| Read the complete testbench and compilation file list | `tb/` and `tb/filelist.f` |
| Investigate a particular run | `runs/<id>/report.json` and the logs and waveforms for that run |

Keep the plan, testbench description, and referenced agent and implementation files together in version control. The generator refreshes previews and `tb/`. Make persistent changes in the corresponding descriptions or implementation files.

## 6. Simulator and run configuration

For a new task, set `UCAGENT_UVM_SIMULATOR` to `verilator` or `vcs`. The default is `vcs`. An existing project's `simulator` setting in `run.yaml` takes precedence. The agent prepares this file during the workflow. Use the following example to review or adjust it.

```yaml
simulator: verilator
cases: all
seeds: [1]
jobs: auto
compile_timeout_seconds: 600
timeout_seconds: 60
```

| Field | Usage |
| --- | --- |
| `cases` | Use `all` for all planned cases or list existing case IDs, for example `[wrap_to_zero]`. |
| `seeds` | Run each selected case with every seed in the list. |
| `jobs` | `auto` considers available CPUs, task count, and `UCAGENT_UVM_MAX_JOBS`. A positive integer caps concurrency. Use `1` for serial execution. |
| `compile_timeout_seconds` | Time limit in seconds for one compilation. |
| `timeout_seconds` | Simulation time limit in seconds for each case and seed pair. |

For example, selecting two cases with `seeds: [1, 7, 42]` schedules six simulations. With `jobs: 2`, at most two run at once.

If VCS requires a setup script, change `simulator` to `vcs` in the example above and add this fragment. Replace the path with the actual location of a trusted script.

```yaml
environment:
  setup: ./scripts/vcs-env.sh
```

Relative paths resolve from the directory containing `run.yaml`. To specify tool locations directly, set `environment.executable` and `environment.coverage_executable`. After changing simulators, recompile and establish a new regression baseline. See the [run configuration reference](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/UniUVM/src/uniuvm/guide_doc/uvm-run.md) for advanced options.

## 7. Read the verification results

Start with the conclusion in `verification_report.md`, then check the evidence in order.

1. **Confirm the scope.** Compare the expected behaviors in the report with the specification. If a requirement is missing, add it to the plan even if every planned bin was hit.
2. **Verify execution.** Follow the case table to `runs/<id>/report.json` and check that the relevant cases and seeds ran. For compilation failures, inspect `build/compile.log` first. For a failing case, locate `sim.log` and `wave.vcd` by case ID, seed, and attempt number.
3. **Interpret coverage.** Review functional bins, code coverage, and assertion results separately. `N/A` means the simulator reported no coverage points for that metric. Resolve any database read or merge failures before assessing coverage goals.
4. **Review open issues.** Use the reproducing cases and waveforms in `bugs.yaml` to assess suspected defects. In `coverage_gap_review.yaml`, distinguish evidence-backed explanations from gaps that still need investigation.

For Adder, **exercising wraparound and checking its result require two pieces of evidence**. Use the 33-bit sum to confirm that the inputs reached 2³², then check that the scoreboard observed `sum` equal to `0` for the same transaction. A zero output alone would also count `0 + 0` as wraparound. If the case passes but the bin remains empty, check the sampling time and whether the coverage expression discarded the carry.
