"""Check ToffeeUT continuation using temporary hardware and replacement external processes."""

import _ctypes
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from conftest import DVSPEC_MODEL
from rtl2spec.launch import main, read_settings
from dvspec.model_yaml import dump_model, load_yaml_record
from rtl2spec.verification_prepare import delivery_files, generation_inputs, prepare_hardware


GENERIC_RTL = ('`include "width.svh"\nmodule Block #(parameter WIDTH=4)'
               '(input [WIDTH-1:0] data, output [`BASE-1:0] result); endmodule\n')
GENERIC_SHA256 = hashlib.sha256(GENERIC_RTL.encode()).hexdigest()


def documents(root, module="Block", specs=True, config="Configured", rtl="module Block; endmodule\n"):
    """Create byte-sensitive documents without ancillary handoff inputs."""
    root.mkdir(parents=True, exist_ok=True)
    from rtl2spec.delivery import render_delivery
    from dvspec.verification_model import parse_model

    data = load_yaml_record(DVSPEC_MODEL.read_text())
    data.update(module=module, config=config, rtl_sha256=hashlib.sha256(rtl.encode()).hexdigest())
    raw = dump_model(data)
    model = parse_model(raw)
    (root / f'{module}_model.yaml').write_text(raw)
    views = render_delivery(model, raw)
    for filename, content in views.items():
        (root / filename).write_text(content)
    headings = '\n\n'.join(f'#### {name}：测试行为' for name in model.behaviors)
    body = f'\n# 功能说明\n\n## 组件\n\n### 功能和特性描述\n\n转发\n\n### 接口和数据流\n\n{headings}\n\n# 接口描述、时钟与复位\n'
    (root / f'{module}_design_document_zh.md').write_bytes(body.replace('\n', '\r\n').encode())
    if specs:
        (root / "specs/nested").mkdir(parents=True)
        (root / "specs/nested/Child_spec.md").write_bytes(b"spec\r\n\x00")
    (root / "ignored_info.md").write_text("not handed off")


@pytest.mark.parametrize('selector', ['generic-design-document', 'xiangshan-design-document'])
def test_specification_reuse_exports_original_specs_and_both_bodies(tmp_path, selector):
    """Preserve the model, its views and the original specifications when the resolved selector enables FM-Agent specs."""
    source = tmp_path / 'saved'
    documents(source)
    settings = launch_config(tmp_path, rtl2spec={'workspace': 'workspace', 'module': 'Block',
        'workflow': selector, 'mode': 'reuse', 'source': 'saved'}, toffee_ut={'enabled': False},
        fmagent={'enabled': True})
    assert main(['--config', str(settings)]) == 0
    destination = tmp_path / 'workspace/Block_Doc'
    expected = {path.name: path.read_bytes() for path in (*source.glob('Block_*.*'), *source.rglob('*_spec.md'))}
    assert {path.name: path.read_bytes() for path in destination.iterdir()} == expected


def generic(root, parameters=None):
    """Prepare the real Generic parser with ordered sources, include and macro settings."""
    base = root / "inputs/Block"
    (base / "inc dir").mkdir(parents=True)
    (base / "inc dir/width.svh").write_text("`define EXTRA 1\n")
    (base / "first.sv").write_text("module Child; endmodule\n")
    (base / "Block.sv").write_text(GENERIC_RTL)
    config = {"files": ["first.sv", "Block.sv"], "include_dirs": ["inc dir"], "defines": {"BASE": "8"}, "parameters": parameters or {}}
    (base / "rtl2spec.json").write_text(json.dumps(config))
    return base


def launch_config(tmp_path, mode="reuse", **updates):
    """Write a task config with deliberately document-only mission overrides."""
    data = {'rtl2spec': {'workspace': 'workspace', 'module': 'Block', 'workflow': 'generic-design-document', 'mode': mode, 'source': 'saved'}, 'toffee_ut': {'enabled': True}, 'common': {'agent': {'backend': {'key_name': 'blank'}, 'langfuse': {'enable': False}}}, 'template_overwrite': {'GENERIC_CONFIG': 'Configured'}, 'mission': {'name': 'DOCUMENT_ONLY'}, 'tools': {'selected_tools': ['RTL2SpecCommand']}}
    data.update(updates)
    path = tmp_path / "run.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def fake_picker(monkeypatch, fail=None):
    """Replace Picker export, preserving all preparation and frontend code."""
    calls = []
    external = subprocess.run
    monkeypatch.setattr("rtl2spec.verification_prepare.shutil.which", lambda name, path: f"/tools/{name}")

    def run(command, **kwargs):
        """Record export and simulate a complete or incomplete package."""
        if command[0] == sys.executable:
            assert Path(command[3]).name == "package_probe.py"
            return external(command, **kwargs)
        calls.append((command, kwargs))
        assert command[:2] == ["picker", "export"], command
        package = Path(command[command.index("--tdir") + 1]) / command[command.index("--tname") + 1]
        package.mkdir()
        backend = "vcs" if fail in {"backend", "module-backend"} else command[command.index("--sim") + 1]
        name = "Other" if fail == "class" else package.name
        wrapper = f"class DUT{name}:\n    SIMULATOR = {backend!r}\n"
        if fail == "raise":
            wrapper += "raise RuntimeError('wrapper import failed')\n"
        elif fail == "exit":
            wrapper += "raise SystemExit(0)\n"
        elif fail == "dynamic-class-simulator":
            wrapper = f"SIMULATOR = 'verilator'\nclass DUT{name}:\n    SIMULATOR = discover_backend()\n"
        elif backend == "uvs" or fail == "module-backend":
            wrapper = f"SIMULATOR = {backend!r}\nclass DUT{name}: pass\n"
        (package / "__init__.py").write_text(wrapper)
        if fail == "picker":
            kwargs["stdout"].write(b"compile failed\n")
            return SimpleNamespace(returncode=3)
        if fail != "package":
            library = "Other" if fail == "library" else package.name
            native = {"empty": b"", "truncated": b"\x7fELF"}.get(fail, Path(_ctypes.__file__).read_bytes())
            (package / f"libUT{library}.so").write_bytes(native)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("rtl2spec.verification_prepare.subprocess.run", run)
    return calls


