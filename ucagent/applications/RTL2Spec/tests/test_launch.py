"""Exercise file-based startup without a model session or hardware toolchain."""

import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

from rtl2spec.launch import build_command, main


@pytest.mark.parametrize("profile", ["generic", "xiangshan"])
def test_readme_configuration_matches_bundled_template(profile):
    """The copyable README configurations use the actual bundled startup settings."""
    from rtl2spec.documents import markdown_tokens

    root = Path(__file__).resolve().parents[1]
    examples = [
        yaml.safe_load(token.content)
        for token in markdown_tokens((root / "README.md").read_text(encoding="utf-8"))
        if token.type == "fence" and token.info == "yaml"
    ]
    template = root / "src/rtl2spec/launch_configs" / f"{profile}.yaml"
    assert yaml.safe_load(template.read_text(encoding="utf-8")) in examples


@pytest.mark.parametrize("profile", ["generic", "xiangshan"])
def test_bundled_config_resolves_with_the_real_cli(tmp_path, monkeypatch, profile):
    """A copied profile selects the existing workflow and overrides environment defaults."""
    from ucagent.interfaces.cli.arguments import get_args

    config_file = tmp_path / "rtl2spec.yaml"
    assert main(["--init", profile, "--config", str(config_file)]) == 0
    monkeypatch.chdir(tmp_path.parent)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XIANGSHAN_CONFIG", "WrongConfig")
    monkeypatch.setenv("RTL2SPEC_CONFIG", "WrongConfig")
    command = build_command(config_file)
    assert command[:4] == [sys.executable, "-P", "-m", "ucagent"]
    args = get_args(command[4:])
    assert args.workspace == str(tmp_path / f"{profile}-spec-workspace")
    assert args.dut == ("GenericBlock" if profile == "generic" else "Sbuffer")
    assert args.applications == [f"rtl2spec:{profile}-design-document-fmagent"] and not args.plugin
    assert args.config == str(config_file)
    assert args.output == "outputs"
    assert args.history is None and args.mcp == "full"
    assert not Path(args.workspace).exists()
    project = "inputs/GenericBlock" if profile == "generic" else "third_party/XiangShan"
    (Path(args.workspace) / project).mkdir(parents=True)
    from ucagent.core.agent.configuration import resolve_task_configuration
    cfg = resolve_task_configuration(args.workspace, args.dut, config_file=args.config,
        cfg_override=args.override, applications=args.applications).cfg
    field = "GENERIC_CONFIG" if profile == "generic" else "XS_CONFIG"
    assert cfg.get_value(f"template_overwrite.{field}") == ("Generic" if profile == "generic" else "DefaultConfig")
    from ucagent import resolve_agent_config
    assert resolve_agent_config(cfg).agent.backend.key_name == "codex"
    assert len(cfg.stage) == 6
    assert cfg.get_value("fmagent.enabled") is True


@pytest.mark.parametrize("selector,enabled", [("rtl2spec", True), ("rtl2spec:xiangshan-design-document", False)])
def test_direct_xiangshan_workflow_defaults(tmp_path, selector, enabled):
    """Bare selection prepares specifications; explicit plain selection remains RTL-only."""
    from ucagent.core.agent.configuration import resolve_task_configuration

    (tmp_path / "third_party/XiangShan").mkdir(parents=True)
    cfg = resolve_task_configuration(str(tmp_path), "CtrlBlock", applications=[selector]).cfg
    assert cfg.get_value("fmagent.enabled") is enabled
    assert len(cfg.stage) == (6 if enabled else 5)


