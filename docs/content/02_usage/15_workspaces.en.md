
# Project Workspaces

One management root stores Global, Single and Multi tasks together. Master and Global take the root as their workspace. Single and Super take their own task directories. Paths are relative to the launch directory by default.

```text
workspace/
  .ucagent/master_db/
  global/.ucagent/
  task-1@Adder@toffee-ut@ut/
    .ucagent/
    Adder/
    ut_project/
  task-2@AAA@toffee-ut@ut@CCC/
    .ucagent/
    ut_project/
```

Each task has its own execution lease, inputs, checkpoints and workflow outputs. Global stores its identity in `global/.ucagent/global.json` and its conversation alongside it. Single and Super store identity in their own `.ucagent/project.json`. One Master writes the database. Starting Master first lets it stay available after Global exits. Starting Global first creates a local Master if needed. Running `make as_master` then reports the existing URL. Use a fresh root for this layout.

Single and Super share one task sequence under the management root. Numbering starts at `task-1` without padding and continues as `task-2`, `task-20`, `task-1020`, and so on. The directory format is `task-<number>@<DUT>@<application-ID>@<workflow>[@<task-name>]`. The `@` delimiter preserves hyphens in names such as `toffee-ut`. Web, TUI and the filesystem show the same full directory name. APIs and Global commands use `task-N`.

Use `WORKSPACE` for all Make entry points. `init_Adder` allocates a task ID and prepares its inputs. `test_Adder` prepares and launches in one call. Each `test_Adder` creates a new task. To resume, set `CWD` to the full existing task directory and provide the required launch options again.

```bash
make as_master WORKSPACE=workspace
make test_Adder WORKSPACE=workspace
make test_multi_Adder WORKSPACE=workspace TASK_NAME=Adder
```

The example selects `examples/Adder` via `SRC` because this repository has multiple modules named Adder. For an unambiguous source, use `make multi MULTI_DUT=Adder MULTI_TASK_WORKFLOW=toffee-ut:ut MULTI_TASK_NAME=Adder` or `ucagent workspace Adder --agent-mode multi --application toffee-ut:ut --task-name Adder --tui`. Task names allow 1–80 ASCII letters, digits, underscores or hyphens. All-digit names and a leading `task-` are reserved. `--output` selects the workflow artifact directory.

Master discovers independently launched Single controllers directly under this root. Global can inspect them and control them on explicit request. They remain independent of Super scheduling and acceptance.

Single and Super IDs come from the same management-root sequence, so switching modes does not reuse an ID. Web and TUI use the task directory name as the task title.

Resume a Single task with `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--tui --loop'`. Resupply the original `DUT`, `APPLICATION`, `CFG`, `OUTPUT` and `BACKEND` as needed. `continue_Adder` uses current Make variables and does not read saved Web launch settings. `init_Adder` prepares a new numbered task without replacing another task's inputs.

For a new Single, pass the management root as the positional workspace and the DUT directory with `--source`. If the management root already contains a directory named after the DUT, that directory is used when `--source` is omitted. To resume, pass the existing task directory without a source. Make `test_*` and `init_*` invoke the same CLI launch path, with `--prepare-only` for initialization.

```bash
ucagent workspace Adder --source examples/Adder --application toffee-ut:ut --task-name smoke --tui --mcp-server
ucagent workspace Adder --source examples/Adder --application toffee-ut:ut --prepare-only
ucagent workspace Adder --source examples/Adder --application toffee-ut:ut --agent-mode multi --tui
ucagent workspace/task-1@Adder@toffee-ut@ut@smoke Adder --application toffee-ut:ut --tui --mcp-server
```

A shared allocator owns task numbers and directory names. Single and Super use the runtime task preparation service to declare identity and invoke workflow preparation hooks. CLI waits for preparation synchronously. Web and Global use the Master queue. Shared and independent Sub workspaces remain owned by their Super and do not consume top-level task numbers.

## Configuration, Inputs and Logs

Single and Super load `<management-root>/.ucagent/setting.yaml` first, followed by the task directory’s `.ucagent/setting.yaml`, explicit `--config`, then CLI overrides. Relative `plugin.search_paths` in workspace settings resolve from the management root or task directory that declares them. The default project path is resolved before configuration discovery. Workflow `{WORKSPACE}` remains the actual execution directory and `{OUT}` remains the workflow's artifact directory.

Single uses prepared inputs. Multi keeps original sources separate from project storage: after `make multi MULTI_BACKEND=opencode`, enter “Perform ToffeeUT verification on examples/Adder”; the project is created automatically and StartSuper prepares each task from its source. Source discovery defaults to the project and the initial launch directory. A nonempty `multi.global.policy.workspace_roots` replaces the additional roots. Relative source paths are checked under these roots; ambiguous matches require an absolute path. The resolved source roots are saved for CLI/Web reopening. When the same-root Master is already running, Global inherits its source roots by default and can explicitly narrow the scope. To add roots, configure `multi.global.policy.workspace_roots` in the management root's `.ucagent/setting.yaml` and restart Master. For `make test_multi_Adder`, ensure the policy covers `SRC/Adder`.

