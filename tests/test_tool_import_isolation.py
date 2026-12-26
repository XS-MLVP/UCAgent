"""Regression tests for dependency-isolated UCAgent tool imports."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


def test_lightweight_tool_import_avoids_optional_model_stacks() -> None:
    """Importing UCTool and file tools must not initialize model packages."""

    repository = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(
        [str(repository), *([existing] if existing else [])]
    )
    code = """
import json
import sys

from ucagent.core.tools.uctool import UCTool
from ucagent.core.tools import DeleteTextLines, RunSkillScript

print(json.dumps({
    "uctool": UCTool.__module__,
    "file_tool": DeleteTextLines.__module__,
    "skill_tool": RunSkillScript.__module__,
    "loaded": sorted(
        name for name in sys.modules
        if name == "transformers"
        or name.startswith("transformers.")
        or name == "torch"
        or name.startswith("torch.")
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
        "uctool": "ucagent.core.tools.uctool",
        "file_tool": "ucagent.core.tools.fileops",
        "skill_tool": "ucagent.core.tools.skill",
        "loaded": [],
    }


def test_backend_and_memory_import_from_their_owners() -> None:
    """Summary middleware and memory tools are available with the project dependencies."""
    repository = Path(__file__).resolve().parents[1]
    code = """
from ucagent.core.tools.memory import MemoryGet, MemoryPut, SemanticSearchInGuideDoc
from ucagent.core.backends.langchain.middleware.messages import TrimAndSummaryMiddleware
for component in (MemoryGet, MemoryPut, SemanticSearchInGuideDoc, TrimAndSummaryMiddleware):
    assert component.__module__.startswith("ucagent.core.")
"""
    completed = subprocess.run(
        [sys.executable, "-W", "error::DeprecationWarning", "-c", code],
        cwd=repository,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
