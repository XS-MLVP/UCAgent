"""Regression tests for dependency-isolated DesignWithPPA imports."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


def test_source_dependency_without_ambient_toffee_path(tmp_path):
    """Resolve the managed runner and waveform schema outside the checkout cwd."""
    project = Path(__file__).resolve().parents[1]
    code = '''
from design_with_ppa.waveform import DesignWaveformArgs, InspectDesignWaveform, WaveQuery, read_waveform_capture
from design_with_ppa.managed_testing import ManagedDesignRun, toffee_backend
from ucagent.core.plugins import load_plugin
import inspect
import sys

loaded = load_plugin(sys.argv[1], check_dependencies=False)
assert loaded.plugin.name == 'design-with-ppa'
runner = toffee_backend()
assert all(callable(getattr(runner, name)) for name in ('pytest_command', 'pytest_environment', 'execute'))
assert callable(ManagedDesignRun.do)
assert inspect.signature(runner.pytest_command).parameters.keys() == {'plugins', 'safe_path'}
schema = DesignWaveformArgs.model_json_schema()
assert {'waveform', 'signal_groups', 'begin_time', 'end_time'} <= set(schema['properties'])
assert {'waveform'} <= set(schema['required'])
assert WaveQuery(signal_offset=1, signal_limit=20).signal_limit == 20
assert InspectDesignWaveform.model_fields['description'].default.startswith('Inspect rtl_debug.waveform')
assert callable(read_waveform_capture)
'''
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(project.parents[2]), str(project / "src")]))
    subprocess.run([sys.executable, "-c", code, str(project)], cwd=tmp_path, env=env, check=True, timeout=30)


def test_public_runtime_and_tool_imports_avoid_optional_model_stacks() -> None:
    """Runtime helpers and plugin tools must not import model frameworks."""

    plugin_root = Path(__file__).resolve().parents[1]
    repository = plugin_root.parents[2]
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    # Mirror the plugin loader's import roots in the source checkout.
    env["PYTHONPATH"] = os.pathsep.join(
        [
            str(plugin_root / "src"),
            str(repository),
            *([existing] if existing else []),
        ]
    )
    code = """
import json
import sys

from design_with_ppa import AnalyzePPA, create_dut, write_performance_result
from design_with_ppa.plugin import get_plugin

plugin = get_plugin()
print(json.dumps({
    "runtime": create_dut.__module__,
    "performance": write_performance_result.__module__,
    "tool": AnalyzePPA.__module__,
    "plugin": plugin.name,
    "loaded": sorted(
        name for name in sys.modules
        if name == "transformers"
        or name.startswith("transformers.")
        or name == "torch"
        or name.startswith("torch.")
        or name == "trustcall"
        or name.startswith("trustcall.")
        or name == "langmem"
        or name.startswith("langmem.")
        or name == "langchain_openai"
        or name.startswith("langchain_openai.")
        or name == "mem0"
        or name.startswith("mem0.")
    ),
}))
"""
    completed = subprocess.run(
        [sys.executable, "-c", code],
        cwd=repository,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )

    assert completed.returncode == 0, completed.stderr
    assert "PyTorch was not found" not in completed.stderr
    assert "LangGraphDeprecatedSinceV10" not in completed.stderr
    assert json.loads(completed.stdout) == {
        "runtime": "design_with_ppa.python_dut",
        "performance": "design_with_ppa.performance",
        "tool": "design_with_ppa.ppa.tool",
        "plugin": "design-with-ppa",
        "loaded": [],
    }
