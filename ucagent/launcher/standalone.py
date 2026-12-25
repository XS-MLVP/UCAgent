"""Give an interactive standalone execution its own process and workspace lifetime."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from ucagent.interfaces.server.workspace_client import WorkspaceClient
from ucagent.interfaces.terminal.remote import connect_workspace


def launch_terminal(argv, interface):
    """Reparse the same CLI in a new session so only the worker prepares and cleans its workspace."""
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(Path(__file__).resolve().parents[2]), env.get("PYTHONPATH")]))
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as reader, tempfile.TemporaryFile() as diagnostics:
        with os.fdopen(write_fd, "wb"):
            process = subprocess.Popen([sys.executable, "-P", "-m", "ucagent.launcher.standalone", str(write_fd), *argv],
                env=env, pass_fds=(write_fd,), start_new_session=True, stdin=subprocess.DEVNULL,
                stdout=diagnostics, stderr=subprocess.STDOUT)
        line = reader.readline()
        if not line:
            code = process.wait()
            diagnostics.seek(0)
            sys.stderr.write(diagnostics.read().decode(errors="replace"))
            return code
        workspace, client_id = json.loads(line)
    client = WorkspaceClient(workspace, client_id=client_id)
    if not client.transport:
        return process.wait()
    return connect_workspace(client, interface, process=process)


def worker():
    """Publish only the resolved path and execution ID after readiness, never an endpoint key."""
    from ucagent.launcher.entry import run

    with os.fdopen(int(sys.argv[1]), "wb") as channel:
        os.set_inheritable(channel.fileno(), False)

        def ready(host):
            """Release the initial terminal and discard private startup diagnostics."""
            sys.stdout.flush()
            sys.stderr.flush()
            with open(os.devnull, "wb") as sink:
                for fd in (1, 2):
                    os.dup2(sink.fileno(), fd)
            try:
                channel.write(json.dumps([str(host.execution_root), host.events.identity["client_id"]]).encode() + b"\n")
                channel.flush()
            except BrokenPipeError:
                host.startup.release()

        return run(sys.argv[2:], standalone_ready=ready)


if __name__ == "__main__":
    sys.exit(worker())
