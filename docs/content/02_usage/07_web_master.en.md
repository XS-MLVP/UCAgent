
# Web Master User Guide

See [Task Workspaces](15_workspaces.md) for the shared CLI and Web layout.

This document provides the complete operational workflow for UCAgent Web Master:

1. View task and client status on the Master dashboard
2. Select DUT sources and Single/Multi mode in Launch, configure settings and start tasks
3. Manage tasks on the **Tasks** page
4. Perform batch stage operations and review results on the Agent page

---

## 1. Feature Overview

Web Master is not just a status display; it is a complete task management entry point. Core capabilities include:

1. The dashboard lists tasks and clients and supports filtering, sorting, pagination, and offline cleanup
2. Launch supports local file uploads, server directory selection, workflow selection and execution settings
3. **Tasks** lets you filter tasks, inspect logs, reorder the queue, stop executions and delete records
4. Agent: Stage quick actions (HM/Skip/LFail/LPass), stage file viewing, and Diff comparison
5. Web Terminal: Online terminal access (can run in parallel with local terminals)

---

## 2. Quick Start

### 2.1 Starting Master

Master keeps a local Console for Master API, task, terminal, status, and file management commands, without initializing, probing, or calling any model backend. If you run model commands such as `loop`, `chat`, or `next_round`, `BlankBackend` immediately returns an unsupported error.

```bash

# Source repository: persistent ./workspace by default

make as_master

# Select another management root

make as_master WORKSPACE=workspace_B

# Installed command

ucagent --as-master-persist --as-master --export-cmd-api
```

Default access address:

```text
http://localhost:8800
```

If password protection is required:

```bash
ucagent --as-master-persist --as-master --export-cmd-api --as-master-password "your_password"
```

This password protects the HTTP pages as well as all four task/agent terminal and Web Console WebSocket proxies—each proxy authenticates Master credentials first before connecting upstream with child credentials. Without a password, pages and proxies allow unauthenticated access, so never expose a passwordless Master on an untrusted network. For heartbeat registration, pass `--as-master-key <key>` on Master and `--master <host:port> <key>` to each Agent.

Starting Master itself requires no model URL, API key, or model name. To spawn child Agents from the Launch page, set the model environment variables on the Master process so child environments can inherit them.

In Master mode, `--backend` sets the default backend for child Agents started from the Launch page; the Master process itself always runs without a model backend.

To run Master and child Agents in Docker Swarm, set up a 2- or 3-node cluster following the [Docker Swarm deployment guide](11_docker_swarm.md), then run `make swarm_master` on a manager node. This starts Master Web and sets `docker_swarm` as the Launch page's default mode.

### Tasks in the same workspace

Use **Launch** to select a DUT directory and workflow, enter the module name, and choose **Single** or **Multi**. Single creates an independent verification task. Multi creates a Super that delegates to Subs according to its workflow. Every submission allocates a task directory under the Master management root.

Start CLI and Master as the same user with the same management root. Master automatically discovers numbered local Single executions. **Tasks** also lists Supers started by Global. Adding a file source only changes what Launch can browse. Control Global from the CLI or TUI. See [Task Workspaces](15_workspaces.md).

