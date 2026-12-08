"""Replay physical synthetic traces through WaveInfo and evidence gates; no DUT is built."""

from copy import deepcopy
import os
from pathlib import Path
import sys

import pytest
import yaml

from toffee_ut.audit import audit_project, read_spec, summarize
from toffee_ut.case_pack import export_case
from toffee_ut.paths import digest, source_identity, write_json
from toffee_ut.runner import _signature, current_run, run_tests
from toffee_ut.waveform import WaveArgs, WaveInfo, inspect_waveform, validate_waveform_evidence, waveform_revision
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util.config import Config


@pytest.fixture
def waveform_input(project, checked_evidence, attach_wave, monkeypatch, request):
    """Sign a temporary two-case run: both files exist but each belongs to one node."""
    data = checked_evidence
    root = project / "ut_project"
    node, case = next(iter(data["cases"]["cases"].items()))
    other = node + "[other]"
    data["cases"]["cases"][other] = deepcopy(case)
    case["status"] = "FAIL"
    case["phases"]["call"]["outcome"] = "failed"
    sample = attach_wave(node, "test." + getattr(request, "param", "vcd"))
    attach_wave(other, "other.vcd")
    folder = root / data["record"]["run"]
    cases = {**data["cases"], "rootdir": str(root), "collection": [node, other], "errors": [], "collect_only": False,
             "exitstatus": 1, "counts": {"FAIL": 1, "PASS": 1}, "deselected": []}
    manifest = {**data["manifest"], "state": "committed", "coverage_complete": True,
                "tests": cases["counts"], "pytest_exitstatus": 1}
    for artifact in manifest["artifacts"]:
        artifact["sha256"] = digest(artifact["path"])
        if "build" in artifact:
            artifact["build"]["files"] = {name: digest(name) for name in artifact["build"]["files"]}
    write_json(folder / "cases.json", cases)
    write_json(folder / "manifest.json", manifest)
    identity = source_identity(root, project)
    record = {**data["record"], "files": {p.relative_to(folder).as_posix(): digest(p) for p in folder.rglob('*')
                                          if p.is_file() and p.relative_to(root).as_posix() not in data['record']['waveforms']},
              "extra_inputs": [], "source_before": identity, "source_after": identity, "returncode": 1}
    del record["signature"]
    record["signature"] = _signature(project, record, create=True)
    write_json(folder / "receipt.json", record)
    write_json(root / "results/latest.json", record)
    monkeypatch.setattr("toffee_ut.audit.current_run", current_run)
    return current_run(project, "ut_project"), sample


@pytest.mark.parametrize("waveform_input", ["vcd", "fst"], indirect=True)
def test_verified_observation_requires_original_wave_at_every_gate(project, waveform_input, contract_writer, reader_report):
    """Static review, triage and final delivery rely on actual samples, including after an earlier success."""
    data, reference = waveform_input
    node = reference["nodeid"]
    path = project / "ut_project" / reference["waveform"]
    issue = 'docs/bugs/open/BUG-001-CASE-001-mismatch/report.md'
    result = export_case(project, 'ut_project', 'Block', issue, case_markdown(reader_report, {
        "kind": "issue", "run": data["record"]["run"], "nodeids": [node],
        "classification": "rtl", "requirement": "R1", "evidence": "Controlled audit FAIL", "next_action": "Inspect actual DUT separately",
        "waveform_evidence": [reference]}))
    assert result['ok']
    static = project / "ut_project/docs/reviews/Block-static-review.md"
    review = read_spec(static, "static_review", "Block")
    review["candidates"] = [{"id": "candidate", "source": "inputs/Block.sv", "line": 1,
        "hypothesis": "Controlled audit candidate", "status": "rtl", "evidence": "Controlled audit FAIL",
        "requirement": "R1", "run": data["record"]["run"], "nodeids": [node],
        "waveform_evidence": [reference]}]
    contract_writer(static, review)
    assert audit_project(project, "Block", phase="static_validation")["ok"]
    assert audit_project(project, "Block", phase="triage")["ok"]
    assert summarize(project, "Block", "ut_project")["status"] == "FAIL"
    assert audit_project(project, "Block", phase="final")["ok"]
    path.unlink()
    for phase in ("triage", "static_validation", "final"):
        result = audit_project(project, "Block", phase=phase)
        assert not result["ok"], (phase, result)


