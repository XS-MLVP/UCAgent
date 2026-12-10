"""Bounded process-group execution shared by build and test automation."""

import os
import signal
import subprocess
import sys
import time


def pytest_command(*, plugins=(), safe_path=False):
    """Use Toffee's managed pytest backend for callers with their own project layout."""
    return [sys.executable, *(["-P"] if safe_path else []), "-m", "pytest",
            "-p", "toffee._pytest_plugin", "-p", "pytest_asyncio.plugin",
            *(argument for plugin in plugins for argument in ("-p", plugin)), "-o", "addopts="]


def pytest_environment(python_paths, overrides=None):
    """Keep managed plugin selection and import roots under the caller's control."""
    env = {**os.environ, **(overrides or {})}
    for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
        env.pop(key, None)
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys([
        *map(str, python_paths), *filter(None, env.get("PYTHONPATH", "").split(os.pathsep))]))
    return env


def execute(command, cwd, stdout, stderr, timeout, cancelled, progress, env=None, *, on_start=None):
    """Run argv without a shell and terminate all children on timeout or cancellation."""
    interrupted = ""
    with stdout.open("w") as out, stderr.open("w") as err:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=out, stderr=err, start_new_session=True)
        started = last_notice = time.monotonic()
        try:
            if on_start is not None:
                on_start(process)
            while process.poll() is None:
                if cancelled():
                    interrupted = "cancelled"
                    break
                if time.monotonic() - started > timeout:
                    interrupted = "timeout"
                    break
                if time.monotonic() - last_notice >= 5:
                    progress("Operation still executing; output is retained in project results.")
                    last_notice = time.monotonic()
                time.sleep(0.1)
        finally:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            process.wait()
            # A promptly exiting parent may leave children that ignored SIGTERM.
            # The whole group belongs to this operation, even on a normal exit.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    return process.returncode, interrupted
