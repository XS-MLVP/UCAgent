"""Exercise model publication, RTL evidence and application-specific guides."""

import json
import re
import shutil
from pathlib import Path

import pytest
from conftest import DVSPEC_MODEL as MODEL
from dvspec.model_views import coverage_view
from dvspec.model_yaml import dump_model, load_yaml_record
from dvspec.verification_model import Coverpoint, Cross, parse_model
from rtl2spec.generic_evidence import generate_generic, record_generic_related_sources
from rtl2spec.knowledge_mapping import inspect_candidates
from rtl2spec.model_workflow import candidate_groups, candidate_preview, coverage_candidates, output_families, run_model
from rtl2spec.plugin import get_plugin
from rtl2spec.tools import RTL2SpecCommand

from ucagent.util.markdown import markdown_heading_spacing_errors

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/GenericBlock"


@pytest.fixture
def capture(tmp_path):
    inputs = tmp_path / "inputs/GenericBlock"
    inputs.mkdir(parents=True)
    for name in ("rtl2spec.json", "GenericBlock.sv"):
        shutil.copyfile(EXAMPLE / name, inputs / name)
    generate_generic(tmp_path, "GenericBlock", "Generic")
    shutil.copyfile(MODEL, tmp_path / "outputs" / MODEL.name)

    def run(action):
        return run_model(
            tmp_path, "GenericBlock", "Generic", "outputs", generic=True, action=action, preview=True
        )

    return run


def test_guide_and_linked_example_are_exact_projections(capture, tmp_path):
    guide = (get_plugin().root / "guide_doc/verification_model.md").read_text()
    assert guide.split("```yaml\n")[1].split("```")[0] == MODEL.read_text()
    assert not capture("check")["ok"]
    result = capture("render")
    assert result["ok"], result
    assert capture("check")["ok"]
    folder = tmp_path / "outputs"
    raw = MODEL.read_text().splitlines()
    for file in result["views"]:
        content = (folder / file).read_text()
        assert content == (MODEL.parent / file).read_text()
        assert not markdown_heading_spacing_errors(content)
        assert not re.search(r"\b(?:FG|FC|CK)-", content)
        for target, anchor in re.findall(r"\]\(([^#)]*)#([^)]+)\)", content):
            if target == MODEL.name:
                line = raw[int(anchor[1:]) - 1]
                assert ":" in line
            else:
                assert (folder / (target or file)).read_text().count(
                    f'id="{anchor}"'
                ) == 1
    trace = (folder / "GenericBlock_trace.md").read_text()
    for key, number in re.findall(
        r"\[([^]]+)\]\(GenericBlock_model.yaml#L(\d+)\)", trace
    ):
        field = (
            key.split(".")[-1].replace("clock-reset", "clock_reset").replace(r"\_", "_")
        )
        assert f"{field}:" in raw[int(number) - 1]


def test_matrix_and_unresolved_feature_can_track_open_questions_without_planning(
    capture, tmp_path
):
    folder = tmp_path / "outputs"
    path = folder / MODEL.name
    data = load_yaml_record(path.read_text())
    data["issues"]["OPEN-DEBUG"] = {
        "question": "调试模式下写入是否例外？",
        "impact": "未决",
        "resolve": "补规格",
        "sources": ["SRC-WRITE"],
    }
    data["behaviors"]["BEH-CLEAR"]["ports"].remove("clock")
    data["issues"]["OPEN-DEBUG"]["ports"] = ["clock"]
    data["issues"]["OPEN-DEBUG"]["sources"].append("SRC-RESET")
    data["features"]["FEAT-DEBUG"] = {
        "title": "调试",
        "flow": "用法待确认",
        "summary": "需核实调试模式",
        "highlights": [],
        "issues": ["OPEN-DEBUG"],
    }
    data["scenarios"]["SCN-DEBUG"] = {
        "title": "调试写入",
        "given": "进入调试模式",
        "steps": ["尝试写入"],
    }
    data["scenario_reviews"].append(
        {
            "behavior": "BEH-LOAD",
            "scenario": "SCN-DEBUG",
            "decision": "unknown",
            "issue": "OPEN-DEBUG",
            "basis": "调试写入的约束未说明。",
        }
    )
    path.write_text(dump_model(data))
    assert capture("render")["ok"]
    plan = (folder / "GenericBlock_verification_plan_zh.md").read_text()
    matrix, targets = plan.split('id="targets"')
    assert "功能待确认：[OPEN-DEBUG]" in matrix
    assert "待确认：[调试写入的约束未说明。]" in matrix
    assert "(#SCN-DEBUG)" not in targets.split("## 场景")[0]
    assert "涉及端口：[clock]" in targets
    del data["issues"]["OPEN-DEBUG"]["sources"]
    with pytest.raises(ValueError, match="端口用途待确认"):
        parse_model(dump_model(data))


