"""Check document delivery to callers without starting a real agent."""

import json
from types import SimpleNamespace

import pytest
import yaml

from conftest import DVSPEC_MODEL
from dvspec.model_yaml import dump_model, load_yaml_record
from dvspec.verification_model import parse_model
from dvspec.model_views import render_views, seal_document
from rtl2spec.delivery import delivery_files
from rtl2spec.documents import model_navigation
from rtl2spec.launch import generate_documents, main


def documents(root, module="Block", specs=True, config="Configured"):
    """Create byte-sensitive documents without ancillary inputs."""
    root.mkdir(parents=True, exist_ok=True)
    data = load_yaml_record(DVSPEC_MODEL.read_text())
    data.update(module=module, config=config)
    raw = dump_model(data)
    model = parse_model(raw)
    (root / f'{module}_model.yaml').write_text(raw)
    views = render_views(model, raw, preview=False)
    for filename, content in views.items():
        (root / filename).write_text(content)
    headings = '\n\n'.join(f'#### {name}：测试行为' for name in model.behaviors)
    body = f'\n# 功能说明\n\n## 组件\n\n### 功能和特性描述\n\n转发\n\n### 接口和数据流\n\n{headings}\n\n# 接口描述、时钟与复位\n'
    body = f'**{module} 设计文档**\n\n# 概览\n' + body + '\n## 接口分组\n\n'
    design = model_navigation(body, model).replace('\n', '\r\n')
    (root / f'{module}_design_document_zh.md').write_bytes(seal_document(design, module, raw).encode())
    if specs:
        (root / "specs/nested").mkdir(parents=True)
        (root / "specs/nested/Child_spec.md").write_bytes(b"spec\r\n\x00")
    (root / "ignored_info.md").write_text("not handed off")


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
    (source / 'Block_model.yaml').write_text('modified after validation')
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
        with pytest.raises(ValueError, match='config'):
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


def launch_config(root, **options):
    settings = {"workspace": "workspace", "module": "Block", "workflow": "generic-design-document", **options}
    path = root / "run.yaml"
    path.write_text(yaml.safe_dump({"rtl2spec": settings}))
    return path


@pytest.mark.parametrize("workflow", ["generic-design-document", "xiangshan-design-document", "xiangshan-fmagent-analysis"])
def test_reuse_returns_only_documents_without_running_processes(tmp_path, monkeypatch, workflow):
    source = tmp_path / "saved"
    documents(source)
    config = launch_config(tmp_path, mode="reuse", source="saved", workflow=workflow)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(tmp_path.parent)
    monkeypatch.setattr("rtl2spec.launch.subprocess.run", lambda *args, **kwargs: pytest.fail("unexpected process"))
    monkeypatch.setattr("rtl2spec.launch.os.execv", lambda *args: pytest.fail("unexpected process replacement"))
    directory = generate_documents(str(config))
    assert list(workspace.iterdir()) == [directory] == [workspace / "Block_Doc"]
    expected = {path.name for path in source.glob("Block_*.*")}
    if workflow != "xiangshan-fmagent-analysis":
        expected.add("Child_spec.md")
    assert {path.name for path in directory.iterdir()} == expected
    assert main(["--config", str(config)]) == 0


@pytest.mark.parametrize("options", [{"mode": "reuse"}, {"mode": "reuse", "source": "saved", "export_docs": False},
                                     {"mode": "unknown"}])
def test_invalid_document_mode(tmp_path, options):
    with pytest.raises(ValueError, match="mode"):
        generate_documents(launch_config(tmp_path, **options))
    assert not (tmp_path / "workspace").exists()


@pytest.mark.parametrize("section,enabled", [("toffee_ut", True), ("toffee_ut", False), ("unitytest", True)])
def test_rejects_verification_settings_before_launch(tmp_path, section, enabled):
    config = launch_config(tmp_path)
    data = yaml.safe_load(config.read_text())
    data[section] = {"enabled": enabled}
    config.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match=f"Remove the unsupported {section} section"):
        generate_documents(config)
    assert not (tmp_path / "workspace").exists()


