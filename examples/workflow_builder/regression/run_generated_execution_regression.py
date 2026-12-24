"""Exercise generated direct and MCP tools from a fresh workflow without a model."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import yaml

from examples.workflow_builder.tools.workflow_builder.core import build_workflow
from examples.workflow_builder.tools.workflow_tool_generator.core import generate_tools


BUILDER = Path(__file__).resolve().parents[1]


def main():
    """Use a real installed interpreter and assert that disabled tools stay disabled."""
    with TemporaryDirectory(prefix="builder-execution-") as temp:
        home = Path(temp)
        plan = BUILDER / "tools/workflow_builder/test_data/workflow_build.yaml"
        root = Path(build_workflow(plan, base_dir=home).root_path)
        generate_tools(root)
        path = root / "config.yaml"
        config = yaml.safe_load(path.read_text())
        config["common"]["agent"]["langfuse"] = {"enable": False}
        entries = config["tools"]["GeneratedTools"]
        by_name = {item["name"]: item for item in entries}
        by_name["run_command_tool"]["enabled"] = False
        path.write_text(yaml.safe_dump(config))
        generate_tools(root)
        records = yaml.safe_load(path.read_text())["tools"]["GeneratedTools"]
        assert records == entries
        (root / "ucagent_setup.sh").touch(exist_ok=True)
        env = {**os.environ, "HOME": str(home), "PYTHONPATH": str(BUILDER.parents[1])}
        make = ["make", f"PYTHON={sys.executable}", "UCAGENT_SETUP_CMD=true"]
        cmd = dict(cwd=root, env=env, text=True, timeout=100)
        write_target = root / "output/tool_tests/write_text_file_basic.txt"
        direct = subprocess.run([*make, "check_config", "test_tools"], stdout=subprocess.PIPE, check=True, **cmd)
        assert "read_text_file_tool.basic_read" in direct.stdout
        assert "run_command_tool." not in direct.stdout
        assert write_target.read_text() == "hello workflow tool\n"
        write_target.unlink()
        subprocess.run([*make, "test_mcp"], check=True, **cmd)
        assert write_target.read_text() == "hello workflow tool\n"
        lines = (root / "output/mcp_test_result.log").read_text().splitlines()
        assert [line for line in lines if line.startswith("[PASS] MCP call ")] == [
            "[PASS] MCP call read_text_file_tool", "[PASS] MCP call write_text_file_tool"]
        by_name["read_text_file_tool"]["file"] = by_name["write_text_file_tool"]["file"]
        path.write_text(yaml.safe_dump(config))
        for target in ("test_tools", "test_mcp"):
            rejected = subprocess.run([*make, target], capture_output=True, **cmd)
            assert rejected.returncode != 0 and "registration does not match" in rejected.stderr
    print("[PASS] Generated direct and MCP invocation with selected tools")


if __name__ == "__main__":
    main()