`make test_multi_Adder PREPARE_OPTIONS='{"key":"value"}'` passes a JSON object to preparation for the initial Super. Use keys and values supported by the selected workflow. Direct CLI launches accept `--prepare-options`.

Discovery skips other declared projects. Preparation normally excludes project logs and registered managed output trees. Explicitly selecting an existing task workspace as the source preserves its task artifacts, including `results/` and `dut/` in an existing Toffee project. For a fresh verification, select the original DUT directory or a copy of the inputs without prior runs and compiled packages.

`--log`, `--log-file` or `--msg-file` enable text logs. Single defaults to project `log/ucagent-log.log` and `log/ucagent-msg.log`; Global uses `log/global/`, and the Web Master controller uses `log/master/`. Explicit relative log paths resolve against the project; absolute paths are preserved.

## Web Projects

In Master Launch, upload a local DUT directory or select an external directory, configure Single/Multi and the application workflow, then submit. Each submission creates a task. Single and Super share the management root's number sequence. See the [Web Master guide](07_web_master.md) for settings.

Projects can reopen a prepared task. Ordinary CLI resume inherits its declared workflow. On a Single UT task, explicitly selecting `toffee-ut:adopt`, `toffee-ut:review` or `toffee-ut:fix` preserves the original workflow. A task without a successful preparation marker must be prepared again from its source. Global uses the management root. Relaunch keeps the directory and `task_id`, assigning a new execution `client_id`. Closing the browser leaves the task running. Task views expose stage progress, Message/Console, files and Xpra tool results.

Projects lists declared tasks, Global controllers and retained project history. Run framework-only workspaces without a task number, such as MiniWorkflow’s `output/`, through their original CLI entry point.

When you explicitly switch configurations in Projects, Single and Global use the progress file selected for that execution. Separate progress files stay independent. If multiple configurations share one progress file, Web keeps backups by full configuration path. Switching back to a previous path restores its progress, even when the filenames in different directories match.

## Cleaning projects and development caches

Run these commands from the repository root. They default to `workspace/`. Set `WORKSPACE` to select a different management root.

| Command | What it deletes |
| --- | --- |
| `make clean` | Deletes all of `workspace/`, then removes repository development caches and build artifacts. |
| `make clean WORKSPACE=workspace_B` | Deletes `workspace_B/`, then removes repository development caches and build artifacts. |
| `make clean_task-2` | Deletes the Single or Super task directory with ID `task-2`. |
| `make clean_task-2@AAA@toffee-ut@ut@CCC` | Deletes only an exact match for the complete name. |
| `make clean_cache` | Removes only repository development caches and build artifacts. |

These Make targets run Bash commands directly on Linux or WSL without Python. They require GNU Make, GNU Coreutils, GNU find and `flock`. Removing an individual task with a `.ucagent/project.json` file also requires `jq` to validate its identity. Preview the commands with `make -n clean` or `make -n clean_task-2`.

`make clean` deletes the entire management root without prompting, including Master data, Global, tasks, inputs and logs. Stop all controllers first. Active workspace locks block cleanup. Passing `FORCE=1` on the Make command line bypasses the root lock check and can cause data loss while processes are still running. A failed workspace deletion skips cache cleanup.

`make clean_task-2` matches the complete ID and fails on duplicates. Once you include `@`, the full directory name must match. Other `make clean_<directory>` targets select a direct child by name. Use `WORKSPACE` to choose the root. Cleanup rejects explicit `MULTI_WORKSPACE`, `CWD` and `FORMAL_CWD`. Child cleanup checks locks even with `FORCE=1`. It preserves siblings and external history copies, but files referenced inside the deleted directory become unavailable.

Both workspace cleanup commands remove the directory itself. A missing target succeeds. Cleanup refuses filesystem roots, the user home, repository roots and target paths containing symlinks. Symlinks inside a deleted tree are removed without following them. DUT sources outside the workspace, such as `examples/Adder`, remain intact.

Cache cleanup removes `.pytest_cache`, `__pycache__`, `UCAgent.egg-info`, `build`, `dist` and `site` at the repository root, plus Python caches in the `ucagent/` and `tests/` source trees. It skips projects and virtual environments in these locations. Root-level `output/` and `log/` directories remain intact.

For a task placed outside the management root through `CWD` or `FORMAL_CWD`, use `ucagent clean-project --workspace <directory>`. This CLI path resolves against the current directory. The CLI continues to check runtime locks, project identities and nested independent projects.

Make and `clean-project` check directory permissions before removing files. If cleanup reports a protected directory, confirm the task has exited, restore the original permissions on the reported path and retry. `FORCE=1` does not bypass this check.
