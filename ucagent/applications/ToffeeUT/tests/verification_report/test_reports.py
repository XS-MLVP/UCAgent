"""Pure rendering regressions: synthetic receipts only, with no Toffee runtime or DUT."""

from copy import deepcopy
import json
from pathlib import Path
import re
from urllib.parse import unquote

import pytest

from toffee_ut.verification_report.view import result_view
from toffee_ut.verification_report.rendering import (
    SUMMARY_END,
    SUMMARY_START,
    machine_summary,
    render_summary,
    report_link,
    render_report_template,
    validate_markdown_headings,
    validate_report,
)


@pytest.fixture
def report_data():
    """Provide the report projection without running an adapter, stage or simulator."""
    node = "testbenches/block/tests/test_contract.py::test_value[param]"
    identity = {"class": "DUTBlock", "source": "/work/ut_project/dut/Block/__init__.py"}
    phases = {phase: {"outcome": "passed", "duration": 0.01, "wasxfail": None}
              for phase in ("setup", "call", "teardown")}
    return {
        'matrix': {'M1': {'group': 'G1', 'requirement': 'R1', 'checkpoint': 'C1', 'scenario': 'S1',
                          'outcome': 'identity', 'status': 'planned', 'comparisons': {node: 'PASS'}}},
        'checkpoints': {'C1': {'group': 'G1', 'requirement': 'R1', 'comparison': 'Compare with input',
                               'cells': ['M1'], 'cases': [], 'unmapped_failures': [], 'coverage': [], 'status': 'UNCERTAIN',
                               'compared': 1, 'planned': 1, 'results': {'PASS': 1}}},
        'progress': {'groups': 1, 'functions': 1, 'checkpoints': 1, 'checkpoint_results': {'UNCERTAIN': 1},
                     'planned': 1, 'compared': 1, 'cell_results': {'PASS': 1}, 'percent': 100.0},
        'rca': {}, 'rca_warnings': [], 'checkpoints_for_review': [],
        "status": "INCOMPLETE", "run": "results/synthetic", "tests": {"PASS": 1}, "full_selection": True,
        "problems": [], "missing_scenarios": [], "unconfirmed_requirements": ["R1"], "scope_exclusions": [],
        "static_candidates": [], "unregistered_cases": [], "unclassified_failures": [], "failing_nodes": [],
        "issues": [], "scenarios": {"S1": {"scope": "active", "nodeids": [node], "outcomes": {"PASS": 1}}},
        "functional_coverage": {"covered": False, "groups": [], "state": "missing_report"},
        "native_coverage": {"required": False, "review": {"state": "not_required"},
                            "targets": {metric: {"threshold": None, "state": "not_collected", "effective_coverage": None,
                                                 "justified_points": 0, "optional_points": 0}
                                        for metric in ("line", "branch", "toggle")},
                            **{metric: {"state": "not_collected", "coverage": None, "hit": 0, "found": 0}
                                for metric in ("line", "branch", "toggle")}},
        "requested_seed": 17, "coverage_artifacts": [],
        "case_counts": {"all": {"total": 1, "outcomes": {"PASS": 1}},
                        "functional": {"total": 1, "outcomes": {"PASS": 1}},
                        "selftest": {"total": 0, "outcomes": {}}},
        "case_details": {node: {"status": "PASS", "phases": phases, "selftest": False, "roles": ["api"],
                                 "scenarios": ["S1"], "native_duts": [identity], "declared_native_seed": 17,
                                 "waveforms": [], "waveform_errors": []}},
        "contracts": {"design_path": "docs/spec/design/Block.md",
                      "verification_path": "docs/spec/verification/Block.md",
                      "requirements": {"R1": {"id": "R1", "statement": "Identity is preserved",
                          "precondition": "Legal input", "observation": "Returned value", "timing": "On response",
                          "source": "inputs/interface.md#identity", "basis": "inferred", "next_action": "Confirm source"}},
                      "scenarios": {"S1": {"id": "S1", "requirement": "R1", "stimulus": "Offer one legal input",
                          "expected": "Same value", "oracle": "Candidate interface contract",
                          "completion": "Compare returned value", "status": "active"}}},
        "provenance": {"project_root": "/work/ut_project", "workspace_root": "/work",
                       "runtime": {"python": "/runtime/bin/python", "toffee_version": "synthetic"},
                       "selection": {"targets": ["testbenches/block/tests"], "keyword": "", "markers": ""},
                       "returncode": 0, "source_identity": {"files": 3, "sha256": "synthetic-source-map-digest"},
                       "native_builds": [{"name": "DUTBlock", "build_id": "synthetic-build", "file_count": 1,
                                          "native_duts": [identity]}],
                       "raw_artifacts": ["results/synthetic/cases.json", "results/synthetic/manifest.json",
                                         "results/synthetic/receipt.json", "results/synthetic/stdout.log"]},
    }