def test_config_preserves_agent_options_and_space_containing_paths(tmp_path, monkeypatch):
    """The exact YAML reaches UCAgent; launcher paths are independent of the current directory."""
    folder = tmp_path / "config with spaces"
    folder.mkdir()
    config_file = folder / "run.yaml"
    config_file.write_text(yaml.safe_dump({'rtl2spec': {'workspace': '../workspace with spaces', 'module': 'Top', 'workflow': 'generic-design-document', 'output': 'runs/second run'}, 'common': {'agent': {'backend': {'key_name': 'langchain'}, 'langfuse': {'enable': False}}}}))
    monkeypatch.chdir(tmp_path.parent)
    command = build_command(config_file)
    assert command[4:12] == ["run", str(tmp_path / "workspace with spaces"), "--root", str(tmp_path / "workspace with spaces"), "--dut", "Top", "--app", "rtl2spec:generic-design-document-fmagent"]
    assert command[command.index("--config") + 1] == str(config_file)
    assert command[command.index("--output") + 1] == "runs/second run"
    assert "--backend" not in command


@pytest.mark.parametrize("workspace", ["~/spec-workspace", "/tmp/absolute-spec-workspace"])
def test_workspace_expands_home_and_preserves_absolute_paths(tmp_path, monkeypatch, workspace):
    """User paths follow ordinary path rules without shell evaluation."""
    monkeypatch.setenv("HOME", str(tmp_path))
    config_file = tmp_path / "run.yaml"
    config_file.write_text(yaml.safe_dump({"rtl2spec": {"workspace": workspace, "module": "Top", "workflow": "generic-design-document"}}))
    assert build_command(config_file)[5] == str(Path(workspace).expanduser().resolve())


@pytest.mark.parametrize("text", [
    "", "[]", 'common:\n  agent:\n    backend:\n      key_name: codex\n', "rtl2spec: null",
    "rtl2spec: {module: Top, workflow: generic-design-document}",
    "rtl2spec: {workspace: ., module: Top, workflow: generic-design-document, outpt: outputs}",
    "rtl2spec: {workspace: ., module: '../Top', workflow: generic-design-document}",
    "rtl2spec: {workspace: ., module: Top, workflow: wrong}",
    "rtl2spec: {workspace: 1, module: Top, workflow: generic-design-document}",
    "rtl2spec: [unclosed",
])
def test_invalid_yaml_never_starts_an_agent(tmp_path, monkeypatch, capsys, text):
    """Missing, malformed and mistyped startup settings fail before any launch."""
    config_file = tmp_path / "run.yaml"
    config_file.write_text(text)

    def unexpected_exec(*args):
        """Fail the test if invalid input reaches process replacement."""
        pytest.fail("Invalid settings must not start UCAgent")

    monkeypatch.setattr("rtl2spec.launch.os.execv", unexpected_exec)
    with pytest.raises(SystemExit) as error:
        main(["--config", str(config_file)])
    assert error.value.code == 2
    assert "rtl2spec:" in capsys.readouterr().err


@pytest.mark.parametrize("output", ["", ".", "../outside", "/tmp/outside"])
def test_output_must_stay_inside_the_workspace(tmp_path, output):
    """The configuration cannot direct generated artifacts outside the selected workspace."""
    config_file = tmp_path / "run.yaml"
    config_file.write_text(yaml.safe_dump({"rtl2spec": {"workspace": "workspace", "module": "Top", "workflow": "generic-design-document", "output": output}}))
    with pytest.raises(ValueError):
        build_command(config_file)


def test_output_symlink_cannot_escape_workspace(tmp_path):
    """Existing output symlinks are resolved before accepting a run directory."""
    workspace = tmp_path / "generic-spec-workspace"
    workspace.mkdir()
    (workspace / "outputs").symlink_to(tmp_path, target_is_directory=True)
    config_file = tmp_path / "run.yaml"
    main(["--init", "generic", "--config", str(config_file)])
    with pytest.raises(ValueError, match="escapes workspace"):
        build_command(config_file)