def test_live_scope_audits_rtl_even_when_candidates_have_separate_sources(
    capture, tmp_path
):
    report = capture("init")
    assert report["scope"]["first_drive_lines"] == [13, 15]
    path = tmp_path / "outputs" / MODEL.name
    data = load_yaml_record(path.read_text())
    data["sources"]["SRC-CANDIDATE"] = {
        **data["sources"]["SRC-WRITE"],
        "ranges": [[15, 15]],
    }
    data["sources"]["SRC-WRITE"]["ranges"] = [[8, 9], [11, 14]]
    for review in data["reviews"]:
        review["sources"].append("SRC-CANDIDATE")
    path.write_text(dump_model(data))
    result = capture("validate")
    assert not result["ok"] and "顶层赋值或连接未盘点" in result["error"]
    assert "sv:15" in result["error"]
    data["behaviors"]["BEH-LOAD"]["sources"].append("SRC-CANDIDATE")
    path.write_text(dump_model(data))
    assert capture("validate")["ok"]


def test_inventory_maps_unmatched_top_logic_back_to_original_compilation_unit(tmp_path):
    inputs = tmp_path / "inputs/GenericBlock"
    inputs.mkdir(parents=True)
    (inputs / "Other.sv").write_text("module Other;\nwire flag = 1'b0;\nendmodule\n")
    config = json.loads((EXAMPLE / "rtl2spec.json").read_text())
    config["files"].insert(0, "Other.sv")
    (inputs / "rtl2spec.json").write_text(json.dumps(config))
    rtl = (EXAMPLE / "GenericBlock.sv").read_text()
    (inputs / "GenericBlock.sv").write_text(
        rtl.replace("endmodule", "wire debug_copy = enable;\nendmodule")
    )
    generate_generic(tmp_path, "GenericBlock", "Generic")
    folder = tmp_path / "outputs"
    manifest = json.loads((folder / "evidence/manifest.json").read_text())
    data = load_yaml_record(MODEL.read_text())
    data.update(baseline=manifest["source_baseline"], rtl_sha256=manifest["rtl_sha256"])
    for source in data["sources"].values():
        source["sha256"] = manifest["rtl_sha256"]

    def validate():
        (folder / MODEL.name).write_text(dump_model(data))
        return run_model(
            tmp_path,
            "GenericBlock",
            "Generic",
            "outputs",
            generic=True,
            action="validate",
        )

    result = validate()
    assert not result["ok"] and "GenericBlock.sv:17" in result["error"], result
    assert "GenericBlock.preprocessed.sv:20" in result["error"]
    data["sources"]["SRC-DEBUG"] = {
        **data["sources"]["SRC-WRITE"],
        "ranges": [[17, 17]],
        "basis": "使能信号的内部副本，没有消费端。",
    }
    data["scope_exclusions"].append(
        {"sources": ["SRC-DEBUG"], "reason": "调试副本没有扇出，不影响模块行为。"}
    )
    assert validate()["ok"]


def test_counted_cross_bin_may_add_a_verified_source(capture, tmp_path):
    path = tmp_path / "outputs" / MODEL.name
    data = load_yaml_record(path.read_text())
    source = data["sources"]["SRC-PRIORITY"] = {
        **data["sources"]["SRC-RESET"],
        "ranges": [[12, 14]],
    }
    slot = data["crosses"]["CROSS-CMD"]["bins"]["both"]
    slot["sources"] = ["SRC-PRIORITY"]
    path.write_text(dump_model(data))
    assert capture("validate")["ok"]
    source["ranges"] = [[999, 999]]
    path.write_text(dump_model(data))
    result = capture("validate")
    assert not result["ok"] and "SRC-PRIORITY: 引用了第 999 行" in result["error"]
    source.update(kind="reference", path="notes.md")
    with pytest.raises(ValueError, match="CROSS-CMD.both: 背景资料"):
        parse_model(dump_model(data))
    slot["sources"] = ["SRC-MISSING"]
    with pytest.raises(ValueError, match="CROSS-CMD.both: 未定义 SRC-MISSING"):
        parse_model(dump_model(data))
    slot["reason"] = "不能用计数档表示排除"
    with pytest.raises(ValueError, match="不填排除理由 reason"):
        parse_model(dump_model(data))


