
# Docker Swarm Deployment

This guide sets up a 2- or 3-node Docker Swarm cluster and runs the UCAgent Master Web service using `make/master.mk`. Master runs as a Swarm service, and verification jobs launched from the Master Web Launch page run as single-instance `replicated-job` services (requiring [Docker Engine API 1.41 or later](https://docs.docker.com/reference/api/engine/version-history/#v141-api-changes)).

These examples run Make and Docker Engine directly on the Linux manager host. With Colima, Make checks the socket and creates the persistence directory through `colima ssh`; with other remote Docker contexts, those steps run on the local Make client while the remote daemon resolves bind mounts. Run these commands directly on the manager host, because switching context alone does not prepare the remote directories or socket.

## 1. Node plan

The example uses three hosts; if you have only two, skip the `swarm-worker-2` steps.

| Node | Example address | Role | Purpose |
| --- | --- | --- | --- |
| `swarm-manager-1` | `192.168.10.11` | manager | Run `make swarm_master` and host Master Web |
| `swarm-worker-1` | `192.168.10.12` | worker | Run verification jobs launched by Master Web |
| `swarm-worker-2` | `192.168.10.13` | worker | Optional second job node |

The addresses in the table and commands below are examples—replace them with addresses reachable between your nodes.

All nodes need to reach each other by hostname or IP and run compatible Docker Engine versions. Every node that may run a task must also be able to pull the task image:

- The default image is `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest`. Because the Make targets do not forward private registry credentials, log in and pull private images on every eligible node beforehand, or set `SWARM_IMAGE` to an image address accessible to all nodes.
- The image is large, so consider running `docker pull <SWARM_IMAGE>` on the manager and workers ahead of time. For mutable tags, `swarm_init` also pulls on the manager so a stale local tag does not drift from the digest Swarm resolves; pinning a fixed digest keeps all nodes on the same version.

Allow these ports between nodes (and from the browser network where noted):

| Port | Protocol | Purpose |
| --- | --- | --- |
| `2377` | TCP | Swarm cluster management |
| `7946` | TCP/UDP | Node discovery and gossip |
| `4789` | UDP | Overlay VXLAN traffic |
| `8800` | TCP | Master Web, published by `make swarm_master` |

Only `8800` needs to be reachable from the browser network; the first three ports must be open between all Swarm nodes. In production, restrict source networks and keep the Docker socket and Swarm management port off the public Internet.

## 2. Install Docker and initialize the manager

Install and start Docker Engine on all three hosts. On Ubuntu, for example:

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker "$USER"
```

Log in again so the current user has Docker access. On `swarm-manager-1`, check:

```bash
docker version
docker info
```

Initialize Swarm with an address reachable from the other nodes:

```bash
docker swarm init --advertise-addr 192.168.10.11
```

`--advertise-addr` must be the manager address that the other nodes can reach.
On multi-homed hosts, do not rely on Docker's automatic interface selection.

Check the manager:

```bash
docker node ls
docker info --format '{{.Swarm.LocalNodeState}} {{.Swarm.ControlAvailable}}'
```

The local state should be `active`, control availability should be `true`, and
the manager should be `Leader` or `Reachable` in `docker node ls`.

## 3. Join 1-2 workers

On the manager, generate the worker join command:

```bash
docker swarm join-token worker
```

Run the complete `docker swarm join --token ... 192.168.10.11:2377` command from
the output on `swarm-worker-1` and, optionally, `swarm-worker-2`. Do not run
`docker swarm init` again on a worker.

Confirm the nodes from the manager:

```bash
docker node ls
```

The result should look like this (IDs and versions will differ):

```text
ID                            HOSTNAME         STATUS  AVAILABILITY  MANAGER STATUS
... *                         swarm-manager-1  Ready   Active         Leader
...                           swarm-worker-1   Ready   Active
...                           swarm-worker-2   Ready   Active
```

- `Down` means the node is offline. Check the Docker service and node-to-node networking.
- `Drain` means the node is unavailable for scheduling. When maintenance is complete, run `docker node update --availability active swarm-worker-1` on the manager using the actual node name. Confirm `Ready` and `Active` with `docker node ls`.

Tasks have no node constraint by default, so a verification
job may run on any available worker or manager. To constrain jobs, add arguments
such as `--constraint` to `launch.cluster.swarm_extra_args` in Master's configuration.
This option requires the Docker CLI in the Master container; the Python Docker SDK path does not apply it.

## 4. Prepare the image, environment, and source path

On the manager that will run `make swarm_master`, change to the UCAgent source
root and set the model environment. The Makefile forwards variable names; Docker
reads their values from the current shell:

```bash
cd /path/to/UCAgent

export OPENAI_API_BASE="https://<openai-compatible-endpoint>/v1"
export OPENAI_API_KEY="<api-key>"
export OPENAI_MODEL="<model-name>"
```

For the built-in `claude` backend, set the three variables above to the URL,
credentials, and model for your Anthropic-compatible service. The backend
uses them to configure the Claude CLI. To set them per task, use
**Environment Variables** in Launch.

These variables are used when Master constructs the launch environment for child
Agents. The selected backend must be authenticated inside the child Agent container.
Logging in to a CLI on the manager host does not automatically pass that host's
login state to a Swarm job.

By default, `make swarm_master` uses the published `SWARM_IMAGE`. To run the
Master container from the current source tree, provide the source directory:

```bash
make swarm_master UCAGENT_MASTER_SOURCE=/path/to/UCAgent
```

The directory is mounted as `/UCAgent` in both Master and child task containers.
Both start with `python3 /UCAgent/ucagent/__main__.py`. The Master service is
constrained to managers; the same host source path must also exist on every node
that can run a child task. The image must contain Python dependencies compatible
with that source. Leave this variable unset to use the published image as-is.

## 5. Start Swarm Master Web

Run this on the manager:

```bash
make swarm_master
```

The target will:

1. Check the Docker CLI, curl, daemon, socket, active Swarm state, and manager access.
2. Create the attachable `overlay` network `ucagent_net`, or validate the driver/scope of an existing network.
3. Pull `SWARM_IMAGE` for every mutable tag, or when a fixed digest is not present locally.
4. Create a single-replica `ucagent_master` service constrained to a manager.
5. Mount `/var/run/docker.sock` and `SWARM_MASTER_PERSIST` into the Master container.
6. Listen on and publish port `8800` by default, and set the default task launch mode to `docker_swarm`.

`make swarm_master` waits for a 1/1 service and probes `/api/launch/config` at the
browser address. HTTP 200 or 401 confirms the service is responding. If it fails,
inspect `docker service ps` and `docker service logs` for startup errors.

Common Make targets and variables:

| Target or variable | Default | Description |
| --- | --- | --- |
| `swarm_check` | - | Check Docker, the socket, active Swarm state, and manager access |
| `swarm_init` | - | Run `swarm_check`, create the overlay network, and ensure the Master image exists |
| `swarm_master` | - | Create or recreate the Master service |
| `swarm_clean` | - | Remove only the Master service named by `SWARM_MASTER_SERVICE` |
| `SWARM_IMAGE` | `ghcr.nju.edu.cn/xs-mlvp/ucagent:latest` | Image used by Master and child Agents |
| `SWARM_NETWORK` | `ucagent_net` | Name of the attachable overlay network |
| `SWARM_MASTER_SERVICE` | `ucagent_master` | Master service name and internal callback address |
| `SWARM_MASTER_PORT` | `8800` | Master Web listener port in the container and published port |
| `SWARM_MASTER_PERSIST` | `/tmp/ucagent_master` | Persistent directory on the manager |
| `SWARM_MASTER_HOST` | Auto-detected | Hostname or IP used for the HTTP readiness check and browser access |
| `SWARM_MASTER_WAIT_SECONDS` | `300` | Positive integer seconds to wait for a 1/1 service and a responding Master API |
| `SWARM_DOCKER_SOCK` | `/var/run/docker.sock` | Docker socket used to create child Agent services |
| `UCAGENT_MASTER_SOURCE` | Empty | Optional host source tree mounted at `/UCAgent` in Master and child tasks |
| `ARGS` | Empty | Additional UCAgent arguments appended to the Master CLI |

This target passes `SWARM_MASTER_PERSIST` explicitly (defaulting to `/tmp/ucagent_master` on the manager), overriding the bare CLI's `./workspace` default. Select Single and `docker_swarm` in **Launch** to start a Swarm task. For a long-running deployment, configure a dedicated persistence directory:

```bash
sudo mkdir -p /srv/ucagent/master
sudo chown "$USER" /srv/ucagent/master

make swarm_master \
  SWARM_MASTER_PERSIST=/srv/ucagent/master \
  SWARM_MASTER_HOST=192.168.10.11
```

`SWARM_MASTER_HOST` is used for the HTTP readiness probe and the browser URL printed at the end, so set it to a manager IP or DNS name reachable from both the host running Make and your browser (it defaults to `127.0.0.1` under Colima host publishing, and should be set explicitly for remote Docker contexts or other network layouts). Internally, Master and child Agents communicate over the overlay network as `ucagent_master:8800`—never set `SWARM_MASTER_HOST` as the child Agent's internal callback address.

Append `ARGS` when the default backend or another CLI option must be changed:

```bash
make swarm_master \
  SWARM_MASTER_HOST=192.168.10.11 \
  ARGS="--override launch.default_args.backend=codex --override launch.default_args.mcp_server_no_file_tools=True"
```

This example selects `codex` for child Agents. It keeps Launch's default MCP service enabled and turns off its file tools. The CLI and its credentials must be available inside each task container.

On success, the command prints two kinds of address:

- `http://ucagent_master:8800` works only for containers on the overlay network.
- `http://192.168.10.11:8800` is the browser address; use the actual manager address printed by the command.

On Launch, select **Single** and **Docker Swarm**, choose the workflow, tag the RTL and requirements and click **Launch Task**. After preparation, the Swarm job `ucagent-<task-id>` registers with Master through `ucagent_master:8800`. Each eligible node needs the task image and overlay network.

The default `use_zip_workspace: false` mounts the task directory at its absolute path. Provide the same data at that path on every eligible node or constrain scheduling to nodes with that mount. A directory local to the manager alone cannot supply workers. For UVS, see the [simulator guide](15_simulators.md#uvs).

For a numbered task, Master also mounts the management root’s `.ucagent/setting.yaml` read-only at the same absolute path when present. Supply a regular file on each eligible node. Use `launch.cluster.extra_mounts` for referenced files and plugin directories outside existing mounts. Keep the management root and its database private.

## 6. Inspect services and tasks

Inspect Master from the manager:

```bash
docker service ls
docker service ps ucagent_master --no-trunc
docker service logs -f ucagent_master
```

After Master Web starts a task, use the service name shown in the task details:

```bash
docker service ls --filter name=ucagent-
task_service=ucagent-task-1  # Replace with the name in Task details.
docker service ps "$task_service" --no-trunc
docker service logs -f "$task_service"
```

If a task never reaches running, inspect the full `docker service ps` error, then verify that the target node can pull `SWARM_IMAGE`, reach the overlay network, and access the configured workspace sync/mount paths. The **Tasks** page also retains stdout/stderr and the Swarm service state.

Seeing a `1/1` service and a registered child Agent confirms that the deployment path works. To verify that verification itself succeeded, check stage progression, final task status, and the test reports and artifacts in the workspace.

## 7. Update, stop, and clean up

Running `make swarm_master` again recreates the same Master service and preserves its data directory. To finish the walkthrough, identify and remove the task service separately before removing the Master:

```bash
docker service ls
task_service=ucagent-task-1  # Replace with this walkthrough's actual service name.
docker service rm "$task_service"
make swarm_clean
```

`make swarm_clean` matches the exact service name in `SWARM_MASTER_SERVICE`, which defaults to `ucagent_master`. If you deployed a custom name, use the same name again, for example `make swarm_clean SWARM_MASTER_SERVICE=lab_master`. A missing service succeeds. Task services, standalone containers, networks and the persistent directory remain intact.

When the test cluster is no longer needed, leave it from each node:

```bash

# worker nodes
docker swarm leave

# finally the manager; a single-manager cluster needs --force
docker swarm leave --force
```

## 8. Troubleshooting

### `make swarm_master` says that Swarm is not active

Run `docker info` and `docker node ls` on the current Docker context. The target
must run on an active manager; a worker cannot create the Master service.

### The overlay network exists with the wrong type

The Makefile requires `ucagent_net` to use driver `overlay` and scope `swarm`:

```bash
docker network inspect ucagent_net
```

Remove it or choose another name before retrying:

```bash
make swarm_master SWARM_NETWORK=ucagent_verification_net
```

### Master Web opens but a Launch task cannot start

Confirm that every schedulable node can pull `SWARM_IMAGE` and that the Master
service has a usable Docker socket:

```bash
docker service ps ucagent_master --no-trunc
docker service logs ucagent_master
```

If `UCAGENT_MASTER_SOURCE` is set, check for the same checkout path on the task node.
For extra local tools or directories, declare `source` and `target` in Master's
`launch.cluster.extra_mounts`. The source path must be visible to the Master process
and exist on every eligible task node.

### The child Agent registers but verification stages do not advance

Check the **Tasks** page output and the selected backend's authentication state inside the child Agent container to verify that model variables or credentials actually reached the job (a running Master Web or `1/1` Swarm service only shows that the container started; stage progression still depends on model calls and validation).

### The browser cannot reach the printed address

Rerun with a manager address reachable from the browser:

```bash
make swarm_master SWARM_MASTER_HOST=192.168.10.11
```

Substitute an address the browser can reach and check host firewall and cloud
security rules for TCP `8800`. Use `127.0.0.1` only if the published port is
reachable on the browser host's loopback interface.