Remote Agents can send heartbeats with `--master`. Registration alone leaves the remote directory outside local task management. If you used **Projects**, see the [migration table](#master-api-migration).

### Sharing Management with Multi

One Master writes each management root. Multi connects to it and reuses `/api/tasks`, `/api/relaunch`, stop, CMD control and events. The Web interface shows the same tasks.

- New tasks receive persistent sequential IDs such as `task-1`, and completed records remain accessible.
- In-place relaunches keep `task_id/workspace_id` while assigning a new `client_id`, and store preparation logs and accepted artifacts under `.ucagent/master_db/task_history/` (see [Global Agent](13_global_agent.md) for Global/Super/Sub text log locations).

The shared queue still enforces `master_api.max_task_count`. Multi also tracks session execution capacity and named resources; paused tasks release their execution slots only after active worker processes finish draining. See [Global Agent](13_global_agent.md) for default sessions, reuse rules, and capability differences.

Use `stop_tasks` in the Master Console or TUI to cancel queued or preparing Single and Super tasks and request shutdown for running tasks. `stop_tasks task-2` selects one task. Each request reports its own result. Exiting Master leaves managed processes running.

### 2.2 Connecting Agent to Master

Add `--master` and the Master address to the task's launch command. These examples use a [prepared ToffeeUT workspace](../01_start/02_normal_mode.md). When Master requires a registration key:

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --master 127.0.0.1:8800 your_key
```

When no registration key is configured:

```bash
ucagent toffee-ut workspace/task-1@Adder@toffee-ut@ut Adder --master 127.0.0.1:8800
```

### 2.3 Single-host container startup

These commands publish the management port only on localhost. They persist tasks, execution records and waveform signing keys separately. The `--export-cmd-api` flag enables **Saved Workspaces**.

```bash
mkdir -p web_management
mkdir -p -m 700 web_executions
docker run --init -it --rm -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --export-cmd-api  # Start Master inside the container
```

The example assumes the container runs as root. When recreating it after `--rm`, reuse the same user, mounts and absolute container paths.

- `web_management/` holds task directories and the management database.
- `web_executions/` mounts at `~/.ucagent/executions/` for local connection details, Web Single stage snapshots, events and retained files. Without this mount, tasks can still appear while their events and files are unavailable.
- The named volume `ucagent_web_waveform_keys` keeps the keys under `~/.ucagent/waveform_keys/` so **Wave** can reopen existing signed waveform links. Use a separate volume name for each independent deployment. Keep both the keys and execution records private and outside the workspace.

Visit `http://localhost:8800`. Container paths are rooted at `/workspaces`; place DUT inputs in the host mount directory or upload them through Launch. Configure model clients inside the container; host login state is not available unless mounted.

If child agents use LangChain, [configure the model API](01_direct.md#1-configure-the-model) on the host, then use this command instead of the `docker run` above. Bare variable names after `-e` let Docker read the current environment:

```bash
docker run --init -it --rm -e OPENAI_API_BASE -e OPENAI_API_KEY -e OPENAI_MODEL -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --export-cmd-api --backend langchain  # Pass API settings to child Agents
```

Alternatively, create `~/.ucagent_docker_env` and replace the placeholders below. Unlike a shell configuration, it must omit `export`, and comments must be on separate lines:

```dotenv
OPENAI_MODEL=<model_name>
OPENAI_API_KEY=<your_key>
OPENAI_API_BASE=https://<provider>/v1
# Optionally add OPENAI_CONTEXT_SIZE and OPENAI_OUTPUT_SIZE to suit the model
```

```bash
docker run --init -it --rm --env-file "$HOME/.ucagent_docker_env" -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --export-cmd-api --backend langchain  # Load child-Agent API settings from a file
```

Choose either `-e` or `--env-file`. Keep credential files private and out of version control. If `ghcr.io` is inaccessible, you can try `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest`, the mirror used in the project's Make configuration; availability depends on the mirror. For multiple hosts, see [Docker Swarm Deployment](11_docker_swarm.md).

---

## 3. Dashboard (Overview Page)

### 3.1 Common Operations

The dashboard shows one row per task. This includes Single tasks that Master discovers in the same workspace, even if they ran from the CLI and exited without registering. The current execution’s client appears on the same row when registered. Independent clients have their own rows.

1. Click **Task ID** to view the task and its execution history.
2. Check **Task status** and **Client status** separately. **No heartbeat** finds tasks without a heartbeat record. They remain visible when **Show offline** is cleared. Local CLI Singles can connect without a heartbeat.
3. Search by task ID, DUT, workflow, client ID, host, or mission. Sort and page through the results.
4. **Show self** includes Master. **Show remove** exposes **Unregister** for online clients and **Delete** for offline records. Select multiple registrations for batch removal. Tasks without registrations have no checkbox. Removing registrations preserves tasks and workspaces.
5. **Show stop** reveals available stop actions. Click **Tasks** in the header to open the task list.

Master applies search and status filters before pagination. If a task is missing, clear the filters and check that Master is serving the original management root.

After restarting Master, use the same `WORKSPACE` and the address printed at startup. When the task and process states differ, **Task status** shows both, for example `cancelled · stopped`. Use the process state to choose an action.

- **Running**. Once CMD is available, **Open** connects to the current execution.
- **Stopped** or **Failed**. **Open** shows saved stages and files for a prepared task directory directly under this management root when a progress file is available. Viewing it leaves the process stopped. **Saved Workspaces** lists these local snapshots. Both views require the Master's CMD service, enabled by `make as_master` or `--export-cmd-api`.
- **Task ID → Resume task** submits immediately. If preparation failed, fix the reported problem and click **Retry preparation**.
- To change settings, open **Saved progress → Relaunch** or use **Saved Workspaces → Open → Relaunch**. A Single allows **Backend** and **Configuration file** overrides. Leave **Stage index** blank to resume saved progress. Selecting a stage fills in its zero-based index. The third stage has index `2`.
- Back up the workspace before rewinding. A rewind resets saved progress for the selected stage and all later stages, which must pass acceptance again. Reopening a specific Super stage requires accepted evidence and an explicit **Instruction**. Click **Resume task** and connect to the new execution from Tasks.

Opening another Dashboard tab in the same browser shows **Dashboard opened in another tab** on the previous tab. The previous tab stops contacting Master and cancels pending requests. Choose **Reactivate this tab** to reload it and resume refreshes.

The list and Detail progress bars count completed and skipped stages, with separate completed and skipped totals. Starting the last stage does not fill the bar. Legacy records without stage state show completion as unavailable rather than inferring completion from the current stage index.

### 3.2 Offline Cleanup Policy

Enable **Auto-delete offline** to let the active Dashboard check registrations during refresh. **Settings** defaults to a 30-second check interval and an offline threshold of 60 minutes. The browser saves these settings locally.

Only filtered registrations on the current page are eligible. Master itself is excluded. Searching, changing pages or clearing **Show offline** changes the scope. Closing the active Dashboard stops cleanup. Removing a registration preserves the task, execution history and workspace.

---

## 4. Launch (Task Creation Page)

### 4.1 Standard Workflow

1. In **Workflow**, select **Application / Workflow** and **Single** or **Multi**. Choose a profile for Multi. Review the source requirements and fill in any preparation options and upstream artifacts.
2. Browse `UCAgent/examples/` in **Source files**, enter the DUT directory in the same browser, then check the files to use. The first selection sets the current directory as the DUT source. To select files across subdirectories, first click **Select DUT Directory** in their common parent directory. Selected files appear in a table where their tags can be changed or rows removed. To add another location, enter it in **Add source path** and click **Add Path**.
3. Recheck the suggested file roles after switching workflows. Workflow settings, preparation options and input references reset. Confirm the DUT name in **Launch Settings** and choose the task name, backend, configuration, output directory, executor and CLI flags as needed.
4. Edit values in **Environment Variables**. The table initially shows three rows, with controls to adjust the visible count, expand all rows, add variables and delete rows. Inherited credentials stay masked. Only explicitly edited values are submitted as overrides. Only environment variables configured as required block launch. Literal values and references continue to use inherited values.
5. A yellow reminder lists missing requirements such as the DUT directory, required file categories for the workflow, workflow or environment variables. Complete them, review **Resolved Command Preview** and click **Launch Task**. Successful submissions display the task ID and a task link. Failed submissions show the reason. **Latest Response** is initially collapsed and can be expanded to inspect the receipt.

The browser starts in the `examples/` directory beside the source installation. Directories in `launch.file_browser_roots` appear as additional roots. If none of these directories exist, the browser opens the Master workspace. Paths added with **Add Path** last for the current Master process. Put paths in the configuration to retain them across restarts. Launch copies only the selected files, preserves their paths relative to the DUT source directory, and writes prepared files into a new task directory.

Follow the selected workflow's input requirements.

- For `toffee-ut:ut`, select one **Main RTL** and one **Verification Needs** file. Main RTL and **Extra RTL** supply `ut_rtl_dirs`. Verification Needs and **Spec** supply `ut_documents`. **Other Source** files are copied but excluded from automatic inventory. Select the actual RTL files individually because Launch does not expand `.f` lists.
- ToffeeUT places raw files under `<DUT>/` and preserves existing project layouts. Use the staged workspace paths in explicit file lists and point `runtime_options.ut_native_build_recipe.source_file` to the selected main file. Preview and submission check explicit file and directory selectors against the files that Launch will copy.
- For `formal:formal`, only **Main RTL** is mandatory. For `toffee-ut:bug_review`, select the complete handoff from `prepare-review`. Use the CLI on an existing project for `review`, `adopt` and `fix`.
- For DesignWithPPA, tag `README.md` as **Case README** and Markdown specifications as **Specification**. The `unit-design-tdd` workflow requires at least one specification. Specifications beside the README go into the case’s `spec/` directory. Existing paths under `spec/` are preserved. If two files map to the same path, select only one. Set `design_with_ppa.repo.source_path` to the Git repository for `repo-module-tdd`.
- `rtl2spec:generic-design-document` needs the module and its dependencies. Leaving **Output Directory** blank selects the default `output`. Unfinished tasks resume in the original resolved directory after any existing evidence passes validation. For the `-fmagent` variant enable `fmagent.enabled` and supply an FM-Agent installation or reusable inputs. This variant requires empty outputs. Inspect history after exit and create a fresh task to run it again.
- `act4:xiangshan-v3-handoff` uses application-specific resource settings. Select the handoff inputs and set **Config Path** as needed.

For ToffeeUT and Formal tasks created with file labels, keep the input selection record in `.ucagent/`. If it is missing, restore the original record or create a new task. This prevents a different set of files from being used on restart.

**Upload Files** stages local files by filename. Select files from a server directory to preserve a directory tree or distinguish duplicate filenames. Each upload can supply one accepted task. Preparation failures retain the upload for **Retry preparation**. Successful preparation or explicit task deletion releases it. To launch another task, upload again. A normal Master shutdown removes unclaimed uploads.

Select **Apply YAML Config** to load launch settings and file categories. File references, including `config`, resolve from the YAML file’s directory and must stay inside the browser root. For a manually selected configuration inside the source directory, select it as **Config**. The task uses the copy prepared by the workflow. Applying another manifest restores omitted fields to their pre-import values and preserves subsequent manual edits. A backend declared in the selected configuration can be named in the YAML. Wait for the updated preview before submitting.

When a source configuration uses relative paths in `include`, `ref` or `expand`, tag every directly or indirectly referenced fragment as **Config** or list it in `files.config`. Missing selections block preview and submission.

For example, next to `Adder.v` and `README.md`, create `defaults.yaml` containing `seed: 42` and `knobs.yaml` containing `runtime_options: {ut_run_seed: "$(ref: defaults.yaml::seed)"}`. Save this manifest as `launch.yaml` in the same directory, select it and click **Apply YAML Config**.

```yaml
workflow: toffee-ut:ut
agent_mode: single
dut: Adder
config: knobs.yaml
files:
  main_rtl: Adder.v
  requirement: README.md
  config: [defaults.yaml]
```

To check launch and history without a model, choose `blank` under **Backend** and clear `loop`, `tui`, `mcp_server` and `exit_on_completion` under **CLI Flags**. If the form reports missing model variables, delete the unused `OPENAI_MODEL`, `OPENAI_API_KEY` and `OPENAI_API_BASE` rows in **Environment Variables** for this launch. Click **Launch Task**. After launch, check that `runtime_options.ut_run_seed` is `42` in the task’s `.ucagent/runtime_config.json`.

Leave **Config Path** blank to use the Multi profile configuration, then `launch.default_args.config`, then the default `config.yaml` search. Relative defaults are resolved from the Master management root before starting the child. A file named `config.yaml` selected as **Other Source** stays a data file. Set **Config Path** explicitly to override the default.

The **Backend** list follows the selected mode, workflow, Multi launch profile and **Config Path**. A valid selection is retained when these change. Multi excludes `blank`. Preview and submission also check the configured default when the backend field is empty. If the backend is unavailable, choose a valid one or correct the configuration.

Enable **Batch** and use **Add YAML Tasks** for server-side YAML files. **Launch Batch** submits them in order with shared mode, workflow, configuration, output, execution settings and environment. Each item uses its own source and task name. YAML launch fields such as `backend` take precedence over form defaults. A file that fails to parse or submit stays in the queue with its error. Other files continue. Correct the file and click **Launch Batch** again to reread failed entries and skip accepted tasks. **Clear Batch** empties the page queue for another batch, including previously used paths. Submitted tasks remain in Master.

Use `dut` for the module and `task_name` for an optional task name. Each YAML file can set `workflow`, `agent_mode` (`single` or `multi`), `launch_profile` (Multi), `workflow_settings`, `preparation` and `inputs`. Use the selected workflow’s roles in `files`. In mixed batches, entries that switch workflows use their own workflow settings, preparation options and input references.

### 4.2 Settings and Execution

CLI controls are generated from `launch.default_args`. The command preview reuses the executor's command builder. Task paths, client identities and service ports use placeholders until launch. Previewing does not allocate a task ID or create a task directory, and credentials are masked.

| Control | Effect |
| --- | --- |
| **Launch Mode Availability** | Shows availability and the reason for the selected executor. Valid `launch_mode` values are `process`, `docker`, `docker_swarm` and `k8s`. Multi uses `process` only. |
| **Workspace Base** | Sets the archive extraction location. Web Launch prepares numbered tasks directly under the management root, regardless of this field. |
| **Master Override** | Sets the Single child’s heartbeat destination as `host:port [access_key]`. Leave blank for the current Master. Multi always uses the current Master. |
| **Force Stage Index** | Uses zero-based stage numbers. Normally leave it blank. Section 3.1 describes the effect of rewinding. |
| **Extra Args** | Enter one command-line argument per line. Put an option and its value on separate lines. Empty lines are ignored. |

Fill in simple preparation fields and required artifacts under **Workflow**. Each artifact needs `task_id`, `client_id` and `path` from an accepted execution. **Advanced task options** accepts workflow settings and complex preparation options as JSON objects.

Single supports configured processes and containers. Container nodes need the task directory mounted at the same absolute path. Multi runs local Super processes using `multi.global.launch_profiles`, `multi.global.policy.max_parallel_supers` and named resource capacities in `multi.global.policy.resources`. Preview and submission validate preparation options. For later preparation failures, inspect the preparation log and use **Retry preparation** after correcting the cause. Use **Resume task** for finished tasks with a prepared directory. Both actions keep the task ID. Web Multi checks the business configuration against the first dispatch. Restore the original settings or create a new task if they changed.

### 4.3 Parallel Task Limit and Waiting Queue

`master_api.max_task_count` controls the maximum number of tasks Master can execute simultaneously, defaulting to 100:

1. Tasks launched after reaching the limit enter the waiting state and do not occupy execution quota
2. Once a task finishes and releases quota, waiting tasks are automatically launched in launch order
3. The dashboard includes waiting tasks. On the Tasks page, waiting tasks appear only in the Launch Queue panel.
4. The Launch Queue panel supports drag-and-drop or ▲▼ buttons to adjust the launch order of waiting tasks; resubmitted tasks are placed at the end of the queue
5. The Waiting statistic on the Master page is displayed at the same level as TOTAL/ONLINE/OFFLINE to show the current number of waiting tasks
6. The Tasks page summary bar persistently displays the current maximum concurrency (`master_api.max_task_count`)
7. In **Tasks**, enable **Show delete**, then click **Cancel** in **Launch Queue**. Cancellation removes the queue record and uploads awaiting preparation. Prepared workspaces are retained. Cancelling a queued Single resume restores the previous execution. The next resume starts with the settings from that execution.

### 4.4 Launch API

In a YAML manifest, set `dut` to the module name and map roles to relative paths or lists of paths under `files`. The API uses `dut_name` and the role IDs returned by the workflow. For example, ToffeeUT’s `files.main_rtl` in YAML corresponds to `main_verilog` in the API.

1. Read `GET /api/launch/workflows`. Browse with `GET /api/launch/file-roots` and `GET /api/launch/files`, add a root with `POST /api/launch/file-roots`, or upload with `POST /api/launch/upload`. Use `POST /api/launch/apply-yaml` to parse a manifest.
2. The backend list in `GET /api/launch/config` applies to the initial Single selection. For other selections, send `agent_mode`, `workflow` and the Multi `launch_profile` to `POST /api/launch/backends` as JSON. If configuration references use `{DUT}` or `{OUT}`, send the same `dut_name` and `output` as in the preview. When specifying `config`, include the same source and file fields as in the preview.
3. Send JSON to `POST /api/launch/preview`. Use an array of relative paths for `source_files` and a path-to-role mapping for `source_categories`. Use objects for `launch_options`, `env`, `workflow_settings`, `preparation` and `inputs`. Submit form data to `POST /api/launch/start`, encoding arrays and objects as JSON strings. Preview and backend lookup can also reuse those encoded fields.
4. Query `GET /api/dashboard`, `GET /api/tasks` and `GET /api/task/{task_id}`. The detail response lists available `actions` and blockers. Use `GET /api/task/{task_id}/history` for history and `GET /api/task/{task_id}/execution/{client_id}` for one execution.
5. Read events with `GET /api/task/{task_id}/events?client_id={client_id}`. Pass a URL-encoded path from `saved_files` to `GET /api/task/{task_id}/execution/{client_id}/file?path=...`. Send `POST /api/history/viewer?task={task_id}&client={client_id}` and open the returned `url`.

For server files, use the browser root ID as `source_root` and the relative DUT directory as `source_path`. For uploads, use the returned `root.id` and `upload_id` with an empty `source_path`. Only one task can claim an upload. Stop and relaunch requests must specify the intended execution’s `client_id` as `expected_client_id`. On HTTP 409, refresh and verify the execution identity.

Run this Python example from the repository root with `httpx` installed and a local, password-free Master on its default port. It uploads Adder, starts a `blank` task, stops it, resumes it and stops it again. Expect the same task number both times, first with one execution ID and then with two.

```python
import json
import time
from pathlib import Path

import httpx


def request(method, path, **kwargs):
    """Return one successful Master response."""
    response = client.request(method, path, **kwargs)
    response.raise_for_status()
    return response.json()


def wait_for(action, client_id):
    """Wait for an action on the intended execution only."""
    for _ in range(120):
        task = request("GET", task_path)["task"]
        if task["client_id"] != client_id or task["process_status"] == "failed":
            raise RuntimeError((task["task_id"], task["process_status"], task["client_id"]))
        if task["actions"].get(action):
            return
        time.sleep(1)
    raise TimeoutError((task_path, action))


with httpx.Client(base_url="http://127.0.0.1:8800", timeout=30, trust_env=False) as client:
    roles = {"Adder.v": "main_verilog", "README.md": "requirement"}
    files = [("files", (name, Path("examples/Adder", name).read_bytes())) for name in roles]
    upload = request("POST", "/api/launch/upload", files=files)
    fields = {
        "agent_mode": "single", "workflow": "toffee-ut:ut", "backend": "blank",
        "dut_name": "Adder", "source_root": upload["root"]["id"], "source_path": "",
        "upload_id": upload["upload_id"], "source_files": list(roles), "source_categories": roles,
        "launch_options": {"mcp_server": False, "loop": False, "tui": False, "exit_on_completion": False},
    }
    print(request("POST", "/api/launch/preview", json=fields)["command"])
    form = {k: v if isinstance(v, str) else json.dumps(v) for k, v in fields.items()}
    task = request("POST", "/api/launch/start", data=form)["task"]
    task_path = "/api/task/" + task["task_id"]
    for attempt in range(2):
        cid = task["client_id"]
        wait_for("connect", cid)
        request("POST", task_path + "/stop", json={"expected_client_id": cid})
        wait_for("resume", cid)
        history = request("GET", task_path + "/history")["history"]
        print(task_path, [run["client_id"] for run in history])
        if attempt == 0:
            task = request("POST", "/api/relaunch", json={
                "task_id": task["task_id"], "expected_client_id": cid,
            })["task"]
```

### 4.5 Migrating from Projects and the previous Launch API {#master-api-migration}

The **Projects** page has been removed. Use **Dashboard** and **Tasks** to find tasks under this management root, and **Launch** to create tasks. **Add Path** adds an input source without importing tasks from another root. Start Global from the CLI or TUI. For existing directories and Make commands, see [Upgrading from project workspaces](15_workspaces.md#workspace-migration).

| Previous client operation | Current Master API |
| --- | --- |
| Register or list projects at `/api/projects` and start one with `POST /api/projects/{project_id}/start` | Query `GET /api/dashboard` or `GET /api/tasks`. For an existing task, check `actions` in `GET /api/task/{task_id}` and call `POST /api/relaunch` if resume is available. |
| Stage files with `POST /api/workspace`, then import, edit, or apply YAML | Edit source files before submission. Browse with `GET /api/launch/files` or upload with `POST /api/launch/upload`. Parse manifests with `POST /api/launch/apply-yaml`. |
| Query `/api/launch/simulators`, pick a module, run Picker, or compile separately | Check input requirements with `GET /api/launch/workflows` and backend choices with `POST /api/launch/backends`. The workflow handles preparation and builds. |
| Start from a staging workspace | Send JSON to `POST /api/launch/preview`, then form data to `POST /api/launch/start`. Track preparation and execution with the returned `task_id`. |
| Download an archive from `/api/workspace/{workspace_id}/download` | Master no longer serves this archive endpoint. For files retained from a specific execution, query `GET /api/task/{task_id}/history`, then use the `client_id` and a path from `saved_files` as shown in section 4.4. |

`GET /api/workspaces` and `GET /api/workspace/{workspace_id}/files` still list current workspaces and files. Resuming keeps the `task_id` and assigns a new `client_id`. See section 5.1 for how to pass `expected_client_id` when stopping, deleting, or resuming a task.

---

## 5. Tasks (Managed Tasks)

### 5.1 Page Capabilities

1. Filter by status, keyword, and DUT (waiting tasks are only displayed in the Launch Queue panel, see 4.3)
2. Paginate through tasks
3. Inspect the task command, current execution and PID
4. View stdout/stderr logs
5. Enable **Show delete** for **Stop**, **Delete** and queue **Cancel**. Stopping retains the record. Delete a finished execution separately to archive it and remove it from the current list. Clients must include `expected_client_id` in the JSON body of `POST /api/task/{task_id}/stop` or the query string of `DELETE /api/task/{task_id}`. When relaunching an existing execution, include `expected_client_id` in the JSON body of `POST /api/relaunch` as well. Refresh after a conflict. Open tasks with the same task number from different roots in separate Masters.
6. Adjust the launch order of waiting tasks and cancel waiting tasks in the Launch Queue panel (see 4.3)

For running managed tasks, **Stop** requests a clean shutdown through the child command service. If the service is unavailable or rejects shutdown, Master can terminate the executor. After acceptance it allows 30 seconds for cleanup. An identity conflict requires a refresh. Deleting a failed preparation releases the task name and preserves the partial directory and history. To retry under the same task ID, keep the record and use **Retry preparation**.

### 5.2 Typical Troubleshooting Path

1. Task stuck in starting: First check the command and environment variable expansion results
2. Task failed: Prioritize checking stderr, then check workspace and DUT parameters
3. Agent not registered: Check --master address, key, and network connectivity
4. Task always waiting: Parallel tasks have reached the `master_api.max_task_count` limit; the queue position is visible in the details page, wait for automatic launch or cancel the task

For `HTTP listeners failed to start`, the error identifies the service and conflicting TCP address or Unix socket path. Automatically generated socket paths fall back to a unique name when occupied; service status and heartbeats report the actual path. An explicitly configured `--sock` path still fails on a conflict, and existing paths are never automatically deleted.

### 5.3 Paged History and Long Runs

Tasks and the waiting queue paginate via server cursors with up to 100 entries per page (queue reordering applies only within the current contiguous window). On the task detail page, Executions / Subs let you page through archived runs and Subs and open execution-scoped details; Dashboard search and pagination also run server-side so background refreshes no longer pull full history.

Click **CMD** in the task row or **Connect to execution** in its details to open the running console. After a normal Single shutdown, **View execution** shows the saved stages, events and retained files. **Executions** lists one entry after the first stop and two after resuming and stopping again, each with its own `client_id`. Live links to the previous execution return 409 after resume. Reconnect from the task details.

Management records live in `.ucagent/master_db/management.sqlite3`. See [Task Workspaces](15_workspaces.md) for choosing and reusing a management root.

---

## 6. Advanced Operations on Agent Page

The left sidebar shows stages, tool call counts, then Agent Status. Each panel scrolls independently. Drag the horizontal separators to adjust panel heights; proportions are saved automatically and Reset UI restores the defaults. Agent Status wraps multiple fields onto each row as space allows.

### 6.1 Stage Quick Controls

The stage list and Master Detail show completed stages in green, the current stage in red, and skipped stages in yellow, with status labels, stage indices, failure counts, and elapsed time. Saved workspaces use the same presentation.

On a live Agent, **HM** toggles human review for the current stage or an editable stage. **Skip** appears only when the skip flag can be edited. Read-only history and saved workspaces do not offer these toggles.

**LF** controls failure suggestions and **LP** controls pass review. Both are off by default. Enable the corresponding [LLM Check](06_llm_check.md) feature to see its per-stage and bulk controls.

### 6.2 Bulk Stage Controls

Select editable stages to use **HM On/Off**, **Skip/Unskip**, **LFail On/Off** or **LPass On/Off**. In a saved workspace, selecting a stage sets the relaunch starting point.

### 6.3 Stage Artifact Review

Choose a task in **Saved Workspaces** to browse its current files. Use **View** for the modal or **Open in browser** for a standalone preview. Relative Markdown links and images stay in the selected workspace. Click **Wave** next to a supported waveform to open the viewer. See [file previews](10_runtime_control.md).

- **Show Files** is on by default. **Max files** defaults to 10 files per group.
- **Current Content** is off by default to show the version saved at the stage. Turn it on to read the current workspace, including later edits. To review a specific run, verify its ID and retained files in **View execution**.
- **Show Git Diff** is off by default. Enable it to see modified and untracked workspace files. The browser remembers the selection.
- Download the **Workspace** from the file manager. In writable workspaces use **New File**, **Upload**, **Rename** and **Edit**. Enable **Show delete** to reveal deletion controls.

The file viewer defaults to approximately 92% of the viewport width and 88% of its height, with scrolling available immediately and fixed header/footer controls. Drag its edges to resize and retain the layout; Reset size in the title bar restores only the file viewer to its large centered default.

Master’s `/view/` opens the management root. Choose the full task directory name and then the results directory once it exists. For example, replace the task directory in `/view/task-1@Adder@toffee-ut@ut/ut_project/results` with your actual directory name. The task’s CMD proxy starts at its own workspace, so append `/view/ut_project/results` directly to that proxy address. Click a file to preview it. Master’s private database directory is reserved for server use.

Standalone directory and file previews use the theme saved by Master in the current browser. Choose **Dark**, **Light**, or **Graphite** in the preview header to also update open pages on the same Master origin.

### 6.4 Message and Console

Open a running Single or Super from **Tasks**. Use **Agents** to inspect children and check the execution and attempt when selecting a Sub.

Single, Super and Sub share the stage, tools, statistics, file and output layout. The two buttons switch one output panel. **Message** opens first and shows user input, model replies, published reasoning and tool exchanges. **Console** shows stage and service diagnostics, standard output and errors, commands and their results. HTTP access records and duplicate terminal echoes stay out of both views. Each channel keeps its cursor, unread count, scroll position and draft. **Clear** affects only the selected channel in this tab. Multiple dashboards can remain open alongside TUI.

When intervention is needed, the strip above the buttons shows **Details** and the actions allowed by the current issue. Details is read-only. Confirm a reply, budget addition, review or resume in its dialog. If the issue or revision has changed, refresh before acting. Sub guidance goes to the parent Super. A shared Sub edits the Super workspace directly. An isolated Sub uses its own attempt directory. File operations and Xpra use the selected workspace.

**History** reads frozen snapshots and retained output. Missing data is marked unavailable. Changed file names alone do not establish that a copy was saved. See [Xpra](09_web_xpra.md) for opening saved artifacts and [Global Agent](13_global_agent.md#local-message-and-log-archives) for retention.

---

### 6.5 Report and Waveform Synchronization

Launch uses the prepared task directory directly (`use_zip_workspace: false`). Reports and waveforms remain in that directory. For viewers that require the original run path, see the [VCS viewer guide](10_vcs.md) and [UVS setup](15_simulators.md#uvs).

---

## 7. Web Terminal and Access Modes

### 7.1 Two Common Modes

1. web-console: Browser console mode (independent Web entry)
2. web-terminal: Web terminal mode (can run in parallel with local terminals)

Use `--web-terminal` when you also need local interaction. [Xpra](09_web_xpra.md) uses a separate connection and can run alongside either mode.

### 7.2 Multi-Session Recommendations

When enabling multiple terminal sessions, it is recommended to distinguish tasks via different URLs/tabs to avoid accidental operations.

The Agent page Runtime command bar keeps directories separate by page and workspace. Switching workspaces returns to the selected workspace root. Path completion follows the current session directory and preserves the command prefix, quoting paths that contain spaces.

---

## 8. Proxy and Network Notes

Master supports unified proxy forwarding to task/agent cmd, terminal, and web-console access paths.

When connection issues occur, troubleshoot in the following order:

1. Master page visible but sub-pages fail: Check proxy paths and authentication
2. Page opens but WS is unstable: Check if the reverse proxy/gateway allows websocket
3. Local connects but remote does not: Check binding address (127.0.0.1 vs 0.0.0.0)

---

## 9. Security and Permission Recommendations

1. Always enable password protection for public or shared networks
2. Use gateway authentication and TLS when exposing externally
3. Regularly clean up offline Agents and invalid task records

---

## 10. FAQ

### Q1: Why can an accepted task fail during execution?

Prioritize checking:

1. Whether the backend is available
2. Whether launch environment variables are complete
3. Whether the master address and key are correct

### Q2: Why can’t I open a running Agent from Tasks?

Open the task details in **Tasks** and check the CMD service status and logs. Once the service is ready, click **Connect to execution**. After a resume, use the new execution link.

### Q3: When to use TUI and when to use Web?

1. TUI: Local quick debugging, fine-grained command operations
2. Web: Centralized management, multi-task operations, remote collaboration