@pytest.mark.parametrize("virtualenv", [True, False])
def test_picker_receives_running_python_environment(tmp_path, monkeypatch, virtualenv):
    """Bind picker discovery to the running virtual environment without changing its parent."""
    generic(tmp_path)
    calls = fake_picker(monkeypatch)
    monkeypatch.setenv("PATH", "/tools")
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    monkeypatch.setenv("PICKER_ENV_SENTINEL", "preserved")
    monkeypatch.setattr(sys, "prefix", "/python/venv" if virtualenv else "/python/base")
    monkeypatch.setattr(sys, "base_prefix", "/python/base")
    prepare_hardware(tmp_path, tmp_path / "verification", tmp_path / "documents", "Block", "Generic",
                     rtl_sha256=GENERIC_SHA256, generic=True, fresh=True)
    environment = calls[0][1]["env"]
    assert environment["PATH"].split(os.pathsep)[0] == str(Path(sys.executable).parent)
    assert environment["PICKER_ENV_SENTINEL"] == "preserved"
    assert environment.get("VIRTUAL_ENV") == ("/python/venv" if virtualenv else None)
    assert os.environ["PATH"] == "/tools"
    assert "VIRTUAL_ENV" not in os.environ


def test_picker_preflight_uses_child_executable_path(tmp_path, monkeypatch):
    """An unactivated interpreter's bin directory can provide both build tools."""
    generic(tmp_path)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    monkeypatch.setattr(sys, "executable", str(bindir / "python"))
    monkeypatch.setenv("PATH", "/missing")
    for name in ("picker", "verilator"):
        tool = bindir / name
        tool.write_text("#!/bin/sh\nexit 17\n")
        tool.chmod(0o755)
    with pytest.raises(ValueError, match="Command exited 17"):
        prepare_hardware(tmp_path, tmp_path / "verification", tmp_path, "Block", "Generic",
                         rtl_sha256=GENERIC_SHA256, generic=True, fresh=True)


@pytest.mark.parametrize("specs", [True, False])
def test_handoff_all_bytes_and_zero_specs(tmp_path, specs):
    """Flat handoff preserves all document bytes and leaves originals untouched."""
    source = tmp_path / "source"
    documents(source, specs=specs)
    if specs:
        (source / "specs/Empty_spec.md").write_bytes(b"")
    before = {path.relative_to(source): path.read_bytes() for path in source.rglob("*") if path.is_file()}
    destination = tmp_path / "Block_Doc"
    destination.mkdir()
    (destination / "keep.txt").write_bytes(b"user data")
    delivery = delivery_files(source, "Block")
    delivery.copy_to(destination)
    timestamps = {path.name: path.stat().st_mtime_ns for path in destination.iterdir()}
    delivery.copy_to(destination)
    assert timestamps == {path.name: path.stat().st_mtime_ns for path in destination.iterdir()}
    assert (destination / "keep.txt").read_bytes() == b"user data"
    delivered = [path for path in destination.iterdir() if path.name != "keep.txt"]
    assert {path.name for path in delivered} == ({"Block_model.yaml", "Block_trace.md", "Block_design_document_zh.md", "Block_verification_plan_zh.md", "Child_spec.md", "Empty_spec.md"} if specs else {"Block_design_document_zh.md", "Block_verification_plan_zh.md", "Block_model.yaml", "Block_trace.md"})
    for path in delivered:
        assert path.read_bytes() == next(value for name, value in before.items() if name.name == path.name)
    assert before == {path.relative_to(source): path.read_bytes() for path in source.rglob("*") if path.is_file()}


def test_handoff_only_copies_linked_diagrams_and_preflights_their_destination(artifacts):
    """A light export preserves image paths and neither leaks unrelated files nor follows redirects."""
    source = artifacts / 'outputs'
    (source / 'diagrams/other.svg').write_text('not referenced')
    destination = artifacts / 'Sbuffer_Doc'
    destination.mkdir()
    (destination / 'diagrams').symlink_to(source / 'diagrams')
    with pytest.raises(ValueError, match='directory conflict'):
        delivery_files(source, 'Sbuffer').copy_to(destination)
    assert not list(destination.glob('*.md'))
    (destination / 'diagrams').unlink()
    delivery_files(source, 'Sbuffer', include_specs=False).copy_to(destination)
    assert list((destination / 'diagrams').iterdir()) == [destination / 'diagrams/01.svg']
    for relative in ('Sbuffer_design_document_zh.md', 'Sbuffer_verification_plan_zh.md', 'diagrams/01.svg'):
        assert (destination / relative).read_bytes() == (source / relative).read_bytes()
    (source / 'diagrams/01.svg').write_text('modified after acceptance')
    with pytest.raises(ValueError, match='验收记录'):
        delivery_files(source, 'Sbuffer').copy_to(artifacts / 'other')
    assert not (artifacts / 'other').exists()


def test_both_exports_use_one_validated_snapshot(tmp_path):
    source = tmp_path / 'source'
    documents(source)
    delivery = delivery_files(source, 'Block')
    first, second = tmp_path / 'first', tmp_path / 'second'
    delivery.copy_to(first)
    (source / 'Block_model.yaml').write_text('modified during hardware preparation')
    (source / 'specs/nested/Child_spec.md').write_text('another revision')
    delivery.copy_to(second)
    assert {path.name: path.read_bytes() for path in first.iterdir()} == {
        path.name: path.read_bytes() for path in second.iterdir()}


@pytest.mark.parametrize('failure', ['model', 'trace', 'stale-plan', 'stale-trace', 'behavior', 'receipt', 'config'])
def test_handoff_rejects_inconsistent_model_delivery(tmp_path, failure):
    source, target = tmp_path / 'source', tmp_path / 'target'
    documents(source)
    if failure == 'model':
        (source / 'Block_model.yaml').unlink()
    elif failure == 'trace':
        (source / 'Block_trace.md').unlink()
    elif failure.startswith('stale-'):
        name = 'trace' if failure == 'stale-trace' else 'verification_plan_zh'
        (source / f'Block_{name}.md').write_text('edited')
    elif failure == 'behavior':
        (source / 'Block_design_document_zh.md').write_text('missing behaviors')
    elif failure == 'receipt':
        (source / 'validation.json').write_text(json.dumps({'module': 'Block', 'config': 'Configured', 'checks': None}))
    else:
        with pytest.raises(ValueError, match='配置'):
            delivery_files(source, 'Block', 'OtherConfig')
        return
    with pytest.raises(ValueError):
        delivery_files(source, 'Block').copy_to(target)
    assert not target.exists()


