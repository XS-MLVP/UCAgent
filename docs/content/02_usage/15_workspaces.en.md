
# Task Workspaces

Use `ucagent run SOURCE` to create a Single or Multi task and `ucagent resume TASK` to restart a stopped task. Both accept `--root` to select a management root, which also holds the optional Global session. CLI paths resolve from the launch directory.

Single and Super tasks always go through Master. A YAML workflow can declare `applications: []` and define its stages directly. Use `ucagent run ./Calculator --config mini.yaml --root output` to stage the source under `output/task-1@Calculator@ucagent@yaml/Calculator/`. Projects with root-relative inputs can use `--prepare '{"project_layout":true}'` to stage the source contents at the task root. Each run gets a new directory. Use `ucagent resume task-1 --root output` to keep the same task and start another execution.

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

Each task has its own execution lease, inputs, checkpoints and workflow outputs. Global stores its identity in `global/.ucagent/global.json` and its conversation alongside it. Single and Super store identity in their own `.ucagent/workspace.json`. One Master writes the database per root. The CLI and `attach` resolve a `global/` directory to its management root only when its saved identity confirms the relationship. After launching a task or opening Global, run `make as_master` for that root to open a Web listener on the existing Master. Tasks and the Web listener remain available after Global exits.

Workspace identity records the directory’s purpose. Orchestration uses `kind=global` with source roots saved in `launch.workspace_roots`. Task directories use `kind=workflow` with `agent_mode=single` or `multi`.

Single and Super share one task sequence under the management root. Numbering starts at `task-1` without padding and continues as `task-2`, `task-20`, `task-1020`, and so on. The directory format is `task-<number>@<DUT>@<application-ID>@<workflow>[@<task-name>]`. The `@` delimiter preserves hyphens in names such as `toffee-ut`. Web, TUI and the filesystem show the same full directory name. APIs and Global commands use `task-N`.

Use `WORKSPACE` to select the management root. Each `make test_Adder` creates a new task, prepares its inputs and starts it. To resume with Make, set `CWD` to the existing task directory.

```bash
make as_master WORKSPACE=workspace
make test_Adder WORKSPACE=workspace
make test_multi_Adder WORKSPACE=workspace TASK_NAME=Adder
```

The example selects `examples/Adder` via `SRC` because this repository has multiple modules named Adder. Global defaults to `./Adder`. For a nested source, specify its path even if the name is unique. Use `make global GLOBAL_DUT=Adder GLOBAL_SOURCE=examples/Adder GLOBAL_TASK_WORKFLOW=toffee-ut:ut GLOBAL_TASK_NAME=Adder` or `ucagent run examples/Adder --multi --app toffee-ut:ut --name Adder --ui tui`. Task names allow 1–80 ASCII letters, digits, underscores or hyphens. All-digit names and a leading `task-` are reserved. `--output` selects the workflow artifact directory.

All same-root tasks enter the Master queue. A direct submission neither creates Global nor uses its request budget.

To resume, use `make continue_Adder CWD='workspace/task-1@Adder@toffee-ut@ut' ARGS='--ui tui --loop'` with the actual task path. The task record supplies the mode, applications and configuration file when omitted. A `config.yaml` copied as input stays data. Relative paths passed to `--config` resolve from the caller’s directory. Make passes `CFG` and `APPLICATION` only when explicitly set. For Single, resupply any required backend, output, interface, loop, service and temporary overrides. Super inherits its last effective settings. Specify the interface and any adjustable settings for this run as needed. For a completed Super, include a starting stage such as `--from-stage 0` in `ARGS`. A rewind applies only to this execution.

Set `guide_doc.path` to a task-relative directory outside `.ucagent` without `..` components. When embedding tools are enabled, guide search indexes that directory. Disabling `guide_doc.enable` turns off guide copying and indexing. Move symbolic links and hard-linked files out of the caches before startup to protect other files.

To refresh copied guides and Skills, stop the task, set `CWD` to its numbered directory and run `make refresh_Adder CWD="$CWD"` with the actual DUT name. Refresh checks task identity, exclusive access and the installed file hashes in `.ucagent/copied_assets.json`. It refuses modified or untracked files. Back them up outside the cache before retrying. The recorded guide directory is used automatically. An explicit `GUIDE_DOC_CACHE` must match it. Resume the task to reinstall assets.

