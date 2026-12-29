
# Web Master User Guide

In the Global Console, use `/agents` to list tasks. In the shell, `ucagent tasks --root DIR` lists basic actions. Check restart eligibility with `ucagent resume TASK --root DIR --preview`.

See [Task Workspaces](15_workspaces.md) for the shared CLI and Web layout.

This document provides the complete operational workflow for UCAgent Web Master:

1. View task and client status on the Master dashboard
2. Select DUT sources and Single/Multi mode in Launch, configure settings and start tasks
3. Manage tasks on the **Tasks** page
4. Perform batch stage operations and review results on the Agent page

---

## 1. Feature Overview

Web Master is not just a status display; it is a complete task management entry point. Core capabilities include:

1. Dashboard separates managed tasks from external clients and supports task controls, filtering, sorting, paging and registration cleanup
2. Launch supports local file uploads, server directory selection, workflow selection and execution settings
3. **Tasks** offers the same task controls as Dashboard along with filters, logs and queue ordering
4. Agent: Stage quick actions (HM/Skip/LFail/LPass), stage file viewing, and Diff comparison
5. Web Terminal: Online terminal access (can run in parallel with local terminals)

---

## 2. Quick Start

### 2.1 Starting Master

The management console connects to the workspace Master without creating an Agent, workflow or model session. Use `help` for commands and `status` for listeners and tasks. `--default-backend` sets the default backend for child tasks only. Run `loop` and `chat` in a task terminal.

In the management TUI, enter `q`, press Ctrl+Q or click **Close TUI** to return to Console. Esc stays at the root and Ctrl+C clears input. Enter `tui` to reopen the panel or `q` to close this management process and release its listeners. The terminal lists running top-level tasks in this root. Background tasks continue. Closing a browser tab only disconnects that client. `--ui none` skips local input.

```bash

# Source repository: persistent ./workspace by default

make as_master

# Select another management root

make as_master WORKSPACE=workspace_B

# Installed command

ucagent master
```

The terminal shows the UCAgent logo and version, workspace path, and the address and start time of each active service. Open the Web page at the address on the `master ready at` line. Enter `tui` for live tasks and press Ctrl+Q to return to the console.

Default access address:

```text
http://127.0.0.1:8800
```

The default listener is `127.0.0.1:8800`. `--listen 127.0.0.1:0` asks the OS for a free port. An occupied fixed port fails at startup. For remote access, choose an explicit network address and set `--password-file` for the dashboard and `--key-file` for registration. Protect both files. The optional command service uses `--cmd-password-file`.

If password protection is required:

```bash
ucagent master --password-file ./master.password --key-file ./registration.key
```

This password protects the HTTP pages as well as all four task/agent terminal and Web Console WebSocket proxies—each proxy authenticates Master credentials first before connecting upstream with child credentials. Without a password, pages and proxies allow unauthenticated access, so never expose a passwordless Master on an untrusted network. For heartbeat registration, pass `--key-file FILE` on Master and `--connect-master HOST:PORT --connect-key-file FILE` to each Agent.

Starting Master itself requires no model URL, API key, or model name. To spawn child Agents from the Launch page, set the model environment variables on the Master process so child environments can inherit them.

To run Master and child Agents in Docker Swarm, set up a 2- or 3-node cluster following the [Docker Swarm deployment guide](11_docker_swarm.md), then run `make swarm_master` on a manager node. This starts Master Web and sets `docker_swarm` as the Launch page's default mode.

### Tasks in the same workspace

Use **Launch → New Task** to select a DUT directory and workflow, enter the module name, and choose **Single** or **Multi**. Single creates an independent verification task. Multi creates a Super that delegates to Subs according to its workflow. Each new task gets a separate directory under the Master management root.

CLI, Make, Web and Global share one Master, preparation queue and execution capacity per root. Local submission starts a loopback service on demand. `master` adds a separately authenticated Web listener. Closing it or leaving a page keeps tasks running. Open the listener with `master` at the management root. A managed workflow rejects `master_api_start` inside its own task directory. Start and access Global sessions in a terminal. Web displays and manages the workflows they submit. File sources affect Launch browsing only. See [Task workspaces](15_workspaces.md).

The background Master exits after 60 idle seconds by default. Queued work, preparation, executions, uploads, pending acceptance, a Global controller or a Web listener keep it alive. The next submission discovers or starts the service. Keep capacity and deployment settings in `.ucagent/setting.yaml` under the management root. If explicit settings conflict with the running Master, let its work drain before restarting with the new policy.

Remote Agents can send heartbeats with `--connect-master`. Registration alone leaves the remote directory outside local task management.

### Shared Management for Single, Multi and Global

One Master writes each management root. Direct Single and Multi tasks and those orchestrated by Global share task listings, relaunch, stop, CMD control and events. The Web interface shows the same tasks.