@pytest.mark.parametrize("failure", ["duplicate", "same-duplicate", "target", "missing", "missing-plan", "target-directory", "destination-file", "target-symlink", "source-directory"])
def test_handoff_preflights_without_partial_copy(tmp_path, failure):
    """Name conflicts or missing design input never leave partial document delivery."""
    source, target = tmp_path / "source", tmp_path / "target"
    documents(source)
    if failure in {"duplicate", "same-duplicate"}:
        (source / "specs/Child_spec.md").write_bytes(b"duplicate" if failure == "duplicate" else b"spec\r\n\x00")
    elif failure == "target":
        target.mkdir()
        (target / "Block_design_document_zh.md").write_text("user data")
    elif failure == "missing":
        (source / "Block_design_document_zh.md").unlink()
    elif failure == "missing-plan":
        (source / "Block_verification_plan_zh.md").unlink()
    elif failure == "destination-file":
        target.write_text("keep")
    elif failure == "source-directory":
        (source / "specs/Directory_spec.md").mkdir()
    else:
        target.mkdir()
        conflict = target / "Block_design_document_zh.md"
        if failure == "target-directory":
            conflict.mkdir()
        else:
            conflict.symlink_to(source / "Block_design_document_zh.md")
    with pytest.raises(ValueError):
        delivery_files(source, "Block").copy_to(target)
    assert not (target / "Child_spec.md").exists()
    if failure == "target":
        assert (target / "Block_design_document_zh.md").read_text() == "user data"


@pytest.mark.parametrize("fresh,existing", [(True, True), (False, True), (False, False)])
def test_generation_uses_explicit_current_result_once(tmp_path, monkeypatch, fresh, existing):
    """Fresh never invokes generation; reuse invokes exactly once only without RTL."""
    rtl = tmp_path / ".cache/current/split/Block.sv"
    result = tmp_path / ".cache/generation-Block.json"
    logs = tmp_path / "logs"
    logs.mkdir()
    calls = []

    def publish():
        """Publish the current generator result and full filelist."""
        rtl.parent.mkdir(parents=True, exist_ok=True)
        rtl.write_text("module Block; endmodule")
        (rtl.parent / "filelist.f").write_text("Block.sv\nOther.sv\n")
        result.write_text(json.dumps({"rtl": str(rtl), "command": "xiangshan.runMain top.TopMain --config Custom"}))

    if existing:
        publish()

    def run(command, **kwargs):
        """Replace the generation entry itself, not its result consumer."""
        calls.append(command)
        assert kwargs["env"]["RTL2SPEC_WORKSPACE"] == str(tmp_path)
        assert kwargs["env"]["XIANGSHAN_ROOT"] == str(tmp_path / "third_party/XiangShan")
        assert kwargs["env"]["RTL2SPEC_PYTHON"] == sys.executable
        publish()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("rtl2spec.verification_prepare.subprocess.run", run)
    assert generation_inputs(tmp_path, "Block", "Custom", fresh, logs) == (rtl, rtl.parent / "filelist.f")
    assert len(calls) == (0 if existing else 1)


def test_fresh_missing_generation_stops_without_rebuild(tmp_path, monkeypatch):
    """Missing fresh result cannot fall back to another generation or cache search."""
    monkeypatch.setattr("rtl2spec.verification_prepare.subprocess.run", lambda *args, **kwargs: pytest.fail("unexpected rebuild"))
    with pytest.raises(ValueError, match="Fresh mission"):
        generation_inputs(tmp_path, "Block", "Custom", True, tmp_path)


def test_xiangshan_reuse_clears_inherited_scala_override(workspace, monkeypatch):
    """Document reuse runs the shipped preflight and stops before compiling a missing class."""
    source = workspace / "third_party/XiangShan"
    (source / "src/main/scala/Sbuffer.scala").write_text("class BufferImpl\n")
    subprocess.run([
        "git", "-C", str(source), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-qam", "Declare only BufferImpl",
    ], check=True, capture_output=True)
    monkeypatch.setenv("RTL2SPEC_PREFLIGHT_SCALA_CLASS", "NoSuchClass")
    logs = workspace / "logs"
    logs.mkdir()

    with pytest.raises(ValueError, match="Command exited 1; preserved log:"):
        generation_inputs(workspace, "Sbuffer", "DefaultConfig", False, logs)
    assert "Chisel class not found under src/main/scala: Sbuffer" in (logs / "generation.log").read_text()
    assert not (workspace / ".cache/compiler-calls").exists()


def test_analysis_reuse_rebuild_uses_only_top_scala_mapping(workspace, monkeypatch):
    """Use the top mapping when the actual generator must rebuild the hardware."""
    project = workspace / 'third_party/XiangShan'
    scala = project / 'src/main/scala/Sbuffer.scala'
    scala.write_text('class BufferImpl\n')
    subprocess.run(['git', '-C', str(project), '-c', 'user.name=Fixture', '-c',
                    'user.email=fixture@example.invalid', 'commit', '-qam', 'Map DUT class'],
                   check=True, capture_output=True)
    monkeypatch.setenv('RTL2SPEC_PREFLIGHT_SCALA_CLASS', 'IgnoredClass')
    monkeypatch.setenv('RTL2SPEC_TEST_FILELIST', '1')
    logs = workspace / 'logs'
    logs.mkdir()
    rtl, filelist = generation_inputs(workspace, 'Sbuffer', 'DefaultConfig', False, logs, scala_map={
        'Sbuffer': {'path': scala.relative_to(workspace).as_posix(), 'class': 'BufferImpl'},
        'Child': 'unused',
    })
    assert rtl.is_file() and filelist.is_file()
    assert (workspace / '.cache/compiler-calls').read_text() == '1'


