"""Verify inert init templates and exec-based optional workflow routing."""

from pathlib import Path

import pytest
import yaml

from rtl2spec import fmagent, fmagent_config
from rtl2spec.launch import build_command, main
from rtl2spec.fmagent_workflow import ANALYSIS_WORKFLOW


@pytest.mark.parametrize("profile", ["generic", "xiangshan"])
def test_init_exports_only_task_settings(tmp_path, monkeypatch, profile):
    """Neither corrupt bindings nor missing dependencies affect task template export."""
    monkeypatch.setattr(fmagent_config, "resolve_paths", lambda *args: pytest.fail("init cannot resolve paths"))
    monkeypatch.setattr(fmagent, "local_status", lambda *args: pytest.fail("init cannot probe environment"))
    target = tmp_path / "run.yaml"
    assert main(["--init", profile, "--config", str(target)]) == 0
    template = Path(__file__).resolve().parents[1] / f"src/rtl2spec/launch_configs/{profile}.yaml"
    assert target.read_bytes() == template.read_bytes()
    assert yaml.safe_load(target.read_text())["fmagent"] == {
        "enabled": True, "mode": "run", "resume": False, "isolate": False,
        "submodule": "." if profile == "generic" else "src/main/scala/xiangshan/mem/sbuffer"}


def test_unknown_template_option_fails_before_writing(tmp_path):
    """An invalid command must leave the requested template path untouched."""
    with pytest.raises(SystemExit) as error:
        main(["--init", "generic", "--config", str(tmp_path / "run.yaml"), "--unknown-option", "/path"])
    assert error.value.code == 2
    assert not (tmp_path / "run.yaml").exists()


@pytest.mark.parametrize("profile", ["generic", "xiangshan"])
@pytest.mark.parametrize("enabled,mode", [(False, "run"), (True, "run"), (True, "reuse")])
def test_exec_routing_never_probes_environment(tmp_path, monkeypatch, profile, enabled, mode):
    """Both entry modes select composed stages while leaving preparation inside UCAgent."""
    target = tmp_path / "run.yaml"
    assert main(["--init", profile, "--config", str(target)]) == 0
    data = yaml.safe_load(target.read_text())
    data["fmagent"].update(enabled=enabled, mode=mode)
    data["rtl2spec"]["export_docs"] = False
    target.write_text(yaml.safe_dump(data))
    monkeypatch.setattr(fmagent_config, "resolve_paths", lambda *args: pytest.fail("launcher cannot resolve environment"))
    monkeypatch.setattr(fmagent, "local_status", lambda *args: pytest.fail("launcher cannot probe environment"))
    commands = []
    monkeypatch.setattr("rtl2spec.launch.os.execv", lambda executable, command: commands.append(command))
    assert main(["--config", str(target)]) == 0
    assert commands == [build_command(target)]
    command = commands[0]
    workspace = str(tmp_path / data["rtl2spec"]["workspace"])
    assert command[4:8] == ["run", workspace, "--root", workspace]
    assert command[command.index("--app") + 1] == f"rtl2spec:{profile}-design-document" + ("-fmagent" if enabled else "")
    assert command[command.index("--dut") + 1] == data["rtl2spec"]["module"]


@pytest.mark.parametrize("fmagent", [None, {}, {"mode": "reuse"}])
def test_generation_uses_enabled_default(tmp_path, fmagent):
    """Missing optional settings leave specification preparation enabled."""
    target = tmp_path / "launch.yaml"
    data = {"rtl2spec": {"workspace": "work", "module": "Top", "workflow": "xiangshan-design-document"}}
    if fmagent is not None:
        data["fmagent"] = fmagent
    target.write_text(yaml.safe_dump(data))
    command = build_command(target)
    assert command[command.index("--application") + 1] == "rtl2spec:xiangshan-design-document-fmagent"


@pytest.mark.parametrize("settings", [{"enabled": "true"}, {"root": "/old"}, {"mode": "reuse", "resume": True}])
def test_invalid_options_stop_before_exec(tmp_path, monkeypatch, settings):
    """Strict task options apply to the CLI before process replacement."""
    target = tmp_path / "run.yaml"
    target.write_text(yaml.safe_dump({"rtl2spec": {"workspace": "work", "module": "Top", "workflow": "generic-design-document"}, "fmagent": settings}))
    monkeypatch.setattr("rtl2spec.launch.os.execv", lambda *args: pytest.fail("invalid config cannot exec"))
    with pytest.raises(SystemExit) as error:
        main(["--config", str(target)])
    assert error.value.code == 2


