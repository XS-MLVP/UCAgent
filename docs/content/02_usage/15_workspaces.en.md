
# Project Workspaces

A workspace owns one project's state, inputs, outputs and logs. CLI, TUI and the Web Projects page use the same single/multi layouts. An omitted workspace defaults to `workspace/` below the launch directory, independently of the installation location. An explicit path is the project root; no extra workspace directory is appended.

## Single and Multi

Single executes and resumes directly in its project. Its workflow still selects its artifact directory, such as `ut_project/` for ToffeeUT. Multi keeps its Global conversation and Super task workspaces inside the project.

```text
workspace_A/                         # single
  .ucagent/                          # configuration, identity, checkpoints
  DUT_A/                             # inputs
  ut_project/                        # example workflow outputs
  log/                               # enabled system/message logs
workspace_B/                         # multi
  .ucagent/
    project.json                     # project identity and mode
    master_db/                       # project Master, tasks and history
  output/
    default/global/                  # Global execution workspace
    task-000001/workspace/            # Super workspace and workflow outputs
  log/global/                        # Global and execution-scoped child logs
```

`.ucagent/project.json` records the project mode and, for single, its DUT. Startup also records the config file location, backend name, application selection and explicit output path for Web reopening, without secrets or a full configuration dump. Keep additional CLI overrides in project configuration or supply them again. Opening an existing project with a different mode or a different single DUT fails. Use the recorded identity or a different workspace. One single/Global controller owns each project at a time; changing the multi output root cannot bypass this process lock. Internal Supers retain their task state without declaring separate top-level projects.