@pytest.mark.parametrize("copy", [False, True])
def test_same_location_cannot_be_renamed_for_another_conclusion(
    copy, capture, tmp_path
):
    path = tmp_path / "outputs" / MODEL.name
    data = load_yaml_record(path.read_text())
    source = data["sources"]["SRC-WRITE"]
    if copy:
        source["path"] = "outputs/evidence/GenericBlock.sv"
        path.write_text(dump_model(data))
        assert capture("validate")["ok"]
    data["sources"]["SRC-HOLD"] = {
        **source,
        "path": "inputs/GenericBlock/GenericBlock.sv",
        "basis": "禁止写入时没有赋值。",
    }
    data["behaviors"]["BEH-HOLD"]["sources"] = ["SRC-HOLD"]
    path.write_text(dump_model(data))
    result = capture("render")
    assert not result["ok"] and "SRC-HOLD 与 SRC-WRITE" in result["error"]
    assert "复用 SRC-WRITE" in result["error"]


def test_only_unedited_views_are_replaceable(capture, tmp_path):
    folder = tmp_path / "outputs"
    path = folder / MODEL.name
    result = capture("render")
    design, plan, trace = [folder / name for name in result["views"]]
    prior = design.read_bytes(), trace.read_bytes()
    path.write_text(path.read_text().replace("保存本拍输入的新值", "保存新值"))
    assert not capture("check")["ok"]
    plan.rename(folder / "saved.md")
    plan.write_text("请保留")
    result = capture("render")
    assert not result["ok"] and "拒绝覆盖" in result["error"]
    assert plan.read_text() == "请保留"
    assert (design.read_bytes(), trace.read_bytes()) == prior
    plan.rename(folder / "edited.md")
    assert capture("render")["ok"] and capture("check")["ok"]
    assert "保存新值" in design.read_text() and "保存新值" in plan.read_text()
    assert capture("init")["ok"] and "保存新值" in path.read_text()
    (tmp_path / "inputs/GenericBlock/GenericBlock.sv").write_text(
        "module other; endmodule"
    )
    assert not capture("check")["ok"]


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "wrong_version",
        "missing_combination",
        "wrong_type",
        "wrong_parent",
        "bad_method_name",
        "unused_method",
        "extra_behavior",
        "extra_checks",
        "extra_review_behavior",
        "missing_bin",
        "orphan",
        "empty",
        "unknown",
        "wrong_ports",
        "wrong_width",
        "stale",
        "wrong_file",
        "wrong_digest",
        "spec",
        "range",
        "duplicate_row",
        "no_scenario",
        "duplicate_highlight",
        "unknown_highlight",
        "wrong_feature",
        "missing_group",
    ],
)
def test_invalid_model_does_not_publish(change, capture, tmp_path):
    path = tmp_path / "outputs" / MODEL.name
    data = load_yaml_record(path.read_text())
    rows = data["testpoints"]["TP-RESET"]["bindings"]
    source = data["sources"]["SRC-WRITE"]
    if change == "wrong_type":
        rows[0]["check"] = "BEH-CLEAR"
    elif change == "wrong_parent":
        rows[0]["check"] = "BEH-LOAD.zero"
    elif change == "bad_method_name":
        checks = data["behaviors"]["BEH-CLEAR"]["checks"]
        checks["bad.name"] = checks.pop("zero")
    elif change == "unused_method":
        checks = data["behaviors"]["BEH-CLEAR"]["checks"]
        checks["unused"] = checks["zero"]
    elif change == "extra_behavior":
        data["behaviors"]["BEH-CLEAR"]["checks"]["zero"]["behavior"] = "BEH-HOLD"
    elif change == "extra_checks":
        data["checks"] = {}
    elif change == "extra_review_behavior":
        data["reviews"][0]["plans"][0]["behavior"] = "BEH-LOAD"
    elif change == "wrong_version":
        data["version"] = 8
    elif change == "missing_combination":
        del data["crosses"]["CROSS-CMD"]["bins"]["reset"]
    elif change == "missing_bin":
        rows[0]["bins"] = ["CROSS-CMD.missing"]
    elif change == "orphan":
        del rows[0]
    elif change == "empty":
        data["behaviors"]["BEH-LOAD"]["expect"] = "  "
    elif change == "unknown":
        data["result"] = "pass"
    elif change == "wrong_ports":
        del data["ports"]["reset"]
    elif change == "wrong_width":
        data["ports"]["data_in"]["shape"] = "I/8"
    elif change == "stale":
        data["baseline"] = "0" * 64
    elif change == "wrong_file":
        source["path"] = "../escape.sv"
    elif change == "wrong_digest":
        source["sha256"] = "0" * 64
    elif change == "spec":
        source["kind"] = "spec"
    elif change == "range":
        source["ranges"] = [[15, 15], [99, 99]]
    elif change == "duplicate_row":
        rows.append(rows[0])
    elif change == "no_scenario":
        del rows[0]["scenario"]
    elif change == "duplicate_highlight":
        data["features"]["FEAT-UPDATE"]["highlights"].append("BEH-HOLD")
    elif change == "unknown_highlight":
        data["features"]["FEAT-UPDATE"]["highlights"] = ["BEH-MISSING"]
    elif change == "wrong_feature":
        data["features"]["FEAT-OTHER"] = data["features"]["FEAT-UPDATE"]
    elif change == "missing_group":
        del data["connections"]["数据通路"]
    path.write_text(
        dump_model(data)
        if change != "duplicate"
        else "version: 10\n" + dump_model(data)
    )
    result = capture("render")
    assert not result["ok"] and result["error_code"] and result["next_action"]
    assert not list(path.parent.glob("*.md"))