@pytest.mark.parametrize("change", [{"begin_time": None}, {"end_time": 22}, {"end_time": 4},
                                   {"test_case_name": "unknown"}, {"waveform": "../outside.vcd"},
                                   {"signal_groups": {"inputs": ["TOP.missing"], "outputs": ["TOP.response"]}}])
def test_wrong_context_cannot_produce_observations(project, waveform_input, change):
    """Unknown signals or nodes and unsupported windows fail without inventing observations."""
    _, sample = waveform_input
    args = {"test_case_name": sample["nodeid"], "signal_groups": sample["signal_groups"], "begin_time": 4, "end_time": 16}
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    assert not tool._run(**{**args, **change})["ok"]


@pytest.mark.parametrize("at,request_bit,response", [(0, "0", "0000"), (9, "1", "10xz"), (20, "1", "0011")])
def test_exact_samples_at_first_held_and_last_time(project, waveform_input, at, request_bit, response):
    """A sample includes held values, the exact binary width, and both endpoint timestamps."""
    checked, sample = waveform_input
    groups = {"inputs": ["TOP.request"], "outputs": ["TOP.response"]}
    values = {"TOP.request": request_bit, "TOP.response": response}
    args = WaveArgs(test_case_name=sample["nodeid"], signal_groups=groups, begin_time=at, end_time=at + 1)
    assert inspect_waveform(project, "ut_project", "Block", args)["timeline"] == [{"time": at, "values": values}]
    validate_waveform_evidence(project, "ut_project", "Block", checked, [sample["nodeid"]],
                               [{**sample, "signal_groups": groups, "at_time": at, "values": values}])


@pytest.fixture
def reader_report():
    """Use the documented complete reader example when exercising synthetic export bindings."""
    guide = Path(__file__).parents[1] / 'src/toffee_ut/guide_doc/ut_results.md'
    return guide.read_text().split('````markdown\n', 1)[1].split('## 机器关联', 1)[0]


def case_markdown(prose, issue):
    """Build the public tool's complete proposal, without creating a maintained draft file."""
    return prose.rstrip() + '\n\n## 机器关联\n\n```yaml\n' + yaml.safe_dump(issue, sort_keys=False) + '```\n'


def test_export_design_case_verifies_original_and_preserves_existing_pack(project, waveform_input, reader_report):
    """The maintained report and trace stand alone, without another reader copy."""
    from toffee_ut.tools import UTProject
    checked, sample = waveform_input
    root = project / 'ut_project'
    relative = 'docs/bugs/open/BUG-001-CASE-001-mismatch/report.md'
    report = root / relative
    issue = dict(kind='issue', run=checked['record']['run'], nodeids=[sample['nodeid']],
                 classification='rtl', requirement='R1', waveform_evidence=[sample],
                 evidence='Mismatch during request', next_action='Check the output')
    markdown = case_markdown(reader_report + 'First mismatch on request. `docs/spec/design/Block.md`。', issue)
    wave = root / sample['waveform']
    kwargs = dict(workspace=str(project), dut='Block', project='ut_project')
    args = dict(action='export_case', report=relative, markdown=markdown)
    for protected in ('ut_project/docs/bugs/open', 'ut_project/results/case-reviews',
                      'ut_project/docs/bugs/open/*/original.log'):
        denied = UTProject(**kwargs, cfg=Config({'runtime_options': {}, 'write_dirs': ['ut_project'],
                                               'un_write_dirs': [protected]}))
        assert not denied.invoke(args)['ok'] and not report.parent.exists()
        assert not (root / 'results/case-reviews').exists()
    tool = UTProject(**kwargs, cfg=Config({'runtime_options': {},
                                         'write_dirs':['ut_project/docs/bugs/open', 'ut_project/results/case-reviews']}))
    for link in ('../other/original.log', '%2e%2e/waveform.vcd', 'unshipped.log'):
        bad = {**args, 'markdown': case_markdown(reader_report + f'\n\n[无关材料]({link})', issue)}
        result = tool.invoke(bad)
        assert not result['ok'] and 'not in this CASE' in result['error']
        assert not report.parent.exists()
    result = tool.invoke(args)
    assert result['ok'], result
    dest = Path(result['directory'])
    assert dest == report.parent and result['report'] == relative and not (root / 'docs/case-packs').exists()
    assert {p.name for p in dest.iterdir()} == {'report.md', 'waveform.vcd', 'original.log'}
    assert (dest/'waveform.vcd').read_bytes() == wave.read_bytes()
    text = (dest/'report.md').read_text()
    assert '[打开 waveform.vcd](waveform.vcd)' in text and '时间戳 **5**' in text and sample['nodeid'] in text
    assert 'First mismatch' in text and '```yaml' not in text and '## 机器关联' not in text
    assert 'spec/design/Block.md' in text
    assert tool.invoke(args) == result and tool.invoke(dict(action='export_case', report=relative)) == result
    receipt = root / 'results/case-reviews' / dest.name / 'original.json'
    assert receipt.is_file()
    assert not tool.invoke({**args, 'markdown': markdown + '\nEdited'})['ok'] and report.read_text() == text
    (dest / 'fix.md').write_text('Unaccepted claim')
    assert not tool.invoke(args)['ok']
    (dest / 'fix.md').unlink()
    (dest/'report.md').write_text('Reviewer notes')
    assert not tool.invoke(args)['ok'] and (dest/'report.md').read_text() == 'Reviewer notes'
    report.write_text(text)
    wave.unlink()
    assert tool.invoke(dict(action='export_case', report=relative)) == result


