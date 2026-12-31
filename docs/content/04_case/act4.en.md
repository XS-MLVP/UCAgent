
# ACT4 Architecture Tests

ACT4 requires a separate installation. It generates and reviews RISC-V ACT4 test assets, or prepares XiangShan Kunminghu V3 whole-core delivery bundles. See [Choose an Application](applications.md) for other applications.

## Choose a workflow

| Workflow | Use it for | Entry |
| --- | --- | --- |
| `privileged-suite-generation` | Scenario tests with state sequences, traps, or privilege; also unprivileged tests that need traps. | `act4-run`, 18 stages |
| `unprivileged-suite-generation` | Table-driven instruction tests without traps, generated or completed from the ISA plan. | `act4-run`, 15 stages |
| `xiangshan-v3-handoff` | Select and adapt whole-core ACT assets for a XiangShan module (such as `Vector` or `LSU`). | direct `ucagent`, 7 stages |

Choose between the first two workflows based on whether the tests need traps or irregular state sequences, rather than by extension name. The XiangShan entry needs no ACT suite name up front and targets whole-core SimTop integration—use a dedicated module-level testbench when testing standalone CSR, MMU, or LSU units. See the [application guide](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/README.md) for details.

## Sstc example

You need Python 3.11+, Git, the `codex` CLI, and model authorization. Run the commands below from the UCAgent repository root. The example YAML sets `workspace: ../../../../output/act4-Sstc` relative to the configuration file. This selects `output/act4-Sstc/` in the repository as the run root.

```bash
python3 -m pip install .
python3 -m pip install ./ucagent/applications/ACT4
ucagent --validate-plugin act4
act4-run ucagent/applications/ACT4/examples/generation.yaml --print-command
```

`--validate-plugin` lists `act4` and its three workflows. `--print-command` only checks the settings. Before the first launch, it shows `<task-directory>` without allocating a task ID. In the JSON `command` array, confirm that `--application` is followed by `act4:privileged-suite-generation` and `--output` by `act4_assets`, then start the run:

```bash
act4-run ucagent/applications/ACT4/examples/generation.yaml
```

For a table-driven task, copy the YAML, switch `workflow` to `unprivileged-suite-generation`, and pick the exact `suite` name from the Test Suite catalog in the application guide. Replace the Sstc description in `target_context` with your suite's scope and assumptions, and point to a fresh workspace. If you move the YAML file, update its relative paths and rerun `--print-command` before launching.

## Check results and recover from failures

The first launch creates a numbered task under the run root. The launcher prints its directory as `configuration.workspace`, for example `output/act4-Sstc/task-1@Sstc@act4@privileged-suite-generation/`. In a second terminal at the repository root, query the run root. The returned `workspace` points to the same task:

```bash
act4-status output/act4-Sstc
```

- **Check progress**: Watch `completed`, `total`, and `stage`. By default, execution pauses after three consecutive stalled rounds; check `current_blocker` and the stage logs to see why.
- **Verify delivery**: Once `process` is `stopped` and `all_completed` is `true`, open `act4_assets/` inside the `workspace` returned by `act4-status`. Check `final.md`, `changes.patch`, and `Sstc-expert-review.zip`. Extract the archive, run `sha256sum -c SHA256SUMS` inside it, and compare the report against the validation records as described in `README.md`. In `final.md`, **Expert review focus** identifies the first file to inspect, relevant ISA Manual passages and suggested DUT checks for each PR. **Mutation testing** compares the baseline and each PR under the same fault. `[TO FILL]` means expert review is pending.
- **Resume**: For preflight errors, check `suite`, configuration fields, overlapping directories, and symlinks. After an interruption, verify that the previous process has exited and rerun with the same workspace and configuration—keep `.ucagent` and omit `--no-history`. Start a fresh workspace only when changing targets or policies.

See [generation and review](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/docs/generation.md) and the [agent guide](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/docs/agent-run.md).

## XiangShan route

Once installation and model authorization are ready, launch `ucagent` directly. For this `Vector` example, put any local assets in `ACT4_SOURCE`. An empty directory works if you have no local inputs. Skip the generation YAML, `act4-run`, and `act4-status` for this workflow.

```bash
ACT4_WORKSPACE="$PWD/output/xiangshan-Vector"
ACT4_SOURCE="$PWD/inputs/xiangshan-Vector"
mkdir -p "$ACT4_SOURCE"
ucagent "$ACT4_WORKSPACE" Vector --source "$ACT4_SOURCE" \
  --application act4:xiangshan-v3-handoff --output act4_xiangshan \
  --backend codex --mcp-server-no-file-tools --loop --exit-on-completion
```

The first launch copies the inputs into a numbered task directory, for example `$ACT4_WORKSPACE/task-1@Vector@act4@xiangshan-v3-handoff/`. To resume, replace `"$ACT4_WORKSPACE"` in the command with the actual task directory and omit `--source "$ACT4_SOURCE"`. When done, inspect `final.md`, `delivery/`, and `Vector-kunminghu-v3.tar.gz` in `act4_xiangshan/` inside that task directory.

This workflow targets a Kunminghu V3 single-hart SimTop whole-core environment. Without a matching `emu`, a `built_not_run` status means the assets compiled cleanly but have not been simulated yet—run them on a matching emulator to verify whole-core execution. See the [XiangShan handoff guide](https://github.com/XS-MLVP/UCAgent/blob/main/ucagent/applications/ACT4/docs/xiangshan.md) for resource versions and delivery criteria.