def test_candidates_follow_direct_writes_not_names_or_fifo(capture, tmp_path):
    path = tmp_path / "outputs" / MODEL.name
    filled = path.read_bytes()
    report = capture("init")
    assert path.read_bytes() == filled
    assert report["candidate_count"] == 4
    assert {item["pair"] for item in report["candidates"]} == {
        item["pair"] for item in load_yaml_record(filled.decode())["reviews"]
    }
    assert all(
        item["confirm"] and item["fault"] and item["sample"] and item["coverage"]
        for item in report["candidates"]
    )
    points = report["coverage_candidates"]
    assert [(item["expression"], item["shape"]) for item in points] == [
        ("reset", "I/1"),
        ("enable", "I/1"),
        ("data_in", "I/32"),
    ]
    for point in points:
        assert point["sample"] == "每个 clock 上升沿"
        assert point["questions"] == [
            {"subject": item["subject"], "pair": item["pair"]}
            for item in report["candidates"]
        ]
    first = report["candidates"][0]
    assert first["original"] == {
        "path": "inputs/GenericBlock/GenericBlock.sv",
        "line": 15,
    }
    assert (
        first["subject"] == "data_out" and first["pair"] == "register_load.back_to_back"
    )
    path.unlink()
    assert capture("init")["ok"]
    skeleton = load_yaml_record(path.read_text())
    assert [item["pair"] for item in skeleton["reviews"]] == [
        item["pair"] for item in report["candidates"]
    ]
    assert not skeleton["testpoints"] and not skeleton["behaviors"]
    assert not skeleton["coverpoints"] and not skeleton["crosses"]
    assert not capture("validate")["ok"]
    ports = [
        {"name": key, "direction": "output" if key == "result" else "input", "width": 1}
        for key in ("clock", "busy", "reset", "irq", "result")
    ]
    header = "module Block(input clock, busy, reset, irq, output logic result); "
    for statement in [
        "assign result = reset && busy;",
        "always_comb if (busy) result = irq; else result = reset;",
        "always_ff @(posedge clock) if (busy && reset) result <= irq;",
    ]:
        candidates, extraction = inspect_candidates(header + statement + " endmodule", "Block", ports)
        assert candidates == [] and extraction["status"] == "no_match"
    text = header + "always_ff @(posedge clock) if (busy) result <= irq; endmodule"
    candidates, extraction = inspect_candidates(text, "Block", ports)
    assert extraction["status"] == "matched"
    assert {item["pair"] for item in candidates} == {
        "register_load.back_to_back",
        "register_hold.unselected_change",
    }


def test_mux_candidates_separate_internal_operands_from_sampled_ports():
    ports = [dict(name=name, direction='output' if name == 'result' else 'input', width=width)
             for name, width in [('select_i', 1), ('data_i', 8), ('result', 8)]]
    header = 'module Block(input select_i, input [7:0] data_i, output [7:0] result); wire [7:0] alt; '
    statement = 'assign result = select_i ? data_i : alt;'
    candidates, extraction = inspect_candidates(header + statement + ' endmodule', 'Block', ports)
    assert extraction['status'] == 'matched' and len(candidates) == 1
    assert candidates[0]['pair'] == 'mux_select.boundary' and candidates[0]['clock'] is None
    assert candidates[0]['branches'] == ['data_i', 'alt']
    points = coverage_candidates(candidate_preview(candidates), ports)
    assert [item['expression'] for item in points] == ['select_i', 'data_i']
    assert all(item['sample'] == '组合逻辑稳定后' for item in points)
    for invalid in (statement * 2, statement.replace('alt', '0'), statement.replace('alt', 'data_i'),
                    statement.replace('alt', 'result'), statement.replace('alt', 'select_i ? alt : data_i'),
                    statement.replace('select_i ? data_i', 'data_i ? select_i')):
        assert inspect_candidates(header + invalid + ' endmodule', 'Block', ports)[0] == []


