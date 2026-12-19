
# Project Workspaces

A workspace is the directory that holds a project's progress, files and logs. Reuse it to resume a task. Choose a different directory for an independent project. The CLI and the web **Projects** page can open the same project.

If you omit the workspace at launch, it defaults to `workspace/` below the launch directory. An explicit path is the project root; no extra `workspace` directory is appended.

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

`.ucagent/project.json` stores the project mode, configuration path, backend name, application selection, explicit output path, and (for single mode) the DUT name. Secrets and full configuration dumps are omitted, so keep extra CLI overrides in project config or pass them again on restart.

Follow these boundaries when working with project directories:

- Opening an existing single-mode project with a different mode or DUT fails; use a separate workspace when switching modes or DUTs.
- Only one direct single or Global controller can run in a project at a time (changing the multi output root does not bypass this lock, which clears when the process exits).
- Internal Supers track their own task state inside the project without acting as top-level projects.

```bash
ucagent workspace_A DUT_A --agent-mode single --backend opencode --tui --log
ucagent workspace_B --agent-mode multi --backend opencode --log
make multi MULTI_BACKEND=opencode
make multi MULTI_BACKEND=opencode MULTI_WORKSPACE=workspace_B
```

Multi mode defaults to project-local `output/`. You can set `multi.global.policy.root` to place outputs in another subdirectory inside the project without creating a separate Master or independent project; `--output` still controls the workflow artifact directory.

Make targets share the repository's `workspace/` directory by default: `make multi` uses `workspace/`, `make test_Adder` uses `workspace/Adder/`, and `make formal_Adder` uses `workspace/formal_Adder/`. The latter two are independent projects (configured via `CWD` and `FORMAL_CWD` respectively) and are unaffected by `MULTI_WORKSPACE`.

To inspect a single-mode task before resuming, run `make continue_Adder ARGS='--tui'`; to resume immediately, use `make continue_Adder ARGS='--tui --loop'`. Because `continue_Adder` reads current Make variables rather than saved Web launch settings, re-supply any original `CWD`, `DUT`, `APPLICATION`, `CFG`, `OUTPUT`, and `BACKEND` overrides (plus flags like `-s`, `-hm`, and `--mcp-server` in `ARGS`).

Every `make test_Adder` runs `init_Adder` first, recopying inputs from `SRC/Adder` and moving replaced files into `.ucagent/preparation-backups/` without resetting stage progress.

## Configuration, Inputs and Logs

Project configuration loads from `<workspace>/.ucagent/setting.yaml` with the standard `--config` and CLI override precedence. Because the default workspace path is resolved before configuration discovery, UCAgent avoids accidentally picking up another project's `.ucagent/setting.yaml` from the launch directory. Inside workflows, `{WORKSPACE}` always points to the active execution directory and `{OUT}` points to the workflow artifact directory.

Single mode runs directly against prepared inputs, while multi mode separates source files from project storage: run `make multi MULTI_BACKEND=opencode`, enter “Perform ToffeeUT verification on examples/Adder”, and Global creates the project and lets StartSuper prepare each task automatically. Source discovery checks the project root and initial launch directory by default (replaceable via a nonempty `multi.global.policy.workspace_roots`), and saves the resolved source roots for future CLI or Web runs. Relative source paths are matched under those roots; ambiguous matches require an absolute path.

Discovery skips other declared projects, and preparation normally excludes project logs and registered managed output trees. However, if you explicitly point to an existing task workspace as the source, its task artifacts (such as `results/` and `dut/` in a Toffee project) are copied along with it; for a fresh verification run, select the original DUT directory or a clean copy of the inputs.

`--log`, `--log-file`, and `--msg-file` enable text logs: single mode defaults to `log/ucagent-log.log` and `log/ucagent-msg.log` inside the project, Global uses `log/global/`, and the Web Master controller uses `log/master/`. Explicit relative log paths resolve against the project root while absolute paths stay unchanged, without creating a separate log tree in the launch directory.

## Web Projects

Start the management service and open **Projects** on the dashboard:

```bash
ucagent web_management --as-master --log
```

Master workspaces are persistent by default: the management database lives under `.ucagent/master_db/`, while the controller's own execution state lives under `.ucagent/master/`, separate from business project checkpoints.

