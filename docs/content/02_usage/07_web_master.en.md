
# Web Master User Guide

Web Master manages projects, tasks and agents in a browser. For your first launch, see the [illustrated tutorial](../01_start/04_master_mode.md). If you already have the dashboard open, choose the page that matches your task.

## 1. Feature Overview

- **Projects:** Create, open or resume single and multi projects in their [project workspaces](15_workspaces.md).
- **Launch:** Upload circuit code and specifications, parse modules, compile and preview launch options.
- **Dashboard:** View online and offline agents, filter by status and sort the list.
- **Task:** Inspect managed tasks and logs, stop a task or delete it.
- **Agent:** Inspect stage files, compare changes, configure reviews or skip a stage.
- **Web Terminal:** Open a browser terminal alongside your local terminal.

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

ucagent --as-master-persist --as-master
```

Default access address:

```text
http://localhost:8800
```

If password protection is required:

```bash
ucagent --as-master-persist --as-master --as-master-password "your_password"
```

This password protects the HTTP pages as well as all four task/agent terminal and Web Console WebSocket proxies—each proxy authenticates Master credentials first before connecting upstream with child credentials. Without a password, pages and proxies allow unauthenticated access, so never expose a passwordless Master on an untrusted network. For heartbeat registration, pass `--as-master-key <key>` on Master and `--master <host:port> <key>` to each Agent.

Starting Master itself requires no model URL, API key, or model name. To spawn child Agents from the Launch page, set the model environment variables on the Master process so child environments can inherit them.

In Master mode, `--backend` sets the default backend for child Agents started from the Launch page; the Master process itself always runs without a model backend.

To run Master and child Agents in Docker Swarm, set up a 2- or 3-node cluster following the [Docker Swarm deployment guide](11_docker_swarm.md), then run `make swarm_master` on a manager node. This starts Master Web and sets `docker_swarm` as the Launch page's default mode.

### Projects and Launch

**Projects** creates, opens and resumes single/multi projects using the same directories as CLI. The complete form and API contract is in [Project Workspaces](15_workspaces.md). Project processes use local execution; the **Launch** upload/compile flow retains its configured process/container executors. Choose Projects to reopen an existing CLI project without copying it.

For a shared workspace, enter `.` in **Projects** for Multi and a directory such as `Adder` for Single. **Super task name** is optional when starting Multi with a DUT and workflow. Use **Attach** to join an existing controller. The separate **Launch** page stages uploaded packages in `.ucagent/staging/` and retains its archive and container execution options.

A management root can register several project roots. Each multi project uses its own Master database; task IDs belong to that database, so two projects may both contain `task-000001`. Web process stdout/stderr are stored under the project’s `log/web/<client_id>/`.

### Sharing Management with Multi

One Master owns database writes for each management root. Multi connects to it and reuses `/api/tasks`, `/api/relaunch`, stop, CMD control, and events, so the Web UI displays the same tasks:

- New tasks receive persistent sequential IDs such as `task-000001`, and completed records remain accessible.
- In-place relaunches keep `task_id/workspace_id` while assigning a new `client_id`, and store preparation logs and accepted artifacts under `.ucagent/master_db/task_history/` (see [Global Agent](13_global_agent.md) for Global/Super/Sub text log locations).

The shared queue still enforces `master_api.max_task_count`. Multi also tracks session execution capacity and named resources; paused tasks release their execution slots only after active worker processes finish draining. See [Global Agent](13_global_agent.md) for default sessions, reuse rules, and capability differences.

### 2.2 Connecting Agent to Master

Add `--master` and the Master address to the task's launch command. These examples use a [prepared ToffeeUT workspace](../01_start/02_normal_mode.md). When Master requires a registration key:

```bash
ucagent toffee-ut workspace/Adder Adder --master 127.0.0.1:8800 your_key
```

When no registration key is configured:

```bash
ucagent toffee-ut workspace/Adder Adder --master 127.0.0.1:8800
```

### 2.3 Single-host container startup

Run on a host with Docker installed. These commands publish the management port only on localhost and persist projects in the host's `web_management/` directory, which remains after the container exits:

```bash
mkdir -p web_management  # Create host storage for projects and execution records
docker run --init -it --rm -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800  # Start Master inside the container
```

Visit `http://localhost:8800`. Container paths are rooted at `/workspaces`; place DUT inputs in the host mount directory or upload them through Launch. Configure model clients inside the container; host login state is not available unless mounted.

