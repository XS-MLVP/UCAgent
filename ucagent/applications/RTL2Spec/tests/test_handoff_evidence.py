"""Exercise signed hierarchy evidence and its independent split cache offline."""

import csv
import json
import shutil
import subprocess
from time import perf_counter

import pytest

from conftest import RTL
from rtl2spec.checkers import RTL2SpecArtifactsChecker
from rtl2spec.evidence import read_json, receipt, scala_source, synthesis_view, validate_evidence
from rtl2spec.fmagent_workflow import FMAgentAnalysisSettings
from rtl2spec.runtime import COMPILATION_FIELDS, check_cache
from rtl2spec.tools import RTL2SpecCommand


def test_cache_is_shared_across_workflows_and_capture_settings(hierarchy_workspace, capture_evidence):
    """One cold compile serves both workflows and a changed capture budget and map."""
    root = hierarchy_workspace
    start = perf_counter()
    plain = capture_evidence("plain")
    cold = perf_counter() - start
    rtl = next(root.glob(".cache/rtl/*/split/Sbuffer.sv"))
    start = perf_counter()
    cached = check_cache(root, rtl, "Sbuffer", "DefaultConfig")
    print(f"fixture cold generation={cold:.6f}s; cache verification={perf_counter() - start:.6f}s")
    analysis = capture_evidence("analysis", FMAgentAnalysisSettings())
    plain_again = capture_evidence("plain-again")
    changed = capture_evidence("analysis-again", FMAgentAnalysisSettings(
        max_depth=1, max_modules=2,
        scala_map={"Sbuffer": {"path": "third_party/XiangShan/src/main/scala/Sbuffer.scala", "class": "Sbuffer"}},
    ))
    assert (root / ".cache/compiler-calls").read_text() == "1"
    assert [m["schema_version"] for m in (plain, analysis, plain_again, changed)] == [2, 4, 2, 4]
    assert plain['defines'] == {'SYNTHESIS': ''}
    assert plain['preprocessed_sha256'] == analysis['modules'][0]['preprocessed_sha256']
    for key in COMPILATION_FIELDS:
        assert plain[key] == cached[key] == analysis[key] == plain_again[key] == changed[key]
    assert set(cached["split_files"]) == {"Sbuffer.sv", "Child.sv", "Leaf.sv", "source-files.f"}
    assert [edge["path"] for edge in analysis["instances"]] == ["Sbuffer.a", "Sbuffer.b", "Sbuffer.a.grandchild", "Sbuffer.b.grandchild"]
    assert changed["depth_truncated_modules"] == ["Child"]
    assert changed["modules"][0]["scala"]["status"] == "explicit"


def test_plain_capture_replays_active_branch(workspace, command, monkeypatch):
    """Keep source lines stable and reject edits even with an updated view digest."""
    import hashlib

    rtl = RTL.replace('assign io_result = io_data;',
                      '`ifdef SYNTHESIS\nassign io_result = io_data;\n`else\nassign io_result = 0;\n`endif')
    monkeypatch.setenv('RTL2SPEC_TEST_STATE_RTL', rtl)
    assert command._run('evidence', 'Sbuffer')['ok']
    folder = workspace / 'outputs/evidence'
    view = folder / 'Sbuffer.preprocessed.sv'
    assert view.read_text().splitlines()[8] == 'assign io_result = io_data;'
    assert 'io_result = 0' not in view.read_text()
    result = command._run('model_init', 'Sbuffer')
    assert result['scope']['sha256'] == hashlib.sha256(view.read_bytes()).hexdigest()
    assert result['extraction']['status'] == 'no_match'
    assert result['extraction']['assignment_count'] == 1
    view.write_text(rtl)
    manifest = read_json(folder / 'manifest.json')
    manifest['preprocessed_sha256'] = hashlib.sha256(view.read_bytes()).hexdigest()
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='preprocessing evidence changed'):
        validate_evidence(workspace, 'Sbuffer', 'DefaultConfig')


