
# Master Mode

Use Master to open projects, start tasks and monitor progress in a browser. **Projects** can reuse a workspace created on the command line. Choose **Launch** when you want to select or upload source files.

## 1. Start Master

Start Master in the environment where UCAgent is installed. The default workspace is `./workspace`:

```bash
ucagent --as-master --export-cmd-api
```

To specify a management directory, use this command instead:

```bash
ucagent --as-master-persist ./web_management --as-master --export-cmd-api
```

At the repository root, the equivalent Make commands are `make as_master` and `make as_master WORKSPACE=./web_management`, respectively. Choose one way to start Master.

In a local browser, open the Master `endpoint.url` from the startup output or `master_api_status` (usually `http://127.0.0.1:8800`). Master defaults to `0.0.0.0:8800` and selects a free port if the default is busy. To change the listener address, specify it after `--as-master`. Add `--as-master-password <password>` to protect the panel and `--as-master-key <key>` to restrict client registration.

## 2. Choose Projects or Launch

Use **Projects** to resume a Single task or attach to a running controller. Use **Launch** to create a task from source files.

### Projects

Open the Single task directory in **Projects** or register the Global controller for the management root. Select **Attach** to view a running task. See [Project workspaces](../02_usage/15_workspaces.md) for directory names and resume commands.

### Launch

1. In **Select DUT**, choose `Adder.v` and `README.md` under `examples/Adder/`, or use **Upload Files** for [your local inputs](first_verification.md#adder-input).
2. In **Launch Settings**, confirm `Adder`, select **Single** or **Multi**, and choose `toffee-ut:ut`. Check the backend and required environment variables.
3. Check **Resolved Command Preview**, click **Launch Task** and open the task link in the response. If preparation fails, correct the cause and select **Retry preparation**. See the [Web Master guide](../02_usage/07_web_master.md) for details.

## 3. Monitor and review {#monitor-master}

- **Dashboard**: View Agent online status, progress, and offline tasks.
- **Task**: View launch commands, stdout/stderr and task status. **Stop** keeps the record. To continue a stopped Single or Super, select its task ID and click **Resume task**. **Delete** archives the execution and removes it from the list.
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