def test_init_never_overwrites_user_config(tmp_path):
    """Initializing a profile is exclusive, including when the destination is a symlink."""
    target = tmp_path / "saved.yaml"
    target.write_text("Preserve my configuration\n")
    link = tmp_path / "run.yaml"
    link.symlink_to(target)
    for path in (target, link):
        with pytest.raises(SystemExit) as error:
            main(["--init", "generic", "--config", str(path)])
        assert error.value.code == 2
    assert target.read_text() == "Preserve my configuration\n"


def test_default_config_starts_ucagent(tmp_path, monkeypatch):
    """Running without arguments starts the task configured in the current directory."""
    monkeypatch.chdir(tmp_path)
    main(["--init", "generic"])
    config = Path("rtl2spec.yaml")
    data = yaml.safe_load(config.read_text())
    data["rtl2spec"]["export_docs"] = False
    config.write_text(yaml.safe_dump(data))
    launched = []

    def record_exec(executable, command):
        """Capture the actual launch request without starting a model backend."""
        launched.append((executable, command))

    monkeypatch.setattr("rtl2spec.launch.os.execv", record_exec)
    assert main([]) == 0
    assert launched == [(sys.executable, build_command(tmp_path / "rtl2spec.yaml"))]


def test_launch_uses_the_current_python_and_exact_argument_list(tmp_path, monkeypatch):
    """The child inherits the terminal and process lifecycle without a shell intermediary."""
    config_file = tmp_path / "run.yaml"
    main(["--init", "generic", "--config", str(config_file)])
    data = yaml.safe_load(config_file.read_text())
    data["rtl2spec"]["export_docs"] = False
    config_file.write_text(yaml.safe_dump(data))
    launched = []

    def record_exec(executable, command):
        """Capture process replacement without starting a model backend."""
        launched.append((executable, command))

    monkeypatch.setattr("rtl2spec.launch.os.execv", record_exec)
    assert main(["--config", str(config_file)]) == 0
    assert launched == [(sys.executable, build_command(config_file))]


def test_missing_config_is_actionable(tmp_path, capsys):
    """A missing configuration reports its path rather than silently using defaults."""
    with pytest.raises(SystemExit) as error:
        main(["--config", str(tmp_path / "absent.yaml")])
    assert error.value.code == 2
    assert "absent.yaml" in capsys.readouterr().err


def test_launcher_and_templates_are_declared_for_installation():
    """Both source and wheel installations expose the entry point and bundled profiles."""
    root = Path(__file__).resolve().parents[1]
    metadata = tomllib.loads((root / "pyproject.toml").read_text())
    assert metadata["project"]["scripts"]["rtl2spec"] == "rtl2spec.launch:main"
    assert "launch_configs/*.yaml" in metadata["tool"]["setuptools"]["package-data"]["rtl2spec"]
    assert "recursive-include src/rtl2spec *.md *.json *.yaml *.sh" in (root / "MANIFEST.in").read_text()


