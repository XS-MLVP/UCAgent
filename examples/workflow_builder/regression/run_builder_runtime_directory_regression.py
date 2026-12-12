# -*- coding: utf-8 -*-
"""Regression for Builder-owned runtime directories and package imports."""

from __future__ import annotations

import tempfile
from pathlib import Path
import sys

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from examples.workflow_builder.tools.workflow_builder.core import (
    WorkflowBuildError, build_workflow, validate_build_config,
)


def main() -> int:
    source = Path(__file__).resolve().parents[1] / "tools/workflow_builder/test_data/workflow_build.yaml"
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    data["config"]["loop_settings"] = {"max_loop_retry": 7}
    try:
        validate_build_config(data)
    except WorkflowBuildError as exc:
        assert "config.common.agent.loop_settings" in str(exc)
    else:
        raise AssertionError("unscoped Agent loop settings must be rejected")
    del data["config"]["loop_settings"]
    data["config"]["common"]["agent"]["loop_settings"]["max_loop_retry"] = 7
    data["root"]["path"] = "./generated"
    data["root"]["overwrite"] = False
    data["directories"]["internal"] = [
        item
        for item in data["directories"]["internal"]
        if item != ".workflow/tool_tests/logs"
    ]

    with tempfile.TemporaryDirectory() as temp_dir:
        temp = Path(temp_dir)
        config = temp / "workflow_build.yaml"
        config.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        report = build_workflow(config, temp)
        root = Path(report.root_path)
        runtime_config = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
        assert runtime_config["common"]["agent"]["loop_settings"]["max_loop_retry"] == 7
        assert "loop_settings" not in runtime_config
        assert (root / ".workflow/tool_tests/logs").is_dir()
        assert ".workflow/tool_tests/logs" in report.created_dirs

    print("[PASS] Builder creates the required tool test log directory")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