1. Enter a project workspace. Relative paths resolve against the management root; absolute paths must fall inside it or an existing directory listed in `launch.file_browser_roots` (see [Web Master](07_web_master.md)).
2. Choose single or multi for a new project, or click **Read existing project** to load an existing identity.
3. For single mode, provide the DUT and optionally set the application/workflow, backend, configuration file, and initial instruction.
4. Click **Create / open project** to register it, then **Start / resume** to launch or continue (launch parameters come from the current form; omitted fields on resume fall back to the saved launch request).
5. Use **Open console** to interact with the project, or **Stop project** to stop it (closing the browser leaves the process running). If **Execution and logs** shows only the task list, copy the value after `?task_id=` from the URL bar to highlight that row—or replace `?task_id=` with `#task-` while keeping the full ID to open its details directly.

Web project launches run local processes directly in the original directories rather than downloading or repackaging the workspace. Web can open CLI-created projects, and the CLI can resume the same directory once Web execution stops. Launching an already-running Web project attaches to the existing run; if a CLI controller already holds the project, Web rejects a second concurrent process until the CLI run stops.

The backing endpoints are `GET /api/projects`, `POST /api/projects` (`workspace`, new-project `mode`, optional `dut`), and `POST /api/projects/{project_id}/start`, reusing the standard task status, Console proxy, and stop APIs. Automatic service ports are assigned independently across projects, whereas explicit fixed ports must avoid conflicts.

The upload/compile task page remains separate for building and launching compiled DUT jobs; use **Projects** for the layouts above (opening a project does not implicitly recompile it).

## Cleaning projects and development caches

Run cleanup commands from the repository root with the same `MULTI_WORKSPACE` setting used at launch:

```bash
make clean
make clean MULTI_WORKSPACE=workspace_B
make clean_cache
```

- `make clean`: Deletes the entire default `workspace/`, then removes development caches and build artifacts.
- With `MULTI_WORKSPACE`: Deletes only the specified project, leaving the default workspace and other projects untouched.
- `make clean_cache`: Keeps all projects intact while deleting `.pytest_cache`, `__pycache__`, `UCAgent.egg-info`, `build`, `dist`, and `site` at the repo root plus Python caches inside `ucagent/` and `tests/` (skipping any projects or virtual environments inside them).

Whole-project cleanup removes `.ucagent/`, databases, history, outputs, logs, inputs, and manual files inside that project while leaving external DUT sources such as `examples/Adder` untouched. Cleanup no longer sweeps the entire repository for `output`, `.dat`, `.vcd`, or `.fst`, and existing root-level `output/` and `log/` directories are preserved.

The CLI workspace argument and `clean-project --workspace` resolve relative to the current directory (with `--output` relative to the workspace). In Web Projects, the workspace field resolves relative to the management root (`web_management/` in the example above, or `workspace/` if omitted) and the config file resolves relative to the project. Check the absolute path in **Projects**, then clean the project from the launch directory:

```bash
ucagent clean-project --workspace web_management/workspace_B
```

Follow these rules when cleaning workspaces:

- **Target full project roots**: Do not delete individual Global session or task subdirectories. Stop the project and its child tasks first (closing a browser tab does not stop execution); cleanup checks runtime locks across the directory tree.
- **Safety checks**: Missing paths succeed without creating directories, while nonempty targets must contain a genuine `.ucagent/` folder whose project identity matches the path. Empty directories, prepared-but-unstarted workspaces, and stopped Master management directories are allowed; filesystem roots, user home, repository roots, symlink workspaces, identity mismatches, and directories still containing nested independent projects are rejected.
- **Per-DUT Make workspaces**: `make clean_Adder` deletes the entire DUT workspace selected by `CWD` (default `workspace/Adder`) without touching development caches, after which `make init_Adder` can prepare fresh inputs for the same `CWD`. `reset_Adder` and `clean_test_Adder` reject partial deletion so completed task state cannot outlive removed evidence. For Formal, select one workspace with `make clean_formal FORMAL_CWD=workspace/formal_Adder`.
- **Nested projects**: If `workspace/` contains started independent single or Formal projects, `make clean` refuses recursive deletion—stop and clean each one explicitly with `make clean_Adder` or `make clean_formal FORMAL_CWD=workspace/formal_Adder` (the same applies if only single tasks have ever run inside `workspace/` without Global).

## Existing Directories

Startup never moves or deletes existing state, outputs, or logs. Pass `.` explicitly to reopen an existing project rooted in the current launch directory, and specify the original in-project Global output root when needed. Because databases and checkpoints store path references, do not migrate a project by moving its directory—moved declared projects fail the identity check.
