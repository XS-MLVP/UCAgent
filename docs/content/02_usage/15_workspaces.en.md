
# Project Workspaces

One management root can contain independent Single projects and Multi tasks at the same time. Master and Global take the root as their workspace. Single takes the exact task directory. Paths are relative to the launch directory by default.

```text
workspace/
  .ucagent/master_db/
  global/.ucagent/
  Adder/
    .ucagent/
    Adder/
    ut_project/
  FIFO/
  task-000001/
    .ucagent/
    ut_project/
  task-Adder/
    .ucagent/
    ut_project/
```

Each task has its own execution lease, inputs, checkpoints and workflow outputs. Global stores its identity in `global/.ucagent/global.json` and its conversation alongside it. Single and Super store identity in their own `.ucagent/project.json`. One Master writes the database. Starting Master first lets it stay available after Global exits. Starting Global first creates a local Master if needed. Running `make as_master` then reports the existing URL. Use a fresh root for this layout.

Use `WORKSPACE` for all Make entry points. Single and Formal also accept `CWD` and `FORMAL_CWD`. With the example below, `Adder/` and `task-Adder/` have independent progress. Run services in separate terminals.

```bash
make as_master WORKSPACE=workspace
make test_Adder WORKSPACE=workspace
make test_multi_Adder WORKSPACE=workspace MULTI_TASK_NAME=Adder
```

The example selects `examples/Adder` via `SRC` because this repository has multiple modules named Adder. For an unambiguous source, use `make multi MULTI_DUT=Adder MULTI_TASK_WORKFLOW=toffee-ut:ut MULTI_TASK_NAME=Adder` or `ucagent workspace Adder --agent-mode multi --application toffee-ut:ut --task-name Adder --tui`. A name is 1–80 ASCII letters, digits, underscores or hyphens. All-digit names and a leading `task-` are reserved. Omit the name for automatic numbering. Use the task ID for control even when the directory is named. `--output` selects the workflow artifact directory.

Master discovers independently launched Single controllers directly under this root. Global can inspect them and control them on explicit request. They remain independent of Super scheduling and acceptance.

Resume a single task with `make continue_Adder ARGS='--tui --loop'`. Resupply any original `CWD`, `DUT`, `APPLICATION`, `CFG`, `OUTPUT`, and `BACKEND` overrides. Include flags such as `-s`, `-hm`, and `--mcp-server` in `ARGS` if needed. `continue_Adder` uses current Make variables, not saved Web launch settings. Every `make test_Adder` runs `init_Adder` first: it copies inputs from `SRC/Adder` again and moves replaced content to `.ucagent/preparation-backups/` in the workspace. Preparing inputs again does not reset stage progress.

## Configuration, Inputs and Logs

Project configuration loads from `<workspace>/.ucagent/setting.yaml`, with the existing explicit `--config` and CLI override precedence. The default project path is resolved before configuration discovery. Workflow `{WORKSPACE}` remains the actual execution directory and `{OUT}` remains the workflow's artifact directory.

Single uses prepared inputs. Multi keeps original sources separate from project storage: after `make multi MULTI_BACKEND=opencode`, enter “Perform ToffeeUT verification on examples/Adder”; the project is created automatically and StartSuper prepares each task from its source. Source discovery defaults to the project and the initial launch directory. A nonempty `multi.global.policy.workspace_roots` replaces the additional roots. Relative source paths are checked under these roots; ambiguous matches require an absolute path. The resolved source roots are saved for CLI/Web reopening. When the same-root Master is already running, Global inherits its source roots by default and can explicitly narrow the scope. To add roots, configure `multi.global.policy.workspace_roots` in the management root's `.ucagent/setting.yaml` and restart Master. For `make test_multi_Adder`, ensure the policy covers `SRC/Adder`.

`make test_multi_Adder PREPARE_OPTIONS='{"key":"value"}'` passes a JSON object to preparation for the initial Super. Use keys and values supported by the selected workflow. Direct CLI launches accept `--prepare-options`.

Discovery skips other declared projects. Preparation normally excludes project logs and registered managed output trees. Explicitly selecting an existing task workspace as the source preserves its task artifacts, including `results/` and `dut/` in an existing Toffee project. For a fresh verification, select the original DUT directory or a copy of the inputs without prior runs and compiled packages.

`--log`, `--log-file` or `--msg-file` enable text logs. Single defaults to project `log/ucagent-log.log` and `log/ucagent-msg.log`; Global uses `log/global/`, and the Web Master controller uses `log/master/`. Explicit relative log paths resolve against the project; absolute paths are preserved.

## Web Projects

Start the management service, then select **Projects** on its dashboard:

```bash
ucagent workspace --as-master --log
```

Master workspaces are persistent by default. Its management database is under `.ucagent/master_db/`; the controller's execution state is under `.ucagent/master/`, separate from business project checkpoints.

Projects discovers projects registered by the current user under the management root or the configured launch roots. **Attach** connects to the running controller without acquiring a second execution lease. **Start / resume** starts work. **History** selects a read-only run. Single saves copies of up to 100 recent output files within 64 MiB on normal shutdown. The private registry and its retained copies are outside the workspace and survive workspace cleanup. Projects can still open retained read-only history after cleanup. Evidence stored within the deleted workspace is removed.

1. Enter `.` for Global at the management root or `Adder` for a Single child. Relative paths resolve against the management root. Absolute paths must be inside it or an existing directory in `launch.file_browser_roots`. See [Web Master](07_web_master.md) for browser settings.
2. Select single/multi for a new project, or **Read existing project** to read an existing identity.
3. Supply the single DUT and optional application/workflow, backend, configuration file and instruction.
4. **Create / open project** registers it. **Start / resume** uses the current form; omitted resume settings retain the saved launch request.
5. Use **Open console**, **Execution and logs**, or **Stop project**. Closing the page leaves execution running.

Project launches use local processes in the original directories. They do not wrap the project in a task workspace or download a copy. Web can open CLI projects; CLI can resume the same root after the Web execution stops. Starting an already running Web project returns its existing execution. A project occupied by a CLI controller rejects another writer; stop that execution before starting it from Web.

APIs are `GET /api/projects`, `POST /api/projects` (`workspace`, new-project `mode`, optional `dut`), and `POST /api/projects/{project_id}/start`. Execution status, Console proxies and stop actions reuse the task APIs. Automatic service ports are allocated independently; explicit fixed ports must not conflict.

The upload/compile task page remains available for preparing and running compiled DUT tasks. Use Projects for the layouts described here; opening a project does not implicitly recompile it.

## Cleaning projects and development caches

Run these commands from the repository root. Cleanup uses the same `WORKSPACE` parameter as startup:

```bash
make clean
make clean WORKSPACE=workspace_B
make clean_cache
```

- `make clean` deletes the entire default `workspace/`, then removes development caches and build artifacts.
- Setting `WORKSPACE` deletes only that project; the default workspace and other projects remain.
- `make clean_cache` preserves projects. It removes `.pytest_cache`, `__pycache__`, `UCAgent.egg-info`, `build`, `dist` and `site` at the repository root, plus Python caches in the `ucagent/` and `tests/` source trees. Projects and virtual environments within these locations are skipped.

Whole-project deletion includes `.ucagent/`, databases and history, outputs, logs, inputs and manually created files inside the project. External DUT sources such as `examples/Adder` remain untouched. Cleanup no longer recursively removes every `output` directory or `.dat`, `.vcd` and `.fst` file in the repository. Existing root-level `output/` and `log/` directories are also preserved.

The CLI workspace argument and `clean-project --workspace` resolve against the current directory; `--output` resolves against the workspace. In Web Projects, the workspace field resolves against the management root and the configuration file against the project. The example above uses `workspace/` as the management root; omitting the workspace defaults to `workspace/`. Check the absolute path in Projects, then clean the example project from the launch directory:

```bash
ucagent clean-project --workspace workspace/workspace_B
```

Select the whole project root. Do not delete individual Global session or task subdirectories. Stop the project and its child tasks first; closing a Web page does not stop execution. Cleanup checks runtime locks within the target tree. A missing path succeeds without creating it. A nonempty directory must contain a real `.ucagent/` directory, and any project identity must match its location. Empty directories, prepared but unstarted workspaces and stopped Master management directories can also be cleaned. Filesystem roots, user home, repository roots, symlink workspaces and mismatched project identities are rejected. Independent projects nested inside a directory must each be cleaned explicitly first.

`make clean_Adder` deletes the entire DUT workspace selected by `CWD` (default `workspace/Adder`) without cleaning development caches. Run `make init_Adder` to prepare fresh inputs from source, using the same `CWD` for both commands. `reset_Adder` and `clean_test_Adder` reject partial deletion with an error, preventing completed task state from surviving the removal of its evidence. For Formal, explicitly select one workspace with `make clean_formal FORMAL_CWD=workspace/formal_Adder`.

If `workspace/` contains independent single/Formal projects that have been started, `make clean` refuses recursive deletion. Stop and clean those projects individually with `make clean_Adder` or `make clean_formal FORMAL_CWD=workspace/formal_Adder`. If only single tasks have run and Global has never started, the outer `workspace/` may not be a managed project; clean each DUT separately in that case as well.