def test_synthesis_function_expansion_is_bounded():
    definition = '`define BOTH(left, right) (left & right)\n'
    assert synthesis_view(definition + 'assign out = `BOTH(data, mask);\n') == b'\nassign out = (data & mask);\n'
    for call in ('`BOTH(data)', '`BOTH(data, mask[1])', '`BOTH(data, f(mask))', '`BOTH(a, b, c)'):
        with pytest.raises(ValueError, match='BOTH'):
            synthesis_view(definition + f'assign out = {call};\n')


@pytest.mark.parametrize('analysis', [False, True])
def test_port_locations_follow_active_declaration(workspace, command, monkeypatch, analysis):
    from rtl2spec.documents import port_locations

    if analysis:
        command.analysis = FMAgentAnalysisSettings()
    rtl = '`ifndef SYNTHESIS\n' + RTL + '`else\n' + RTL + '`endif\n'
    monkeypatch.setenv('RTL2SPEC_TEST_STATE_RTL', rtl)
    assert command._run('evidence', 'Sbuffer')['ok']
    _, ports = validate_evidence(workspace, 'Sbuffer', 'DefaultConfig', expected_schema=4 if analysis else 2)
    locations = port_locations(workspace, 'Sbuffer', ports)['io_result']
    line = len(RTL.splitlines()) + 8
    assert locations == [('outputs/evidence/Sbuffer.sv', line), ('outputs/evidence/Sbuffer.preprocessed.sv', line)]


def test_cache_receipt_rejects_copy_to_another_build_directory(hierarchy_workspace, capture_evidence):
    """A valid receipt and identical split bytes cannot cross build directories."""
    root = hierarchy_workspace
    capture_evidence()
    rtl = next(root.glob(".cache/rtl/*/split/Sbuffer.sv"))
    cache_dir = rtl.parent.parent
    copied_dir = cache_dir.with_name("0" * 20 if cache_dir.name != "0" * 20 else "1" * 20)
    shutil.copytree(rtl.parent, copied_dir / "split")
    shutil.copy2(cache_dir / "Sbuffer.receipt.json", copied_dir)
    assert check_cache(root, rtl, "Sbuffer", "DefaultConfig")["cache_dir"] == cache_dir.relative_to(root).as_posix()
    with pytest.raises(ValueError, match="different build directory"):
        check_cache(root, copied_dir / "split/Sbuffer.sv", "Sbuffer", "DefaultConfig")


@pytest.mark.parametrize('analysis,zero_ports', [(False, '1'), (True, '1'), (True, 'conditional')])
def test_zero_port_root_is_rebuilt_on_retry(workspace, command, monkeypatch, zero_ports, analysis):
    """Successful compilation must produce a usable root before signing its receipt."""
    if analysis:
        command.analysis = FMAgentAnalysisSettings()
    monkeypatch.setenv("RTL2SPEC_TEST_ZERO_PORTS", zero_ports)
    failed = command._run("evidence", "Sbuffer")
    assert not failed["ok"] and "generation produced no ports" in failed["stdout"], failed
    assert not list(workspace.glob(".cache/rtl/*/Sbuffer.receipt.json"))
    assert not (workspace / 'outputs/evidence/manifest.json').exists()

    monkeypatch.delenv("RTL2SPEC_TEST_ZERO_PORTS")
    if zero_ports == 'conditional':
        # The inactive declaration has a different width from the active one.
        monkeypatch.setenv('RTL2SPEC_TEST_STATE_RTL',
                           '`ifdef UNUSED\n' + RTL.replace('[7:0]', '[3:0]') + '`else\n' + RTL + '`endif\n')
    result = command._run("evidence", "Sbuffer")
    assert result["ok"], result
    assert (workspace / ".cache/compiler-calls").read_text() == "2"
    rtl = next(workspace.glob(".cache/rtl/*/split/Sbuffer.sv"))
    check_cache(workspace, rtl, "Sbuffer", "DefaultConfig")
    _, ports = validate_evidence(workspace, 'Sbuffer', 'DefaultConfig', expected_schema=4 if analysis else 2)
    assert next(port for port in ports if port['name'] == 'io_data')['width'] == 8