def test_export_unconfirmed_reports_missing_wave_and_refuses_pass(project, waveform_input, reader_report):
    """A missing trace is a visible limitation; another node or a PASS cannot stand in."""
    checked, sample = waveform_input
    root = project/'ut_project'
    report = 'docs/bugs/open/BUG-01-CASE-02-mismatch/report.md'
    issue = dict(kind='issue', run=checked['record']['run'], nodeids=[sample['nodeid']], classification='unconfirmed',
                 evidence='Original comparison did not match', next_action='Recover the optional waveform')
    (root/sample['waveform']).unlink()
    result = export_case(project, 'ut_project', 'Block', report, case_markdown(reader_report, issue))
    assert result['waveforms'] == [] and '文件缺失' in (Path(result['directory'])/'report.md').read_text()
    issue['nodeids'] = [sample['nodeid']+'[other]']
    with pytest.raises(ValueError, match='No signed failure'):
        export_case(project, 'ut_project', 'Block', 'docs/bugs/open/BUG-01-CASE-03-passed/report.md',
                    case_markdown(reader_report, issue))


@pytest.mark.parametrize('old,new', [('## 9. 根因分析', '## 原因是什么？'),
                                      ('## 5. 当前 RTL 行为', '## 6. 缺陷触发过程'),
                                      ('| 直接错误 |', '| 其他说明 |'),
                                      ('**报告状态**：', '**备注**：')])
def test_case_export_rejects_incomplete_reader_contract(reader_report, old, new):
    """Out-of-order sections, missing required summary fields and invalid front matter block publication."""
    from toffee_ut.case_pack import validate_reader_layout
    with pytest.raises(ValueError, match='template'):
        validate_reader_layout(reader_report.strip().replace(old, new))


@pytest.mark.parametrize("change", [
    {"nodeid": "unknown::node"}, {"waveform": "results/unit-audit-only/waveforms/other.vcd"},
    {"waveform": "../outside.vcd"}, {"at_time": 15}, {"at_time": 21}, {"at_time": -1}, {"at_time": True},
    {"at_time": "5"}, {"analysis": "  "}, {"unexpected": 0}, {"receipt": "extra-field"},
    {"signal_groups": {"inputs": ["TOP.request", "TOP.request"], "outputs": ["TOP.response"], "clocks": ["TOP.clk"]}},
    {"signal_groups": {"inputs": ["TOP.request", "TOP.clk"], "outputs": ["TOP.response"], "clocks": ["TOP.clk"]}},
    {"signal_groups": {"inputs": [], "outputs": ["TOP.response"], "clocks": ["TOP.clk", "TOP.request"]}},
    {"signal_groups": {"inputs": ["TOP.request"], "outputs": ["TOP.response"], "other": ["TOP.clk"]}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "10zx"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "10xz", "extra": "0"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1"}},
    {"values": {"TOP.clk": 1, "TOP.request": "1", "TOP.response": "10xz"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "X"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "10XZ"}},
    {"values": {"TOP.clk": "1", "TOP.request": "1", "TOP.response": "010xz"}},
], ids=["unknown-node", "other-case-file", "outside-path", "other-event", "past-end", "before-start", "bool-time",
        "string-time", "blank-analysis", "extra-field", "extra-receipt", "duplicate-in-role", "duplicate-across-roles",
        "empty-inputs", "unknown-role", "xz-swapped", "extra-signal", "missing-value", "numeric-value", "invalid-value",
        "uppercase", "wrong-width"])
def test_invalid_observations_fail_direct_replay(project, waveform_input, change):
    """A signed run does not validate a claim with wrong provenance, schema, time or bits."""
    checked, sample = waveform_input
    with pytest.raises(ValueError):
        validate_waveform_evidence(project, "ut_project", "Block", checked, [sample["nodeid"]], [{**sample, **change}])


def test_duplicate_node_cannot_stand_in_for_another(project, waveform_input):
    """Every requested node must have its own observation even when the entry count matches."""
    checked, sample = waveform_input
    with pytest.raises(ValueError):
        validate_waveform_evidence(project, "ut_project", "Block", checked, list(checked["cases"]["cases"]), [sample, sample])


def test_changed_waveform_hash_invalidates_even_an_identical_observation(project, waveform_input):
    """Keeping all signal values intact cannot substitute for the exact signed bytes."""
    checked, sample = waveform_input
    path = project / "ut_project" / sample["waveform"]
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError):
        validate_waveform_evidence(project, "ut_project", "Block", checked, [sample["nodeid"]], [sample])


