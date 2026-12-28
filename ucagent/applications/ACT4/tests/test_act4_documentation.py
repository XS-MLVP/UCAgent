"""Check the agent-first documentation entry and executable workflow examples."""

import json
from pathlib import Path
import re
import shlex

from ucagent.interfaces.cli.arguments import get_args
from ucagent_act4 import run_config

import pytest


PROJECT = Path(__file__).resolve().parents[1]


def test_readme_has_one_agent_request_instead_of_shell_setup() -> None:
    """Keep the public entry concise and link setup and targets to dedicated documents."""
    text = (PROJECT / "README.md").read_text(encoding="utf-8")
    requests = re.findall(r"```text\n(.*?)\n```", text, flags=re.DOTALL)
    assert len(requests) == 1
    request = requests[0]
    assert "ucagent/applications/ACT4/docs/agent-run.md" in request
    assert "codex" in request
    assert "监看地址" in request
    assert "privileged-suite-generation" in request and "Sstc" in request
    assert len(re.findall(r"【[^】]+】", request)) == 5
    assert "```bash" not in text
    assert "ACT4-SUITES:START" not in text
    assert "(docs/quickstart.md)" in text
    assert "(docs/test-suites.md)" in text
    assert "(docs/agent-run.md)" in text


@pytest.mark.parametrize("document", ["quickstart.md", "generation.md", "review.md"])
def test_documented_run_configs_preview_without_creating_workspaces(document, tmp_path, capsys):
    """Exercise every complete tutorial YAML with the launcher, including local input paths."""
    text = (PROJECT / "docs" / document).read_text(encoding="utf-8")
    examples = re.findall(r"```yaml\n(.*?)\n```", text, flags=re.DOTALL)
    assert examples
    (tmp_path / "my-act4").mkdir()
    source = tmp_path / "run.yaml"
    for example in examples:
        source.write_text(example, encoding="utf-8")
        assert run_config.main([str(source), "--print-command"]) == 0
        config = json.loads(capsys.readouterr().out)["configuration"]
        assert set(config["assets"]) == set(run_config.ASSET_TYPES)
        assert not Path(config["workspace"]).exists()


@pytest.mark.parametrize("document", [
    "docs/agent-run.md", "docs/generation.md", "docs/review.md", "docs/xiangshan.md",
    "src/ucagent_act4/guide_doc/act4_extension_review_guide.md",
    "src/ucagent_act4/guide_doc/act4_xiang_shan_handoff_guide.md",
    "src/ucagent_act4/guide_doc/act4_privileged_suite_workflow_guide.md",
])
def test_workflow_launch_examples_start_codex_and_exit_after_completion(document, monkeypatch) -> None:
    """Validate documented commands through the real CLI, including Codex's MCP dependency."""
    text = (PROJECT / document).read_text(encoding="utf-8")
    examples = re.findall(r"```bash\n(.*?)\n```", text, flags=re.DOTALL)
    commands = [line for example in examples for line in example.replace("\\\n", " ").splitlines()
                if "--application act4:" in line]
    assert commands or "act4-run " in text or "run-configuration.md" in text or "act4_run_guide.md" in text
    for command in commands:
        assert "--backend codex" in command
        assert "--loop" in command
        assert "--exit-on-completion" in command
        arguments = shlex.split(command)
        monkeypatch.setattr("sys.argv", arguments[arguments.index("ucagent"):])
        parsed = get_args()
        assert parsed.backend == "codex"
        assert parsed.loop and parsed.exit_on_completion
        if parsed.applications == ["act4:xiangshan-v3-handoff"]:
            assert parsed.mcp_server_no_file_tools
        else:
            assert parsed.mcp_server and not parsed.mcp_server_no_file_tools
        if document == 'docs/xiangshan.md':
            assert parsed.source == "$ACT4_SOURCE"
            assert parsed.export_cmd_api == '127.0.0.1:0' and parsed.as_master is None


def test_documentation_links_resolve_after_moving_setup_and_targets() -> None:
    """Keep local entry links valid and remove references to the replaced README sections."""
    documents = [PROJECT / "README.md", *(PROJECT / "docs").glob("*.md")]
    for document in documents:
        text = document.read_text(encoding="utf-8")
        assert "README.md#" not in text
        for link in re.findall(r"\]\(([^)]+)\)", text):
            if "://" in link or link.startswith("#"):
                continue
            assert (document.parent / link.split("#", 1)[0]).exists(), (document, link)