- New tasks receive persistent sequential IDs such as `task-1`, and completed records remain accessible.
- In-place relaunches keep `task_id/workspace_id` while assigning a new `client_id`, and store preparation logs and accepted artifacts under `.ucagent/master_db/task_history/` (see [Global Agent](13_global_agent.md) for Global/Super/Sub text log locations).

Set project options in `.ucagent/setting.yaml` under the management root or pass `--override management.max_task_count=1` when starting Master. The limit must be a positive integer. Listener and workspace synchronization settings belong under `services.master`.

`deployment.launch_mode` accepts a single executor or an ordered, nonempty list such as `[docker, process]`. Launch selects the first available choice. If none is available, fix the environment or change the list. Each submission selects one executor. Master reports unknown settings, invalid executor names and incorrect types at startup.

Declare `deployment.default_env` as an ordered list. A name such as `TEAM_JOB` requires a value. A single-entry mapping sets a scalar default or references a variable such as `$TEAM_JOB`. References can use earlier assignments. Names use letters, digits and underscores and cannot begin with a digit. The preview masks credentials through chains of references.

`management.max_task_count` limits concurrent tasks in the root. Named resources draw on shared capacity. Only Supers count toward `max_parallel_supers`. Paused tasks release their resources once active writers have drained. See [Global Agent](13_global_agent.md) for orchestration rules.

In the Master Console or TUI, run `master_api_list --tasks` for task summaries or `master_api_list --queue` for waiting tasks in queue order. Add `--after task-2` to continue after that record. Plain `master_api_list` lists connected instances. Dashboard and Tasks share the source, execution mode, workflow, resources, queue position, preparation progress and acceptance state. Only successful executions with `evidence_status=accepted` can supply downstream artifacts.

In the Master Console or TUI, use `pause_task task-2` to pause, `continue_task task-2` to continue the current execution, `stop_tasks task-2` to stop and retain progress, or `cancel_task task-2` to withdraw a queued submission. Without a task ID, `stop_tasks` requests a stop for all tasks, including those queued or preparing, and reports each result.

To delete a task permanently, enter `delete_task task-2`, check the directory, then enter the full command shown with the current execution ID. Confirmation fails if the execution changed. See [workspace management](15_workspaces.md) for shell and Make commands.

### 2.2 Connecting Agent to Master

Tasks in the same management root already use its local Master. Add `--connect-master` to report heartbeats to an additional Master. Choose one example to start a task from the `Adder/` inputs in the [single-task guide](../01_start/02_normal_mode.md).

```bash
ucagent run Adder --app toffee-ut --ui tui --connect-master 127.0.0.1:8800 --connect-key-file ./registration.key
```

When no registration key is configured:

```bash
ucagent run Adder --app toffee-ut --ui tui --connect-master 127.0.0.1:8800
```

Custom heartbeat clients send a JSON object with a nonempty string `id` to `POST /api/register`. Use booleans for `client_exit` and `force`, and objects for `web_console` and `terminal_api`. Master determines the launch task ID from its task binding. Omit services you are not reporting. Unknown top-level fields invalidate the registration.

### 2.3 Single-host container startup

These commands publish the management port only on localhost. They persist tasks, execution records and waveform signing keys separately. The `--cmd-api` flag enables **Saved Workspaces**.

```bash
mkdir -p web_management
mkdir -p -m 700 web_executions
docker run --init -it --rm -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent master /workspaces --listen 0.0.0.0:8800 --cmd-api  # Start Master inside the container
```

The example assumes the container runs as root. When recreating it after `--rm`, reuse the same user, mounts and absolute container paths.

- `web_management/` holds task directories and the management database.
- `web_executions/` mounts at `~/.ucagent/executions/` for local connection details, Web Single stage snapshots, events and retained files. Without this mount, tasks can still appear while their events and files are unavailable.
- The named volume `ucagent_web_waveform_keys` keeps the keys under `~/.ucagent/waveform_keys/` so **Wave** can reopen existing signed waveform links. Use a separate volume name for each independent deployment. Keep both the keys and execution records private and outside the workspace.

Visit `http://127.0.0.1:8800`. Container paths are rooted at `/workspaces`; place DUT inputs in the host mount directory or upload them through Launch. Configure model clients inside the container; host login state is not available unless mounted.