@pytest.mark.parametrize("trace", ["", "not a waveform\n"])
def test_unreadable_wave_cannot_produce_a_sample(project, checked_evidence, attach_wave, monkeypatch, trace):
    """A matching file identity alone cannot turn empty or malformed bytes into observations."""
    node = next(iter(checked_evidence["cases"]["cases"]))
    sample = attach_wave(node, trace=trace)
    monkeypatch.setattr("toffee_ut.waveform.current_run", lambda *args, **kwargs: checked_evidence)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    result = tool._run(test_case_name=node, signal_groups=sample["signal_groups"], begin_time=4, end_time=6)
    assert not result["ok"] and result["next_action"] and "timeline" not in result


@pytest.mark.parametrize("filename", ["quiet.vcd", "quiet.fst"])
def test_nonzero_start_and_quiet_tail_are_part_of_the_recording(project, checked_evidence, attach_wave, monkeypatch, filename):
    """Recorded timestamps bound the window even when no selected signal changes at its end."""
    node = next(iter(checked_evidence["cases"]["cases"]))
    attach_wave(node, filename, trace='''$timescale 1ns $end
$scope module TOP $end
$var wire 1 ! request $end
$var wire 4 # response [3:0] $end
$upscope $end
$enddefinitions $end
#7
0!
b0000 #
#10
1!
b0011 #
#20
''')
    monkeypatch.setattr("toffee_ut.waveform.current_run", lambda *args, **kwargs: checked_evidence)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    catalog = tool.invoke({"test_case_name": node})
    assert (catalog["begin_time"], catalog["end_time"]) == (7, 20)
    groups = {"inputs": ["TOP.request"], "outputs": ["TOP.response"]}
    args = {"test_case_name": node, "signal_groups": groups, "begin_time": 20, "end_time": 21}
    assert tool.invoke(args)["timeline"] == [{"time": 20, "values": {"TOP.request": "1", "TOP.response": "0011"}}]
    assert not tool.invoke({**args, "begin_time": 6})["ok"]


def test_waveinfo_runtime_unavailable(project, waveform_input, monkeypatch):
    """A missing reader returns a task-level recovery action instead of a fabricated sample."""
    _, sample = waveform_input
    monkeypatch.setitem(sys.modules, "pywellen", None)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    result = tool.invoke({"test_case_name": sample["nodeid"]})
    assert not result["ok"] and result["error_code"] == "UT_WAVEFORM_UNAVAILABLE" and result["next_action"]
    assert "pywellen" not in str(result)