@pytest.mark.parametrize("profile", ["generic", "xiangshan"])
def test_yaml_launch_initializes_a_real_agent(workspace, tmp_path, monkeypatch, profile):
    """Startup config reaches actual stages and tools without relying on environment defaults."""
    from conftest import RTL
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.server.api_mcp import _collect_mcp_tools
    from ucagent.runtime.host import RuntimeHost
    from ucagent import VerifyAgent

    config_file = tmp_path / "rtl2spec.yaml"
    main(["--init", profile, "--config", str(config_file)])
    data = yaml.safe_load(config_file.read_text())
    data["rtl2spec"].update(workspace=str(workspace), module="Sbuffer", output="runs/from-config")
    data["fmagent"]["enabled"] = False
    data["common"]["agent"]["backend"]["key_name"] = "langchain"
    data["common"]["agent"]["langfuse"] = {"enable": False}
    data["skill"] = {"enabled": False}
    field = "GENERIC_CONFIG" if profile == "generic" else "XS_CONFIG"
    data["template_overwrite"][field] = "TestConfig"
    config_file.write_text(yaml.safe_dump(data))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XIANGSHAN_CONFIG", "WrongConfig")
    monkeypatch.setenv("RTL2SPEC_CONFIG", "WrongConfig")
    if profile == "generic":
        inputs = workspace / "inputs/Sbuffer"
        inputs.mkdir(parents=True)
        (inputs / "Sbuffer.sv").write_text(RTL)
    args = get_args(build_command(config_file)[4:])
    agent = VerifyAgent(
        workspace=args.workspace, dut_name=args.dut, output=args.output, config_file=args.config,
        no_embed_tools=True, no_history=args.history is False, applications=args.applications,
    )
    try:
        assert agent.cfg.agent.backend.key_name == "langchain"
        assert not (workspace / ".ucagent/skills").exists()
        assert len(agent.stage_manager.stages) == 5
        assert "WrongConfig" not in agent.get_default_system_prompt()
        assert "TestConfig" in agent.get_default_system_prompt()
        tools = {t.name: t for t in _collect_mcp_tools(agent, no_file_ops=args.mcp == "restricted")}
        tool = tools["RTL2SpecCommand"]
        assert tool.output_dir == "runs/from-config"
        action = "generic_evidence" if profile == "generic" else "evidence"
        result = tool._run(action, "Sbuffer", config="TestConfig")
        assert result["ok"], result
        action = "generic_ports" if profile == "generic" else "ports"
        result = tool._run(action, "Sbuffer", config="TestConfig")
        assert result["ok"], result
        stage = agent.stage_manager.stages[0]
        stage.need_pass_llm_suggestion = False
        for name in stage.reference_files:
            agent.tool_read_text.invoke({"path": name})
        passed, result = stage.do_check(is_complete=True)
        assert passed, result

        # Managed Codex sessions rely on the workflow's MCP editor for drafting.
        editor = tools["EditTextFile"]
        draft = f"{args.output}/Sbuffer_design_document_zh.md"
        content = "\n# Sbuffer\n\nDraft.\n"
        editor.invoke({"path": draft, "content": content})
        assert (workspace / draft).read_text() == content

        source = ("inputs/Sbuffer/Sbuffer.sv" if profile == "generic"
                  else "third_party/XiangShan/src/main/scala/Sbuffer.scala")
        original = (workspace / source).read_bytes()
        denied = editor.invoke({"path": source, "content": content})
        assert "not allowed to write" in denied
        assert (workspace / source).read_bytes() == original
    finally:
        host = RuntimeHost(agent)
        host.start()
        host.request_shutdown()
        assert host.wait(5)["instance"] == "closed"


def test_readme_example_has_real_configured_ports(tmp_path):
    """The copyable RTL/config pair captures a 32-bit register with the real frontend."""
    from rtl2spec.generic_evidence import generate_generic, validate_generic_evidence

    source = Path(__file__).resolve().parents[1] / "examples/GenericBlock"
    shutil.copytree(source, tmp_path / "inputs/GenericBlock")
    generate_generic(tmp_path, "GenericBlock", "Generic")
    _, ports = validate_generic_evidence(tmp_path, "GenericBlock", "Generic")
    widths = {port["name"]: port["width"] for port in ports}
    assert widths == {"clock": 1, "reset": 1, "enable": 1, "data_in": 32, "data_out": 32}