If child agents use LangChain, [configure the model API](01_direct.md#1-configure-the-model) on the host, then use this command instead of the `docker run` above. Bare variable names after `-e` let Docker read the current environment:

```bash
docker run --init -it --rm -e OPENAI_API_BASE -e OPENAI_API_KEY -e OPENAI_MODEL -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent master /workspaces --listen 0.0.0.0:8800 --cmd-api --default-backend langchain  # Pass API settings to child Agents
```

Alternatively, create `~/.ucagent_docker_env` and replace the placeholders below. Unlike a shell configuration, it must omit `export`, and comments must be on separate lines:

```dotenv
OPENAI_MODEL=<model_name>
OPENAI_API_KEY=<your_key>
OPENAI_API_BASE=https://<provider>/v1
# Optionally add OPENAI_CONTEXT_SIZE and OPENAI_OUTPUT_SIZE to suit the model
```

```bash
docker run --init -it --rm --env-file "$HOME/.ucagent_docker_env" -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" -v "$PWD/web_executions:/root/.ucagent/executions" -v ucagent_web_waveform_keys:/root/.ucagent/waveform_keys ghcr.io/xs-mlvp/ucagent:latest ucagent master /workspaces --listen 0.0.0.0:8800 --cmd-api --default-backend langchain  # Load child-Agent API settings from a file
```

Choose either `-e` or `--env-file`. Keep credential files private and out of version control. If `ghcr.io` is inaccessible, you can try `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest`, the mirror used in the project's Make configuration; availability depends on the mirror. For multiple hosts, see [Docker Swarm Deployment](11_docker_swarm.md).

---

## 3. Dashboard (Overview Page)

### 3.1 Common Operations

The dashboard shows each task and its current execution, including queued CLI and Web submissions. Independently registered external clients appear separately.

1. Click **Task ID** to view the task and its execution history.
2. **Managed tasks** shows queued, preparing, running, paused and finished tasks, even without a heartbeat. When a registration exists, select **Connection** for diagnostics.
3. Search by task ID, DUT, workflow, client ID, host, or mission. Sort and page through the results.
4. Switch to **External clients** to inspect online status. **Show self** includes Master. **Show remove** reveals **Unregister** for online clients and **Remove client** for offline records. You can also select multiple external registrations. Removal affects registrations only.
5. **Managed tasks** and **Tasks** share the same [task controls](#task-actions). Enable **Show delete** for applicable **Stop**, **Cancel** and **Delete Task** buttons.

Master applies search and status filters before pagination. If a task is missing, clear the filters and check that Master is serving the original management root.

After restarting Master, use the same `WORKSPACE` and the address printed at startup. **Task status** shows the primary task state. Hover over it to inspect the process state. A paused task can have a `running` process.

- **Running**. Once CMD is available, **Open** connects to the current execution.
- **Stopped** or **Failed**. **Open** shows saved stages and files for a prepared task directory directly under this management root when a progress file is available. Viewing it leaves the process stopped. **Saved Workspaces** lists these local snapshots. Both views require the Master's CMD service, enabled by `make as_master` or `--cmd-api`.
- Select **Task ID**, then **Resume task in Launch** or **Retry preparation in Launch** to [review an existing task](#existing-task). From **Saved progress** or **Saved Workspaces → Open**, optionally select one stage and click **Open in Launch**. These links only prefill the form. Choose **View execution** to inspect results.

Use **Open** to inspect live tool activity. Master’s saved display can lag behind the running task. In the task configuration, `services.master.display_snapshot_interval` sets the periodic check interval in seconds. It accepts positive integers and defaults to `30`. Workers check on heartbeats and refresh sooner when stages, Sub states, tool counts or activity indicators change. They capture a final snapshot on exit.

Opening another Dashboard tab in the same browser shows **Dashboard opened in another tab** on the previous tab. The previous tab stops contacting Master and cancels pending requests. Choose **Reactivate this tab** to reload it and resume refreshes.

The list and Detail progress bars count completed and skipped stages, with separate completed and skipped totals. Starting the last stage does not fill the bar. Records without stage state show completion as unavailable rather than inferring completion from the current stage index.

### 3.2 Offline Cleanup Policy

Offline cleanup runs while the active Dashboard shows **External clients** with **Auto-delete offline** enabled. **Settings** defaults to a 30-second check interval and an offline threshold of 60 minutes. The browser stores these preferences locally.

Only filtered registrations on the current page are eligible. Master itself is excluded. Searching, changing pages or clearing **Show offline** changes the scope. Closing the active Dashboard stops cleanup. Removing a registration preserves the task, execution history and workspace.

---

## 4. Launch

Use Launch to confirm new tasks, new executions and preparation retries. Opening, refreshing or switching forms never starts work. Pause, resume, review, add budget and finish verification on the live Agent page. Master dispatches queued work automatically.

### Resume Task {#existing-task}

1. Under **Resume Task**, select a task or enter its ID and click **Review current task**. Check the DUT, workflow, run mode, directory, previous execution ID and saved progress. Resolve any blockers shown. To change the DUT, source or workflow, choose **New Task**.
2. Click **Resume Task** for a stopped or failed execution. Blank fields preserve saved settings and progress. Single allows **Backend** and **Configuration file** overrides. Resuming a completed Single does not repeat completed work.
3. Use **Continue** for a live Super. After exit, expand **Launch options** to change settings. Blank fields inherit the last effective settings. Choose either **Reload last config** or **Configuration file**. Relative server paths resolve from the task directory. Click **Preview** to check the result or **Restore inherited settings** to clear changes. See [restart rules](00_lifecycle.md#super-resume).
4. **Stage index** starts at 0. Confirmation resets that stage and all later progress. A completed Super requires a stage. For unfinished work, leave it blank or select the current stage or an earlier accepted, unskipped stage. **Instruction** provides optional guidance for this run.
5. If preparation failed, inspect the preparation log and fix the cause. Click **Retry preparation** and confirm. Master archives the failed directory and prepares the original inputs again. On success, the task automatically enters the execution queue.
6. The receipt shows the same task ID and a new execution ID. Click **Open task** to inspect that execution. If another operator has started a different execution, stale links and submissions report a conflict. Click **Review current task** and check the details again. If only the receipt was lost, retry unchanged in the same tab so Master can reconcile the original submission.

### 4.1 New Task

1. Choose **Application / Workflow** and **Single** or **Multi** in **Workflow**. Select a profile for Multi. Fill in preparation options and any upstream artifact references. **Launch preview** lists the source requirements, effective settings and source fingerprint.
2. Open a DUT folder in **Source files**, select the files and check their roles. The first selection sets the current directory as the DUT source. To select across subdirectories, first open their common parent and choose **Directory actions → Select DUT Directory** on the right of the table header. Setting the DUT directory again clears the selection. Switching workflows resets workflow options and artifact references. Recheck the roles after a switch.
3. Review the task name, DUT name, backend, launch mode, configuration file and output directory in **Launch Settings**. This panel is on the right, or below the file list on narrow screens. The other groups start collapsed. Expand **Agent & execution**, **Services & logging** or **Advanced options** as needed.
4. Expand **Environment variables** to edit, add or remove rows. Initially three rows are visible. Adjust the count or expand the list. Credentials stay masked. Only edited values are submitted as overrides. Missing required variables block launch.
5. Review **Launch preview** and click **Launch Task** once. While Master responds the button shows **Launching…**. Once a receipt arrives, the form becomes a read-only view of the submitted inputs and **Task details**. Expand **Task receipt** to check the task and execution IDs. **Open Task** opens that execution. Choose **Create another task** to return to the form. A failed execution with a receipt is already registered. Use **Resume Task** to retry it.

#### Browsing and selecting files

The browser starts in the `examples/` directory beside the source installation. Configure additional roots in `management.file_browser_roots`. If none of these directories exist, the browser opens the Master workspace. To add a directory for the current Master process, click **Add path**, enter a server directory and press Enter.

- Expand **Folders** to browse sibling directories. Click a directory in the path to go back. Press `/` to focus the search box. The header checkbox affects only visible files and skips the contents of subdirectories.
- Click **Selected** to see all files chosen under this DUT. Open **···** on a row and choose **Open folder** to locate a file or **Remove** to deselect it. **Clear selection** deselects all files and keeps the DUT directory. These actions leave the source files on disk.
- Launch copies only the selected files, preserves their paths relative to the DUT source directory and writes prepared files into a new task directory.

Follow the selected workflow's input requirements.

- For `toffee-ut:ut`, select one **Main RTL** and one **Verification Needs** file. Main RTL and **Extra RTL** supply `ut_rtl_dirs`. Verification Needs and **Spec** supply `ut_documents`. **Other Source** files are copied but excluded from automatic inventory. Select the actual RTL files individually because Launch does not expand `.f` lists.
- ToffeeUT places raw files under `<DUT>/` and preserves existing project layouts. Use the staged workspace paths in explicit file lists and point `runtime_options.ut_native_build_recipe.source_file` to the selected main file. Preview and submission check explicit file and directory selectors against the files that Launch will copy.
- For `formal:formal`, only **Main RTL** is mandatory. For `toffee-ut:bug_review`, select the complete handoff from `prepare-review`. Use the CLI on an existing project for `review`, `adopt` and `fix`.
- For DesignWithPPA, tag `README.md` as **Case README** and Markdown specifications as **Specification**. The `unit-design-tdd` workflow requires at least one specification. Specifications beside the README go into the case’s `spec/` directory. Existing paths under `spec/` are preserved. If two files map to the same path, select only one. Set `design_with_ppa.repo.source_path` to the Git repository for `repo-module-tdd`.
- `rtl2spec:generic-design-document` needs the module and its dependencies. Leaving **Output Directory** blank selects the default `output`. Unfinished tasks resume in the original resolved directory after any existing evidence passes validation. For the `-fmagent` variant enable `fmagent.enabled` and supply an FM-Agent installation or reusable inputs. This variant requires empty outputs. Inspect history after exit and create a fresh task to run it again.
- `act4:xiangshan-v3-handoff` uses application-specific resource settings. Select the handoff inputs and set **Config Path** as needed.

For ToffeeUT and Formal tasks created with file labels, keep the input selection record in `.ucagent/`. If it is missing, restore the original record or create a new task. This prevents a different set of files from being used on restart.

**Upload files** stages local files by filename. Select files from a server directory to preserve a directory tree or distinguish duplicate filenames. Each upload can supply one accepted task. Preparation failures retain the upload for **Retry preparation**. Successful preparation or explicit task deletion releases it. To launch another task, upload again. A normal Master shutdown removes unclaimed uploads.

#### Launch manifests and task configuration

- **Apply YAML** loads launch settings and replaces the selection with the files and roles in a manifest. Click **Apply YAML** directly on an unchecked row or open **···** for a checked row. File references, including `config`, resolve from the manifest directory and must stay inside the browser root. Applying another manifest restores omitted fields to their pre-import values and preserves subsequent manual edits.
- Choose **··· → Use as Config** on a YAML row to mark the file in the DUT as **Config** and fill **Config Path** with its relative path. The task uses the copy prepared by the workflow. A manifest can select a backend declared in that configuration. Wait for the preview to update before submitting.

When a source configuration uses relative paths in `include`, `ref` or `expand`, tag every directly or indirectly referenced fragment as **Config** or list it in `files.config`. Missing selections block preview and submission.

For example, copy `Adder.v` and `README.md` from `examples/Adder/` into a new directory on the server. Open it with **Add path**. In that directory, create `defaults.yaml` containing `seed: 42` and `knobs.yaml` containing `runtime_options: {ut_run_seed: "$(ref: defaults.yaml::seed)"}`. Save this manifest as `launch.yaml` in the same directory and click **Apply YAML** on that row.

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

To inspect a Single launch and its history, select **Agent & execution → Current Agent model → Disabled**. Set **Loop** and **Exit On Completion** to **Off** in the same group. Turn off **Tui** and **Mcp Server** under **Services & logging**. Click **Launch Task**. Verify that `runtime_options.ut_run_seed` is `42` and `runtime_options.agent_model_enabled` is `false` in the task’s `.ucagent/runtime_config.json`.

#### Submitting, refreshing and creating another task

- **Task details** shows the current submission. It may still be queued, preparing or waiting for input. **Verified** requires both a successful outcome and accepted evidence. **Execution progress** tracks multiple executions, including Batch and Resume Task submissions. **Dismiss** clears this tab’s tracking list while keeping the current details open. It leaves the tasks running.
- If the receipt is missing, leave the form unchanged and click **Retry submission** in the same tab. If you already refreshed or changed the inputs, check **Tasks** for the original submission first.
- Refreshing queries confirmed executions by management root, task ID and execution ID. If a task has resumed, **Open Task** on the original receipt takes you to the earlier execution’s history. The page does not persist form values or unconfirmed submission keys.
- **Create another task** clears the task name and retains reusable server file selections and settings. Upload local inputs again for a new task. After a refresh, creating another task starts from the initial form.

#### Configuration inheritance

When **Config Path** shows **Default**, Master resolves the file. Paths inside the management root appear relative to that root. Hover to see the full path. A relative path entered by hand resolves from the DUT directory, even if the text is identical. For example, the default `config.yaml` may belong to the management root. Typing `config.yaml` requires selecting the file in the DUT and tagging it as **Config**.

The first declared default wins in this order — `management.target_configs` for the workflow, the selected profile, `management.task_config`, then the project bound at Master startup. A missing file is an error. Resolve relative declarations from their containing file. Enter an absolute path for an external configuration and keep it and its local references inside the selected browse root. A `config.yaml` marked **Other Source** stays input data.

The **Backend** list follows the selected mode, workflow, Multi launch profile and **Config Path**. A valid selection is retained when these change. Preview and submission also check the configured default when you leave the backend unchanged. If the backend is unavailable, choose a valid one or correct the configuration.

#### Batch submission

Enable **Batch**, check server-side YAML manifests and click **Add YAML Tasks**. **Launch Batch** submits them in order with shared mode, workflow, configuration, output, execution settings and environment. Each item uses its own source and task name. YAML launch fields such as `backend` take precedence over form defaults. A file that fails to parse or submit stays in the queue with its error. Other files continue. After a parsing error or an explicit form rejection, correct the file and click **Launch Batch** to reread that YAML entry. If a connection failure left the outcome unknown, the page resends the original fields and key for that entry to recover its receipt. This retry ignores later YAML and shared form edits. Each receipt links to its task and shows the execution ID. Batch skips entries that already have a receipt, even if execution failed. Open the task and use **Resume Task** to retry it. **Clear Batch** empties the page queue for another batch, including previously used paths. Submitted tasks remain in Master.

Use `dut` for the module and `task_name` for an optional task name. Each YAML file can set `workflow`, `agent_mode` (`single` or `multi`), `launch_profile` (Multi), `workflow_settings`, `preparation` and `inputs`. Use the selected workflow’s roles in `files`. In mixed batches, entries that switch workflows use their own workflow settings, preparation options and input references.

### 4.2 Settings and Execution

Fields marked **Default** display the resolved settings. Leaving them unchanged preserves inheritance. For selectors that support inheritance, choose the first option marked **Default** to restore it. Clear **Config Path** or **Output Directory** and leave the field to restore its default. **Reset** clears the task name and resets launch settings, workflow options, artifact references and environment edits. It keeps the workflow and selected files.

Configure the interface and services in `management.web` and managed task defaults in `management.task_defaults`. Backend and Use Skill inherit the workflow and task configuration by default. Administrators can set explicit defaults and operators can select values on the form. The command preview reuses the executor's command builder. Task paths, client identities and service ports use placeholders until launch. Previewing does not allocate a task ID or create a task directory, and credentials are masked.

- Setting `mcp_server=false` disables MCP even when `management.web.services.mcp.mode` is `restricted`. When MCP is enabled, `mcp_server_no_file_tools` controls file tools. The listener inherits the host and port from `management.web.services.mcp`.
- Enabling `management.web.services.web_console.enabled` selects the browser console. Setting `management.web.ui.mode=web` also enables it and conflicts with explicitly disabling the service.
- Set `enabled` under `management.web.logging`. The optional `file` and `message_file` fields take distinct filenames without directories. Single writes under `log/` in the numbered task directory. Each Super execution uses its own `log/<task-id>/<client-id>/`. Disabling logging suppresses inherited paths. Selecting a file and disabling logging in the same request is an error.

| Control | Effect |
| --- | --- |
| **Launch preview** | Shows availability and the reason for the selected executor. Valid `launch_mode` values are `process`, `docker`, `docker_swarm` and `k8s`. Multi uses `process` only. |
| **Workspace Base** | Sets the archive extraction location. Web Launch prepares numbered tasks directly under the management root, regardless of this field. |
| **Master Override** | Adds an extra heartbeat observer for Single at `host:port [access_key]`. The current Master retains scheduling and acceptance. The form disables this field for Multi. |
| **Web Terminal** and **Web Console** | Keep the default, choose **On** to set a listening address, or select **Off** to disable the service. |
| **Stage index** (resume) | Uses zero-based stage numbers. Normally leave it blank. [Section 4 (Resume Task)](#existing-task) describes the effect of rewinding. |
| **Extra Args** | Enter one argument per line, with an option and its value on separate lines. Add supplemental task options such as `--log`, a seed or reference files. Dedicated fields and task policy control the application, configuration, execution mode, history, services and identity. Run management commands separately in a terminal. |

Fill in simple preparation fields and required artifacts under **Workflow**. Each artifact needs `task_id`, `client_id` and `path` from an accepted execution. **Advanced options** accepts workflow settings and complex preparation options as JSON objects.

Single supports configured processes and containers. Container nodes need the task directory mounted at the same absolute path. Master mounts the external task configuration and each local YAML dependency read-only. Make these files accessible on every execution node. Declare worker environment variables in `deployment.default_env`. The shipped list includes `UC_ENV_CMD_BACKEND_EX_ARGS` and its `_N` and `_C` variants. Keep the reporting listener reachable from the container until the execution ends. Multi runs local Super processes using `management.profiles`, `management.max_parallel_supers` and named resource capacities in `management.resources`. Preview and submission validate preparation options. Web Multi checks the business configuration against the first dispatch. Restore the original settings or create a new task if they changed.

### 4.3 Parallel Task Limit and Waiting Queue

`management.max_task_count` controls the maximum number of tasks Master can execute simultaneously, defaulting to 100:

1. Tasks launched after reaching the limit enter the waiting state and do not occupy execution quota
2. Once a task finishes and releases quota, waiting tasks are automatically launched in launch order
3. The dashboard includes waiting tasks. On the Tasks page, waiting tasks appear only in the Launch Queue panel.
4. The Launch Queue panel supports drag-and-drop or ▲▼ buttons to adjust the launch order of waiting tasks; resubmitted tasks are placed at the end of the queue
5. **Waiting** counts queued tasks in **Managed tasks**. Online and offline counts appear only in **External clients**.
6. The Tasks page summary bar persistently displays the current maximum concurrency (`management.max_task_count`)
7. In **Dashboard** or **Tasks**, enable **Show delete** and click **Cancel**. This withdraws a queued submission and releases unused uploads. A prepared new task stays in the list as stopped so you can resume or delete it. Cancelling a queued resume restores the preceding execution and its settings.

### 4.4 Launch API

Built-in pages submit through Launch. Authorized scripts can still use the management APIs. When available, `actions.launch` in `GET /api/task/{task_id}` links to the prefilled form. Query `GET /api/relaunch/status` for eligibility and blockers. For a recorded execution, send `task_id`, `expected_client_id` and a per-request `submission_key` to `POST /api/relaunch`. Include `retry_preparation=true` for a preparation retry. On HTTP 409, read and review the current execution ID again.

Super preview and submission use the same option checks. Send the task ID, current execution ID and only the changes for this run to `POST /api/relaunch/preview`. Omitted settings inherit their last effective values. Completed tasks require a zero-based `force_stage_index`. Use dotted keys or nested objects in `override` for adjustable settings. A preparation retry takes only the target, submission key and retry flag. Only Single supports switching offline progress through `DELETE /api/relaunch/ucagent-info`.

The Launch page assigns a separate submission key to each task, including each batch entry. Retrying with the original key and form values returns the original receipt even after Master consumes an upload. If the task has since resumed, the original receipt still identifies the first execution. After **Create another task**, the next submission uses a new key.

API clients can send `submission_key` with the `POST /api/launch/start` form. Use 32 lowercase hexadecimal characters and retain the same key and form values for retries. The same key with different fields is rejected. Omitting the key gives each call a new request. Preview and backend queries do not use this field. Task summaries and details expose `agent_mode` as `single` or `multi` when the workflow executor is known. New Launch tasks carry `submission_source=web`. Manually launching Multi does not create a Global session.

In a YAML manifest, set `dut` to the module name and map roles to relative paths or lists of paths under `files`. The API uses `dut_name` and the role IDs returned by the workflow. For example, ToffeeUT’s `files.main_rtl` in YAML corresponds to `main_verilog` in the API.

1. Read `GET /api/launch/workflows`. Browse with `GET /api/launch/file-roots` and `GET /api/launch/files`, add a root with `POST /api/launch/file-roots`, or upload with `POST /api/launch/upload`. Use `POST /api/launch/apply-yaml` to parse a manifest.
2. `GET /api/launch/config` returns the backend list and resolved `defaults` for the initial Single selection. For other selections, send `agent_mode`, `workflow` and the Multi `launch_profile` to `POST /api/launch/backends` as JSON to get the corresponding backends and `defaults`. If configuration references use `{DUT}` or `{OUT}`, send the same `dut_name` and `output` as in the preview. When specifying `config`, include the same source and file fields as in the preview.
3. Send JSON to `POST /api/launch/preview`. Use an array of relative paths for `source_files` and a path-to-role mapping for `source_categories`. Use objects for `launch_options`, `env`, `workflow_settings`, `preparation` and `inputs`. Submit form data to `POST /api/launch/start`, encoding arrays and objects as JSON strings. Preview and backend lookup can also reuse those encoded fields.
4. Query `GET /api/dashboard`, `GET /api/tasks` and `GET /api/task/{task_id}`. The detail response lists available `actions` and blockers. For tasks created through Web Launch, `GET /api/task/{task_id}?include_logs=false&include_launch=true` also returns `launch_summary`. It includes file names, relative paths, roles and sizes at submission, the configuration path, output directory and backend. The summary excludes environment variables and the raw request. Use `GET /api/task/{task_id}/history` for history and `GET /api/task/{task_id}/execution/{client_id}` for one execution.
5. Read events with `GET /api/task/{task_id}/events?client_id={client_id}`. Pass a URL-encoded path from `saved_files` to `GET /api/task/{task_id}/execution/{client_id}/file?path=...`. Send `POST /api/history/viewer?task={task_id}&client={client_id}` and open the returned `url`.

For server files, use the browser root ID as `source_root` and the relative DUT directory as `source_path`. For uploads, use the returned `root.id` and `upload_id` with an empty `source_path`. Only one task can claim an upload. Stop and relaunch requests must specify the intended execution’s `client_id` as `expected_client_id`. On HTTP 409, refresh and verify the execution identity.

Run this Python example from the repository root with `httpx` installed and a local, password-free Master on its default port. It uploads Adder, starts a task with its model disabled, stops it, resumes it and stops it again. Expect the same task number both times, first with one execution ID and then with two.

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
        "agent_mode": "single", "workflow": "toffee-ut:ut",
        "workflow_settings": {"runtime_options.agent_model_enabled": False},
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

## 5. Tasks (Managed Tasks)

### 5.1 Task controls {#task-actions}

1. Filter by status, keyword, and DUT (waiting tasks are only displayed in the Launch Queue panel, see 4.3)
2. Paginate through tasks
3. Inspect the task command, current execution and PID
4. View stdout/stderr logs
5. **Pause** requests a pause at a safe boundary. **Continue** runs the model loop in the current process. After exit, start another execution through **Launch → Resume Task**.
6. Adjust the launch order of waiting tasks and cancel waiting tasks in the Launch Queue panel (see 4.3)

Enable **Show delete** in Dashboard or Tasks to reveal the actions available for the current task.

| Action | Scope and result |
| --- | --- |
| **Cancel** | Withdraw a queued submission. Once preparation starts, use **Stop**. |
| **Stop** | End this execution and keep its record, files and history. Master requests normal shutdown and allows up to 30 seconds for cleanup after acceptance. If the command service is unavailable or rejects the request, Master may terminate the executor. |
| **Delete Task** | After a stopped or failed task finishes cleanup, confirm permanent deletion of the record, workspace, results, all execution history and logs, and related registrations. This releases the task name and preserves external DUT sources. To retry preparation, keep the task and choose **Retry preparation**. |

Deletion fails if another page started a new execution, writers are active or another task depends on the directory. If cleanup fails midway, inspect the error and retry **Delete Task**. A task marked `deleting` cannot resume.

Scripts can query `GET /api/dashboard?scope=tasks` for managed tasks or `scope=clients` for independent registrations. Include `expected_client_id` in the JSON body of `POST /api/task/{task_id}/stop`, `POST /api/task/{task_id}/cancel` and `POST /api/relaunch`. Permanent deletion requires `DELETE /api/task/{task_id}?expected_client_id=CLIENT_ID&permanent=true`. Refresh and verify the execution ID after any conflict. Use the Master for the correct root when task numbers coincide.

### 5.2 Typical Troubleshooting Path

1. Task stuck in starting: First check the command and environment variable expansion results
2. For a failed task, confirm the execution ID and check `failure.phase`, `failure.message` and `failure.next_action`. `evidence_error` records receipt or acceptance problems separately. If a receipt is missing, investigate any startup or execution error first.
3. Agent not registered: Check --connect-master address, key, and network connectivity
4. Task always waiting: Parallel tasks have reached the `management.max_task_count` limit; the queue position is visible in the details page, wait for automatic launch or cancel the task

For `HTTP listeners failed to start`, the error identifies the service and conflicting TCP address or Unix socket path. Automatically generated socket paths fall back to a unique name when occupied; service status and heartbeats report the actual path. An explicitly configured `--sock` path still fails on a conflict, and existing paths are never automatically deleted.

### 5.3 Paged History and Long Runs

Tasks and the waiting queue paginate via server cursors with up to 100 entries per page (queue reordering applies only within the current contiguous window). On the task detail page, Executions / Subs let you page through archived runs and Subs and open execution-scoped details; Dashboard search and pagination also run server-side so background refreshes no longer pull full history.

Click **CMD** in the task row or **Connect to execution** in its details to open the running console. After a normal Single shutdown, **View execution** shows the saved stages, events and retained files. **Executions** lists one entry after the first stop and two after resuming and stopping again, each with its own `client_id`. Live links to the previous execution return 409 after resume. Reconnect from the task details.

Management records live in `.ucagent/master_db/management.sqlite3`. See [Task Workspaces](15_workspaces.md) for choosing and reusing a management root.

### 5.4 Diagnosing slow requests

Master logs lock waits and hold times separately. Compare `master.launch.wait` and `records.writer.wait` with `SQLite transaction` fields `sql_ms` and `commit_ms`. The latter measures the commit call, including any SQLite work it triggers. Use `Master HTTP` for the affected route and `Master event loop` for listener delays. Repeated warnings are rate limited. Correlate these readings with host storage metrics over the same interval before attributing a timeout to disk load.

Web Console keeps the latest 1 MiB of raw terminal bytes in memory by default. On abnormal exit it examines up to the last 256 KiB and replays up to 100 lines. The buffer disappears when the parent process exits. An explicit capture path keeps appending the full stream, including output from earlier runs already in the file. Runtime message and console history have separate retention policies.

---

## 6. Advanced Operations on Agent Page

The left sidebar shows stages, tool call counts, then Agent Status. Each panel scrolls independently. Drag the horizontal separators to adjust panel heights; proportions are saved automatically and Reset UI restores the defaults. Agent Status wraps multiple fields onto each row as space allows.

When the Agent shows **Stages complete · awaiting finalization**, inspect the results, then click **Finish & verify** and confirm. Return to Tasks for Master’s acceptance decision. See [Runtime Control](10_runtime_control.md) for exit policies.

### 6.1 Stage Quick Controls

The stage list and Master Detail show completed stages in green, the current stage in red, and skipped stages in yellow, with status labels, stage indices, failure counts, and elapsed time. Saved workspaces use the same presentation.

On a live Agent, **HM** toggles human review for the current stage or an editable stage. **Skip** appears only when the skip flag can be edited. Read-only history and saved workspaces do not offer these toggles.

**LF** controls failure suggestions and **LP** controls pass review. Both are off by default. Enable the corresponding [LLM Check](06_llm_check.md) feature to see its per-stage and bulk controls.

### 6.2 Bulk Stage Controls

Select editable stages to use **HM On/Off**, **Skip/Unskip**, **LFail On/Off** or **LPass On/Off**. In a saved workspace, selecting a stage sets the relaunch starting point.

A changed execution or stage revision clears your selection. Check the refreshed stages before selecting again. A rejected edit is never retried automatically. See [runtime controls](10_runtime_control.md) for request fields.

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

Use `--web-terminal` when you also need local interaction. For a CLI-submitted managed task, the browser and local terminals connect to the same execution with independent working directories. Closing the browser leaves the task running. [Xpra](09_web_xpra.md) uses a separate connection and can run alongside either mode.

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