def test_mux_groups_preserve_both_branches_beyond_preview():
    fields = [(receiver, index) for receiver, count in [('ftq', 9), ('issue', 6)] for index in range(count)]
    names = [f'{receiver}_bits_{index}' for receiver, index in fields]
    ports = [{'name': name, 'direction': 'output', 'width': 1} for name in names]
    body = '\n'.join(f'assign {name} = select_{receiver} ? a_{index} : b_{index};'
                     for name, (receiver, index) in zip(names, fields))
    candidates, _ = inspect_candidates(f'module Block(output {", ".join(names)});\n{body}\nendmodule', 'Block', ports)
    groups = candidate_groups(candidates)
    assert len(candidate_preview(candidates)) == 10
    assert [(group['receiver'], len(group['fields'])) for group in groups] == [('ftq', 9), ('issue', 6)]
    assert groups[-1]['fields'][-1] == {'subject': names[-1], 'line': 16, 'branches': ['a_5', 'b_5']}
    points = coverage_candidates(candidates, ports)
    assert [len(point['questions']) for point in points] == [9, 6]
    assert all(point['shape'] is None and point['confirm'] for point in points)


def test_failed_or_partial_extraction_is_not_no_match(monkeypatch):
    _, failure = inspect_candidates('`ifdef SKIP\n`endif', 'Block', [])
    assert failure['status'] == 'failed' and failure['candidate_count'] is None
    assert failure['assignment_count'] is None and failure['reason']

    def unsupported(*args):
        raise ValueError('unsupported expression')

    monkeypatch.setattr('rtl2spec.knowledge_mapping.update_patterns', unsupported)
    _, partial = inspect_candidates('module Block(output result); assign result = 1; endmodule',
                                    'Block', [dict(name='result', direction='output', width=1)])
    assert partial['status'] == 'partial' and partial['first_skipped'] == ['result']


def test_family_audit_detects_an_unchecked_lane_without_counting_inputs():
    data = load_yaml_record(MODEL.read_text())
    for lane in range(3):
        port = f'io_pc_{lane}_target'
        data['ports'][port] = dict(data['ports']['data_out'])
        data['behaviors']['BEH-LOAD']['ports'].append(port)
    ports = [dict(name=name, direction='output', width=32) for name in data['ports'] if name.startswith('io_')]
    ports += [dict(name=f'req_{lane}', direction='input', width=32) for lane in range(3)]
    assert output_families(ports)['count'] == 1
    data['behaviors']['BEH-LOAD']['checks']['input']['checked_ports'].append('io_pc_0_target')
    summary = output_families(ports, parse_model(dump_model(data)))
    assert summary['examples'][0]['examples'] == ['io_pc_1_target', 'io_pc_2_target']
    assert summary['examples'][0]['unchecked'] == 2


def test_model_init_derives_review_questions_from_assignments(tmp_path):
    inputs = tmp_path / "inputs/Clues"
    inputs.mkdir(parents=True)
    (inputs / "Clues.sv").write_text("""module Clues(
  input logic clk, clear, fire, available, offer,
  input logic [7:0] data, other,
  output logic ready,
  output logic [7:0] held, count, state, choice, unrelated
);
assign ready = available;
always_ff @(posedge clk) begin
  if (clear) held <= '0;
  else if (ready && offer) held <= data;
  if (fire) count <= count + 8'd1;
  if (state == 8'd1) state <= 8'd2;
  if (fire) choice <= other;
  else if (offer) choice <= data;
  if (offer && available) unrelated <= data;
end
endmodule
""")
    generate_generic(tmp_path, "Clues", "Generic")
    report = run_model(
        tmp_path, "Clues", "Generic", "outputs", generic=True, action="init"
    )
    assert report["ok"], report
    candidates = {
        (item["subject"], item["pair"]): item["original"]["line"]
        for item in report["candidates"]
    }
    assert candidates == {
        ("held", "sink_transfer.back_to_back"): 10,
        ("held", "sink_transfer.wait_resume"): 10,
        ("count", "counter_step.boundary"): 11,
        ("state", "state_next.state_edge"): 12,
        ("choice", "register_load.back_to_back"): 14,
        ("choice", "register_hold.unselected_change"): 14,
        ("choice", "update_priority.simultaneous"): 14,
    }
    points = {item["expression"]: item for item in report["coverage_candidates"]}
    assert set(points) == {"clear", "ready", "offer", "data", "count", "fire", "state"}
    assert points["state"]["shape"] == "O/8"
    assert {item["subject"] for item in points["offer"]["questions"]} == {
        "held",
        "choice",
    }
    skeleton = load_yaml_record((tmp_path / "outputs/Clues_model.yaml").read_text())
    assert len(skeleton["reviews"]) == len(candidates)
    assert all(review["decision"] == "unknown" for review in skeleton["reviews"])
    assert not skeleton["behaviors"] and not skeleton["testpoints"]