Before creating a task, run `ucagent plan examples/Adder --app toffee-ut:ut --multi` to check the backend, output, Skills, source digest, preparation options and quotas. Before resuming, use `ucagent plan --path workspace/task-1@Adder@toffee-ut@ut --dut Adder --ui tui --no-loop` to check the task, mode and effective choices. Preview allocates no ID and starts no service. `ucagent config explain` only reports settings and their sources. Admission checks startup requirements and dispatch rechecks inputs and settings.

For new tasks, supply the DUT directory as `SOURCE`. For a known task directory, `resume --path TASK_DIR` opens that directory and verifies its identity.

```bash
ucagent run examples/Adder --app toffee-ut:ut --name smoke --ui tui --mcp full
ucagent run examples/Adder --app toffee-ut:ut --multi --ui tui
ucagent resume --path workspace/task-1@Adder@toffee-ut@ut@smoke --dut Adder --app toffee-ut:ut --ui tui --mcp full
```

Master assigns a task ID and calls the workflow preparation hook. On success, the same execution enters the queue automatically. CLI, Web and Global share this record. Retry and resume keep the task ID and allocate a new execution ID. Super manages its Sub directories.

## Configuration, Inputs and Logs

After framework, workflow and personal settings, Single and Super apply managed defaults, the selected task file, task `.ucagent/setting.yaml`, explicit profile fields and this request in order. Relative `plugin.search_paths` in a workspace’s `.ucagent/setting.yaml` resolve from the containing `.ucagent/` directory. The default workspace path is resolved before configuration discovery. Workflow `{WORKSPACE}` remains the actual execution directory and `{OUT}` remains the workflow's artifact directory.

For orchestration, after `make global GLOBAL_BACKEND=opencode`, enter “Perform ToffeeUT verification on examples/Adder”; the management root is created automatically and StartWorkflowTask prepares each task from its source. Source discovery defaults to the management root and the initial launch directory. A nonempty `management.workspace_roots` replaces the additional roots. Relative source paths are checked under these roots; ambiguous matches require an absolute path. Global reuses the saved source roots when reopened. When the same-root Master is already running, Global inherits its source roots by default and can explicitly narrow the scope. Adding a directory in the Web file browser does not expand the configured Global source roots. To add roots, configure `management.workspace_roots` in the management root's `.ucagent/setting.yaml` and restart Master. For `make test_multi_Adder`, ensure the policy covers `SRC/Adder`.

`make test_multi_Adder PREPARE_OPTIONS='{"key":"value"}'` passes a JSON object to preparation for the initial Super. Use keys and values supported by the selected workflow. Direct CLI launches accept `--prepare`.

Discovery skips other task workspaces. Preparation normally excludes workspace logs and managed output trees. Explicitly selecting an existing task workspace as the source preserves its task artifacts, including `results/` and `dut/` in an existing Toffee project. For a fresh verification, select the original DUT directory or a copy of the inputs without prior runs and compiled packages.

`--log`, `--log-file` or `--msg-file` enable text logs. Single defaults to `log/ucagent-log.log` and `log/ucagent-msg.log` in the task directory. Global and Web Master use `log/global/` and `log/master/` under the management root. Explicit relative log paths resolve against the launch workspace. Absolute paths are preserved.

## Creating and resuming tasks from Web

Run `make as_master WORKSPACE=workspace` as the same OS user to enable Web on this root. The background Master starts on demand. Select sources in **Launch** to create tasks. See [Web Master](07_web_master.md).

Open or inspect executions in **Tasks**. Resuming preserves the directory and number (`workspace_id` equals `task_id`) and assigns a new `client_id`. Closing the browser leaves tasks running. After a Master restart you can inspect progress and history, and follow the link from task details to **Launch → Resume Task** to confirm a new execution. Connection details, stage snapshots, events and retained files for local CLI and Web Single runs live under the current user’s `~/.ucagent/executions/`.

CLI resume inherits the declared workflow. For a Single UT task, explicitly selecting `toffee-ut:adopt`, `toffee-ut:review` or `toffee-ut:fix` preserves the primary workflow. If preparation failed, select the task in Launch and click **Retry preparation**. Use the CLI for unnumbered framework workspaces and a terminal to operate Global.

Each management root has its own numbering. To keep using current tasks, restart Master with the same root.

## Manage tasks from the command line

`ucagent tasks --root workspace` lists the task ID, current execution ID, status, DUT, workflow and available actions. Replace `workspace` with the management root and verify the ID first. Requests connect to that root's Master and start the local service if needed.