@pytest.mark.parametrize("failure", ["picker", "package", "library", "class", "empty", "backend", "module-backend", "dynamic-class-simulator", "raise", "exit", "truncated", None])
def test_generic_native_preparation_and_failure_logs(tmp_path, monkeypatch, failure):
    """File order/include/macros and FST survive; failures keep artifacts without retries."""
    base = generic(tmp_path)
    (base / "README.md").write_bytes(b"Task instructions\r\n")
    calls = fake_picker(monkeypatch, failure)
    target = tmp_path / "verification"
    if failure:
        with pytest.raises(ValueError, match=r"picker\.log"):
            prepare_hardware(tmp_path, target, tmp_path / "docs", "Block", "Custom",
                             rtl_sha256=GENERIC_SHA256, generic=True, fresh=True)
    else:
        prepare_hardware(tmp_path, target, tmp_path / "docs", "Block", "Custom",
                         rtl_sha256=GENERIC_SHA256, generic=True, fresh=True)
    command = calls[0][0]
    assert command[command.index("--sim") + 1] == "verilator"
    assert command[command.index("--rw") + 1] == "mem_direct"
    assert command[command.index("-w") + 1].endswith("Block.fst")
    assert "--sdir" not in command
    lines = [json.loads(line) for line in (target / ".rtl2spec-preparation/compilation.f").read_text().splitlines()]
    assert lines == ["-I" + str(base / "inc dir"), "+define+BASE=8", str(base / "first.sv"), str(base / "Block.sv")]
    assert (target / "Block_RTL/Block.sv").read_bytes() == (base / "Block.sv").read_bytes()
    assert not (target / "Block_RTL/inc dir/width.svh").exists()
    assert len(calls) == 1
    assert (target / ".rtl2spec-preparation/picker.log").exists()
    if not failure:
        assert b"Task instructions\r\n" in (target / "Block/README.md").read_bytes()
        assert b"Documents: ../Block_Doc/" in (target / "Block/README.md").read_bytes()


@pytest.mark.parametrize(("simulator", "access", "suffix"), [
    ("verilator", "mem_direct", "fst"), ("vcs", "dpi", "fsdb"), ("uvs", "dpi", "usdb"),
])
def test_parameterized_handoff_uses_picker_native_options(tmp_path, monkeypatch, simulator, access, suffix):
    """Elaborate the same width in the RTL2Spec parser and the selected Picker backend."""
    from rtl2spec.generic_evidence import generic_input_preflight

    base = generic(tmp_path, {"WIDTH": 19})
    facts = generic_input_preflight(tmp_path, "Block")
    assert next(port for port in facts["ports"] if port["name"] == "data")["width"] == 19
    calls = fake_picker(monkeypatch)
    target = tmp_path / "verification with spaces"
    prepare_hardware(tmp_path, target, tmp_path, "Block", "Custom", rtl_sha256=GENERIC_SHA256,
                     generic=True, fresh=False, simulator=simulator)
    assert len(calls) == 1
    command = calls[0][0]
    assert command[command.index("--sim") + 1] == simulator
    assert command[command.index("--rw") + 1] == access
    assert command[command.index("-w") + 1] == str(target / f"Block/Block.{suffix}")
    assert command[command.index("--rtl-param") + 1] == "WIDTH=19"
    assert "WIDTH=4" in (base / "Block.sv").read_text()


@pytest.mark.parametrize("mode,exit_code,completed", [("reuse", 0, False), ("run", 0, True), ("run", 1, True), ("run", 1, False), ("run", 3, True)])
def test_two_missions_keep_the_explicit_toffee_workflow_isolated(tmp_path, monkeypatch, mode, exit_code, completed):
    """Reuse skips upstream; fresh requires explicit new completion, not any exit code one."""
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.interfaces.cli.arguments import get_args
    from rtl2spec import verification as handoff

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RTL2SPEC_CONFIG", "WrongConfig")
    monkeypatch.setenv("CONTINUATION_SENTINEL", "unchanged")
    config = launch_config(tmp_path, mode)
    source = tmp_path / ("saved" if mode == "reuse" else "workspace/outputs")
    documents(source)
    events, execs = [], []
    workspace = tmp_path / "workspace"

    def run(command, **kwargs):
        """Publish only the existing core completion record, without starting an Agent."""
        events.append("upstream")
        assert "--loop" in command and "--exit-on-completion" in command
        assert command[command.index("--mcp-server-port") + 1] == "-1"
        assert kwargs == {"check": False}
        assert os.environ["CONTINUATION_SENTINEL"] == "unchanged"
        info = workspace / ".ucagent/ucagent_info.json"
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text(json.dumps({"all_completed": completed, "dut_name": "Block", "stages_info": {"0": {"complete": True}}}))
        return SimpleNamespace(returncode=exit_code)

    def prepare(root, target, docs, module, resolved_config, **kwargs):
        """Capture resolved settings and hardware source binding."""
        events.append("prepare")
        assert root == workspace and docs == source
        assert resolved_config == "Configured"
        assert kwargs == {"generic": True, "fresh": mode == "run", "simulator": "verilator",
                          "rtl_sha256": hashlib.sha256(b'module Block; endmodule\n').hexdigest()}
        (target / "Block_RTL").mkdir(parents=True)
        (target / "Block_RTL/Block.sv").write_text("module Block; endmodule\n")
        (target / module).mkdir()
        (target / module / "README.md").write_text("Block requirements\n")

    def execute(executable, command):
        """Confirm the ToffeeUT baseline through the exact downstream configuration."""
        events.append("downstream")
        execs.append(command)
        assert command[:4] == [sys.executable, "-P", "-m", "ucagent"]
        args = get_args(command[4:])
        assert not args.plugin and args.applications == ["toffee-ut:ut"]
        assert args.mcp_server and not args.mcp_server_no_file_tools
        assert command[command.index("--mcp-server-port") + 1] == "-1"
        selected_config = Path(command[command.index("--config") + 1])
        data = yaml.safe_load(selected_config.read_text())
        assert not {"mission", "tools", "stage", "template", "template_overwrite", "fmagent"}.intersection(data)
        cfg = resolve_task_configuration(args.workspace, args.dut, config_file=args.config,
                                         applications=args.applications).cfg
        baseline = resolve_task_configuration(args.workspace, args.dut, config_file=args.config,
                                              applications=["toffee-ut"]).cfg
        assert [stage.as_dict() for stage in cfg.stage] == [stage.as_dict() for stage in baseline.stage]
        assert cfg.mission.as_dict() == baseline.mission.as_dict()
        assert cfg.tools.as_dict() == baseline.tools.as_dict()
        assert cfg.write_dirs == baseline.write_dirs
        assert cfg.un_write_dirs == baseline.un_write_dirs
        assert cfg.mission.name != "DOCUMENT_ONLY"
        assert len(cfg.stage) > 4
        assert cfg.template is None and cfg.output == "ut_project"
        assert cfg.get_value("runtime_options.ut_dut_package") == "Block"
        assert cfg.get_value("runtime_options.ut_documents") == ["Block_Doc", "Block/README.md"]
        assert cfg.get_value("runtime_options.ut_rtl_dirs") == ["Block_RTL"]
        assert cfg.get_value("runtime_options.ut_document_mode") == "provided"
        assert cfg.get_value("runtime_options.ut_simulator") == "verilator"
        assert cfg.single.direct.autonomous_stage_work is True
        assert cfg.single.direct.max_stalled_rounds == 2
        assert "ut_workers" not in data.get("runtime_options", {})
        assert "ut_case_followup" not in data.get("runtime_options", {})
        assert cfg.agent.backend.key_name == "blank"
        assert selected_config.stat().st_mode & 0o077 == 0
        from toffee_ut.workspace.project_setup import inspect_inputs

        inventory = inspect_inputs(args.workspace, 'Block', documents=cfg.runtime_options.ut_documents,
                                   rtl_dirs=cfg.runtime_options.ut_rtl_dirs, mode=cfg.runtime_options.ut_document_mode)
        for name in ('Block_design_document_zh.md', 'Block_verification_plan_zh.md', 'Block_trace.md'):
            assert inventory['documents'][f'Block_Doc/{name}'] == hashlib.sha256((source / name).read_bytes()).hexdigest()
        delivered = delivery_files(Path(args.workspace) / 'Block_Doc', 'Block', 'Configured')
        assert delivered.rtl_sha256 == inventory['rtl']['Block_RTL/Block.sv']
        assert delivered.files[Path('Block_model.yaml')] == (source / 'Block_model.yaml').read_bytes()

    monkeypatch.setattr(handoff.subprocess, "run", run)
    monkeypatch.setattr(handoff, "prepare_hardware", prepare)
    monkeypatch.setattr(handoff.os, "execv", execute)
    result = main(["--config", str(config)])
    success = mode == "reuse" or exit_code in (0, 1) and completed
    assert bool(execs) == success
    assert events == (([] if mode == "reuse" else ["upstream"]) + (["prepare", "downstream"] if success else []))
    assert result == (0 if success else exit_code or 1)


