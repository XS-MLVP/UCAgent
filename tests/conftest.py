# -*- coding: utf-8 -*-
"""Make the repository importable when pytest collects tests without an installed package.

Bare ``pytest`` does not place the repository root on ``sys.path``, while test
modules import ``ucagent`` and ToffeeUT directly. Apply the same
path setup the self-bootstrapping test files use so every collected module,
including newly merged upstream tests, imports uniformly.
"""

import os
import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
_TOFFEE_UT_SRC = str(Path(_REPO_ROOT) / "ucagent" / "applications" / "ToffeeUT" / "src")

for _entry in (_REPO_ROOT, _TOFFEE_UT_SRC):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)


import pytest
from unittest.mock import patch


@pytest.fixture(autouse=True)
def bypass_loopback_proxy(monkeypatch):
    """Keep local test servers and their subprocesses on direct loopback connections."""
    exclusions = os.environ.get("no_proxy") or os.environ.get("NO_PROXY", "")
    hosts = ",".join(filter(None, (exclusions, "localhost", "127.0.0.1", "::1")))
    monkeypatch.setenv("no_proxy", hosts)
    monkeypatch.setenv("NO_PROXY", hosts)


@pytest.fixture
def wait_for_pty_exit():
    """Keep reading a terminal while its child process shuts down."""
    import errno
    import os
    import select
    import time

    def wait(process, master, transcript):
        """Drain shutdown output and check the exit code within a bounded deadline."""
        deadline = time.monotonic() + 30
        while process.poll() is None and time.monotonic() < deadline:
            if not select.select([master], [], [], 0.1)[0]:
                continue
            try:
                chunk = os.read(master, 65536)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                break
            if not chunk:
                break
            transcript.extend(chunk)
        assert process.wait(timeout=max(0, deadline - time.monotonic())) == 0, transcript.decode(errors="replace")[-6000:]

    return wait


@pytest.fixture
def local_worker(monkeypatch):
    """Keep patched factories and local plugin hooks in this process for unit tests."""
    from master_workspace_fixture import allocated_launch
    from ucagent.launcher import launch
    original = launch.prepare_launch
    monkeypatch.setattr(launch, "prepare_launch",
                        lambda request, **kwargs: original(allocated_launch(request), **kwargs))
    monkeypatch.setattr("ucagent.launcher.submission.submit_cli", lambda request, args: launch.run_application(request))


@pytest.fixture
def cli_runtime(tmp_path, local_worker):
    """Isolate argument-plumbing tests; real CLI lifecycle lives in test_runtime_cli."""
    with patch("ucagent.runtime.host.RuntimeHost") as factory, patch("ucagent.interfaces.terminal.console.Console") as console, \
         patch("ucagent.launcher.global_agent.configure_agent_sessions"), patch("ucagent.launcher.launch.configure_workflow_execution"), \
         patch("ucagent.runtime.executions.prepare_run", return_value=True), \
         patch("ucagent.runtime.executions.publish_owner"):

        host = factory.return_value
        host.agent.workspace = str(tmp_path)
        host.agent_sessions = None
        host.start.return_value = {"instance": "ready"}
        host.snapshot.return_value = {"instance": "closed"}
        host.wait.return_value = {"exit_code": 0}
        host.services.start.return_value = {"ok": True}
        host.services.start_mcp.return_value = {"ok": True}
        host.services.status.return_value = {"state": "stopped"}
        host.registry.execute.return_value.data = {"ok": True}
        console.return_value.execute_line.side_effect = lambda line: host.registry.execute(line, console.return_value.session)
        yield host