| Action | Command | Effect |
| --- | --- | --- |
| Pause | `ucagent pause task-1 --root workspace` | Request a pause at a safe boundary. The process stays alive. |
| Continue | `ucagent continue task-1 --root workspace` | Run the model loop in the current execution. |
| Restart task | `ucagent resume task-1 --root workspace` | Restart an exited Single or Super task in its workspace. For a completed Super, [select a stage](00_lifecycle.md#super-resume). |
| Stop | `ucagent stop task-1 --root workspace` | End this execution and keep the workspace, history and progress. |
| Cancel | `ucagent cancel task-1 --root workspace` | Withdraw a queued submission. Cancelling a resume restores the preceding execution. |
| Delete permanently | `ucagent delete task-1 --root workspace` | Review the execution ID and directory, then enter `y`. Scripts must explicitly pass `--yes`. |

## Cleaning workspaces and development caches

Run Make commands from the source repository root. The default management root is `workspace/`. Use `PYTHON` to override the default `python3` interpreter. Activate an environment with runtime dependencies before deleting a managed task. Root and cache cleanup only need GNU Make and Python 3.11+ on Linux or WSL. Preview a command and its target with `make -n clean WORKSPACE=workspace_B`.

| Command | What it deletes |
| --- | --- |
| `make clean` | Deletes all of `workspace/`, then removes repository development caches and build artifacts. |
| `make clean WORKSPACE=workspace_B` | Deletes `workspace_B/`, then removes repository development caches and build artifacts. |
| `make clean_task-2` | Permanently deletes Single or Super task `task-2`, its directory and execution history. |
| `make clean_task-2@AAA@toffee-ut@ut@CCC` | Deletes only an exact match for the complete name. |
| `make clean_cache` | Removes only repository development caches and build artifacts. |
| `ucagent clean-workspace PATH` | Remove the specified stopped workspace. PATH is required. |

`make clean` deletes the entire management root without prompting, including Master data, Global, tasks, inputs and logs. Stop all controllers first. Active workspace locks block cleanup. Passing `FORCE=1` on the Make command line bypasses the root lock check and can cause data loss while processes are still running. A failed workspace deletion skips cache cleanup.

Single-task cleanup accepts only a numbered ID or a full task directory name. For example, `make clean_task-2 WORKSPACE=workspace_B` selects a direct child of `workspace_B/` starting with `task-2@` and leaves `task-20@…` intact. To also check the DUT and workflow, use `make clean_task-2@Adder@formal@formal WORKSPACE=workspace_B`. For a named task, include the final `@task-name` in the full name.

**Single-task Make cleanup runs without a second confirmation.** For managed tasks, `make clean_task-1` performs the same action as `ucagent delete task-1 --root workspace --yes`. Master removes the workspace, results, all execution records, historical copies, logs and related registrations. Task IDs stay allocated. Sibling tasks, independent Global records and external DUT sources remain intact. For standalone directories without a management database, Make removes only the selected directory.

Deletion fails if there are duplicate numbers, the directory identity differs, the task is still running or other tasks depend on its files. `FORCE=1` cannot bypass task locks. If cleanup fails midway, correct the reported problem and retry the same command.

For a managed task, `ucagent clean-workspace` also asks for confirmation and delegates deletion to Master. For other directories it checks runtime locks and workspace identity. A nonempty target must contain a real `.ucagent/` directory. Remove nested independent Single or Multi workspaces separately first. Super tasks can be deleted with their management root. This command leaves repository caches intact.

Direct cleanup succeeds if the directory is already absent. Managed deletion requires a verifiable task record. Cleanup refuses filesystem roots, the user home, repository roots and target paths containing symlinks. Symlinks inside a deleted tree are removed without following them.

Make and `clean-workspace` check directory permissions before removing a workspace. If cleanup reports a protected directory, confirm the task has exited, restore the original permissions on the reported path and retry. `FORCE=1` does not bypass this check.

The cache cleanup step in `make clean_cache` and `make clean` lists the removed paths and their total count.

| Location | Artifacts removed |
| --- | --- |
| Repository root and recursively under `ucagent/`, `tests/` and `examples/` | `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `*.pyc`, `*.pyo` |
| Repository root and application roots with `ucagent-plugin.toml` directly under `ucagent/applications/` | `build/`, `dist/`, `*.egg-info/`, `htmlcov/`, `.coverage`, `.coverage.*`, `coverage.xml` |
| Repository root | `site/` |
| The `src/` directory of each application above | `*.egg-info/` |

Cache discovery skips workspaces, virtual environments, nested Git repositories, symlinks, `output/` and `log/`. A build directory containing a workspace, virtual environment or Git repository is preserved in full. The version file `ucagent/_version.py` is also preserved.