@pytest.mark.parametrize("waveform_input", ["vcd", "fst"], indirect=True)
def test_repeated_local_queries_on_read_only_workspace(project, waveform_input, monkeypatch):
    """Catalog and half-open timeline stay deterministic without any writable directory."""
    _, sample = waveform_input
    cfg = Config({"write_dirs": [], "un_write_dirs": ["ut_project"]})
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=cfg)
    assert to_mcp_tool(tool).parameters["additionalProperties"] is False
    monkeypatch.setitem(sys.modules, "wavekit", None)
    monkeypatch.chdir(project)
    paths = [project, *project.rglob("*")]
    modes = {p: p.stat().st_mode for p in paths}
    try:
        for p, mode in modes.items():
            p.chmod(mode & ~0o222)
        before = {p: (p.stat().st_mtime_ns, digest(p) if p.is_file() else None) for p in paths}
        for _ in range(2):
            catalog = tool.invoke({"test_case_name": sample["nodeid"], "signal_query": "TOP.re*",
                                   "signal_offset": 1, "signal_limit": 1})
            assert catalog["ok"] and catalog["total"] == 2 and "receipt" not in catalog, catalog
            assert catalog["signals"] == [{"name": "TOP.response", "width": 4}]
            assert (catalog["begin_time"], catalog["end_time"]) == (0, 20)
            result = tool.invoke({"test_case_name": sample["nodeid"], "signal_groups": sample["signal_groups"],
                                  "begin_time": 4, "end_time": 15})
            assert result["ok"] and "receipt" not in result and result["waveform"] == sample["waveform"], result
            assert result["timeline"] == [
                {"time": 4, "values": {"TOP.clk": "0", "TOP.request": "0", "TOP.response": "0000"}},
                {"time": 5, "values": sample["values"]},
                {"time": 10, "values": {**sample["values"], "TOP.clk": "0"}}]
        after = {p: (p.stat().st_mtime_ns, digest(p) if p.is_file() else None) for p in [project, *project.rglob("*")]}
        assert before == after
    finally:
        for p, mode in modes.items():
            p.chmod(mode)


def test_waveinfo_archive_is_current_and_does_not_move_latest(project, waveform_input):
    """An explicit signed archive is inspected in place and stale inputs cannot reuse it."""
    data, sample = waveform_input
    root = project / "ut_project"
    run = data["record"]["run"]
    latest = root / "results/latest.json"
    write_json(latest, {"run": "results/another-selection"})
    before = digest(latest)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block",
                    cfg=Config({"write_dirs": [], "un_write_dirs": []}))
    args = {"test_case_name": sample["nodeid"], "signal_groups": sample["signal_groups"],
            "run": run, "begin_time": 5, "end_time": 6}
    response = tool.invoke(args)
    assert response["ok"] and response["run"] == run and digest(latest) == before, response
    assert response["timeline"] == [{"time": 5, "values": sample["values"]}]
    (root / "pytest.ini").write_text("[pytest]\n# input changed since this run\n")
    stale = tool.invoke(args)
    assert not stale["ok"] and "stale" in stale["error"]
    assert digest(latest) == before


def test_catalog_rejects_wrong_dut_and_modified_run_signature(project, waveform_input):
    """Having a readable trace and a valid node name cannot authorize another DUT or forged run."""
    checked, sample = waveform_input
    query = {"test_case_name": sample["nodeid"]}
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Other", cfg=Config({"write_dirs": []}))
    assert not tool.invoke(query)["ok"]
    latest = project / "ut_project/results/latest.json"
    write_json(latest, {**checked["record"], "seed": checked["record"]["seed"] + 1})
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({"write_dirs": []}))
    assert not tool.invoke(query)["ok"]