def test_launch_does_not_import_an_uninstalled_core_from_the_current_directory(tmp_path, monkeypatch):
    """The child uses the configured Python environment even inside an unrelated checkout."""
    import ucagent
    monkeypatch.setenv("PYTHONPATH", str(Path(ucagent.__file__).resolve().parent.parent))
    local_package = tmp_path / "ucagent"
    local_package.mkdir()
    (local_package / "__init__.py").write_text('raise RuntimeError("Unexpected local package")\n')
    config_file = tmp_path / "run.yaml"
    main(["--init", "generic", "--config", str(config_file)])
    command = build_command(config_file)
    result = subprocess.run([*command[:5], "--help"], cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--app" in result.stdout


@pytest.mark.parametrize("value", ["true", "false", 0, 1, None, [], {}])
def test_export_switch_is_strict_boolean(tmp_path, value):
    """Only actual YAML booleans can enable or disable document export."""
    from rtl2spec.launch import read_settings

    config = tmp_path / "run.yaml"
    config.write_text(yaml.safe_dump({"rtl2spec": {"workspace": ".", "module": "Top", "workflow": "generic-design-document", "export_docs": value}}))
    with pytest.raises(ValueError):
        read_settings(config)


def test_omitted_export_switch_defaults_on_and_reuse_needs_source(tmp_path):
    """Old run configurations acquire export, but reuse never guesses its source."""
    from rtl2spec.launch import read_settings

    config = tmp_path / "run.yaml"
    data = {"rtl2spec": {"workspace": ".", "module": "Top", "workflow": "generic-design-document"}}
    config.write_text(yaml.safe_dump(data))
    assert read_settings(config)[1].export_docs is True
    data["rtl2spec"]["mode"] = "reuse"
    config.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="source"):
        read_settings(config)


def prepared_arguments(arguments):
    """Resolve the selected workflow's inputs before inspecting the worker launch."""
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.core.plugins import resolve_application_selection
    from ucagent.runtime.task_workspaces import prepare_new_task

    args = get_args(arguments)
    if args.source is not None:
        _, (loaded, workflow) = resolve_application_selection(args.applications)
        args.workspace = str(prepare_new_task(workspace_root=args.workspace, source=args.source, dut=args.dut,
            workflow=workflow, workflow_ref=f"{loaded.plugin.name}:{workflow.name}",
            task_name=args.task_name, options=args.prepare_options))
        args.source = None
    return args


def test_numbered_generic_resume_preserves_verified_evidence(tmp_path, monkeypatch):
    """Resume only the declared task and refuse mismatched output or changed captured inputs."""
    from contextlib import ExitStack
    import json

    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    from rtl2spec.generic_evidence import generate_generic
    from rtl2spec.launch import generation_command

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    cfg = tmp_path / "run.yaml"
    main(["--init", "generic", "--config", str(cfg)])
    data = yaml.safe_load(cfg.read_text())
    data["fmagent"]["enabled"] = False
    data["common"]["agent"]["backend"]["key_name"] = "langchain"
    cfg.write_text(yaml.safe_dump(data))
    root = tmp_path / "generic-spec-workspace"
    shutil.copytree(Path(__file__).resolve().parents[1] / "examples/GenericBlock", root / "inputs/GenericBlock")
    (root / "unrelated.txt").write_text("preserve")
    (root / "task-4@Other@rtl2spec@generic-design-document").mkdir()

    def resolve(command):
        """Use the same CLI parsing and preparation as UCAgent without creating a model."""
        request = LaunchRequest(**parse_launch_options(prepared_arguments(command[4:])))
        with ExitStack() as cleanup:
            prepared, _, _ = prepare_launch(request, cleanup=cleanup)
            return Path(prepared.workspace)

    command = build_command(cfg)
    assert command[command.index("run") + 1] == str(root)
    task = resolve(command)
    assert task.name == "task-5@GenericBlock@rtl2spec@generic-design-document"
    assert not (task / "unrelated.txt").exists()
    assert not (task / "task-4@Other@rtl2spec@generic-design-document").exists()
    generate_generic(task, "GenericBlock", "Generic")
    info = {"workflow_ref": "rtl2spec:generic-design-document", "dut_name": "GenericBlock",
            "stages_info": {"0": {"is_completed": False}}, "all_completed": False}
    (task / ".ucagent/ucagent_info.json").write_text(json.dumps(info))
    data["rtl2spec"]["workspace"] = str(task)
    cfg.write_text(yaml.safe_dump(data))
    execution, ref, resume = generation_command(cfg, prepare=True)
    assert execution == task and ref == info["workflow_ref"]
    assert "--standalone" in resume and "--no-history" not in resume
    assert resolve(resume) == task
    assert not list(task.glob("task-*"))
    data["rtl2spec"]["output"] = "another"
    cfg.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="original task"):
        build_command(cfg)
    data["rtl2spec"]["output"] = "outputs"
    cfg.write_text(yaml.safe_dump(data))
    (task / "inputs/GenericBlock/GenericBlock.sv").write_text("module GenericBlock; endmodule\n")
    with pytest.raises(ValueError, match="source changed"):
        resolve(resume)
    assert (task / "outputs/evidence/manifest.json").is_file()


