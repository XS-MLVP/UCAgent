"""Start iFlow in the exact task returned by Master once that execution's MCP listener is ready."""
import argparse
import json
import math
from pathlib import Path
import shlex
import subprocess
import sys
import time
from urllib.parse import urlsplit

from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.launcher.plan import LaunchRequest
from ucagent.launcher.submission import admit_cli
from ucagent.runtime.task_contracts import TaskUnavailable


def wait_for_mcp(client, task, timeout):
    """Fence all reads to one admitted client and stop polling on failure or replacement."""
    task_id, run = task["task_id"], task["client_id"]
    workspace = Path(task["workspace_dir"])
    deadline = time.monotonic() + timeout
    pending = None
    while time.monotonic() < deadline:
        try:
            row = client.task(task_id)
            if row["client_id"] != run or Path(row["workspace_dir"]) != workspace:
                raise RuntimeError(f"Execution {task_id}/{run} was replaced")
            if row["process_status"] in {"stopping", "failed", "stopped"}:
                raise RuntimeError(row.get("error") or f"Execution {task_id}/{run} ended before MCP was ready")
            if row.get("cmd_api", {}).get("status") == "running":
                operation = (client.operation(task_id, pending) if pending else
                             client.command(task_id, "mcp_server_status", expected_client_id=run)["data"])
                if operation["state"] in {"queued", "running"}:
                    pending = operation["id"]
                elif operation["state"] != "succeeded":
                    raise RuntimeError(f"Cannot query MCP for {task_id}/{run}")
                else:
                    pending = None
                    result = operation["result"]
                    if result["state"] == "ready":
                        return workspace, result["endpoint"]["url"].rstrip("/") + "/mcp"
                    if result["state"] == "failed":
                        raise RuntimeError(result.get("message") or "MCP failed to start")
        except TaskUnavailable:
            pass
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))
    raise TimeoutError(f"MCP was not ready for {task_id}/{run} within {timeout}s")


def main():
    """Submit a local service and expose only its MCP endpoint to the iFlow pane."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("timeout must be positive and finite")
    settings = json.loads((Path.home() / ".iflow/settings.json").read_text())
    targets = []
    for name, spec in settings["mcpServers"].items():
        for key in ("url", "httpUrl"):
            url = urlsplit(spec.get(key, ""))
            if url.hostname in {"localhost", "127.0.0.1", "::1"} and url.path.rstrip("/") == "/mcp":
                targets.append((name, key))
    if len(targets) != 1:
        parser.error("Configure exactly one local /mcp server in ~/.iflow/settings.json")
    name, key = targets[0]
    cli = get_args(["run", "examples/Adder", "--root", str(args.root.resolve()), "--dut", "Adder",
                    "--app", "toffee-ut:ut", "--mcp", "full", "--mcp-port", "-1",
                    "--no-loop", "--embed-tools", "off", "--override", "runtime_options.agent_model_enabled=False"])
    client, task = admit_cli(LaunchRequest(**parse_launch_options(cli)), cli)
    task_id, run = task["task_id"], task["client_id"]
    print(task_id, run, task["workspace_dir"], flush=True)
    try:
        client.timeout = min(args.timeout, 5)
        workspace, endpoint = wait_for_mcp(client, task, args.timeout)
        local = {"mcpServers": {name: {key: endpoint}}}
        directory = workspace / ".iflow"
        directory.mkdir(mode=0o700)
        with (directory / "settings.json").open("x") as stream:
            json.dump(local, stream)
        session = "ucagent-" + run
        attach = shlex.join([sys.executable, "-m", "ucagent", "attach", "--path", str(workspace)])
        print("MCP", endpoint, flush=True)
        subprocess.run(["tmux", "new-session", "-d", "-s", session, attach,
                        ";", "split-window", "-h", "-t", session, "-c", str(workspace),
                        "npx -y @iflow-ai/iflow-cli@latest -y"], check=True)
    except (Exception, KeyboardInterrupt) as error:
        try:
            row = client.task(task_id)
            if row["client_id"] == run and row["process_status"] not in {"failed", "stopping", "stopped"}:
                client.stop_task(task_id, expected_client_id=run)
        except (TaskUnavailable, ValueError, KeyError, TypeError) as cleanup:
            error.add_note(f"Could not confirm shutdown of {task_id}/{run} ({type(cleanup).__name__}). Check Master.")
        raise
    subprocess.run(["tmux", "attach-session", "-t", session], check=True)


if __name__ == "__main__":
    main()
