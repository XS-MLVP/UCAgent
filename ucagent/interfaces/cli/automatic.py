"""Supervise a standalone CLI job and require a matching private completion receipt."""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import signal
import subprocess
import sys
import tempfile

from ucagent.runtime.automatic import COMPLETION_FD, MAX_FRAME, completion_identity


def _forward_log(process, log):
    """Stream output without waiting on inherited pipe descriptors after the worker exits."""
    with Path(log).open("wb") as output, selectors.DefaultSelector() as events:
        events.register(process.stdout, selectors.EVENT_READ)
        while True:
            ready = events.select(0.2)
            if not ready:
                if process.poll() is not None and not events.select(0):
                    return
                continue
            data = os.read(process.stdout.fileno(), 65536)
            if not data:
                return
            output.write(data)
            sys.stdout.buffer.write(data)
            sys.stdout.buffer.flush()


def _verify_receipt(stream, expected, pid):
    """Require matching admission and completion frames for the originating worker."""
    from ucagent.runtime.executions import workspace_key

    def read(event):
        """Reject missing, truncated and out-of-order messages."""
        line = stream.readline(MAX_FRAME)
        if not line.endswith(b"\n"):
            raise RuntimeError("Expected exactly one completion receipt for this run")
        frame = json.loads(line)
        if (not isinstance(frame, dict) or set(frame) != {"event", "run"} or frame["event"] != event
                or not isinstance(frame["run"], dict)):
            raise RuntimeError("Invalid automatic workflow result")
        return frame["run"]

    started = read("started")
    completed = read("completed")
    if started != completed or stream.read(1):
        raise RuntimeError("Conflicting or duplicate completion receipt")
    for key, size in (("generation", 32), ("plan", 64), ("business", 64)):
        value = started.pop(key, None)
        if not isinstance(value, str) or not re.fullmatch(f"[a-f0-9]{{{size}}}", value):
            raise RuntimeError(f"Invalid automatic workflow {key}")
    if started != dict(expected, pid=pid, workspace_key=workspace_key(expected["identity"]["workspace"])):
        raise RuntimeError("Completion receipt does not match the launched workflow")


def run(command, arguments, log=None):
    """Require a normal process exit and exactly one matching receipt, independently of stdout."""
    parser = argparse.ArgumentParser(allow_abbrev=False, add_help=False)
    parser.add_argument("workspace")
    parser.add_argument("dut")
    parser.add_argument("--config", required=True)
    args, _ = parser.parse_known_args(arguments)
    expected = dict(identity=completion_identity(args.workspace, args.dut, args.config, arguments), nonce=secrets.token_hex(24))
    with tempfile.TemporaryFile() as stream:
        payload = json.dumps(expected).encode() + b"\n"
        if len(payload) > MAX_FRAME:
            raise ValueError("Automatic workflow request exceeds the channel limit")
        stream.write(payload)
        stream.seek(0)
        fd = stream.fileno()
        with subprocess.Popen([*command, *arguments], pass_fds=(fd,), env={**os.environ, COMPLETION_FD: str(fd)},
                              stdout=subprocess.PIPE if log else None,
                              stderr=subprocess.STDOUT if log else None) as process:
            try:
                if log:
                    _forward_log(process, log)
                status = process.wait()
            except BaseException:
                process.kill()
                raise
        if status:
            return status if status > 0 else 128 - status
        stream.seek(0)
        if stream.readline(len(payload) + 1) != payload:
            raise RuntimeError("Invalid automatic workflow result channel")
        _verify_receipt(stream, expected, process.pid)
    return 0


def main():
    """Parse supervisor options separately from the unmodified agent command."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--log")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    if "--" not in sys.argv:
        parser.error("expected COMMAND -- WORKSPACE DUT --config FILE")
    boundary = sys.argv.index("--")
    options = parser.parse_args(sys.argv[1:boundary])
    if not options.command:
        parser.error("a workflow command is required before --")
    def cancel(signum, frame):
        """Let the process owner reap the worker even on a noninteractive cancellation."""
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, cancel)
    try:
        return run(options.command, sys.argv[boundary + 1:], options.log)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    sys.exit(main())
