
# Task Workspaces

Master and Global use the management root. To create a Single, supply this root and `--source`. To resume, pass the specific task directory. Supers run in the directories allocated by Master. Relative paths default to the launch directory.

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

Each task has its own execution lease, inputs, checkpoints and workflow outputs. Global stores its identity in `global/.ucagent/global.json` and its conversation alongside it. Single and Super store identity in their own `.ucagent/workspace.json`. One Master writes the database. Starting Master first lets it stay available after Global exits. Starting Global first creates a local Master if needed. Running `make as_master` then reports the existing URL. Use a fresh root for this layout.

Single and Super share one task sequence under the management root. Numbering starts at `task-1` without padding and continues as `task-2`, `task-20`, `task-1020`, and so on. The directory format is `task-<number>@<DUT>@<application-ID>@<workflow>[@<task-name>]`. The `@` delimiter preserves hyphens in names such as `toffee-ut`. Web, TUI and the filesystem show the same full directory name. APIs and Global commands use `task-N`.

Use `WORKSPACE` for all Make entry points. `init_Adder` allocates a task ID and prepares its inputs. `test_Adder` prepares and launches in one call. Each `test_Adder` creates a new task. To resume, set `CWD` to the full existing task directory and provide the required launch options again.

```bash
make as_master WORKSPACE=workspace
make test_Adder WORKSPACE=workspace
make test_multi_Adder WORKSPACE=workspace TASK_NAME=Adder
```

The example selects `examples/Adder` via `SRC` because this repository has multiple modules named Adder. For an unambiguous source, use `make multi MULTI_DUT=Adder MULTI_TASK_WORKFLOW=toffee-ut:ut MULTI_TASK_NAME=Adder` or `ucagent workspace Adder --agent-mode multi --application toffee-ut:ut --task-name Adder --tui`. Task names allow 1–80 ASCII letters, digits, underscores or hyphens. All-digit names and a leading `task-` are reserved. `--output` selects the workflow artifact directory.

Master discovers independently launched Single controllers directly under this root. Global can inspect them and control them on explicit request. They remain independent of Super scheduling and acceptance.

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

Single and Super load `<management-root>/.ucagent/setting.yaml` first, followed by the task directory’s `.ucagent/setting.yaml`, explicit `--config`, then CLI overrides. Relative `plugin.search_paths` in workspace settings resolve from the management root or task directory that declares them. The default workspace path is resolved before configuration discovery. Workflow `{WORKSPACE}` remains the actual execution directory and `{OUT}` remains the workflow's artifact directory.

Single uses prepared inputs. Multi keeps original sources separate from workspace storage: after `make multi MULTI_BACKEND=opencode`, enter “Perform ToffeeUT verification on examples/Adder”; the management root is created automatically and StartSuper prepares each task from its source. Source discovery defaults to the management root and the initial launch directory. A nonempty `multi.global.policy.workspace_roots` replaces the additional roots. Relative source paths are checked under these roots; ambiguous matches require an absolute path. The resolved source roots are saved for CLI/Web reopening. When the same-root Master is already running, Global inherits its source roots by default and can explicitly narrow the scope. To add roots, configure `multi.global.policy.workspace_roots` in the management root's `.ucagent/setting.yaml` and restart Master. For `make test_multi_Adder`, ensure the policy covers `SRC/Adder`.

`make test_multi_Adder PREPARE_OPTIONS='{"key":"value"}'` passes a JSON object to preparation for the initial Super. Use keys and values supported by the selected workflow. Direct CLI launches accept `--prepare-options`.

Discovery skips other task workspaces. Preparation normally excludes workspace logs and managed output trees. Explicitly selecting an existing task workspace as the source preserves its task artifacts, including `results/` and `dut/` in an existing Toffee project. For a fresh verification, select the original DUT directory or a copy of the inputs without prior runs and compiled packages.

`--log`, `--log-file` or `--msg-file` enable text logs. Single defaults to `log/ucagent-log.log` and `log/ucagent-msg.log` in the task directory. Global and Web Master use `log/global/` and `log/master/` under the management root. Explicit relative log paths resolve against the launch workspace. Absolute paths are preserved.

## Creating and resuming tasks from Web

Use the same OS user and management root for Master and your tasks. By default `make as_master` uses `workspace/` under the launch directory. Master discovers numbered Single executions in direct child directories and manages the Supers started by Global. **Launch** selects input sources and allocates a new task directory. See [Web Master](07_web_master.md).

Open or inspect executions in **Tasks**. Resuming preserves the directory and number (`workspace_id` equals `task_id`) and assigns a new `client_id`. Closing the browser leaves tasks running. After a Master restart you can inspect progress and history, and resume eligible workflows from the details page. Connection details, stage snapshots, events and retained files for local CLI and Web Single runs live under the current user’s `~/.ucagent/executions/`.

CLI resume inherits the declared workflow. For a Single UT task, explicitly selecting `toffee-ut:adopt`, `toffee-ut:review` or `toffee-ut:fix` preserves the primary workflow. Prepare again if the ready marker is missing. Use the CLI for unnumbered framework workspaces and the CLI or TUI to operate Global.

