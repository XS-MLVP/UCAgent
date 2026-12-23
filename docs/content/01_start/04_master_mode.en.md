
# Master Mode

Use Master to start tasks, interact with existing tasks in the same workspace and track progress in a browser.

## 1. Start Master

Start Master in the environment where UCAgent is installed. The default workspace is `./workspace`:

```bash
ucagent --as-master --export-cmd-api
```

To specify a management directory, use this command instead:

```bash
ucagent ./web_management --as-master --export-cmd-api
```

At the repository root, the equivalent Make commands are `make as_master` and `make as_master WORKSPACE=./web_management`, respectively. Choose one way to start Master.

In a local browser, open the URL printed after `master ready at` (usually `http://127.0.0.1:8800`). You can also find it under `endpoint.url` in `master_api_status`. Master defaults to `0.0.0.0:8800` and selects a free port if the default is busy. To change the listener address, specify it after `--as-master`. Add `--as-master-password <password>` to protect the panel and `--as-master-key <key>` to restrict client registration.

## 2. Open or create a task

### Existing tasks

Find your Single or Super under the same management root, including tasks submitted by Global from a terminal. In **Dashboard**, click **Open**. In **Tasks**, click **CMD** in the row or **Connect to execution** in its details once the service is ready. See [Task Workspaces](../02_usage/15_workspaces.md).

### Launch

1. In **Launch → New Task → Workflow**, choose `toffee-ut:ut` and **Single** or **Multi**.
2. In **Source files**, choose `Adder.v` and `README.md` under `examples/Adder/` or upload [local inputs](first_verification.md#adder-input). Check the file roles, DUT name `Adder`, backend and required environment variables.
3. Check **Resolved Command Preview**, click **Launch Task** and open the task link in the response. If preparation fails, correct the cause, select the task under **Launch → Resume Task** and click **Retry preparation**. See the [Web Master guide](../02_usage/07_web_master.md) for details.

## 3. Monitor and review {#monitor-master}

- Check progress and status in **Dashboard → Managed tasks**. **External clients** lists independent connections.
- In **Tasks**, inspect commands and logs. Use **Pause** and **Continue** on a live execution. Enable **Show delete** to withdraw a queued submission (**Cancel**), end execution and keep the task (**Stop**), or permanently erase a finished task, workspace and history (**Delete Task**). To resume later, select the task ID and **Resume task in Launch**, then confirm in Launch.
- In **Agent**, review stage files and changes. Use **HM** for human review and **Skip** on eligible stages. The **LFail** and **LPass** controls require the corresponding [LLM Check](../02_usage/06_llm_check.md) feature.
- **Web Terminal**: Access the sub-Agent's terminal; whether it can run in parallel with the local terminal depends on the sub-Agent's launch parameters.

Review the Checker results and the [generated artifacts](06_summary.md) under `ut_project/` in the task workspace. Whether issue reports, waveforms, and coverage reports are produced depends on the workflow, test outcomes, and configuration.

For more page capabilities, agents, and access control, see the [Web Master User Guide](../02_usage/07_web_master.md).

## 4. Docker Swarm Deployment

To run Master and child Agents in Docker Swarm, follow the [Docker Swarm deployment guide](../02_usage/11_docker_swarm.md)
to prepare a 2- or 3-node cluster, then run `make swarm_master` on a manager. The
target starts Master Web, creates the overlay network, and sets `docker_swarm` as
the Launch page's default mode. The deployment guide lists the image, Docker
socket, network, and persistent-directory requirements.