def test_complete_view_is_deterministic_literal_and_does_not_mutate_evidence(report_data):
    """Human and machine views share evidence, preserve raw data and state proof limits."""
    before = deepcopy(report_data)
    text = render_summary(report_data)
    assert text == render_summary(report_data)
    assert report_data == before
    assert "```json" not in text and "(delivery-summary.json)" in text
    assert json.loads(machine_summary(report_data)) == report_data
    view = result_view({"docs/delivery-summary.json"}, lambda _: machine_summary(report_data))
    assert view["status"] == "INCOMPLETE" and view["metrics"]["通过"] == 1
    assert list(view["percentages"].values()) == [None] * 4
    assert text.count("<details>") == 2
    for phrase in ("全量选择：true", "交付状态：INCOMPLETE", "| 功能候选 | 1 |",
                   "| 设施自检 | 0 |", "已比较：1 / 1 个计划项（100.00%）", "1 / 1 | UNCERTAIN |",
                   "计划合同", "本轮回执不证明", "逐 UID",
                   "声明的原生种子：17", "回执未证明实际生效的原生种子",
                   "synthetic-build", "不是硬件验收结论"):
        assert phrase in text
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if re.match(r"^#{1,6} ", line):
            assert lines[index - 1] == "" and lines[index + 1] == ""


def test_report_template_and_generated_headings_have_a_validated_canonical_shape():
    """The fixed report shell rejects a heading without its required spacing."""
    template = render_report_template("Block")
    assert validate_report(template, "Block")
    with pytest.raises(ValueError, match="标题前后必须各留一空行"):
        validate_markdown_headings("正文\n## 标题\n正文\n", "docs/Report.md")
    with pytest.raises(ValueError, match="必须以独立空行和标题"):
        validate_report(template.replace("# Block 单元验证报告", "# Wrong"), "Block")


def test_all_issue_links_and_unattributed_failures_survive_without_root_grouping(report_data):
    """One case report per failing node while unclassified failures remain visible."""
    node, case = next(iter(report_data["case_details"].items()))
    case["status"] = "FAIL"
    case["phases"]["call"].update(outcome="failed", failure="identical assertion text")
    other = node + "-other"
    report_data["case_details"][other] = deepcopy(case)
    report_data["failing_nodes"] = [node, other]
    report_data["unclassified_failures"] = [other]
    report_data["issues"] = [{"path": f"docs/bugs/open/BUG-001-CASE-{index:03d}-failure/report.md",
                              "classification": "unconfirmed", "state": "open", "run": "results/synthetic",
                              "nodeids": [failing], "requirement": "R1", "evidence": "Not a phase diagnostic",
                              "bug": "001", "case": f"{index:03d}"}
                             for index, failing in enumerate((node,), 1)]
    report_data["issue_problems"] = [
        "bugs/open/BUG-001-CASE-002-other/report.md: failing node is already registered"]
    text = render_summary(report_data)
    human = text
    assert "失败用例数：2；本轮问题记录数：1。" in human
    assert "(bugs/open/BUG-001-CASE-001-failure/report.md)" in human
    assert "BUG / CASE" in human and "001 / 001" in human
    assert "共用 BUG 编号不代表根因已经确认" in human
    assert "失败用例的问题报告诊断（分诊与交付验收仍受阻）" in human
    assert human.count("identical assertion text") == 2
    assert "Not a phase diagnostic" not in human
    assert "尚未归因的失败用例" in human and "-other" in human
    assert 'RCA' not in human
    assert "inferred" in human and "../../inputs/interface.md#identity" in human


