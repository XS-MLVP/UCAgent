"""The desktop command hands off to an independent executable before project discovery."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


def invoke(project, arguments, *, local_client=False):
    """Isolate both client lookup locations and import the current checkout."""
    # An actual client alongside the test runner would take precedence over our PATH.
    env_dir = project / "caller"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env_dir)], check=True)
    if local_client:
        client = env_dir / "bin/uc-desktop"
        client.write_text("#!/bin/sh\nprintf 'local:%s' \"$1\"\n")
        client.chmod(0o700)
    return subprocess.run([str(env_dir / "bin/python"), "-m", "ucagent", "desktop", *arguments], cwd=project,
                          env=dict(os.environ, HOME=str(project), PATH=str(project), PYTHONPATH=str(ROOT),
                                   PYTHONPYCACHEPREFIX=str(project / "caller-cache")),
                          capture_output=True, text=True, timeout=30)


@pytest.mark.parametrize("arguments", [[], ["--help"], ["--connect", "compute-01:8765"],
                                       ["--project", "a path; echo never", "--future-flag"]])
def test_desktop_hands_off_arguments_and_status(tmp_path, arguments):
    command = tmp_path / "uc-desktop"
    command.write_text(f"#!{sys.executable}\nimport sys,json,os\n"
                       "print(json.dumps([os.getcwd(), sys.argv[1:], os.getenv('PYTHONPYCACHEPREFIX')]))\nsys.exit(23)\n")
    command.chmod(0o700)
    (tmp_path / "config.yaml").write_text("invalid: [")
    result = invoke(tmp_path, arguments)
    assert result.returncode == 23, result.stderr
    assert json.loads(result.stdout) == [str(tmp_path), arguments, str(tmp_path / "caller-cache")]
    assert not (tmp_path / "workspace").exists()


def test_desktop_binds_current_interpreter_and_import_root(tmp_path):
    command = tmp_path / "uc-desktop"
    command.write_text(f"#!{sys.executable}\nimport os\nprint(os.environ['UC_DESKTOP_RUNTIME'])\n")
    command.chmod(0o700)
    result = invoke(tmp_path, [])
    assert result.returncode == 0, result.stderr
    runtime = json.loads(result.stdout)
    assert runtime["kind"] == "caller" and runtime["version"]
    assert runtime["python"] == str(tmp_path / "caller/bin/python") and runtime["source"] == str(ROOT)


def test_desktop_prefers_same_environment_to_other_client_on_path(tmp_path):
    other = tmp_path / "uc-desktop"
    other.write_text("#!/bin/sh\necho foreign\n")
    other.chmod(0o700)
    result = invoke(tmp_path, ["--help"], local_client=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "local:--help"


def test_desktop_missing_on_path(tmp_path):
    result = invoke(tmp_path, [])
    assert result.returncode == 127
    assert "uc-desktop" in result.stderr and "PATH" in result.stderr
    assert not (tmp_path / "workspace").exists()