def test_analysis_child_ports_use_synthesis_declaration(hierarchy_workspace, capture_evidence, monkeypatch):
    """Use SYNTHESIS branches in child port tables, handoff metadata and schema 4 revalidation."""
    monkeypatch.setenv('RTL2SPEC_TEST_CHILD_RTL',
                       '`ifndef SYNTHESIS\nmodule Child(input [3:0] stale); endmodule\n'
                       '`else\nmodule Child(input [7:0] data, output valid); endmodule\n`endif\n')
    root = hierarchy_workspace
    manifest = capture_evidence(settings=FMAgentAnalysisSettings())
    child = next(record for record in manifest['modules'] if record['rtl_name'] == 'Child')
    assert child['port_count'] == 2
    csv_path = root / 'outputs/evidence' / child['ports_file']
    with csv_path.open(newline='') as handle:
        ports = [(row['name'], row['direction'], row['width']) for row in csv.DictReader(handle)]
    assert ports == [('data', 'input', '8'), ('valid', 'output', '1')]
    validate_evidence(root, 'Sbuffer', 'DefaultConfig', expected_schema=4)


def test_analysis_uses_active_instances_and_signed_artifact_hashes(hierarchy_workspace, capture_evidence, monkeypatch):
    """Retain active branches and verify their capture without rerunning discovery."""
    from rtl2spec import evidence, handoff

    monkeypatch.setenv('RTL2SPEC_TEST_CHILD_RTL',
                       'module Child;\n`ifdef SYNTHESIS\nLeaf active();\n'
                       '`else\nMissing inactive();\n`endif\nendmodule\n')
    root = hierarchy_workspace
    source = root / 'third_party/XiangShan'
    (source / 'src/main/scala/Child.scala').write_text('class Child\n')
    subprocess.run(['git', '-C', str(source), 'add', 'src/main/scala/Child.scala'], check=True)
    subprocess.run(['git', '-C', str(source), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    'commit', '-qm', 'Add child mapping fixture'], check=True)
    manifest = capture_evidence(settings=FMAgentAnalysisSettings())
    assert [item['path'] for item in manifest['instances'] if item['parent'] == 'Child'] == [
        'Sbuffer.a.active', 'Sbuffer.b.active',
    ]
    assert all(item['start_line'] == 3 for item in manifest['instances'] if item['parent'] == 'Child')

    def forbidden(*args, **kwargs):
        pytest.fail('schema 4 verification must use the signed capture')

    for name in ('capture_modules', 'read_scala_sources'):
        monkeypatch.setattr(evidence, name, forbidden)
    for name in ('render_handoff_json', 'render_ports_summary'):
        monkeypatch.setattr(handoff, name, forbidden)
    validate_evidence(root, 'Sbuffer', 'DefaultConfig', expected_schema=4)
    child = next(item for item in manifest['modules'] if item['rtl_name'] == 'Child')
    # Git identity and clean status alone do not attest the bytes of a mapped file.
    monkeypatch.setattr(evidence, 'source_state', lambda root: manifest['source_state'])
    for path in (root / 'outputs/evidence' / child['ports_file'], root / child['scala']['path']):
        original = path.read_bytes()
        path.write_bytes(original + b'\n')
        with pytest.raises(ValueError, match=path.name + r': .*changed evidence'):
            validate_evidence(root, 'Sbuffer', 'DefaultConfig', expected_schema=4)
        path.write_bytes(original)


def test_linked_split_file_does_not_receive_a_receipt(workspace, command, monkeypatch):
    """Reject links anywhere in the split cache, even when the root is parseable."""
    monkeypatch.setenv('RTL2SPEC_TEST_FUNCTION_MACRO', 'linked')
    failed = command._run('evidence', 'Sbuffer')
    assert not failed['ok'] and 'split artifacts must be ordinary files' in failed['stdout'], failed
    assert not list(workspace.glob('.cache/rtl/*/Sbuffer.receipt.json'))


