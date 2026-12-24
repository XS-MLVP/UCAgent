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
    WorkflowBuildError, build_workflow, validate_build_config, copy_input_example_tree, resolve_example_source,
)


def main() -> int:
    source = Path(__file__).resolve().parents[1] / "tools/workflow_builder/test_data/workflow_build.yaml"
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    data["config"]["unexpected_field"] = {"max_loop_retry": 7}
    try:
        validate_build_config(data)
    except WorkflowBuildError as exc:
        assert "unexpected_field" in str(exc)
    else:
        raise AssertionError("Unknown configuration fields must be rejected")
    del data["config"]["unexpected_field"]
    data["config"]["common"]["agent"]["loop_settings"]["max_loop_retry"] = 7
    for path, template in (("README.md", "missing_probe"), ("unrelated.txt", "makefile_basic"),
                           ("config/inc.yaml", "empty")):
        item = {"path": path, "template": template}
        modified = {**data, "files": {**data["files"], "public": [item]}}
        try:
            validate_build_config(modified)
        except WorkflowBuildError as exc:
            assert exc.code == "BUILD-CFG-008", str(exc)
        else:
            raise AssertionError(f"Accepted an invalid template pairing for {path}")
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
        assert (root / ".workflow/tool_tests/logs").is_dir()
        assert ".workflow/tool_tests/logs" in report.created_dirs

        source_dir = temp / "input/test_input"
        (source_dir / "a").mkdir(parents=True)
        (source_dir / "b").mkdir()
        for path in ("a/data", "b/data"):
            (source_dir / path).write_text(path)
        (source_dir / "resource.json").write_text('{"resources":[{"path":"a/data"}]}')
        manifest_path = temp / "manifest.yaml"
        asset = {"declared_path": "a/data", "source_path": "a/data"}
        manifest = {"source_dir": "input/test_input", "target_dir": "input/example", "copy_mode": "copy_tree",
                    "required_input": [{"path": "a/data", "type": "file"}], "resource_paths": [asset]}
        for patch in ({"required_input": [17]}, {"copy_mode": "unspecified"},
                      {"resource_paths": [{**asset, "source_path": "b/data"}]},
                      {"resource_paths": [{"source_path": "a/data"}]}, {"resource_paths": [True]}):
            manifest_path.write_text(yaml.safe_dump({**manifest, **patch}))
            try:
                copy_input_example_tree(temp, root, manifest_path)
            except WorkflowBuildError:
                assert not (root / "input/example/a/data").exists()
            else:
                raise AssertionError("Invalid example manifest allowed a write")
        manifest_path.write_text(yaml.safe_dump(manifest))
        assert resolve_example_source(temp, manifest_path)[0] == source_dir
        (source_dir / "link").symlink_to(config)
        try:
            copy_input_example_tree(temp, root, manifest_path)
        except WorkflowBuildError as exc:
            assert "link" in str(exc)
        else:
            raise AssertionError("Unrelated symlink entered the declared input tree")

    print("[PASS] Builder creates the required tool test log directory")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