def test_waveinfo_verifies_only_selected_recording_and_reuses_time_bounds(project, waveform_input, monkeypatch):
    """Catalog and sample queries share verification while strict replay still reads originals."""
    from toffee_ut import paths, waveform

    checked, sample = waveform_input
    root = project / "ut_project"
    selected = root / sample["waveform"]
    other, = (root / path for path in checked["record"]["waveforms"] if path != sample["waveform"])
    other.write_text("Modified recording belonging to another case")
    coverage = Path(checked["manifest"]["artifacts"][0]["path"])
    assert current_run(project, "ut_project")["record"]["signature"] == checked["record"]["signature"]
    coverage.write_text("Modified coverage does not affect a waveform query")
    hashed, scanned = [], []
    time_bounds = waveform._time_bounds

    def track_hash(path):
        """Record full-content reads through the real hash implementation."""
        hashed.append(Path(path))
        return digest(path)

    def track_bounds(path, file_format):
        """Record complete time-bound scans independently of catalog generation."""
        scanned.append(path)
        return time_bounds(path, file_format)

    monkeypatch.setattr(paths, "digest", track_hash)
    monkeypatch.setattr(waveform, "_time_bounds", track_bounds)
    tool = WaveInfo(workspace=str(project), project="ut_project", dut="Block", cfg=Config({}))
    catalog = tool.invoke({"test_case_name": sample["nodeid"]})
    assert catalog["ok"], catalog
    assert hashed.count(selected) == 1 and scanned == [selected]
    assert other not in hashed and coverage not in hashed
    hashed.clear()
    args = {"test_case_name": sample["nodeid"], "signal_groups": sample["signal_groups"],
            "begin_time": 5, "end_time": 6}
    window = tool.invoke(args)
    assert window["ok"] and window["timeline"][0]["values"] == sample["values"], window
    assert not hashed and scanned == [selected]

    decode = waveform._decode

    def edit_while_reading(*args, **kwargs):
        """Change the recording after consulting the verified warm revision."""
        result = decode(*args, **kwargs)
        before = selected.stat()
        selected.write_bytes(selected.read_bytes().replace(b"#20", b"#21"))
        os.utime(selected, ns=(before.st_atime_ns, before.st_mtime_ns))
        return result

    with monkeypatch.context() as during_decode:
        during_decode.setattr(waveform, "_decode", edit_while_reading)
        concurrent_edit = tool.invoke(args)
        assert not concurrent_edit["ok"] and "changed during analysis" in concurrent_edit["error"]
    rejected = tool.invoke(args)
    assert not rejected["ok"] and "changed" in rejected["error"], rejected
    with pytest.raises(ValueError, match="changed"):
        validate_waveform_evidence(project, "ut_project", "Block", checked, [sample["nodeid"]], [sample])


@pytest.mark.parametrize("workers,scope", [(1, "function"), (2, "function"), (1, "session")])
def test_capture_hook_records_paths_without_advancing_a_dut(project, workers, scope, monkeypatch):
    """Serial/xdist adapter doubles test capture only, not native simulation correctness."""
    root = project / "ut_project"
    (root / "conftest.py").write_text('''import pytest
from pathlib import Path
class CaptureDouble:
    def SetCoverage(self, path): raise AssertionError("No actual coverage in this adapter double")
    def GetCovMetrics(self): return 0
    def GetXClock(self): return None
    def SetWaveform(self, path): self.path = path
    def Step(self, *args): raise AssertionError("Capture must not advance simulation")
    def Finish(self): Path(self.path).write_text("decoder-double-only")
@pytest.fixture(scope=SCOPE)
def native_dut(request):
    dut = CaptureDouble()
    if request.scope == "function":
        request.getfixturevalue("toffee_register_dut")(dut)
    yield dut
    dut.Finish()
'''.replace('SCOPE', repr(scope)))
    (root / "testbenches/block/tests/test_contract.py").write_text('''import pytest
@pytest.mark.scenario("S1")
@pytest.mark.parametrize("value", [1, 2])
def test_capture(native_dut, value):
    assert value in (1, 2)
''')
    from toffee_ut import paths as path_helpers

    hashed = []
    def record_digest(path):
        """Count actual content hashing done by the UT host."""
        hashed.append(Path(path))
        return digest(path)

    monkeypatch.setattr(path_helpers, "digest", record_digest)
    result = run_tests(project, "Block", workers=workers)
    assert result["ok"], result
    checked = current_run(project, "ut_project")
    paths = [wave["path"] for case in checked["cases"]["cases"].values() for wave in case["waveforms"]]
    assert all(path.suffix not in {".fst", ".log", ".xml", ".html"} for path in hashed)
    if scope == "session":
        assert not paths and checked["cases"]["counts"] == {"PASS": 2}
        assert all("shared a DUT instance" in case["waveform_errors"][0] for case in checked["cases"]["cases"].values())
        return
    assert len(paths) == len(set(paths)) == 2
    assert all((root / path).read_text() == "decoder-double-only" for path in paths)
    assert all(isinstance(revision, list) for revision in checked["record"]["waveforms"].values())
    assert set(checked["record"]["files"]) == {"cases.json", "manifest.json"}
    (root / paths[0]).unlink()
    assert current_run(project, "ut_project")["record"]["signature"] == checked["record"]["signature"]
    (root / paths[0]).write_text("changed")
    assert current_run(project, "ut_project")["record"]["signature"] == checked["record"]["signature"]
    with pytest.raises(ValueError, match="Waveform changed"):
        waveform_revision(root, checked["record"], paths[0])
    assert waveform_revision(root, checked["record"], paths[1])[0] == root / paths[1]
