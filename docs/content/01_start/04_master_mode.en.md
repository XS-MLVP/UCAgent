
# Master Mode

Use Master to open projects, start tasks and monitor progress in a browser. **Projects** can reuse a workspace created on the command line. Choose **Launch** when you want to upload and compile circuit code on the server.

## 1. Start Master

Start Master in the environment where UCAgent is installed. The default workspace is `./workspace`:

```bash
ucagent --as-master --export-cmd-api
```

To specify a management directory, use this command instead:

```bash
ucagent --as-master-persist ./web_management --as-master --export-cmd-api
```

At the repository root, the equivalent Make commands are `make as_master` and `make as_master_persist PATH_PERSISTENT=./web_management`, respectively. Choose one way to start Master.

In a local browser, open the Master `endpoint.url` from the startup output or `master_api_status` (usually `http://127.0.0.1:8800`). Master defaults to `0.0.0.0:8800` and selects a free port if the default is busy. To change the listener address, specify it after `--as-master`. Add `--as-master-password <password>` to protect the panel and `--as-master-key <key>` to restrict client registration.

## 2. Choose Projects or Launch

Use **Projects** for a single or multi project with a workspace. Use **Launch** to upload raw RTL and requirements and compile on the server. Choose one entry point.

### Projects: open a single or multi project

Open **Projects** from the dashboard and enter a workspace path. Pick single or multi for a new project (or **Read existing project** for an existing one), then click **Create / open project** and **Start / resume** (single mode also requires a DUT name). Once stopped from the Web UI, you can resume the same path directly from the CLI. Projects currently launches tasks as local processes; see [Project Workspaces](../02_usage/15_workspaces.md) for layout and saved-settings rules.

![Projects form for adder-demo in single mode with DUT Adder and workflow toffee-ut:ut](master-projects.png)

Once the project starts, go straight to [monitoring](#monitor-master).

### Launch: upload and compile a DUT

This example uses `Adder.v` and `README.md` from `examples/Adder/` in the repository. You can also [create both inputs by hand](first_verification.md#adder-input).

1. Open the Master address in a browser and navigate to **Launch**.
2. Wait for the page to reserve a workspace. Check the **Workspace ID** and **Reserved Path**, then upload RTL, README, or other requirement files.
3. Tag one file as **Main RTL** or provide a `.f` filelist, and tag the verification requirements file as **Verification Needs**.

![Launch identifies the tags for Adder.v and README.md and lists Adder as the top](master-inputs.png)

Confirm the top is `Adder`, choose Verilator under **Picker Simulator**, and click **Compile Adder**. Wait for `Compiled package Adder` before setting up the task. This step only builds the DUT package rather than running tests; if it fails, check the first error in **Compile Console** and the [simulator requirements](../02_usage/15_simulators.md).

![Web Master shows Compiled package Adder after building with Verilator](master-compiled.png)

### Launch: start the task agent

Select the following in **Launch Settings**:

- **Config Path**: Select `UT` (`toffee-ut:ut`) to start a unit testing task.
- **Backend**: Defaults to `launch.default_args.backend`, currently `opencode`; you may also select configured backends such as `langchain` or `codex`.
- **Launch Mode**: Only `process` is enabled by default. For Docker, Docker Swarm, or Kubernetes, enable the corresponding mode in `launch.default_args.launch_mode` and prepare its environment.
- **CLI Flags**: Enable TUI, streaming output, or exit-after-completion as needed.

In **Environment Variables**, fill in the selected backend's required variables and remove unused empty rows. See the [Web Master User Guide](../02_usage/07_web_master.md) for child Agent configuration. Check **Resolved Command Preview**, then click **Launch Task**. Master starts the child Agent and waits for it to register via `--master`.

## 3. Monitor and review {#monitor-master}

- **Dashboard**: View Agent online status, progress, and offline tasks.
- **Task**: View launch commands, stdout/stderr and task status. **Stop** here schedules automatic record deletion. To keep the record, enable **Show stop** on Dashboard and click **Stop** for that instance.
- **Agent**: View phases, files, and Diffs; batch switch between HM, Skip, LFail, and LPass.
- **Web Terminal**: Access the sub-Agent's terminal; whether it can run in parallel with the local terminal depends on the sub-Agent's launch parameters.

Review the Checker results and the [generated artifacts](06_summary.md) under `ut_project/` in the task workspace. Whether issue reports, waveforms, and coverage reports are produced depends on the workflow, test outcomes, and configuration.

For more page capabilities, agents, and access control, see the [Web Master User Guide](../02_usage/07_web_master.md).

## 4. Docker Swarm Deployment

To run Master and child Agents in Docker Swarm, follow the [Docker Swarm deployment guide](../02_usage/11_docker_swarm.md)
to prepare a 2- or 3-node cluster, then run `make swarm_master` on a manager. The
target starts Master Web, creates the overlay network, and sets `docker_swarm` as
the Launch page's default mode. The deployment guide lists the image, Docker
socket, network, and persistent-directory requirements.