def test_unmocked_default_export_cannot_start_real_agent(tmp_path):
    """The shared safety guard stops a forgotten subprocess mock before process creation."""
    target = tmp_path / "run.yaml"
    assert main(["--init", "generic", "--config", str(target)]) == 0
    workspace = tmp_path / "generic-spec-workspace"
    (workspace / "inputs/GenericBlock").mkdir(parents=True)
    (workspace / "inputs/GenericBlock/GenericBlock.sv").write_text("module GenericBlock(input clk); endmodule\n")
    with pytest.raises(pytest.fail.Exception, match="Real agent process forbidden"):
        main(["--config", str(target)])
    assert not (workspace / "GenericBlock_Doc").exists()


@pytest.mark.parametrize("mode", ["run", "reuse"])
def test_analysis_init_and_launch_never_probe(tmp_path, monkeypatch, mode):
    """The analysis template and launcher select the explicit analysis workflow."""
    monkeypatch.setattr(fmagent_config, "resolve_paths", lambda: pytest.fail("unexpected binding"))
    target = tmp_path / "analysis.yaml"
    assert main(["--init", ANALYSIS_WORKFLOW, "--config", str(target)]) == 0
    content = target.read_bytes()
    with pytest.raises(SystemExit) as exc:
        main(["--init", ANALYSIS_WORKFLOW, "--config", str(target)])
    assert exc.value.code == 2
    assert target.read_bytes() == content
    data = yaml.safe_load(content)
    assert data["fmagent"] == {"enabled": True, "mode": "run", "resume": False,
                              "isolate": False, "submodule": "."}
    assert data["rtl2spec"]["export_docs"] is True
    assert "toffee_ut" not in data
    data["rtl2spec"]["export_docs"] = False
    data["fmagent"]["mode"] = mode
    target.write_text(yaml.safe_dump(data))
    calls = []
    monkeypatch.setattr("rtl2spec.launch.os.execv", lambda executable, command: calls.append(command))
    assert main(["--config", str(target)]) == 0
    assert calls == [build_command(target)]
    assert calls[0][calls[0].index("--application") + 1] == f"rtl2spec:{ANALYSIS_WORKFLOW}"


@pytest.mark.parametrize("profile", ["generic", "xiangshan"])
@pytest.mark.parametrize("enabled", [False, True])
def test_launcher_rejects_analysis_settings_on_other_workflows(tmp_path, profile, enabled):
    """An explicitly default-valued analysis key is a selection error."""
    selector = f"{profile}-design-document"
    target = tmp_path / "launch.yaml"
    target.write_text(yaml.safe_dump({"rtl2spec": {"workspace": "work", "module": "Top", "workflow": selector},
                                     "fmagent": {"enabled": enabled, "analysis": {"max_depth": 2}}}))
    with pytest.raises(ValueError, match=rf"{selector} conflicts with fmagent\.analysis"):
        build_command(target)


@pytest.mark.parametrize("analysis", [{}, {"max_depth": 2}])
def test_document_reuse_rejects_explicit_analysis_settings(tmp_path, monkeypatch, capsys, analysis):
    """The real document-reuse entry rejects even an empty or default-valued analysis section."""
    monkeypatch.setattr(fmagent_config, "resolve_paths", lambda: pytest.fail("unexpected binding"))
    monkeypatch.setattr(fmagent, "local_status", lambda: pytest.fail("unexpected environment probe"))
    source = tmp_path / "saved"
    source.mkdir()
    for name in ("design_document", "verification_plan"):
        (source / f"Top_{name}_zh.md").write_text(f"# Saved {name}\n")
    target = tmp_path / "launch.yaml"
    target.write_text(yaml.safe_dump({
        "rtl2spec": {"workspace": "work", "module": "Top", "workflow": "generic-design-document",
                     "mode": "reuse", "source": "saved"},
        "fmagent": {"analysis": analysis},
    }))

    with pytest.raises(SystemExit) as error:
        main(["--config", str(target)])
    assert error.value.code == 2
    assert "generic-design-document conflicts with fmagent.analysis" in capsys.readouterr().err
    assert not (tmp_path / "work").exists()