@pytest.mark.parametrize("patch", [
    {"rtl2spec": {"workspace": ".", "module": "Block", "workflow": "generic-design-document", "mode": "bad"}},
    {"toffee_ut": {"enabled": "true"}}, {"toffee_ut": {"enabled": True, "workspace": 2}},
    {"rtl2spec": {"workspace": ".", "module": "Block", "workflow": "generic-design-document", "mode": "reuse", "source": "saved", "export_docs": False}, "toffee_ut": {"enabled": False}},
])
def test_invalid_continuation_settings(tmp_path, patch):
    """Strict new switches fail before any external operation."""
    config = launch_config(tmp_path, **patch)
    with pytest.raises(ValueError):
        read_settings(config)


def test_reuse_ignores_fmagent_settings_and_environment(tmp_path, monkeypatch):
    """Whole-document reuse does not validate or execute optional FM-Agent settings."""
    from rtl2spec import verification as handoff

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config = launch_config(tmp_path, fmagent={"enabled": True, "mode": "not-used", "submodule": "../not-used"})
    documents(tmp_path / "saved")
    monkeypatch.setattr(handoff, "prepare_hardware", lambda *args, **kwargs: None)
    monkeypatch.setattr(handoff.os, "execv", lambda *args: None)
    monkeypatch.setattr(handoff.subprocess, "run", lambda *args, **kwargs: pytest.fail("reuse launched upstream"))
    assert main(["--config", str(config)]) == 0


def test_xiangshan_full_filelist_separate_analysis(tmp_path, monkeypatch):
    """A non-special DUT uses all generated dependencies but only registered analysis sources."""
    module = "ArbitraryUnit"
    split = tmp_path / ".cache/rtl/current/split"
    split.mkdir(parents=True)
    rtl = split / f"{module}.sv"
    rtl.write_text(f"module {module}; endmodule\n")
    (split / "Other.sv").write_text("module Other; endmodule\n")
    filelist = split / "filelist.f"
    filelist.write_text(f"{module}.sv\nOther.sv\n")
    (tmp_path / f".cache/generation-{module}.json").write_text(json.dumps({"rtl": str(rtl), "command": "xiangshan.runMain top.TopMain --config Custom"}))
    related = tmp_path / "third_party/XiangShan/src/Related.scala"
    related.parent.mkdir(parents=True)
    related.write_text("class Related\n")
    source = tmp_path / "old docs"
    (source / "evidence").mkdir(parents=True)
    (source / "evidence/manifest.json").write_text(json.dumps({"related_sources": [{"path": str(related.relative_to(tmp_path))}]}))
    calls = fake_picker(monkeypatch)
    target = tmp_path / "verification"
    prepare_hardware(tmp_path, target, source, module, "Custom", rtl_sha256=hashlib.sha256(rtl.read_bytes()).hexdigest(),
                     generic=False, fresh=True)
    assert len(calls) == 1
    command = calls[0][0]
    assert command[command.index("--fs") + 1] == str(filelist)
    assert command[command.index("--sname") + 1] == module
    analysis = target / f"{module}_RTL"
    assert (analysis / rtl.relative_to(tmp_path)).read_bytes() == rtl.read_bytes()
    assert (analysis / related.relative_to(tmp_path)).read_bytes() == related.read_bytes()
    assert not list(analysis.rglob("Other.sv"))
    assert filelist.read_text() == f"{module}.sv\nOther.sv\n"


@pytest.mark.parametrize("reason", ["config", "outside", "module", "missing-filelist"])
def test_generation_rejects_wrong_result(tmp_path, monkeypatch, reason):
    """Explicit results cannot redirect hardware to another module, config, or workspace."""
    rtl = tmp_path / ".cache/split/Block.sv"
    rtl.parent.mkdir(parents=True)
    rtl.write_text("module Block; endmodule")
    (rtl.parent / "filelist.f").write_text("Block.sv\n")
    if reason == "outside":
        rtl = tmp_path.parent / "foreign.sv"
    elif reason == "module":
        rtl = rtl.with_name("Wrong.sv")
    elif reason == "missing-filelist":
        (rtl.parent / "filelist.f").unlink()
    (tmp_path / ".cache/generation-Block.json").write_text(json.dumps({"rtl": str(rtl), "command": f"xiangshan.runMain top.TopMain --config {'Wrong' if reason == 'config' else 'Custom'}"}))
    monkeypatch.setattr("rtl2spec.verification_prepare.subprocess.run", lambda *args, **kwargs: pytest.fail("unexpected generation"))
    with pytest.raises(ValueError):
        generation_inputs(tmp_path, "Block", "Custom", True, tmp_path)


