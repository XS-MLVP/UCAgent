"""Installer boundary tests use no network and never mutate an existing real environment."""

import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("legacy_present", [False, True])
def test_installer_uses_toffee2_requirements_and_refuses_a_mixed_venv(tmp_path, monkeypatch, legacy_present):
    """Install from both manifests and reject overlapping Toffee distributions."""
    script_path = Path(__file__).resolve().parents[1] / "scripts/setup_env.py"
    spec = importlib.util.spec_from_file_location("setup_toffee_ut_test", script_path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    source = tmp_path / "source"
    marker = source / "ucagent/core/plugins.py"
    marker.parent.mkdir(parents=True)
    marker.write_text('"""Source-checkout marker, not imported."""\n')
    (source / "requirements.txt").write_text("-r requirements-core.txt\nuc-toffee[runner]>=2.5.0,<3\n")
    plugin = source / "ucagent/applications/ToffeeUT"
    plugin.mkdir(parents=True)
    (plugin / "requirements.txt").write_text("uc-toffee[runner]\n")
    environment = plugin / ".venv"
    environment.mkdir()
    (environment / "pyvenv.cfg").write_text("# Pre-existing controlled test fixture\n")
    purelib = environment / "lib"
    purelib.mkdir()
    installed = []

    def run(command, **kwargs):
        """Capture install input while replacing every external command with a controlled result."""
        if "distributions;" in command[-1]:
            return subprocess.CompletedProcess(command, int(legacy_present))
        if "-r" in command:
            installed.extend(Path(command[index + 1]) for index, arg in enumerate(command) if arg == "-r")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(script, "__file__", str(plugin / "scripts/setup_env.py"))
    monkeypatch.setattr(script.subprocess, "run", run)
    monkeypatch.setattr(script.subprocess, "check_output", lambda *args, **kwargs: str(purelib))
    monkeypatch.setattr(sys, "argv", [str(script_path), "--ucagent", str(source), "--venv", str(environment)])
    if legacy_present:
        with pytest.raises(SystemExit) as raised:
            script.main()
        assert raised.value.code == 2 and not installed
        assert not (purelib / "ucagent-source.pth").exists()
    else:
        script.main()
        assert installed == [source / "requirements.txt", plugin / "requirements.txt"]
        assert (purelib / "ucagent-source.pth").read_text() == str(source) + "\n"