def test_invalid_analysis_root_body_is_rebuilt_on_retry(workspace, command, monkeypatch):
    """Analysis must parse the active root body before signing its receipt."""
    command.analysis = FMAgentAnalysisSettings()
    monkeypatch.setenv("RTL2SPEC_TEST_INVALID_RTL_BODY", "1")
    failed = command._run("evidence", "Sbuffer")
    assert not failed["ok"] and "expected expression" in failed["stdout"], failed
    rtl = next(workspace.glob(".cache/rtl/*/split/Sbuffer.sv"))
    assert not (rtl.parent.parent / "Sbuffer.receipt.json").exists()

    monkeypatch.delenv("RTL2SPEC_TEST_INVALID_RTL_BODY")
    result = command._run("evidence", "Sbuffer")
    assert result["ok"], result
    assert (workspace / ".cache/compiler-calls").read_text() == "2"
    check_cache(workspace, rtl, "Sbuffer", "DefaultConfig")


def test_public_analysis_evidence_uses_mapped_scala_declaration(workspace, command, monkeypatch):
    """Both preflights use the mapped declaration and generation still captures Sbuffer.sv."""
    source = workspace / "third_party/XiangShan"
    scala = source / "src/main/scala/Sbuffer.scala"
    scala.write_text("  class BufferImpl\n")
    subprocess.run([
        "git", "-C", str(source), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-qam", "Use a distinct Scala class name",
    ], check=True, capture_output=True)

    monkeypatch.setenv("RTL2SPEC_PREFLIGHT_SCALA_CLASS", "BufferImpl")
    plain = command._run("preflight", "Sbuffer")
    assert not plain["ok"] and "Chisel class not found under src/main/scala: Sbuffer" in plain["stderr"], plain
    monkeypatch.delenv("RTL2SPEC_PREFLIGHT_SCALA_CLASS")
    command.analysis = FMAgentAnalysisSettings(scala_map={
        "Sbuffer": {"path": scala.relative_to(workspace).as_posix(), "class": "BufferImpl"},
    })
    preflight = command._run("preflight", "Sbuffer")
    assert preflight["ok"], preflight
    result = command._run("evidence", "Sbuffer")
    assert result["ok"], result
    manifest, _ = validate_evidence(workspace, "Sbuffer", "DefaultConfig", expected_schema=4)
    assert manifest["rtl_source"] == "Sbuffer.sv"
    assert manifest["modules"][0]["scala"]["class"] == "BufferImpl"
    assert manifest["modules"][0]["scala"]["status"] == "explicit"


def test_explicit_scala_mapping_rejects_absolute_path(workspace):
    """Reject an absolute mapping even when the file belongs to the XiangShan checkout."""
    scala = workspace / "third_party/XiangShan/src/main/scala/Sbuffer.scala"
    with pytest.raises(ValueError, match=r"fmagent\.analysis\.scala_map\.Sbuffer\.path must be workspace-relative"):
        scala_source(workspace, "Sbuffer", {"path": str(scala), "class": "Sbuffer"})


@pytest.mark.parametrize("damage", ["legacy", "old-version", "signature", "add", "remove", "change", "symlink"])
def test_invalid_split_cache_rebuilds(hierarchy_workspace, capture_evidence, damage):
    """Rebuild with the shipped shell script on any unattested cache entry."""
    root = hierarchy_workspace
    manifest = capture_evidence()
    rtl = next(root.glob(".cache/rtl/*/split/Sbuffer.sv"))
    path = rtl.parent.parent / "Sbuffer.receipt.json"
    match damage:
        case "legacy":
            path.write_text(json.dumps(manifest))
        case "old-version":
            old = {**read_json(path), "compilation_receipt_version": 1}
            path.write_text(json.dumps(receipt(root, old, sign=True)))
        case "signature":
            path.write_text(json.dumps({**read_json(path), "signature": "bad"}))
        case "add":
            (rtl.parent / "extra.f").touch()
        case "remove":
            (rtl.parent / "source-files.f").unlink()
        case "change":
            (rtl.parent / "Child.sv").write_text("changed")
        case "symlink":
            (rtl.parent / "redirect").symlink_to(root / "outputs", target_is_directory=True)
    with pytest.raises(ValueError):
        check_cache(root, rtl, "Sbuffer", "DefaultConfig")
    capture_evidence("rebuild", FMAgentAnalysisSettings())
    assert (root / ".cache/compiler-calls").read_text() == "2"