def test_failed_reuse_generator_not_retried(tmp_path, monkeypatch):
    """A generation failure preserves its log and never calls picker or retries."""
    calls = []

    def run(command, **kwargs):
        """Keep the failed external entry visible in its real diagnostic log."""
        calls.append(command)
        kwargs["stdout"].write(b"generator failed\n")
        return SimpleNamespace(returncode=7)

    monkeypatch.setattr("rtl2spec.verification_prepare.subprocess.run", run)
    with pytest.raises(ValueError, match="exited 7"):
        generation_inputs(tmp_path, "Block", "Custom", False, tmp_path)
    assert len(calls) == 1
    assert (tmp_path / "generation.log").read_bytes() == b"generator failed\n"


@pytest.mark.parametrize("state", ["Block", ".ucagent", "ut_project", ".rtl2spec-toffee-ut", ".rtl2spec-preparation"])
def test_existing_verification_state_is_preserved(tmp_path, monkeypatch, state):
    """Never overwrite existing packages or verification state even before upstream starts."""
    config = launch_config(tmp_path, mode="run")
    existing = tmp_path / "workspace/verification" / state
    existing.mkdir(parents=True)
    (existing / "keep").write_bytes(b"user content")
    monkeypatch.setattr("rtl2spec.verification.subprocess.run", lambda *args, **kwargs: pytest.fail("existing state reached a process"))
    with pytest.raises(SystemExit) as error:
        main(["--config", str(config)])
    assert error.value.code == 2
    assert (existing / "keep").read_bytes() == b"user content"


def test_reuse_rejects_changed_top_before_picker(tmp_path, monkeypatch, capsys):
    """A matching module name and configuration cannot authorize a stale hardware description."""
    config = launch_config(tmp_path)
    documents(tmp_path / 'saved', rtl=GENERIC_RTL)
    base = generic(tmp_path / 'workspace')
    (base / 'Block.sv').write_text(GENERIC_RTL.replace('WIDTH=4', 'WIDTH=8'))
    calls = fake_picker(monkeypatch)
    monkeypatch.setattr(os, 'execv', lambda *args: pytest.fail('mismatched RTL reached verification'))
    with pytest.raises(SystemExit) as error:
        main(['--config', str(config)])
    assert error.value.code == 2 and not calls
    assert '顶层 RTL 摘要与 Block_model.yaml 不一致' in capsys.readouterr().err


def test_full_generic_reuse_does_not_load_dotenv(tmp_path, monkeypatch):
    """The complete reuse path uses current hardware, all docs and inherited environment only."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CONTINUATION_SENTINEL", "inherited")
    config = launch_config(tmp_path)
    documents(tmp_path / "saved", rtl=GENERIC_RTL)
    generic(tmp_path / "workspace")
    (tmp_path / "workspace/.env").write_text("CONTINUATION_SENTINEL=from_dotenv\n")
    calls = fake_picker(monkeypatch)
    execs = []
    monkeypatch.setattr("rtl2spec.verification.os.execv", lambda executable, command: execs.append(command))
    assert main(["--config", str(config)]) == 0
    assert len(calls) == 1 and len(execs) == 1
    assert os.environ["CONTINUATION_SENTINEL"] == "inherited"
    assert calls[0][1]["env"]["CONTINUATION_SENTINEL"] == "inherited"
    verification = tmp_path / "workspace/verification"
    assert (verification / "Block_Doc/Child_spec.md").read_bytes() == b"spec\r\n\x00"
    assert (verification / "Block_RTL/Block.sv").is_file()


def test_preparation_failure_never_starts_downstream(tmp_path, monkeypatch):
    """An incomplete package stops handoff and leaves build logs in place."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config = launch_config(tmp_path)
    documents(tmp_path / "saved", rtl=GENERIC_RTL)
    generic(tmp_path / "workspace")
    calls = fake_picker(monkeypatch, "package")
    monkeypatch.setattr("rtl2spec.verification.os.execv", lambda *args: pytest.fail("failed preparation started verification"))
    with pytest.raises(SystemExit) as error:
        main(["--config", str(config)])
    assert error.value.code == 2 and len(calls) == 1
    verification = tmp_path / "workspace/verification"
    assert (verification / "Block/__init__.py").is_file()
    assert (verification / ".rtl2spec-preparation/picker.log").is_file()
    assert not (verification / "Block_Doc").exists()
    assert (tmp_path / "workspace/Block_Doc/Child_spec.md").read_bytes() == b"spec\r\n\x00"


def test_copied_package_imports_without_source_cwd(tmp_path):
    """All continuation code and workflow resources remain discoverable in a relocated package."""
    import shutil
    import rtl2spec
    import ucagent

    package_root = tmp_path / "installed"
    shutil.copytree(Path(rtl2spec.__file__).parent, package_root / "rtl2spec", ignore=shutil.ignore_patterns("__pycache__"))
    result = subprocess.run([sys.executable, "-P", "-c", f"import sys;sys.path.insert(0, {str(package_root)!r});import rtl2spec.verification;from pathlib import Path;assert Path(rtl2spec.verification.__file__).is_relative_to({str(package_root)!r});assert (Path(rtl2spec.verification.__file__).parent/'workflows/generic_design_document.yaml').is_file()"],
                            env=dict(os.environ, PYTHONPATH=str(Path(ucagent.__file__).resolve().parent.parent)),
                            cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("options", [
    {"ut_documents": []}, {"ut_documents": ["other"]}, {"ut_document_mode": "derive"},
    {"ut_documents": ["Block_Doc", "other"]}, {"ut_rtl_dirs": "Block_RTL"},
    {"ut_case_followup": "fix"},
    {"ut_rtl_dirs": ["."]}, {"ut_task": "review only"}, {"ut_task_stages": ["dut_function_understanding"]},
    {"ut_dut_package": "external"}, {"ut_native_build_recipe": {}}, {"ut_simulator": "gsim"},
    {"ut_simulator": ""}, {"ut_simulator": "uvs", "ut_line_coverage": True},
    {"ut_line_coverage": False, "ut_native_coverage_thresholds": {"line": 80}},
])
def test_handoff_rejects_conflicts_before_upstream(tmp_path, monkeypatch, options, capsys):
    """Invalid input routing or capability choices must not start or export anything."""
    config = launch_config(tmp_path, "run", runtime_options=options,
                           common={"agent": {"backend": {"key_name": "codex"}}})
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("started upstream"))
    with pytest.raises(SystemExit) as error:
        main(["--config", str(config)])
    assert error.value.code == 2 and "runtime_options.ut_" in capsys.readouterr().err
    assert not (tmp_path / "workspace").exists()