@pytest.mark.parametrize(
    "change,diagnostic",
    [
        ("skip", "reviews 缺少"),
        ("duplicate", "重复"),
        ("invent", "未知"),
        ("wrong_line", "sources 需覆盖"),
        ("wrong_row", "同一目标"),
        ("no_issue", "unknown"),
        ("two_answers", "applicable"),
        ("unrelated", "ports 必须包含"),
        ("missing_output", "checked_ports"),
        ("wrong_method", "checked_ports"),
    ],
)
def test_candidate_reviews_cannot_disappear_or_claim_an_unrelated_row(
    change, diagnostic, capture, tmp_path
):
    path = tmp_path / "outputs" / MODEL.name
    data = load_yaml_record(path.read_text())
    review = data["reviews"][0]
    if change == "skip":
        data.pop("reviews")
    elif change == "duplicate":
        data["reviews"].append(review)
    elif change == "invent":
        review["pair"] = "register_hold.back_to_back"
    elif change == "wrong_line":
        data["sources"]["SRC-WRITE"]["ranges"] = [[11, 14], [16, 16]]
    elif change == "wrong_row":
        review["plans"][0]["scenario"] = "SCN-HOLD"
    elif change == "no_issue":
        review.pop("plans")
        review["decision"] = "unknown"
    elif change == "two_answers":
        review["decision"] = "excluded"
    elif change == "missing_output":
        del data['behaviors']['BEH-LOAD']['checks']['input']['checked_ports']
    elif change == "wrong_method":
        methods = data['behaviors']['BEH-LOAD']['checks']
        methods['another'] = {**methods['input'], 'checked_ports': []}
        rows = data['testpoints']['TP-UPDATE']['bindings']
        rows.append({**rows[0], 'check': 'BEH-LOAD.another'})
        review['plans'][0]['check'] = 'BEH-LOAD.another'
    elif change == "unrelated":
        data["behaviors"]["BEH-LOAD"]["ports"].remove("data_out")
        del data["behaviors"]["BEH-LOAD"]["checks"]["input"]["checked_ports"]
    path.write_text(dump_model(data))
    result = capture("render")
    assert not result["ok"] and diagnostic in result["error"], result
    assert not list(path.parent.glob("*.md"))