def test_diagnostics_and_contracts_cannot_inject_markdown_html_or_markers(report_data):
    """Untrusted evidence is literal in human views and round-trips through the JSON view."""
    payload = '\n</details><script>alert("x")</script>\n```\n# injected\n| a | b |\n' + SUMMARY_START
    node, case = report_data["case_details"].popitem()
    report_data["case_details"][node + payload] = case
    report_data["scenarios"]["S1"]["nodeids"] = [node + payload]
    report_data['matrix']['M1'].update(comparisons={node + payload: 'FAIL'}, outcome=payload)
    case["phases"]["call"].update(outcome="failed", failure=payload)
    report_data["contracts"]["scenarios"]["S1"]["expected"] = payload
    text = render_summary(report_data)
    human = text
    assert "<script>" not in human and "\n# injected" not in human
    assert "&lt;script&gt;" in human and "&#96;&#96;&#96;" in human
    assert "&#124;" in human
    assert text.count(SUMMARY_START) == text.count(SUMMARY_END) == 1
    assert json.loads(machine_summary(report_data)) == report_data


@pytest.mark.parametrize("path,workspace,expected", [
    ("results/run x/a(1)|`#.json", False, "../results/run%20x/a%281%29%7C%60%23.json"),
    ("/work/ut_project/results/run/file.json", False, "../results/run/file.json"),
    ("inputs/spec x.md#section(1)", True, "../../inputs/spec%20x.md#section%281%29"),
    ("docs/bugs/open/a.md", False, "bugs/open/a.md"),
    ('https://example.org/spec?q="x"&n=(1)#a', True, 'https://example.org/spec?q=%22x%22&n=%281%29#a'),
])
def test_links_are_relative_to_report_and_special_characters_are_encoded(report_data, path, workspace, expected):
    """Local results, absolute artifacts, sources and URLs use safe report-relative targets."""
    link = report_link(report_data, path, workspace=workspace)
    assert link.endswith("(" + expected + ")")
    if path.startswith("results/"):
        assert unquote(expected) == "../" + path


@pytest.mark.parametrize("path", ["javascript:alert(1)", "file:///etc/passwd", "../../outside",
                                  "//example.org", "https://[", "a\\b", "a\nb"])
def test_unusable_or_unsafe_sources_remain_nonclickable(report_data, path):
    """Open requirements may lack a checked source; do not convert arbitrary input into a target."""
    assert "](" not in report_link(report_data, path, workspace=True)


def test_missing_metadata_and_blocking_text_do_not_create_proof_claims(report_data):
    """No test-name or error-string heuristic upgrades templates, oracles or completion."""
    case = next(iter(report_data["case_details"].values()))
    case.pop("declared_native_seed")
    case["phases"] = {"setup": {"outcome": "failed", "failure": 'pytest.fail("blocked template")'}}
    case["native_duts"] = []
    text = render_summary(report_data)
    assert "| call | not recorded |" in text and "| teardown | not recorded |" in text
    assert "声明的原生种子：not recorded" in text
    assert "blocked template" in text
    assert "未登记原生 DUT，不推定该用例获得原生执行证明" in text
    assert "实现状态" in text and "本轮回执不证明" in text


def test_waveforms_and_setup_teardown_failures_retain_case_identity(report_data):
    """Each real phase failure and waveform path stays attached to its exact case and DUT."""
    case = next(iter(report_data["case_details"].values()))
    identity = case["native_duts"][0]
    case["phases"]["setup"].update(outcome="failed", failure="original setup mismatch")
    case["phases"]["teardown"].update(outcome="failed", failure="original teardown mismatch")
    case["waveforms"] = [{"path": "results/synthetic/waves/a (b)|#.fst", "native_dut": identity}]
    case["waveform_errors"] = ["capture warning <unsafe>"]
    human = render_summary(report_data)
    assert "original setup mismatch" in human and "original teardown mismatch" in human
    assert "(../results/synthetic/waves/a%20%28b%29%7C%23.fst)" in human
    assert "capture warning &lt;unsafe&gt;" in human
    assert "波形链接也不证明波形已分析或文件仍可用" in human
    case["phases"]["call"].update(outcome="failed", failure="original call mismatch")
    assert render_summary(json.loads(machine_summary(report_data))) == render_summary(report_data)