@pytest.mark.parametrize("protected", ["output", "source", "parent", "symlink"])
def test_document_destination_must_be_separate(tmp_path, protected):
    options = {"mode": "reuse", "source": "saved"}
    if protected == "output":
        options = {"output": "Block_Doc/subdir"}
    elif protected == "source":
        options["source"] = "workspace/Block_Doc"
    elif protected == "parent":
        options["source"] = "workspace"
    else:
        (tmp_path / "workspace").mkdir()
        (tmp_path / "workspace/Block_Doc").symlink_to(tmp_path / "saved", target_is_directory=True)
    with pytest.raises(ValueError, match="overlaps"):
        generate_documents(launch_config(tmp_path, **options))


def document_process(monkeypatch, workspace, *, status=0, failure=None):
    info = workspace / ".ucagent/ucagent_info.json"
    info.parent.mkdir(parents=True, exist_ok=True)
    payload = {"all_completed": failure != "incomplete", "dut_name": "Other" if failure == "wrong-dut" else "Sbuffer",
               "stages_info": {} if failure == "no-stages" else {"0": {}}}
    if failure == "stale":
        info.write_text(json.dumps(payload))
    calls = []

    def run(command, *, check):
        calls.append(command)
        if failure not in ("stale", "missing"):
            info.write_text(json.dumps(payload))
        return SimpleNamespace(returncode=status)

    monkeypatch.setattr("rtl2spec.launch.subprocess.run", run)
    monkeypatch.setattr("rtl2spec.launch.os.execv", lambda *args: pytest.fail("must return to caller"))
    monkeypatch.setattr(
        "rtl2spec.launch.generation_command",
        lambda config_file, *, prepare, specifications=None: (
            workspace,
            "rtl2spec:xiangshan-design-document-fmagent",
            ["ucagent", "run", str(workspace), "--dut", "Sbuffer", "--app",
             "rtl2spec:xiangshan-design-document-fmagent"],
        ),
    )
    return calls


@pytest.mark.parametrize("entry,export,status", [("api", True, 0), ("api", False, 0), ("cli", True, 1)])
def test_document_run_returns_a_consumable_plan(artifacts, monkeypatch, entry, export, status):
    config = launch_config(artifacts.parent, workspace=artifacts.name, module="Sbuffer",
                           workflow="xiangshan-design-document", export_docs=export)
    calls = document_process(monkeypatch, artifacts, status=status)
    directory = artifacts / ("Sbuffer_Doc" if export else "outputs")
    if entry == "api":
        assert generate_documents(config) == directory
    else:
        assert main(["--config", str(config)]) == 0
    assert len(calls) == 1
    command = calls[0]
    assert command[command.index("--app") + 1] == "rtl2spec:xiangshan-design-document-fmagent"
    assert "--exit-on-completion" in command
    assert (artifacts / "Sbuffer_Doc").exists() is export
    model = parse_model((directory / "Sbuffer_model.yaml").read_text())
    assert model.module == "Sbuffer" and list(model.obligations())
    for filename in ("Sbuffer_verification_plan_zh.md", "Sbuffer_design_document_zh.md", "Sbuffer_trace.md", "diagrams/01.svg"):
        assert (directory / filename).read_bytes() == (artifacts / "outputs" / filename).read_bytes()


@pytest.mark.parametrize("failure", ["missing", "stale"])
def test_fresh_run_requires_final_acceptance(artifacts, monkeypatch, failure):
    config = launch_config(artifacts.parent, workspace=artifacts.name, module="Sbuffer", workflow="xiangshan-design-document")
    receipt = artifacts / "outputs/validation.json"
    if failure == "missing":
        receipt.unlink()
    else:
        value = json.loads(receipt.read_text())
        value["checks"]["phase"] = "draft"
        receipt.write_text(json.dumps(value))
    document_process(monkeypatch, artifacts)
    with pytest.raises(ValueError, match="validation.json"):
        generate_documents(config)
    assert not (artifacts / "Sbuffer_Doc").exists()


@pytest.mark.parametrize("failure", ["stale", "missing", "wrong-dut", "incomplete", "no-stages", "process"])
def test_unsuccessful_run_cannot_publish_documents(tmp_path, monkeypatch, failure, capsys):
    config = launch_config(tmp_path, module="Sbuffer")
    workspace = tmp_path / "workspace"
    status = 3 if failure == "process" else 0
    calls = document_process(monkeypatch, workspace, status=status, failure=failure)
    assert main(["--config", str(config)]) == (status or 1)
    assert "No current completed document mission for Sbuffer" in capsys.readouterr().err
    assert len(calls) == 1 and not (workspace / "Sbuffer_Doc").exists()