def test_investigation_and_coverage_gap_do_not_invent_obligations(capture, tmp_path):
    path = tmp_path / "outputs" / MODEL.name
    data = load_yaml_record(path.read_text())
    data["scenarios"]["SCN-PROBE"] = {
        "title": "调查首次写入",
        "given": "复位解除",
        "steps": ["第一拍送入非零值。"],
    }
    data["issues"]["OPEN-FIRST"] = {
        "kind": "unspecified",
        "sources": ["SRC-WRITE"],
        "question": "首拍是否允许写入？",
        "impact": "不能确认首次合法写入时刻",
        "resolve": "补充接口时序约束",
        "scenario": "SCN-PROBE",
        "observe": "在首次上升沿后记录输出变化",
    }
    data["issues"]["OPEN-SAMPLE"] = {
        "question": "首次写入从何时起算？",
        "impact": "统计窗口未定",
        "resolve": "确认起算沿",
    }
    data["issues"]["OPEN-DATA"] = {
        "question": "是否按首拍数据的最高位分档？",
        "impact": "数据范围待定",
        "resolve": "确认是否需要两档",
    }
    row = data["testpoints"]["TP-RESET"]["bindings"][-1]
    row["coverage_issues"] = ["OPEN-SAMPLE", "OPEN-DATA"]
    data["reviews"][-1]["plans"][0]["coverage_issues"] = ["OPEN-SAMPLE"]
    review = data["reviews"][0]
    review.pop("plans")
    review.update(
        decision="unknown", issue="OPEN-FIRST", basis="需先核实首次写入的合法条件。"
    )
    data["reviews"].append(
        {
            "subject": "data_out",
            "pair": "fifo_reset.after_reset",
            "decision": "excluded",
            "sources": ["SRC-WRITE"],
            "basis": "单个寄存器，没有队列。",
        }
    )
    path.write_text(dump_model(data))
    result = capture("render")
    assert result["ok"] and capture("check")["ok"], result
    plan = (path.parent / result["views"][1]).read_text()
    assert "单个寄存器，没有队列" in plan
    pending = "统计条件待定：[OPEN-SAMPLE](#OPEN-SAMPLE)、[OPEN-DATA](#OPEN-DATA)"
    assert plan.count(f"(#CP-SEQUENCE.first)；{pending}") == 2
    reviews = plan.split("## 附录：候选评审")[1]
    assert "(#OPEN-SAMPLE)" in reviews and "(#OPEN-DATA)" not in reviews
    for key in row["coverage_issues"]:
        question = plan.split(f"### {key}\n")[1].split('<a id="')[0]
        assert "TP-RESET" in question and "TP-UPDATE" not in question
    investigation = plan.split('id="SCN-PROBE"')[1].split("## 正确性检查")[0]
    assert "仅调查，不判对错" in investigation and "BEH-" not in investigation
    assert "实现路径缺少规格说明" in plan and "[调查首次写入](#SCN-PROBE)" in plan
    assert "#OPEN-FIRST" in (path.parent / result["views"][2]).read_text()
    design = (path.parent / result["views"][0]).read_text()
    assert "首拍是否允许写入" in design and "首次写入从何时起算" not in design
    assert "是否按首拍数据的最高位分档" not in design
    issue = data["issues"]["OPEN-FIRST"]
    issue["scenario"] = "SCN-PAIR"
    with pytest.raises(ValueError, match="调查场景"):
        parse_model(dump_model(data))
    issue["scenario"] = "SCN-PROBE"
    issue.pop("observe")
    with pytest.raises(ValueError, match="observe"):
        parse_model(dump_model(data))


def test_documented_bin_examples_match_the_coverage_tables():
    guide = (get_plugin().root / "guide_doc/verification_model.md").read_text()
    example = guide.split('<a id="bin-examples"></a>')[1].split("```yaml\n")[1]
    data = load_yaml_record(example.split("```")[0])
    points = {
        name: Coverpoint.model_validate(point)
        for name, point in data["coverpoints"].items()
    }
    cross = Cross.model_validate(data["crosses"]["CROSS-ACCESS"])
    cross.validate_combinations("CROSS-ACCESS", points)
    records = {**points, "CROSS-ACCESS": cross}
    slots = {
        f"{name}.{key}": slot
        for name, record in records.items()
        for key, slot in record.bins.items()
    }
    tables = "\n".join(
        line
        for name, record in records.items()
        for line in coverage_view(name, record, points, slots, "trace.md", str)
    )
    assert "| 覆盖分档 | 分档类型 | 命中条件 | 计划要求 | 目标 |" in tables
    assert "| 精确值（Value） | 7 |" in tables
    assert "| 范围（Range） | 1 至 5（含两端） |" in tables
    assert "| 集合（Set） | {0, 6} |" in tables
    assert "| 通配（Wildcard） | `00?`" in tables
    assert "| 兜底（Default） | 未匹配其他单次采样分档的值 | 非法" in tables
    assert "| Range → Set | 1 至 5（含两端） → {0, 6} | — |" in tables
    assert "[读](#CP-OP.read) × [受限区](#CP-REGION.restricted) 或 " in tables


def test_model_actions_honor_write_policy_and_symlinks(capture, tmp_path):
    tool = RTL2SpecCommand(
        workspace=str(tmp_path),
        write_dirs=["outputs"],
        un_write_dirs=["outputs/*trace.md"],
    )
    assert (
        tool._run("generic_model_render", "GenericBlock", config="Generic")[
            "error_code"
        ]
        == "WRITE_POLICY_DENIED"
    )
    (tmp_path / "outputs/GenericBlock_trace.md").symlink_to(
        tmp_path / "inputs/GenericBlock/GenericBlock.sv"
    )
    result = capture("render")
    assert not result["ok"] and result["artifact"] == "outputs/GenericBlock_trace.md"
    result = run_model(
        tmp_path, "GenericBlock", "Generic", "../outside", generic=True, action="check"
    )
    assert not result["ok"] and result["next_action"]