Each management root has its own numbering. To keep using current tasks, restart Master with the same root.

## Upgrading from project workspaces {#workspace-migration}

Back up the entire old management root before upgrading. Master does not import old JSON management records or automatically migrate projects registered on the **Projects** page. To continue an old task, open its original workspace with the version that created it. To verify the design again in the new version, choose a fresh management root and pass the original DUT directory as `--source`.

| Previous usage | Current usage |
| --- | --- |
| `make as_master_persist PATH_PERSISTENT=…` | `make as_master WORKSPACE=workspace_B`. The CLI still accepts `--as-master-persist` to select the root. |
| `make multi MULTI_WORKSPACE=…` | `make multi WORKSPACE=workspace_B`. Use the same root for both commands to see the tasks in the same Master. |
| Rerun `make test_Adder` to continue a task | `test_Adder` always creates a task. To resume, run `make continue_Adder CWD='workspace_B/task-1@Adder@toffee-ut@ut' ARGS='--tui --loop'` with the actual task directory. |
| `make clean_Adder` or `make clean_formal` | Delete one stopped task by ID, for example `make clean_task-2 WORKSPACE=workspace_B`. Check the directory name first: several tasks may target the same DUT. |
| `ucagent clean-project --workspace …` | `ucagent clean-workspace --workspace <directory>`. See the next section for the scope and restrictions. |

If you manage tasks with scripts, see the [Master HTTP API migration table](07_web_master.md#master-api-migration).

## Cleaning workspaces and development caches

Run Make from the source repository root. The management root defaults to `workspace/`. Cleanup requires GNU Make and Python 3.11+ on Linux or WSL. You can run it without installing UCAgent's runtime dependencies. Set `PYTHON` to select an interpreter instead of the default `python3`. Preview the command and target path with `make -n clean WORKSPACE=workspace_B`.

| Command | What it deletes |
| --- | --- |
| `make clean` | Deletes all of `workspace/`, then removes repository development caches and build artifacts. |
| `make clean WORKSPACE=workspace_B` | Deletes `workspace_B/`, then removes repository development caches and build artifacts. |
| `make clean_task-2` | Deletes the Single or Super task directory with ID `task-2`. |
| `make clean_task-2@AAA@toffee-ut@ut@CCC` | Deletes only an exact match for the complete name. |
| `make clean_cache` | Removes only repository development caches and build artifacts. |
| `ucagent clean-workspace --workspace <directory>` | Deletes one stopped workspace. Works outside the repository and defaults to `workspace/` under the current directory. |

`make clean` deletes the entire management root without prompting, including Master data, Global, tasks, inputs and logs. Stop all controllers first. Active workspace locks block cleanup. Passing `FORCE=1` on the Make command line bypasses the root lock check and can cause data loss while processes are still running. A failed workspace deletion skips cache cleanup.

Single-task cleanup accepts only a numbered ID or a full task directory name. For example, `make clean_task-2 WORKSPACE=workspace_B` selects a direct child of `workspace_B/` starting with `task-2@` and leaves `task-20@…` intact. To also check the DUT and workflow, use `make clean_task-2@Adder@formal@formal WORKSPACE=workspace_B`. For a named task, include the final `@task-name` in the full name.

Cleanup fails on duplicate IDs, invalid directory names, inconsistent workspace identities or active tasks. It checks task locks even with `FORCE=1`. Use `WORKSPACE` to choose the root. Explicit `MULTI_WORKSPACE`, `CWD` and `FORMAL_CWD` values are rejected. Siblings and external history copies remain available, but history references to files inside the deleted task will no longer work.

`ucagent clean-workspace` checks runtime locks and any declared workspace identity. A nonempty target must contain a real `.ucagent/` directory. Remove nested independent Single or Multi workspaces separately first. Super tasks can be deleted with their management root. This command leaves repository caches intact.

Workspace cleanup removes the directory itself. A missing target succeeds. Cleanup refuses filesystem roots, the user home, repository roots and target paths containing symlinks. Symlinks inside a deleted tree are removed without following them. DUT sources outside the workspace, such as `examples/Adder`, remain intact.

Make and `clean-workspace` check directory permissions before removing a workspace. If cleanup reports a protected directory, confirm the task has exited, restore the original permissions on the reported path and retry. `FORCE=1` does not bypass this check.

The cache cleanup step in `make clean_cache` and `make clean` lists the removed paths and their total count.

| Location | Artifacts removed |
| --- | --- |
| Repository root and recursively under `ucagent/`, `tests/` and `examples/` | `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `*.pyc`, `*.pyo` |
| Repository root and application roots with `ucagent-plugin.toml` directly under `ucagent/applications/` | `build/`, `dist/`, `*.egg-info/`, `htmlcov/`, `.coverage`, `.coverage.*`, `coverage.xml` |
| Repository root | `site/` |
| The `src/` directory of each application above | `*.egg-info/` |

Cache discovery skips workspaces, virtual environments, nested Git repositories, symlinks, `output/` and `log/`. A build directory containing a workspace, virtual environment or Git repository is preserved in full. The version file `ucagent/_version.py` is also preserved.
