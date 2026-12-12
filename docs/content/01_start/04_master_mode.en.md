
# Master Mode

Master is used to create, launch, and monitor multiple verification tasks. The browser panel is responsible for creating workspaces, uploading and compiling RTL, dispatching tasks, and viewing logs.

## 4.1 Starting Master

In the source code repository:

```bash

# Persistent Master workspace ./workspace

make as_master

# Specify or use the default persistent workspace (default ./workspace)

make as_master_persist
```

Without using the Makefile:

```bash
ucagent --as-master --export-cmd-api
ucagent --as-master-persist --as-master
```

`--as-master-persist` must be used together with `--as-master`. The default Master address comes from the `master_api` configuration, typically `http://127.0.0.1:8800`; add `--as-master-password <password>` to protect the panel, and add `--as-master-key <key>` to restrict client registration.

### Open a Single or Multi Project

Open **Projects** from the dashboard. Enter a workspace, select single/multi for a new project or **Read existing project** for an existing one, then **Create / open project** and **Start / resume**. Single needs a DUT name. Use the same project path when resuming from CLI after stopping Web execution. Project launches currently use local processes; see [Project Workspaces](../02_usage/15_workspaces.md) for input preparation, path boundaries and saved settings.

The following Launch workflow is for uploading and compiling DUT inputs. Opening an existing project in Projects does not repeat that preparation.

## 4.2 Creating and Compiling Tasks

1. Open the Master address in a browser and navigate to **Launch**.
2. Create a workspace and upload RTL, README, or other requirement files.
3. Mark one **Main RTL** (you may also provide a filelist) and mark the verification requirement file as **Verification Needs**.
4. Select the top-level module and click **Compile**. Compilation is performed by the picker; syntax or parameter errors must be fixed based on the Compile Console.

Labels and page fields may vary by version; refer to the current page's required field prompts and command preview. A successful compilation only indicates that the DUT package was generated successfully; it does not imply that verification is complete.

## 4.3 Launching Sub-Agents

Select the following in **Launch Settings**:

- **Config Path**: Select `UT` (`toffee-ut:ut`) for new unit verification.
- **Backend**: Defaults to `launch.default_args.backend`, currently `opencode`; you may also select configured backends such as `langchain` or `codex`.
- **Launch Mode**: Defaults to `process`; Docker, Docker Swarm, and Kubernetes are also supported (requiring the corresponding environments).
- **CLI Flags**: Enable TUI, streaming output, or exit-after-completion as needed.

Fill in model-related environment variables in **Environment Variables**. See the [Web Master User Guide](../02_usage/07_web_master.md) for sub-Agent configuration details. After clicking **Launch Task**, Master starts the sub-Agent and waits for it to register via `--master`.

## 4.4 Monitoring and Review

- **Dashboard**: View Agent online status, progress, and offline tasks.
- **Task**: View launch commands, stdout/stderr, and task status; stop or delete managed tasks.
- **Agent**: View phases, files, and Diffs; batch switch between HM, Skip, LFail, and LPass.
- **Web Terminal**: Access the sub-Agent's terminal; whether it can run in parallel with the local terminal depends on the sub-Agent's launch parameters.

Review Checker results and the [actual evidence](06_summary.md) under `ut_project/` in the task workspace. Issue reports, waveforms, and coverage reports depend on the workflow, test results, and configuration.

For more page capabilities, agents, and access control, see the [Web Master User Guide](../02_usage/07_web_master.md).

## 4.5 Docker Swarm Deployment

To run Master and child Agents in Docker Swarm, follow the [Docker Swarm deployment guide](../02_usage/11_docker_swarm.md)
to prepare a 2- or 3-node cluster, then run `make swarm_master` on a manager. The
target starts Master Web, creates the overlay network, and sets `docker_swarm` as
the Launch page's default mode. The deployment guide lists the image, Docker
socket, network, and persistent-directory requirements.