def test_selftest_without_scenario_does_not_acquire_planned_obligations(report_data):
    """Infrastructure selftests or unknown tags cannot borrow another case's planned oracle."""
    case = next(iter(report_data["case_details"].values()))
    case.update(selftest=True, scenarios=[])
    report_data["scenarios"]["S1"]["nodeids"] = []
    human = render_summary(report_data)
    assert "设施自检：true" in human and "场景标签：—" in human
    assert "没有记录到匹配的 call 阶段候选用例" in human
    case["scenarios"] = ["selftest-only"]
    human = render_summary(report_data)
    assert "场景标签：selftest-only" in human
    assert "没有记录到匹配的 call 阶段候选用例" in human


def test_traceability_keeps_unexecuted_and_excluded_scenarios_visible(report_data):
    """A missing call and excluded scope stay visible without inferred checking credit."""
    before = deepcopy(report_data)
    for scenario, scope in (("S-missing", "active"), ("S-deferred", "deferred"), ("S-outside", "out-of-domain")):
        contract = deepcopy(report_data["contracts"]["scenarios"]["S1"])
        contract.update(id=scenario, status=scope, reason="Unresolved boundary | no run <yet>")
        report_data["contracts"]["scenarios"][scenario] = contract
        report_data["scenarios"][scenario] = {"scope": scope, "nodeids": [], "outcomes": {}}
    source = deepcopy(report_data)
    text = render_summary(report_data)
    human = text.split("### 场景与用例追溯\n", 1)[1].split("### Bug 与逐例问题记录", 1)[0]
    for scenario in ("S1", "S-missing", "S-deferred", "S-outside"):
        assert "| " + scenario + " | R1 / inferred |" in human
    assert human.count("没有记录到匹配的 call 阶段候选用例") == 3
    assert "Unresolved boundary &#124; no run &lt;yet&gt;" in human
    assert "原始用例结果不等于需求结论" in human and "并不证明 DUT 已原生执行" in human
    assert report_data == source
    assert json.loads(machine_summary(report_data)) == source
    assert before["status"] == report_data["status"] == "INCOMPLETE"


def test_traceability_preserves_many_to_many_case_links_without_adding_credit(report_data):
    """Several tags and cases remain literal links rather than independent requirement passes."""
    node = next(iter(report_data["case_details"]))
    other = node + "[other::parameter]"
    second = deepcopy(report_data["case_details"][node])
    second.update(status="FAIL", scenarios=["S1", "S2"])
    second["phases"]["call"].update(outcome="failed", failure="recorded mismatch")
    report_data["case_details"][other] = second
    report_data["tests"] = {"PASS": 1, "FAIL": 1}
    report_data["failing_nodes"] = report_data["unclassified_failures"] = [other]
    report_data["status"] = "FAIL"
    for population in ("all", "functional"):
        report_data["case_counts"][population] = {"total": 2, "outcomes": {"PASS": 1, "FAIL": 1}}
    report_data["contracts"]["scenarios"]["S2"] = {
        **report_data["contracts"]["scenarios"]["S1"], "id": "S2"}
    report_data["scenarios"]["S1"].update(nodeids=[node, other], outcomes={"PASS": 1, "FAIL": 1})
    report_data["scenarios"]["S2"] = {"scope": "active", "nodeids": [other], "outcomes": {"FAIL": 1}}
    text = render_summary(report_data)
    human = text.split("### 场景与用例追溯\n", 1)[1].split("### Bug 与逐例问题记录", 1)[0]
    assert "| S1 |" in human and "| S2 |" in human
    assert human.count("[C2](#case-2)") == 2
    assert text.count('id="case-2"') == text.count("other::parameter") == 1
    assert "FAIL: 1" in human and "同一用例可关联多个场景" in human
    assert report_data["case_counts"]["functional"]["total"] == 2
    assert report_data["status"] == "FAIL"