@pytest.mark.parametrize("module", ["shared", "Shared", "ut_project", "guide_doc"])
def test_reserved_downstream_names(tmp_path, monkeypatch, module, capsys):
    """Reject workspace and testbench collisions before any build."""
    config = launch_config(tmp_path, "run")
    config.write_text(config.read_text().replace("module: Block", f"module: {module}"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("started upstream"))
    with pytest.raises(SystemExit):
        main(["--config", str(config)])
    assert "Reserved ToffeeUT" in capsys.readouterr().err


def test_handoff_preserves_compatible_options(tmp_path, monkeypatch):
    """Explicit generated selectors and optional verification settings reach the child."""
    options = dict(ut_documents=["Block_Doc"], ut_rtl_dirs=["./Block_RTL/"], ut_reference_model=True,
                   ut_simulator="uvs", ut_line_coverage=False, ut_workers=2, ut_run_seed=13,
                   ut_case_followup="reproduce")
    config = launch_config(tmp_path, runtime_options=options, single={"direct": {"autonomous_stage_work": False}})
    documents(tmp_path / "saved", rtl=GENERIC_RTL)
    generic(tmp_path / "workspace")
    settings = tmp_path / "workspace/.ucagent/setting.yaml"
    settings.parent.mkdir()
    settings.write_text("single:\n  direct:\n    max_stalled_rounds: 0\n")
    calls = fake_picker(monkeypatch)
    monkeypatch.setattr(os, "execv", lambda *args: None)
    assert main(["--config", str(config)]) == 0
    assert "uvs" in calls[0][0]
    data = yaml.safe_load((tmp_path / "workspace/verification/.rtl2spec-toffee-ut/config.yaml").read_text())
    assert all(data["runtime_options"][k] == v for k, v in options.items())
    assert data["single"]["direct"] == {"autonomous_stage_work": False, "max_stalled_rounds": 0}


def test_handoff_preserves_nested_runtime_option_leaf_sources(tmp_path, monkeypatch):
    """Keep explicitly configured nested coverage while omitting ToffeeUT baseline leaves."""
    config = launch_config(tmp_path, "reuse", runtime_options={
        "ut_native_coverage_thresholds": {"line": 87}, "ut_simulator": "verilator"})
    documents(tmp_path / "saved", rtl=GENERIC_RTL)
    generic(tmp_path / "workspace")
    fake_picker(monkeypatch)
    monkeypatch.setattr(os, "execv", lambda *args: None)
    assert main(["--config", str(config)]) == 0
    data = yaml.safe_load((tmp_path / "workspace/verification/.rtl2spec-toffee-ut/config.yaml").read_text())
    assert data["runtime_options"]["ut_native_coverage_thresholds"] == {"line": 87}
    assert "ut_workers" not in data["runtime_options"]


@pytest.mark.parametrize("redirect", [False, True])
def test_generic_inputs_tree_is_read_only(tmp_path, monkeypatch, redirect, capsys):
    """Even siblings of the selected module remain protected before generation."""
    config = launch_config(tmp_path, "run", toffee_ut={"enabled": True, "workspace": "inputs/verification"})
    root = tmp_path / "workspace"
    (root / "inputs").mkdir(parents=True)
    if redirect:
        (root / "alias").symlink_to(root / "inputs")
        config.write_text(config.read_text().replace("inputs/verification", "alias/verification"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("started upstream"))
    with pytest.raises(SystemExit):
        main(["--config", str(config)])
    assert "overlaps inputs" in capsys.readouterr().err
    assert not list((root / "inputs").iterdir())


@pytest.mark.parametrize("verify", [False, True])
@pytest.mark.parametrize("failure", ["old", "wrong-dut", "no-stages"])
def test_stale_completed_mission_cannot_continue(tmp_path, monkeypatch, verify, failure):
    """An old complete record must not turn a newly failed child into success."""
    from rtl2spec import verification as handoff

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config = launch_config(tmp_path, mode="run", toffee_ut={"enabled": verify})
    info = tmp_path / "workspace/.ucagent/ucagent_info.json"
    info.parent.mkdir(parents=True)
    payload = {"all_completed": True, "dut_name": "Other" if failure == "wrong-dut" else "Block",
               "stages_info": {} if failure == "no-stages" else {"0": {}}}
    info.write_text(json.dumps(payload))

    def run(*args, **kwargs):
        if failure != "old":
            os.utime(info, ns=(info.stat().st_atime_ns, info.stat().st_mtime_ns + 1000000))
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(handoff.subprocess, "run", run)
    monkeypatch.setattr(handoff, "prepare_hardware", lambda *args, **kwargs: pytest.fail("stale record reached preparation"))
    assert main(["--config", str(config)]) == 1
    assert not (tmp_path / "workspace/Block_Doc").exists()


def test_xiangshan_fresh_chain_never_regenerates_downstream(tmp_path, monkeypatch):
    """One substituted upstream generation entry feeds the whole fresh continuation."""
    from rtl2spec import verification as handoff

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    config = launch_config(tmp_path, mode="run")
    data = yaml.safe_load(config.read_text())
    data["rtl2spec"].update(workflow="xiangshan-design-document", output="custom/output")
    data["template_overwrite"] = {"XS_CONFIG": "Custom"}
    config.write_text(yaml.safe_dump(data))
    workspace = tmp_path / "workspace"
    calls = fake_picker(monkeypatch)
    external = subprocess.run
    upstream_generations = []
    execs = []

    def run(command, **kwargs):
        """Publish one actual-shaped generation result, then let preparation consume it."""
        if "ucagent" in command:
            upstream_generations.append(command)
            split = workspace / ".cache/current/split"
            split.mkdir(parents=True)
            (split / "Block.sv").write_text("module Block; endmodule\n")
            (split / "filelist.f").write_text("Block.sv\nDependency.sv\n")
            (workspace / ".cache/generation-Block.json").write_text(json.dumps({"rtl": str(split / "Block.sv"), "command": "xiangshan.runMain top.TopMain --config Custom"}))
            documents(workspace / "custom/output", config="Custom")
            info = workspace / ".ucagent/ucagent_info.json"
            info.parent.mkdir(parents=True, exist_ok=True)
            info.write_text(json.dumps({"all_completed": True, "dut_name": "Block", "stages_info": {"0": {}}}))
            return SimpleNamespace(returncode=1)
        assert command[0] != "bash", "downstream invoked generation entry"
        return external(command, **kwargs)

    monkeypatch.setattr(handoff.subprocess, "run", run)
    monkeypatch.setattr(handoff.os, "execv", lambda executable, command: execs.append(command))
    assert main(["--config", str(config)]) == 0
    assert len(upstream_generations) == 1 and len(calls) == 1 and len(execs) == 1
    assert (workspace / "verification/Block_Doc/Child_spec.md").read_bytes() == b"spec\r\n\x00"


@pytest.mark.parametrize("mode", ["run", "reuse"])
@pytest.mark.parametrize("export,verify", [(False, False), (True, False), (False, True), (True, True)])
def test_export_and_verification_switch_matrix(tmp_path, monkeypatch, mode, export, verify):
    """Independent switches choose one upstream, optional package and isolated downstream."""
    from rtl2spec import verification as handoff

    config = launch_config(tmp_path, mode, toffee_ut={"enabled": verify})
    data = yaml.safe_load(config.read_text())
    data["rtl2spec"]["export_docs"] = export
    config.write_text(yaml.safe_dump(data))
    workspace = tmp_path / "workspace"
    source = tmp_path / "saved" if mode == "reuse" else workspace / "outputs"
    documents(source)
    events = []

    def run(command, **kwargs):
        """Publish a current native completion without running a workflow."""
        events.append("upstream")
        info = workspace / ".ucagent/ucagent_info.json"
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text(json.dumps({"all_completed": True, "dut_name": "Block", "stages_info": {"0": {}}}))
        return SimpleNamespace(returncode=1)

    def prepare(*args, **kwargs):
        """Require the independent package to precede hardware when selected."""
        events.append("hardware")
        assert (workspace / "Block_Doc").exists() == export

    monkeypatch.setattr(handoff.subprocess, "run", run)
    monkeypatch.setattr(handoff, "prepare_hardware", prepare)
    monkeypatch.setattr(handoff.os, "execv", lambda *args: events.append("exec"))
    if mode == "reuse" and not (export or verify):
        with pytest.raises(SystemExit) as error:
            main(["--config", str(config)])
        assert error.value.code == 2
        assert not events
        return
    assert main(["--config", str(config)]) == 0
    assert events == ((["upstream"] if export or verify else ["exec"]) if mode == "run" else []) + (["hardware", "exec"] if verify else [])
    assert (workspace / "Block_Doc").exists() == export
    assert (workspace / "verification/Block_Doc").exists() == verify


@pytest.mark.parametrize("workflow", ["generic-design-document", "xiangshan-design-document"])
def test_pure_reuse_has_no_agent_hardware_or_state_dependencies(tmp_path, monkeypatch, workflow):
    """Only YAML launch fields and source bytes matter for document-only reuse."""
    from rtl2spec import verification as handoff

    config = launch_config(tmp_path, toffee_ut={"enabled": False}, fmagent="invalid-unused", backend="invalid-unused", template_overwrite="invalid-unused")
    data = yaml.safe_load(config.read_text())
    data["rtl2spec"]["workflow"] = workflow
    config.write_text(yaml.safe_dump(data))
    documents(tmp_path / "saved")
    state = tmp_path / "workspace/verification/.ucagent"
    state.mkdir(parents=True)
    (state / "keep").write_text("old mission")
    monkeypatch.setattr("ucagent.util.config.get_config", lambda *args, **kwargs: pytest.fail("loaded agent configuration"))
    monkeypatch.setattr("ucagent.util.functions.load_ucagent_info", lambda *args: pytest.fail("read old mission"))
    monkeypatch.setattr(handoff, "prepare_hardware", lambda *args, **kwargs: pytest.fail("prepared hardware"))
    monkeypatch.setattr(handoff.subprocess, "run", lambda *args, **kwargs: pytest.fail("started external process"))
    monkeypatch.setattr(handoff.os, "execv", lambda *args: pytest.fail("started agent"))
    monkeypatch.setenv("PATH", "")
    assert main(["--config", str(config)]) == 0
    assert (state / "keep").read_text() == "old mission"
    assert (tmp_path / "workspace/Block_Doc/Child_spec.md").read_bytes() == b"spec\r\n\x00"


@pytest.mark.parametrize("protected", ["source", "source-parent", "output", "verification", "verification-parent", "symlink"])
def test_export_overlap_rejected_before_execution(tmp_path, monkeypatch, protected):
    """Resolved overlaps in either direction fail even with ToffeeUT disabled."""
    config = launch_config(tmp_path, "run", toffee_ut={"enabled": False})
    data = yaml.safe_load(config.read_text())
    if protected.startswith("source"):
        data["rtl2spec"].update(mode="reuse", source="workspace/Block_Doc" if protected == "source" else "workspace")
    elif protected == "output":
        data["rtl2spec"]["output"] = "Block_Doc/nested"
    elif protected.startswith("verification"):
        data["toffee_ut"]["workspace"] = "Block_Doc/nested" if protected == "verification" else "."
    else:
        workspace = tmp_path / "workspace"
        workspace.mkdir()
        (workspace / "Block_Doc").symlink_to(workspace / "outputs", target_is_directory=True)
    config.write_text(yaml.safe_dump(data))
    monkeypatch.setattr("rtl2spec.verification.subprocess.run", lambda *args, **kwargs: pytest.fail("overlap reached upstream"))
    with pytest.raises(SystemExit) as error:
        main(["--config", str(config)])
    assert error.value.code == 2


def test_export_conflict_blocks_hardware(tmp_path, monkeypatch):
    """A package conflict prevents hardware and downstream execution without cleanup."""
    config = launch_config(tmp_path)
    documents(tmp_path / "saved")
    target = tmp_path / "workspace/Block_Doc"
    target.mkdir(parents=True)
    (target / "Child_spec.md").write_bytes(b"keep")
    monkeypatch.setattr("rtl2spec.verification.prepare_hardware", lambda *args, **kwargs: pytest.fail("export failure reached hardware"))
    with pytest.raises(SystemExit) as error:
        main(["--config", str(config)])
    assert error.value.code == 2
    assert (target / "Child_spec.md").read_bytes() == b"keep"
    assert not (target / "Block_design_document_zh.md").exists()