def test_xiangshan_preparation_preserves_local_git_submodules(workspace, tmp_path):
    """Recreate a clean local checkout with nested submodules and no shared output cache."""
    from rtl2spec.evidence import source_state
    from rtl2spec.launch import generation_command

    def git(root, *args):
        """Create local Git fixtures without configured user details or remote connections."""
        subprocess.run(["git", "-C", root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "-c", "protocol.file.allow=always", *args], capture_output=True, check=True)

    source = workspace / "third_party/XiangShan"
    child = tmp_path / "sub"
    nested = tmp_path / "child"
    for repo in (child, nested):
        repo.mkdir()
        git(repo, "init", "-q")
        (repo / "source.scala").write_text("class Helper\n")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "Initial")
    for repo, dependency, name in ((child, nested, "nested"), (source, child, "sub one")):
        git(repo, "submodule", "add", "-q", str(dependency), name)
        git(repo, "commit", "-qm", "Add dependency")
    git(source, "submodule", "update", "--init", "--recursive")
    before = source_state(workspace)
    config = tmp_path / "run.yaml"
    main(["--init", "xiangshan", "--config", str(config)])
    data = yaml.safe_load(config.read_text())
    data["rtl2spec"]["workspace"] = str(workspace)
    config.write_text(yaml.safe_dump(data))
    task, _, _ = generation_command(config, prepare=True)
    assert source_state(task)["commit"] == before["commit"]
    assert len(source_state(task)["submodules"].splitlines()) == 2
    assert (task / "third_party/XiangShan/sub one/nested/source.scala").read_text() == "class Helper\n"
    assert not (task / ".cache").exists()
    assert source_state(workspace) == before
    (source / "src/main/scala/Sbuffer.scala").write_text("class Changed\n")
    with pytest.raises(RuntimeError, match="dirty"):
        generation_command(config, prepare=True)


def test_generic_resume_with_implicit_output(tmp_path, monkeypatch):
    """The default resolved on first launch authorizes only matching unfinished evidence."""
    from contextlib import ExitStack
    import json
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch
    from rtl2spec.generic_evidence import generate_generic

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    ref = "rtl2spec:generic-design-document"
    source = tmp_path / "source"
    shutil.copytree(Path(__file__).resolve().parents[1] / "examples/GenericBlock", source / "inputs/GenericBlock")
    root = tmp_path / "tasks"
    for launch in (True, False):
        target = [str(source), "--root", str(root)] if launch else ["--standalone", str(root)]
        args = ["run", *target, "--dut", "GenericBlock", "--app", ref, "--backend", "langchain"]
        request = LaunchRequest(**parse_launch_options(prepared_arguments(args)))
        with ExitStack() as cleanup:
            prepared, _, _ = prepare_launch(request, cleanup=cleanup)
        assert prepared.output == "output"
        if launch:
            root = Path(prepared.workspace)
            generate_generic(root, "GenericBlock", "Generic", prepared.output)
            (root / ".ucagent/ucagent_info.json").write_text(json.dumps({
                "workflow_ref": ref, "dut_name": "GenericBlock",
                "stages_info": {"0": {"is_completed": False}}, "all_completed": False}))
        else:
            assert Path(prepared.workspace) == root
