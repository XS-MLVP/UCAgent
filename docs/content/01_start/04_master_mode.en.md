
# Master Mode

Use Master to start tasks, interact with existing tasks in the same workspace and track progress in a browser.

## 1. Start Master

Start Master in the environment where UCAgent is installed. The default workspace is `./workspace`:

```bash
ucagent master --cmd-api
```

To specify a management directory, use this command instead:

```bash
ucagent master ./web_management --cmd-api
```

At the repository root, the equivalent Make commands are `make as_master` and `make as_master WORKSPACE=./web_management`, respectively. Choose one way to start Master.

Open the URL printed after `master ready at` in a local browser. The default is `http://127.0.0.1:8800`. You can also find it under `endpoint.url` in `master_api_status`. Startup fails if a fixed port is busy. Use `--listen 127.0.0.1:0` to let the system choose a free port. Set the dashboard password with `--password-file FILE` and the registration key with `--key-file FILE`.

## 2. Open or create a task

### Existing tasks

Find your Single or Super under the same management root, including tasks submitted by Global from a terminal. In **Dashboard**, click **Open**. In **Tasks**, click **CMD** in the row or **Connect to execution** in its details once the service is ready. See [Task Workspaces](../02_usage/15_workspaces.md).

### Launch

1. In **Launch → New Task → Workflow**, choose `toffee-ut:ut` and **Single** or **Multi**. Choose a profile for Multi.
2. In **Source files**, open `examples/Adder/` and click **Apply YAML** on the `launch.yaml` row. Check that `Adder.v` is **Main RTL**, `README.md` is **Verification Needs**, the DUT is `Adder` and the output directory is `ut_project`. You can also select the two inputs manually or use **Upload files** for [local inputs](first_verification.md#adder-input).
3. Check the backend and required environment variables in **Launch Settings**, then expand **Launch preview** to review the command. Click **Launch Task**. When the receipt arrives, click **Open Task** to inspect that execution. If preparation fails, correct the cause, select the task under **Launch → Resume Task** and click **Retry preparation**. See the [Web Master guide](../02_usage/07_web_master.md) for details.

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
