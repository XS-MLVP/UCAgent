"""Generated agent instructions preserve canonical Markdown heading spacing."""

from ucagent import VerifyAgent
from ucagent.util.markdown import markdown_heading_spacing_errors

def test_generated_instruction_file_has_blank_lines_before_every_heading(tmp_path):
    dut_dir = tmp_path / "Adder"
    dut_dir.mkdir()
    (dut_dir / "README.md").write_text(
        "# DUT Overview\nDetails\n",
        encoding="utf-8",
    )
    agent = VerifyAgent.__new__(VerifyAgent)
    agent.workspace = str(tmp_path)
    agent.dut_name = "Adder"
    agent._default_system_prompt = "## Required Work\nRun verification."

    agent.generate_instruction_file("AGENT.md")

    content = (tmp_path / "AGENT.md").read_text(encoding="utf-8")
    assert markdown_heading_spacing_errors(content) == []
    assert content.startswith("\n# Goal Description\n")


def test_codex_budget_preserves_instructions_and_original_readme(tmp_path):
    """UTF-8 byte limits apply only to the selected client and never slice either source."""
    from ucagent.util.config import Config

    agent = VerifyAgent.__new__(VerifyAgent)
    agent.workspace, agent.dut_name = str(tmp_path), "Adder"
    readme = tmp_path / "Adder/README.md"
    readme.parent.mkdir()
    readme.write_text("验证" * 6000)
    agent._default_system_prompt = "Check all inputs."
    entry = tmp_path / "AGENTS.md"
    for backend in ("opencode", "codex"):
        agent.cfg = Config({"agent": {"backend": {"key_name": backend}}})
        agent.generate_instruction_file("AGENTS.md")
        assert ("验证" in entry.read_text()) == (backend == "opencode")
        assert agent._default_system_prompt in entry.read_text()
    assert "Adder/README.md" in entry.read_text() and entry.stat().st_size <= 32768
    agent._default_system_prompt = "检查" * 6000 + " End."
    agent.generate_instruction_file("AGENTS.md")
    supplement = tmp_path / ".ucagent/verification-instructions.md"
    assert supplement.name in entry.read_text() and entry.stat().st_size <= 32768
    assert agent._default_system_prompt in supplement.read_text()
    assert readme.read_text() == "验证" * 6000