```bash
ucagent workspace_A DUT_A --agent-mode single --backend opencode --tui --log
ucagent workspace_B --agent-mode multi --backend opencode --log
make multi MULTI_BACKEND=opencode
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

Multi now defaults to project-local `output/`. An explicit `multi.global.policy.root` selects another output subdirectory, not another Master or independent project. `--output` continues to select the workflow artifact directory.

Make defaults share the repository's `workspace/` directory: `make multi` uses `workspace/`, `make test_Adder` uses `workspace/Adder/`, and `make formal_Adder` uses `workspace/formal_Adder/`. The latter two are independent projects, not Global-created tasks; override their paths with `CWD` and `FORMAL_CWD` respectively. Changing `MULTI_WORKSPACE` affects only the Global entry point.

Resume a single task with `make continue_Adder ARGS='--tui --loop'`. Resupply any original `CWD`, `DUT`, `APPLICATION`, `CFG`, `OUTPUT`, and `BACKEND` overrides. Include flags such as `-s`, `-hm`, and `--mcp-server` in `ARGS` if needed. `continue_Adder` uses current Make variables, not saved Web launch settings. Every `make test_Adder` runs `init_Adder` first: it copies inputs from `SRC/Adder` again and moves replaced content to `.ucagent/preparation-backups/` in the workspace. Preparing inputs again does not reset stage progress.

## Configuration, Inputs and Logs

Project configuration loads from `<workspace>/.ucagent/setting.yaml`, with the existing explicit `--config` and CLI override precedence. The default project path is resolved before configuration discovery. Workflow `{WORKSPACE}` remains the actual execution directory and `{OUT}` remains the workflow's artifact directory.

Single uses prepared inputs. Multi keeps original sources separate from project storage: after `make multi MULTI_BACKEND=opencode`, enter “Perform ToffeeUT verification on examples/Adder”; the project is created automatically and StartSuper prepares each task from its source. Source discovery defaults to the project and the initial launch directory. A nonempty `multi.global.policy.workspace_roots` replaces the additional roots. Relative source paths are checked under these roots; ambiguous matches require an absolute path. The resolved source roots are saved for CLI/Web reopening.

Discovery skips other declared projects. Preparation normally excludes project logs and registered managed output trees. Explicitly selecting an existing task workspace as the source preserves its task artifacts, including `results/` and `dut/` in an existing Toffee project. For a fresh verification, select the original DUT directory or a copy of the inputs without prior runs and compiled packages.

`--log`, `--log-file` or `--msg-file` enable text logs. Single defaults to project `log/ucagent-log.log` and `log/ucagent-msg.log`; Global uses `log/global/`, and the Web Master controller uses `log/master/`. Explicit relative log paths resolve against the project; absolute paths are preserved.

## Web Projects

Start the management service, then select **Projects** on its dashboard:

```bash
ucagent web_management --as-master --log
```

Master workspaces are persistent by default. Its management database is under `.ucagent/master_db/`; the controller's execution state is under `.ucagent/master/`, separate from business project checkpoints.

1. Enter a project workspace. Relative paths resolve against the management root. Absolute paths must be inside it or an existing directory in `launch.file_browser_roots`. See [Web Master](07_web_master.md) for browser settings.
2. Select single/multi for a new project, or **Read existing project** to read an existing identity.
3. Supply the single DUT and optional application/workflow, backend, configuration file and instruction.
4. **Create / open project** registers it. **Start / resume** uses the current form; omitted resume settings retain the saved launch request.
5. Use **Open console**, **Execution and logs**, or **Stop project**. Closing the page leaves execution running.

Project launches use local processes in the original directories. They do not wrap the project in a task workspace or download a copy. Web can open CLI projects; CLI can resume the same root after the Web execution stops. Starting an already running Web project returns its existing execution. A project occupied by a CLI controller rejects another writer; stop that execution before starting it from Web.

APIs are `GET /api/projects`, `POST /api/projects` (`workspace`, new-project `mode`, optional `dut`), and `POST /api/projects/{project_id}/start`. Execution status, Console proxies and stop actions reuse the task APIs. Automatic service ports are allocated independently; explicit fixed ports must not conflict.

The upload/compile task page remains available for preparing and running compiled DUT tasks. Use Projects for the layouts described here; opening a project does not implicitly recompile it.

## Cleaning projects and development caches

Run these commands from the repository root. Cleanup uses the same `MULTI_WORKSPACE` parameter as startup:

```bash
make clean
make clean MULTI_WORKSPACE=workspace_B
make clean_cache
```

- `make clean` deletes the entire default `workspace/`, then removes development caches and build artifacts.
- Setting `MULTI_WORKSPACE` deletes only that project; the default workspace and other projects remain.
- `make clean_cache` preserves projects. It removes `.pytest_cache`, `__pycache__`, `UCAgent.egg-info`, `build`, `dist` and `site` at the repository root, plus Python caches in the `ucagent/` and `tests/` source trees. Projects and virtual environments within these locations are skipped.

Whole-project deletion includes `.ucagent/`, databases and history, outputs, logs, inputs and manually created files inside the project. External DUT sources such as `examples/Adder` remain untouched. Cleanup no longer recursively removes every `output` directory or `.dat`, `.vcd` and `.fst` file in the repository. Existing root-level `output/` and `log/` directories are also preserved.

The CLI workspace argument and `clean-project --workspace` resolve against the current directory; `--output` resolves against the workspace. In Web Projects, the workspace field resolves against the management root and the configuration file against the project. The example above uses `web_management/` as the management root; omitting the workspace defaults to `workspace/`. Check the absolute path in Projects, then clean the example project from the launch directory:

```bash
ucagent clean-project --workspace web_management/workspace_B
```

Select the whole project root. Do not delete individual Global session or task subdirectories. Stop the project and its child tasks first; closing a Web page does not stop execution. Cleanup checks runtime locks within the target tree. A missing path succeeds without creating it. A nonempty directory must contain a real `.ucagent/` directory, and any project identity must match its location. Empty directories, prepared but unstarted workspaces and stopped Master management directories can also be cleaned. Filesystem roots, user home, repository roots, symlink workspaces and mismatched project identities are rejected. Independent projects nested inside a directory must each be cleaned explicitly first.

`make clean_Adder` deletes the entire DUT workspace selected by `CWD` (default `workspace/Adder`) without cleaning development caches. Run `make init_Adder` to prepare fresh inputs from source, using the same `CWD` for both commands. `reset_Adder` and `clean_test_Adder` reject partial deletion with an error, preventing completed task state from surviving the removal of its evidence. For Formal, explicitly select one workspace with `make clean_formal FORMAL_CWD=workspace/formal_Adder`.

If `workspace/` contains independent single/Formal projects that have been started, `make clean` refuses recursive deletion. Stop and clean those projects individually with `make clean_Adder` or `make clean_formal FORMAL_CWD=workspace/formal_Adder`. If only single tasks have run and Global has never started, the outer `workspace/` may not be a managed project; clean each DUT separately in that case as well.

## Existing Directories

Startup does not move or delete existing state, outputs or logs. Explicitly select `.` for an existing project rooted at the launch directory, and explicitly select the original in-project Global output root when necessary. Databases and checkpoints contain path references. Do not migrate by moving directories; a moved declared project fails its identity check.