def test_schema_gates_and_related_sources(hierarchy_workspace, capture_evidence, monkeypatch):
    """Dispatch only after signature verification and revalidate schema 4 after updates."""
    root = hierarchy_workspace
    capture_evidence("plain")
    capture_evidence("analysis", FMAgentAnalysisSettings())
    for output, required in [("plain", 4), ("analysis", 2)]:
        checker = RTL2SpecArtifactsChecker("Sbuffer", phase="evidence", output_dir=output,
                                           evidence_schema=required).set_workspace(str(root))
        ok, details = checker.do_check()
        assert not ok and f"expected schema {required}" in details["error"]
    path = root / "analysis/evidence/manifest.json"
    old = read_json(path)
    path.write_text(json.dumps({**old, "schema_version": 88}))
    with pytest.raises(ValueError, match="invalid tool receipt"):
        validate_evidence(root, "Sbuffer", "DefaultConfig", "analysis")
    path.write_text(json.dumps(receipt(root, {**old, "schema_version": 88}, sign=True)))
    with pytest.raises(ValueError, match="unsupported evidence schema 88"):
        validate_evidence(root, "Sbuffer", "DefaultConfig", "analysis")
    path.write_text(json.dumps(old))
    tool = RTL2SpecCommand(workspace=str(root), output_dir="analysis", write_dirs=["analysis"])
    result = tool._run("related_sources", "Sbuffer", related_modules=["DefaultConfig"])
    assert result["ok"], result
    new, _ = validate_evidence(root, "Sbuffer", "DefaultConfig", "analysis")
    assert new["related_sources"][0]["module"] == "DefaultConfig"
    assert new["fmagent_handoff_sha256"] == old["fmagent_handoff_sha256"]
    from rtl2spec import evidence

    def forbidden(*args):
        pytest.fail("signed related sources must not be rediscovered during schema 4 verification")

    monkeypatch.setattr(evidence, "collect_related_sources", forbidden)
    validate_evidence(root, "Sbuffer", "DefaultConfig", "analysis")
    related = root / new["related_sources"][0]["path"]
    original = related.read_bytes()
    related.write_bytes(original + b"\n")
    with monkeypatch.context() as patch:
        patch.setattr(evidence, "source_state", lambda root: new["source_state"])
        with pytest.raises(ValueError, match="related source changed; rerun related_sources"):
            validate_evidence(root, "Sbuffer", "DefaultConfig", "analysis")
    related.write_bytes(original)
    handoff = path.with_name("fmagent_handoff.json")
    handoff.write_bytes(handoff.read_bytes() + b"\n")
    assert not tool._run("related_sources", "Sbuffer", related_modules=["DefaultConfig"])["ok"]


def test_duplicate_instances_and_module_limit(hierarchy_workspace, capture_evidence):
    """Reject ambiguous names and over-limit trees while allowing explicit depth truncation."""
    from rtl2spec.evidence import capture_modules, synthesis_view

    root = hierarchy_workspace
    capture_evidence()
    rtl = next(root.glob(".cache/rtl/*/split/Sbuffer.sv"))

    def capture(**limits):
        text = rtl.read_text()
        return capture_modules(rtl.parent, "Sbuffer", text, synthesis_view(text), **limits)

    with pytest.raises(ValueError, match="exceeds max_modules=1"):
        capture(max_modules=1)
    assert capture(max_modules=1, max_depth=0)[3] == ["Sbuffer"]
    rtl.write_text(rtl.read_text().replace("Child b", "Child a"))
    with pytest.raises(ValueError, match="duplicate instance name a"):
        capture()