@pytest.mark.parametrize("kind", ["spec", "standard", "reference"])
def test_registered_document_locators_and_evidence_roles(tmp_path, kind):
    inputs = tmp_path / "inputs/GenericBlock"
    inputs.mkdir(parents=True)
    for name in ("rtl2spec.json", "GenericBlock.sv"):
        shutil.copyfile(EXAMPLE / name, inputs / name)
    (inputs / "spec.md").write_text("4.2 复位优先级\n见表 2\n复位时输出清零。\n")
    generate_generic(tmp_path, "GenericBlock", "Generic")
    record_generic_related_sources(tmp_path, "GenericBlock", "Generic", ["spec.md"])
    folder = tmp_path / "outputs"
    manifest = json.loads((folder / "evidence/manifest.json").read_text())
    spec = manifest["related_sources"][0]
    data = load_yaml_record(MODEL.read_text())
    data["baseline"] = manifest["source_baseline"]
    data["sources"]["SRC-SPEC"] = {
        "kind": kind,
        "path": spec["path"],
        "sha256": spec["sha256"],
        "ranges": [[1, 1], [3, 3]],
        "locator": "4.2 复位优先级",
        "basis": "复位时输出清零。",
    }
    data["behaviors"]["BEH-CLEAR"]["sources"].append("SRC-SPEC")
    data["sources"]["SRC-INDEX"] = {
        "kind": "reference",
        "path": spec["path"],
        "sha256": spec["sha256"],
        "ranges": [[2, 2]],
        "basis": "表格索引",
    }
    data["scope_exclusions"] = [
        {"sources": ["SRC-INDEX"], "reason": "交叉引用，不含新要求"}
    ]

    def run(action="validate"):
        (folder / MODEL.name).write_text(dump_model(data))
        return run_model(
            tmp_path, "GenericBlock", "Generic", "outputs", generic=True, action=action, preview=True
        )

    exclusion = data["scope_exclusions"].pop()
    index_source = data["sources"].pop("SRC-INDEX")
    result = run()
    assert not result["ok"] and "spec.md:2" in result["error"]
    spec_source = data["sources"].pop("SRC-SPEC")
    data["behaviors"]["BEH-CLEAR"]["sources"].remove("SRC-SPEC")
    result = run()
    assert not result["ok"] and "spec.md:1" in result["error"]
    data["sources"].update({"SRC-SPEC": spec_source, "SRC-INDEX": index_source})
    data["behaviors"]["BEH-CLEAR"]["sources"].append("SRC-SPEC")
    data["scope_exclusions"].append(exclusion)
    result = run("render")
    assert result["ok"], result
    design = (folder / result["views"][0]).read_text()
    trace = (folder / "GenericBlock_trace.md").read_text()
    assert "spec.md：1、3（4.2 复位优先级）" in trace
    assert "范围排除" in trace
    if kind == "reference":
        assert "尚未用独立规格确认" in design
        refs = data["behaviors"]["BEH-CLEAR"]["sources"]
        refs.remove("SRC-RESET")
        assert "背景资料不能单独" in run()["error"]
        refs.append("SRC-RESET")
    else:
        assert design.count("仅由实现推导") == 2 and "尚未用独立规格确认" not in design
    document = data["sources"]["SRC-SPEC"]
    document["locator"] = "表 2"
    assert "找不到 locator" in run()["error"]
    document["kind"] = "implementation"
    assert "locator 仅用于文字资料" in run()["error"]
    document.pop("locator")
    result = run()
    assert not result["ok"] and "实现源码" in result["error"]


@pytest.mark.parametrize("kind", ["generic", "xiangshan"])
@pytest.mark.parametrize("enabled", [False, True])
def test_model_stage_is_mandatory(kind, enabled, tmp_path):
    from ucagent.util.config import get_config

    name = kind + "-design-document" + ("-fmagent" if enabled else "")
    workflow = next(item for item in get_plugin().workflows if item.name == name)
    cfg = get_config(None, [], str(tmp_path), workflow_config_file=str(workflow.config_file))
    stages = list(cfg.stage)[int(enabled):]
    assert [item.name for item in stages[1:]] == [
        "author_verification_model", "draft_design_document", "review_source_semantics", "validate_and_finalize"
    ]
    stage = stages[1]
    assert stage.checker[-1].clss == "RTL2SpecModelChecker"
    assert "guide_doc/verification_model.md" in stage.reference_files
    for term in ("model_init", "model_render", "BEH.CHK", "CP.BIN", "CROSS.BIN", "scenario_reviews"):
        assert term in " ".join(stage.task)
    assert set(stage.output_files) <= set(stages[-1].output_files)