If child agents use LangChain, [configure the model API](01_direct.md#1-configure-the-model) on the host, then use this command instead of the `docker run` above. Bare variable names after `-e` let Docker read the current environment:

```bash
docker run --init -it --rm -e OPENAI_API_BASE -e OPENAI_API_KEY -e OPENAI_MODEL -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --backend langchain  # Pass API settings to child Agents
```

Alternatively, create `~/.ucagent_docker_env` and replace the placeholders below. Unlike a shell configuration, it must omit `export`, and comments must be on separate lines:

```dotenv
OPENAI_MODEL=<model_name>
OPENAI_API_KEY=<your_key>
OPENAI_API_BASE=https://<provider>/v1
# Optionally add OPENAI_CONTEXT_SIZE and OPENAI_OUTPUT_SIZE to suit the model
```

```bash
docker run --init -it --rm --env-file "$HOME/.ucagent_docker_env" -p 127.0.0.1:8800:8800 -v "$PWD/web_management:/workspaces" ghcr.io/xs-mlvp/ucagent:latest ucagent /workspaces --as-master 0.0.0.0:8800 --backend langchain  # Load child-Agent API settings from a file
```

Choose either `-e` or `--env-file`. Keep credential files private and out of version control. If `ghcr.io` is inaccessible, you can try `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest`, the mirror used in the project's Make configuration; availability depends on the mirror. For multiple hosts, see [Docker Swarm Deployment](11_docker_swarm.md).

---

## 3. Dashboard (Overview Page)

### 3.1 Common Operations

1. Search Agents (ID/Host/Mission)
2. Filter by status (online/offline)
3. Sort by fields (last_seen/stage position, etc.)
4. Paginate through large-scale Agent lists
5. Batch delete offline Agents

Status filters apply to the current page. Search results can also be limited to the loaded page. If an Agent is missing, clear filters and page through the list, or look up its task ID on the Task page. An empty filtered view does not mean all tasks have stopped.

Opening another Dashboard tab in the same browser shows **Dashboard opened in another tab** on the previous tab. The previous tab stops contacting Master and cancels pending requests. Choose **Reactivate this tab** to reload it and resume refreshes.

The list and Detail progress bars count completed and skipped stages, with separate completed and skipped totals. Starting the last stage does not fill the bar. Legacy records without stage state show completion as unavailable rather than inferring completion from the current stage index.

### 3.2 Offline Cleanup Policy

You can enable Auto-delete offline and set the check interval and threshold time to reduce interference from zombie instances on the panel.

Recommendations:

1. Development environment: Shorter threshold (e.g., 5-10 minutes)
2. Shared environment: Longer threshold (e.g., 30-60 minutes)

---

## 4. Launch (Task Creation Page)

### 4.1 Standard Workflow

The Launch file browser defaults to the Master management workspace. List the required directories as absolute paths in `launch.file_browser_roots`. Relative paths resolve against Master's startup directory. Valid directories replace the default; if none are valid, the browser uses the management workspace.

1. Open **Launch**, wait for automatic workspace reservation, and verify the **Workspace ID** and **Reserved Path**
2. Upload or import RTL/Spec/Requirement/Config files. Ordinary files retain only their category and basename. For relative includes or duplicate basenames, use **Select On Server** to pick a server-side `.f` filelist in place and check its paths and include directories
3. Tag **Main RTL** (or add a `.f` filelist) and **Verification Needs**, then parse or enter the top module
4. Select the DUT name, module, and Picker simulator, then execute compilation
5. Choose a preset under **Launch Settings → Config Path**, check the command preview, and launch the hosted task

Built-in presets use `applications`: **UT** (unit testing) selects `toffee-ut:ut`, and **Formal** selects `formal:formal`.
The command preview shows the selected workflow baseline as `--application`; optional YAML supplies user configuration. Leave output blank to use the workflow default. For **Formal**, install the application and FormalMC, enter `formal_test` in **Output Directory**, and confirm that the command preview contains `--output formal_test`.

The compilation form's **Picker Simulator** displays inline radio choices in the order of the `launch.default_args.simulator` list and selects the first available simulator. The default priority is `[verilator, vcs, gsim, uvs]`. To prefer VCS, for example, configure:

```yaml
launch:
  default_args:
    simulator: [vcs, verilator, gsim, uvs]
```

The `simulator` list must be nonempty with unique entries; only configured simulators are shown and eligible for auto-selection. The page inspects the Master process's `PATH` for `picker` and each simulator binary:

- Unavailable options appear grayed out and disabled (hover to view the reason); click **Refresh** to re-detect.
- Refreshing keeps your manual selection if it is still available, or falls back to the highest-priority available simulator. If none are available, nothing is selected and compilation is disabled.
- Compilation runs in the Master environment, so check the compile logs for license and toolchain readiness.

| Simulator | Waveform suffix configured at compile time | Access mode |
| --- | --- | --- |
| Verilator | `.fst` | `--rw mem_direct` |
| GSim | None; recording is not wired up in the current Picker wrapper | `--rw mem_direct` |
| VCS | `.fsdb` | `--rw dpi` |
| UVS | `.usdb` | `--rw dpi` |

Simulator selection works uniformly across single and batch runs:

- **Batches and switching**: A batch keeps its selected simulator for all compile and launch requests. Changing the simulator requires recompilation before launching; Launch and Relaunch reuse the simulator recorded in an existing compiled package without rechecking compiler availability.
- **YAML and API fields**: Single-task YAML imports use a top-level `simulator: vcs`, and compile API requests accept a string `simulator` field (omitting it picks the first available candidate by priority). Batch tasks share the form selection.
- **Extra arguments**: Additional `picker_args` cannot override the simulator, access mode, waveform filename, or target name. See the [unit testing simulator guide](15_simulators.md) for backend inputs and configuration.

Launch defaults to `mcp_server: true` and `mcp_server_no_file_tools: false`, starting MCP with file tools for new tasks (subject to workflow registration, `tools.ignore_tools` / `tools.selected_tools`, and file permissions). Switching backends, generating command previews, and submitting single or batch tasks all preserve your file-tool choice.

Task workflows can declare required MCP tool names in `runtime_options.required_mcp_tools` (empty by default). Before MCP starts, the resolved tool set is checked and any missing required tools fail with a diagnostic and recovery steps. Multi-agent supervisor MCP endpoints expose tools based on delegation permissions rather than this workflow list.

These defaults apply only to newly launched tasks. To enable file tools on an existing task, pause it, run `mcp_server_status` in its Console to note the listening host and port, run `stop_mcp_server`, and restart it with `start_mcp_server <host> <port>` (omitting `--no-file-ops`). Once `state` returns `ready`, reconnect to `/mcp` at that address and refresh the client's tool list.

Docker, Docker Swarm, and Kubernetes launches preserve the application providers resolved by Master. Local application projects and extra Python import directories listed in their manifests are mounted at the exact same absolute paths inside the container (existing mounts covering those paths are reused); with `UCAGENT_MASTER_SOURCE`, repository application mounts map to that host checkout. Execution nodes must have access to those host directories, and container images still need the application's dependencies. Installed applications continue to resolve by ID inside the image.

### 4.2 Best Practices

1. Recompile after every adjustment to the main module
2. Retain version tags for Requirement and Config to facilitate traceability
3. Review the Command Preview before launching to confirm backend/master/export-cmd-api parameters

### 4.3 Parallel Task Limit and Waiting Queue

`master_api.max_task_count` controls the maximum number of tasks Master can execute simultaneously, defaulting to 100:

1. Tasks launched after reaching the limit enter the waiting state and do not occupy execution quota
2. Once a task finishes and releases quota, waiting tasks are automatically launched in launch order
3. Waiting tasks are only listed in the Launch Queue panel on the Task page (including task ID, DUT, creation and enqueue time, etc.); the main task list does not display waiting tasks
4. The Launch Queue panel supports drag-and-drop or ▲▼ buttons to adjust the launch order of waiting tasks; resubmitted tasks are placed at the end of the queue
5. The Waiting statistic on the Master page is displayed at the same level as TOTAL/ONLINE/OFFLINE to show the current number of waiting tasks
6. The Task page summary bar persistently displays the current maximum concurrency (`master_api.max_task_count`)
7. To cancel a waiting task, enable **Show delete** on the Task page, then select **Cancel** in Launch Queue. Confirming deletes the waiting task record and its workspace directory.

---

## 5. Task (Hosted Task Page)

### 5.1 Page Capabilities

1. Filter by status, keyword, and DUT (waiting tasks are only displayed in the Launch Queue panel, see 4.3)
2. Paginate through tasks
3. View task details (command, registration status, PID)
4. View stdout/stderr logs
5. Enable **Show delete** to use **Stop** and **Delete**. Three seconds after a successful **Stop** request here, the page automatically tries to delete the record. The server rejects deletion if the task is still stopping. To keep the record, enable **Show stop** on Dashboard and click **Stop** next to the starting or running managed instance.
6. Adjust the launch order of waiting tasks and cancel waiting tasks in the Launch Queue panel (see 4.3)

### 5.2 Typical Troubleshooting Path

1. Task stuck in starting: First check the command and environment variable expansion results
2. Task failed: Prioritize checking stderr, then check workspace and DUT parameters
3. Agent not registered: Check --master address, key, and network connectivity
4. Task always waiting: Parallel tasks have reached the `master_api.max_task_count` limit; the queue position is visible in the details page, wait for automatic launch or cancel the task

For `HTTP listeners failed to start`, the error identifies the service and conflicting TCP address or Unix socket path. Automatically generated socket paths fall back to a unique name when occupied; service status and heartbeats report the actual path. An explicitly configured `--sock` path still fails on a conflict, and existing paths are never automatically deleted.

### 5.3 Paged History and Long Runs

Tasks and the waiting queue paginate via server cursors with up to 100 entries per page (queue reordering applies only within the current contiguous window). On the task detail page, Executions / Subs let you page through archived runs and Subs and open execution-scoped details; Dashboard search and pagination also run server-side so background refreshes no longer pull full history.

Management records are stored in `.ucagent/master_db/management.sqlite3`. Legacy JSON management directories require an explicit offline import; see [architecture](../03_develop/12_multi_agent_architecture.md#history-storage-and-resource-bounds).

---

## 6. Advanced Operations on Agent Page

The left sidebar shows stages, tool call counts, then Agent Status. Each panel scrolls independently. Drag the horizontal separators to adjust panel heights; proportions are saved automatically and Reset UI restores the defaults. Agent Status wraps multiple fields onto each row as space allows.

### 6.1 Stage Quick Controls

The stage list and Master Detail show completed stages in green, the current stage in red, and skipped stages in yellow, with status labels, stage indices, failure counts, and elapsed time. Saved workspaces use the same presentation.

The page supports single-stage quick toggles:

1. HM: Human review toggle
2. Skip: Skip toggle
3. LF: LLM Fail Suggestion toggle
4. LP: LLM Pass Suggestion toggle

### 6.2 Stage Batch Controls

You can select multiple stages and batch set:

1. HM On/Off
2. Skip/Unskip
3. LFail On/Off
4. LPass On/Off

### 6.3 Stage Artifact Review

For stage output files, you can:

1. View content
2. View Diff (comparison between current result and changes)
3. Quickly locate artifacts corresponding to failed stages

The file viewer defaults to approximately 92% of the viewport width and 88% of its height, with scrolling available immediately and fixed header/footer controls. Drag its edges to resize and retain the layout; Reset size in the title bar restores only the file viewer to its large centered default.

Append `/view/ut_project/results` to the Master address to browse that directory in its management workspace. Open `/view/` for the workspace root. Click a directory to open it or a file to preview it. Append the same path to a task or Agent's CMD proxy address to browse that instance's workspace. Master's private database directory is reserved for server use.

Standalone directory and file previews use the theme saved by Master in the current browser. Choose **Dark**, **Light**, or **Graphite** in the preview header to also update open pages on the same Master origin.

### 6.4 Message and Console

**Projects → Attach** opens the running controller. Global shows the conversation, a count of tasks waiting for a person, task summaries and explicit pause, continue and cancel actions. **Agents** opens a floating tree shared by Global, Super and Sub. Search filters the current page. Expand a Super to page through its children. Use the breadcrumb to return or Ctrl-click a link to open a second tab.

Single, Super and Sub share the stage, tools, statistics, file and output layout. The two buttons switch one output panel. **Message** opens first and shows user input, model replies, published reasoning and tool exchanges. Global limits this channel to the conversation. **Console** shows stage and service diagnostics, standard output and errors, commands and their results. HTTP access records and duplicate terminal echoes stay out of both views. Each channel keeps its cursor, unread count, scroll position and draft. **Clear** affects only the selected channel in this tab. Multiple dashboards can remain open alongside TUI.

When intervention is needed, the strip above the buttons shows **Details** and the actions allowed by the current issue. Details is read-only. Confirm a reply, budget addition, review or resume in its dialog. If the issue or revision has changed, refresh before acting. Sub guidance goes to the parent Super. A shared Sub edits the Super workspace directly. An isolated Sub uses its own attempt directory. File operations and Xpra use the selected workspace.

**History** reads frozen snapshots and retained output. Missing data is marked unavailable. Changed file names alone do not establish that a copy was saved. See [Xpra](09_web_xpra.en.md) for opening saved artifacts and [Global Agent](13_global_agent.en.md#local-message-and-log-archives) for retention.

---

### 6.5 Report and Waveform Synchronization

When tasks use archived workspaces, the child Agent's `master_api.sync_workspace.on_stage_complete` and `on_exit` synchronize the workspace back to Master at stage completion and exit by default. The default filters retain the unit test results directory (normally `ut_project/results/`) and Picker native databases and omit caches and other temporary files. For cases that need the original run path, see the [VCS viewer guide](10_vcs.md) and [UVS setup](15_simulators.md#uvs).

`master_api.sync_workspace.ignore_patterns` applies both when Master packages downloads and when a child Agent uploads sync-back archives, with each side reading its own resolved configuration:

- A custom list replaces the entire default list.
- Excluding DUT databases disrupts coverage collection in child tasks; excluding result directories strips reports and referenced waveforms from Master.
- Reload affected services or tasks after updating the config—previously filtered files are not restored automatically.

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

### Q1: Why does Launch compilation succeed but task launch fail?

Prioritize checking:

1. Whether the backend is available
2. Whether launch environment variables are complete
3. Whether the master address and key are correct

### Q2: Why does Task show running, but the Agent page cannot be opened?

This is usually due to registration delay or proxy chain issues; first check the registration status and logs in Task details.

### Q3: When to use TUI and when to use Web?

1. TUI: Local quick debugging, fine-grained command operations
2. Web: Centralized management, multi-task operations, remote collaboration