def test_guide_contains_the_complete_current_generated_example(report_data):
    """Check the normative Markdown example against known synthetic inputs, without embedded JSON."""
    guide = Path(__file__).parents[2] / "src/toffee_ut/guide_doc/ut_results.md"
    example = guide.read_text().split(SUMMARY_START, 1)[1].split(SUMMARY_END, 1)[0]
    capture = {"unit": "unicode_characters", "retention": "head",
               "limits": {"section_chars": 6000, "phase_chars": 12000, "sections": 12},
               "sections": [{"name": "Captured stdout call", "text": "runtime note\n", "original_chars": 13,
                             "retained_chars": 13, "truncated": False}], "omitted_sections": 0, "omitted_chars": 0}
    next(iter(report_data["case_details"].values()))["phases"]["call"]["captured_diagnostics"] = capture
    assert SUMMARY_START + example + SUMMARY_END == render_summary(report_data)


def test_runtime_captured_diagnostics_remain_literal_text_not_comparison_proof(report_data):
    """Captured messages are labeled evidence-limited text, not parsed checker or seed results."""
    payload = '</pre></details><script>unsafe</script>\n```\n# not a heading\n| expected | actual |\n' + SUMMARY_START
    capture = {"unit": "unicode_characters", "retention": "head",
               "limits": {"section_chars": 6000, "phase_chars": 12000, "sections": 12},
               "sections": [{"name": "Captured stdout call", "text": payload,
                             "original_chars": len(payload) + 10, "retained_chars": len(payload), "truncated": True}],
               "omitted_sections": 2, "omitted_chars": 30}
    next(iter(report_data["case_details"].values()))["phases"]["call"]["captured_diagnostics"] = capture
    before = deepcopy(report_data)
    text = render_summary(report_data)
    human = text
    assert "运行时采集诊断，不构成独立证明" in human
    assert "Captured stdout call" in human and "&lt;script&gt;" in human and "&#96;&#96;&#96;" in human
    assert "<script>" not in human and text.count(SUMMARY_START) == text.count(SUMMARY_END) == 1
    assert "\n# not a heading" not in human and "&#35; not a heading" in human
    assert f"保留/原始字符数：{len(payload)}/{len(payload) + 10}" in human and "采集时截断：true" in human
    assert "省略片段数：2" in human and "省略字符数：30" in human
    assert "采集消息不会被解析为比较、完成状态或有效种子证据" in human
    assert report_data == before and render_summary(report_data) == text
    assert json.loads(machine_summary(report_data)) == before


def test_case_without_capture_does_not_gain_runtime_diagnostic_claims(report_data):
    """Optional absence neither breaks older cases nor implies empty output or functional checking."""
    human = render_summary(report_data)
    assert "**call — runtime captured diagnostics" not in human
    assert "回执未证明实际生效的原生种子" in human and "实现状态" in human


def test_many_zero_points_and_long_diagnostics_are_indexed_not_inlined(report_data):
    """README size follows cases/metrics, not native bit width or retained diagnostic length."""
    rows = [{"line": 9, "source": "Block.sv", "point": f"wire_bit_{bit}", "count": 0} for bit in range(8192)]
    report_data["native_coverage"]["toggle"].update(state="collected", found=8193, hit=1,
                                                   coverage=100/8193, uncovered=rows)
    report_data["native_coverage"]["artifacts"] = ["/work/ut_project/results/synthetic/native/coverage.dat"]
    case = next(iter(report_data["case_details"].values()))
    case["phases"]["call"].update(outcome="failed", failure="x" * 5000 + "omitted middle" + "x" * 5000 + "diagnostic tail")
    text = render_summary(report_data)
    assert "| 翻转覆盖 | collected | 1 / 8193 | 8192 | 0.01% |" in text
    assert "(../results/synthetic/native/coverage.dat)" in text
    assert "(see cases.json)" in text and "(../results/synthetic/cases.json)" in text
    assert "diagnostic tail" in text
    for raw in ("omitted middle", "wire_bit_", '"case_details"', "```json"):
        assert raw not in text
    machine = json.loads(machine_summary(report_data))
    assert machine == report_data and len(text.encode()) < len(machine_summary(report_data)) // 20
