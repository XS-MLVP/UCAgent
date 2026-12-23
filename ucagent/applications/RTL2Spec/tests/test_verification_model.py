"""Exercise the machine-first workflow, rendered navigation and live evidence gates."""

import json
import re
import shutil
from pathlib import Path

import pytest
from conftest import RTL
from ucagent.util.markdown import markdown_heading_spacing_errors

from rtl2spec.generic_evidence import generate_generic, record_generic_related_sources
from rtl2spec.knowledge import unique_keys
from rtl2spec.knowledge_mapping import write_candidates
from rtl2spec.model_views import coverage_view, render_views
from rtl2spec.model_workflow import run_model
from rtl2spec.plugin import get_plugin
from rtl2spec.tools import RTL2SpecCommand
from rtl2spec.verification_model import (
    Coverpoint,
    Cross,
    VerificationModel,
    parse_model,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/GenericBlock"
MODEL = EXAMPLE / "model/GenericBlock_model.json"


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
            tmp_path, "GenericBlock", "Generic", "outputs", generic=True, action=action
        )

    return run


def test_guide_and_linked_example_are_exact_projections(capture, tmp_path):
    guide = (get_plugin().root / "guide_doc/verification_model.md").read_text()
    assert guide.split("```json\n")[1].split("```")[0] == MODEL.read_text()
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
        r"\[([^]]+)\]\(GenericBlock_model.json#L(\d+)\)", trace
    ):
        field = (
            key.split(".")[-1].replace("clock-reset", "clock_reset").replace(r"\_", "_")
        )
        assert f'"{field}"' in raw[int(number) - 1]


def test_plan_example_matches_the_published_model():
    proposal = (ROOT / "docs/verification_organization_v2.md").read_text()
    example = proposal.split('<a id="example"></a>')[1].split('<a id="qa">')[0]
    data = json.loads(MODEL.read_text())
    definitions, table = example.split('<a id="reset-binding"></a>')
    for section in ("testpoints", "scenarios", "behaviors"):
        for name in data[section]:
            assert f"| `{name}`" in definitions
    for name, behavior in data["behaviors"].items():
        for method in behavior["checks"]:
            assert f"| `{name}.{method}` |" in definitions
    actual = [
        tuple(re.findall(r"`([^`]+)`", line.rsplit("|", 2)[0]))
        for line in table.splitlines()
        if line.startswith("| `TP-")
    ]
    expected = [
        (target, item["scenario"], item["check"], *item["bins"])
        for target, point in data["testpoints"].items()
        for item in point["bindings"]
    ]
    assert sorted(actual) == sorted(expected)


def test_feature_and_target_views_share_the_same_obligations():
    data = json.loads(MODEL.read_text())
    data["features"]["FEAT-UPDATE"]["highlights"] = []
    data["features"]["FEAT-REG"] = data["features"].pop("FEAT-REG")
    data["features"]["FEAT-UPDATE"]["title"] = "装入与保持"
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    model = parse_model(raw)
    assert model.feature_paths()["FEAT-UPDATE"] == "数据寄存器 / 装入与保持"
    views = render_views(model, raw)
    plan = views["GenericBlock_verification_plan_zh.md"]
    matrix, targets = plan.split('id="targets"')
    assert matrix.count("必查，已规划") == 4 and matrix.count("不适用：") == 1
    assert "未评审，不等于不适用" in matrix
    load = next(line for line in matrix.splitlines() if "(#SCN-PAIR)" in line)
    assert "(#TP-UPDATE)" in load and "(#TP-RESET)" in load
    assert "#BEH-HOLD)" in matrix
    reset = targets.split('id="TP-RESET"')[1].split("## 场景")[0]
    assert "(#FEAT-RESET)" in reset and "(#FEAT-UPDATE)" in reset
    assert "数据寄存器 / 装入与保持" in reset
    trace = views["GenericBlock_trace.md"]
    assert "(#FEAT-UPDATE) → [BEH-LOAD]" in trace
    assert "GenericBlock_verification_plan_zh.md#FEAT-UPDATE" in trace
    assert len(list(model.obligations())) == 5


def test_feature_depth_follows_parent_without_renaming_links():
    data = json.loads(MODEL.read_text())
    data["features"]["FEAT-REG"]["title"] = "寄存器 / 存储"
    data["features"]["FEAT-REG"] = data["features"].pop("FEAT-REG")
    for parent, depth in [("FEAT-REG", 2), ("FEAT-UPDATE", 3)]:
        data["features"]["FEAT-RESET"]["parent"] = parent
        raw = json.dumps(data, ensure_ascii=False, indent=2)
        views = render_views(parse_model(raw), raw)
        plan = views["GenericBlock_verification_plan_zh.md"]
        assert "[L1:FEAT-REG](GenericBlock_trace.md#FEAT-REG)" in plan
        assert f"[L{depth}:FEAT-RESET](GenericBlock_trace.md#FEAT-RESET)" in plan
        assert plan.count('id="FEAT-RESET"') == 1
        assert "(#FEAT-RESET)" in plan


def test_same_scenario_can_reuse_checks_from_different_behaviors():
    data = json.loads(MODEL.read_text())
    data["scenario_reviews"].append(
        {
            "behavior": "BEH-CLEAR",
            "scenario": "SCN-PAIR",
            "decision": "required",
            "basis": "复位后连写前先核对起始拍清零。",
        }
    )
    data["testpoints"]["TP-RESET"]["bindings"].append(
        {"scenario": "SCN-PAIR", "check": "BEH-CLEAR.zero"}
    )
    model = parse_model(json.dumps(data))
    rows = model.testpoints["TP-RESET"].bindings
    assert {row.scenario for row in rows if row.check == "BEH-CLEAR.zero"} == {
        "SCN-RESET",
        "SCN-BOTH",
        "SCN-PAIR",
    }
    assert {row.check for row in rows if row.scenario == "SCN-PAIR"} == {
        "BEH-CLEAR.zero",
        "BEH-LOAD.input",
    }


@pytest.mark.parametrize(
    "change,diagnostic",
    [
        ("cycle", "存在环"),
        ("orphan", "未定义父功能"),
        ("owner", "在 features 中补充"),
        ("empty", "末级功能"),
        ("no_source", "带来源的 OPEN"),
        ("other_highlight", "只能引用本功能"),
        ("binding", "extra_forbidden"),
        ("excluded_port", "端口已关联"),
        ("port", "端口未关联"),
        ("spec", "规格或标准未关联"),
    ],
)
def test_feature_inventory_requires_valid_ownership_and_dispositions(
    change, diagnostic
):
    data = json.loads(MODEL.read_text())
    features = data["features"]
    if change == "cycle":
        features["FEAT-REG"]["parent"] = "FEAT-RESET"
    elif change == "orphan":
        features["FEAT-RESET"]["parent"] = "FEAT-MISSING"
    elif change == "owner":
        features["FEAT-UPDATE"]["highlights"] = []
        data["behaviors"]["BEH-LOAD"]["feature"] = "FEAT-MISSING"
    elif change in {"empty", "no_source"}:
        features["FEAT-EXTRA"] = {**features["FEAT-REG"]}
        if change == "no_source":
            data["issues"]["OPEN-EXTRA"] = {
                "question": "是否有调试口？",
                "impact": "接口不明",
                "resolve": "查配置",
            }
            features["FEAT-EXTRA"]["issues"] = ["OPEN-EXTRA"]
    elif change == "other_highlight":
        features["FEAT-REG"]["highlights"] = ["BEH-LOAD"]
    elif change == "binding":
        data["testpoints"]["TP-RESET"]["bindings"][0]["feature"] = "FEAT-RESET"
    elif change == "excluded_port":
        data["scope_exclusions"].append(
            {"sources": ["SRC-WRITE"], "ports": ["enable"], "reason": "不用"}
        )
    elif change == "port":
        data["behaviors"]["BEH-CLEAR"]["ports"].remove("clock")
    elif change == "spec":
        data["sources"]["SRC-ONLY-CP"] = {
            "kind": "standard",
            "path": "protocol.md",
            "sha256": "d" * 64,
            "ranges": [[1, 2]],
            "basis": "标准要求",
        }
        data["coverpoints"]["CP-DATA"]["sources"].append("SRC-ONLY-CP")
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(data))


@pytest.mark.parametrize(
    "change,diagnostic",
    [
        ("missing", "BEH-CLEAR × SCN-RESET: 必查但缺少 Binding"),
        ("unreviewed", "已有 Binding 未评审"),
        ("excluded", "与已有 Binding 矛盾"),
        ("duplicate", "重复评审"),
        ("unknown", "必须引用 issue"),
        ("unrelated", "调查场景不一致"),
        ("undefined", "未定义 SCN-NEVER"),
    ],
)
def test_matrix_compares_independent_requirements_to_actual_bindings(
    change, diagnostic
):
    data = json.loads(MODEL.read_text())
    reviews = data["scenario_reviews"]
    if change == "missing":
        target = data["testpoints"]["TP-RESET"]
        target["bindings"].pop(0)
        data["testpoints"]["TP-FORMAL"] = {
            "method": "formal",
            "goal": "证明清零",
            "priority": "P0",
            "bindings": [{"check": "BEH-CLEAR.zero"}],
        }
    elif change == "unreviewed":
        reviews.pop(0)
    elif change == "excluded":
        reviews[0]["decision"] = "excluded"
    elif change == "duplicate":
        reviews.append({**reviews[0], "decision": "excluded"})
    elif change == "unknown":
        reviews[-1]["decision"] = "unknown"
    elif change == "unrelated":
        data["scenarios"]["SCN-PROBE"] = data["scenarios"]["SCN-HOLD"]
        data["issues"]["OPEN-PROBE"] = {
            "scenario": "SCN-PROBE",
            "observe": "data_out",
            "sources": ["SRC-WRITE"],
            "question": "何时更新？",
            "impact": "判据不明",
            "resolve": "核实",
        }
        reviews[-1].update(decision="unknown", issue="OPEN-PROBE")
    elif change == "undefined":
        reviews[-1]["scenario"] = "SCN-NEVER"
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(data))


def test_matrix_and_unresolved_feature_can_track_open_questions_without_planning(
    capture, tmp_path
):
    folder = tmp_path / "outputs"
    path = folder / MODEL.name
    data = json.loads(path.read_text())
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
    path.write_text(json.dumps(data))
    assert capture("render")["ok"]
    plan = (folder / "GenericBlock_verification_plan_zh.md").read_text()
    matrix, targets = plan.split('id="targets"')
    assert "功能待确认：[OPEN-DEBUG]" in matrix
    assert "待确认：[调试写入的约束未说明。]" in matrix
    assert "(#SCN-DEBUG)" not in targets.split("## 场景")[0]
    assert "涉及端口：[clock]" in targets
    del data["issues"]["OPEN-DEBUG"]["sources"]
    with pytest.raises(ValueError, match="端口用途待确认"):
        parse_model(json.dumps(data))


def test_live_scope_audits_rtl_even_when_candidates_have_separate_sources(
    capture, tmp_path
):
    report = capture("init")
    assert report["scope"]["first_drive_lines"] == [13, 15]
    path = tmp_path / "outputs" / MODEL.name
    data = json.loads(path.read_text())
    data["sources"]["SRC-CANDIDATE"] = {
        **data["sources"]["SRC-WRITE"],
        "ranges": [[15, 15]],
    }
    data["sources"]["SRC-WRITE"]["ranges"] = [[8, 9], [11, 14]]
    for review in data["reviews"]:
        review["sources"].append("SRC-CANDIDATE")
    path.write_text(json.dumps(data))
    result = capture("validate")
    assert not result["ok"] and "顶层赋值或连接未盘点" in result["error"]
    assert "sv:15" in result["error"]
    data["behaviors"]["BEH-LOAD"]["sources"].append("SRC-CANDIDATE")
    path.write_text(json.dumps(data))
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
    data = json.loads(MODEL.read_text())
    data.update(baseline=manifest["source_baseline"], rtl_sha256=manifest["rtl_sha256"])
    for source in data["sources"].values():
        source["sha256"] = manifest["rtl_sha256"]

    def validate():
        (folder / MODEL.name).write_text(json.dumps(data))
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


def test_plan_steps_reconstruct_the_published_model_without_overwrites():
    def add_fields(record, fields):
        for key, value in fields.items():
            if key not in record:
                record[key] = value
            else:
                assert isinstance(record[key], dict) and isinstance(value, dict), key
                add_fields(record[key], value)

    proposal = (ROOT / "docs/verification_organization_v2.md").read_text()
    example = proposal.split('<a id="example"></a>')[1].split('<a id="qa">')[0]
    steps = re.split(r"^### 3\.\d+ ", example, flags=re.MULTILINE)[1:]
    assert len(steps) == 6
    model = {}
    for step in steps:
        fragments = re.findall(r"```json\n(.*?)\n```", step, flags=re.DOTALL)
        assert fragments, step.splitlines()[0]
        for fragment in fragments:
            add_fields(model, json.loads(fragment, object_pairs_hook=unique_keys))
    assert model == json.loads(MODEL.read_text())
    parse_model(json.dumps(model))


def test_reference_handbook_matches_generic_block():
    handbook = (ROOT / "docs/verification_organization_handbook_zh.md").read_text()
    assert not markdown_heading_spacing_errors(handbook)
    for anchor in re.findall(r"\]\(#([^)]+)\)", handbook):
        assert handbook.count(f'<a id="{anchor}"></a>') == 1, anchor

    rtl = handbook.split("```systemverilog\n")[1].split("```")[0]
    assert rtl in (EXAMPLE / "GenericBlock.sv").read_text()
    model = json.loads(MODEL.read_text())
    fragments = [
        json.loads(snippet, object_pairs_hook=unique_keys)
        for snippet in re.findall(r"```json\n(.*?)\n```", handbook, re.DOTALL)
    ]
    target = model["testpoints"]["TP-RESET"]
    assert {"TP-RESET": target} in fragments
    assert any(binding in fragments for binding in target["bindings"])

    def compare_fields(actual, expected):
        for key, value in actual.items():
            if isinstance(value, dict):
                compare_fields(value, expected[key])
            else:
                assert value == expected[key], key

    for fragment in fragments:
        if "scenario" in fragment:
            assert fragment in target["bindings"]
        else:
            expected = model["testpoints"] if "TP-RESET" in fragment else model
            compare_fields(fragment, expected)
    assert any("CROSS-CMD" in fragment.get("crosses", {}) for fragment in fragments)
    assert any("CP-SEQUENCE" in fragment.get("coverpoints", {}) for fragment in fragments)


def test_json_handbook_covers_the_contract_and_links():
    proposal = (ROOT / "docs/verification_organization_v2.md").read_text()
    handbook = proposal.split('<a id="json-reference"></a>')[1].split(
        '<a id="example"></a>'
    )[0]
    schema = VerificationModel.model_json_schema()
    for definition in [schema, *schema["$defs"].values()]:
        for field in definition.get("properties", {}):
            assert f"`{field}`" in handbook, field
    assert "\ufffd" not in proposal and not markdown_heading_spacing_errors(proposal)
    for anchor in re.findall(r"\]\(#([^)]+)\)", proposal):
        assert proposal.count(f'<a id="{anchor}"></a>') == 1, anchor
    for snippet in re.findall(r"```json\n(.*?)\n```", proposal, flags=re.DOTALL):
        json.loads(snippet, object_pairs_hook=unique_keys)


def test_architecture_maps_every_hardware_term_into_the_plan():
    proposal = (ROOT / "docs/verification_organization_v2.md").read_text()
    glossary = proposal.split("### 1.2 ")[1].split("### 1.3 ")[0]
    architecture = proposal.split("### 2.1 ")[1].split("### 2.2 ")[0]
    mapping = architecture.split('<a id="hardware-mapping"></a>')[1].split("#### 放大")[
        0
    ]
    for label in re.findall(r"^\| ([^|]+) \|", glossary, flags=re.MULTILINE)[2:]:
        for term in label.split("、"):
            assert term in mapping, term
    assert not re.search(r"\.svg\b|<svg\b", proposal, re.IGNORECASE)
    diagrams = re.findall(r"```(?:text|mermaid)\n(.*?)\n```", architecture, re.DOTALL)
    assert not re.search(
        r"\b(?:scenario|check|(?<!\.)bins?|binding|coverage_issues|feature|parent|sources?|"
        r"behaviors?|points|coverpoint|testpoint)\b",
        "\n".join(diagrams),
        re.IGNORECASE,
    )


@pytest.mark.parametrize("edition", ["v2", "handbook_zh"])
def test_plan_diagrams_use_scoped_labels_and_feature_levels(edition):
    document = (ROOT / f"docs/verification_organization_{edition}.md").read_text()
    assert not re.search(r"\b(?:BEH|CP|CROSS)[.-][\u4e00-\u9fff]", document)
    views = re.findall(r"```mermaid\n(.*?)\n```", document, re.DOTALL)
    for root, view in zip(("TP", "FEAT"), views, strict=True):
        assert re.match(rf"flowchart\s+\w+\s+{root}\b", view)
        for label in (
            "TP",
            "FEAT",
            "(TP, SCN, BEH.CHK)",
            "验证关联",
            "CP.BIN",
            "CROSS.BIN",
            "OPEN",
            "SRC",
        ):
            assert label in view
    assert "L1:FEAT" in views[1] and "L2:FEAT" in views[1]
    assert "BEH × SCN" in views[1]


def test_architecture_pairs_reset_scenarios_with_their_checks_and_bins():
    proposal = (ROOT / "docs/verification_organization_v2.md").read_text()
    diagram = proposal.split("#### 放大")[1].split("```text\n")[1].split("```")[0]
    assert diagram.startswith("TP-RESET")
    rows = json.loads(MODEL.read_text())["testpoints"]["TP-RESET"]["bindings"]
    expected = [(row["scenario"], row["check"], *row["bins"]) for row in rows]
    actual = [
        tuple(re.findall(r"(?:SCN|BEH|CP|CROSS)-[A-Z0-9-]+(?:\.[a-z0-9_]+)?", line))
        for line in diagram.splitlines()[1:]
    ]
    assert sorted(actual) == sorted(expected)


@pytest.fixture
def reply_model():
    proposal = (ROOT / "docs/verification_organization_v2.md").read_text()

    def fragment(anchor):
        section = proposal.split(f'<a id="{anchor}"></a>')[1]
        return json.loads(section.split("```json\n")[1].split("```")[0])

    behavior = fragment("transaction-example")["behaviors"]["BEH-REPLY"]
    points = fragment("point-vs-bin")["coverpoints"]
    ports = {}
    for port in behavior["ports"]:
        direction = (
            "O" if port in {"req_ready", "rsp_valid", "rsp_id", "rsp_data"} else "I"
        )
        width = 8 if port.endswith(("_id", "_data")) else 1
        ports[port] = {
            "shape": f"{direction}/{width}",
            "group": "接口",
            "domain": "clk",
            "description": port,
        }
    return {
        "version": 9,
        "module": "Reply",
        "config": "Example",
        "parameters": {},
        "generation_status": "provided",
        "baseline": "a" * 64,
        "rtl_sha256": "b" * 64,
        "overview": "乱序响应示例",
        "features": {
            "FEAT-REPLY": {
                "title": "请求与响应",
                "summary": "逐笔回送",
                "flow": "握手接收，按 ID 返回。",
                "highlights": ["BEH-REPLY"],
            }
        },
        "connections": {"接口": "请求和响应分别握手"},
        "clock_reset": "clk 上升沿采样",
        "ports": ports,
        "sources": {
            "SRC-REPLY": {
                "kind": "spec",
                "path": "example.md",
                "sha256": "c" * 64,
                "ranges": [[1, 2]],
                "basis": "示例接口的完成约定",
            }
        },
        "behaviors": {"BEH-REPLY": behavior},
        "scenario_reviews": [
            {
                "behavior": "BEH-REPLY",
                "scenario": "SCN-REPLY",
                "decision": "required",
                "basis": "区分在途请求",
            }
        ],
        "coverpoints": points,
        "scenarios": {
            "SCN-REPLY": {
                "title": "连续请求",
                "given": "响应端持续就绪",
                "steps": ["发送不同 ID 的请求并等待交付。"],
            }
        },
        "testpoints": {
            "TP-REPLY": {
                "goal": "每笔请求按约定完成",
                "priority": "P0",
                "method": "simulation",
                "bindings": [
                    {"scenario": "SCN-REPLY", "check": "BEH-REPLY.result"},
                    {
                        "scenario": "SCN-REPLY",
                        "check": "BEH-REPLY.deadline",
                        "bins": [
                            f"CP-LATENCY.{slot}"
                            for slot in points["CP-LATENCY"]["bins"]
                        ],
                    },
                ],
            }
        },
        "crosses": {},
        "issues": {},
    }


def test_documented_inflight_example_and_navigation(reply_model):
    raw = json.dumps(reply_model, indent=2, ensure_ascii=False)
    model = parse_model(raw)
    views = render_views(model, raw)
    design = views["Reply_design_document_zh.md"]
    plan = views["Reply_verification_plan_zh.md"]
    line = raw[: raw.index('"transaction":')].count("\n") + 1
    for content in (design, plan):
        assert "允许乱序完成" in content and "第 1–4 拍" in content
        assert "撤销全部旧请求" in content and "rsp\\_ready" in content
        assert (
            f"Reply_model.json#L{line})" in content
            and not markdown_heading_spacing_errors(content)
        )
    assert "req\\_id ↔ rsp\\_id" in plan
    assert "(#BEH-REPLY.deadline)" in plan and 'id="CP-LATENCY.last"' in plan
    assert "### CP-LATENCY · 3 个普通分档" in plan
    assert "deadline" not in design


def test_channel_scopes_keep_local_names_and_captions_distinct(reply_model):
    point = reply_model["coverpoints"].pop("CP-LATENCY")
    scenario = reply_model["scenarios"].pop("SCN-REPLY")
    review = reply_model["scenario_reviews"].pop()
    target = reply_model["testpoints"].pop("TP-REPLY")
    expected = set()
    for channel in (0, 1):
        scope = f"DMA-CH{channel}"
        parent = f"CP-{scope}-LATENCY"
        stimulus = f"SCN-{scope}-BURST"
        reply_model["scenario_reviews"].append({**review, "scenario": stimulus})
        goal = f"TP-{scope}-TIMEOUT"
        reply_model["coverpoints"][parent] = {
            **point,
            "iff": f"rsp_id 最高位为 {channel} 且对端持续就绪",
        }
        reply_model["scenarios"][stimulus] = {
            **scenario,
            "given": f"req_id 最高位为 {channel}，响应端持续就绪",
        }
        bins = [f"{parent}.{slot}" for slot in point["bins"]]
        reply_model["testpoints"][goal] = {
            **target,
            "bindings": [
                {"scenario": stimulus, "check": "BEH-REPLY.result"},
                {"scenario": stimulus, "check": "BEH-REPLY.deadline", "bins": bins},
            ],
        }
        expected.update((goal, stimulus, ref) for ref in bins)

    raw = json.dumps(reply_model, indent=2, ensure_ascii=False)
    model = parse_model(raw)
    assert {
        (goal, scenario, ref)
        for goal, scenario, check, ref, _ in model.plan_index()
        if check == "BEH-REPLY.deadline"
    } == expected
    views = render_views(model, raw)
    plan = views["Reply_verification_plan_zh.md"]
    trace = views["Reply_trace.md"]
    for channel in (0, 1):
        parent = f"CP-DMA-CH{channel}-LATENCY"
        stimulus = f"SCN-DMA-CH{channel}-BURST"
        ref = f"{parent}.last"
        assert f"[末拍（{ref}）](#{ref})" in plan
        assert f"[连续请求（{stimulus}）](#{stimulus})" in plan
        assert trace.index(f'id="{parent}"') < trace.index(f'id="{ref}"')
        position = raw.index('"last":', raw.index(f'"{parent}":'))
        line = raw.count("\n", 0, position) + 1
        assert f"[{ref}](Reply_model.json#L{line})" in trace


@pytest.mark.parametrize("key", ["CP-LATENCY", "last", "deadline"])
def test_duplicate_names_in_one_scope_cannot_overwrite_definitions(reply_model, key):
    raw = json.dumps(reply_model).replace(f'"{key}":', f'"{key}": {{}}, "{key}":', 1)
    with pytest.raises(ValueError, match=f"重复的 JSON 键：{key}"):
        parse_model(raw)


@pytest.mark.parametrize("ref", ["last", "CP-LATENCY", "CP-DMA-CH1-LATENCY.last"])
def test_binding_does_not_guess_bin_or_its_owner(reply_model, ref):
    binding = reply_model["testpoints"]["TP-REPLY"]["bindings"][1]
    binding["bins"][-1] = ref
    with pytest.raises(ValueError, match=r"bins\.2|未定义 CP-DMA-CH1-LATENCY.last"):
        parse_model(json.dumps(reply_model))


@pytest.mark.parametrize("section", ["coverpoints", "crosses"])
def test_defined_coverage_owners_cannot_have_empty_bins(section):
    data = json.loads(MODEL.read_text())
    owner = next(iter(data[section]))
    data[section][owner]["bins"] = {}
    with pytest.raises(ValueError, match=rf"{section}\.{owner}\.bins"):
        parse_model(json.dumps(data))


@pytest.mark.parametrize(
    "change,diagnostic",
    [
        ({"edge": "clock"}, "edge"),
        ({"clock": "req_data"}, "单比特时钟"),
        ({"clock": "req_id"}, "不能使用时钟"),
        ({"match": "fifo"}, "in_order"),
        ({"match": "reference"}, "仅按 id"),
        ({"request_keys": []}, "逐项对应"),
        ({"request_keys": ["missing"]}, "ports"),
        ({"response_keys": ["rsp_valid"]}, "等宽"),
        (
            {
                "request_keys": ["req_id", "req_id"],
                "response_keys": ["rsp_id", "rsp_data"],
            },
            "不能重复",
        ),
        (
            {"latency": {"min_cycles": 2, "max_cycles": 1, "assumptions": "正常"}},
            "延迟窗口",
        ),
        ({"latency": {"min_cycles": -1, "assumptions": "正常"}}, "min_cycles"),
        ({"latency": {"min_cycles": 1}}, "assumptions"),
        ({"cancel": {"when": "flush"}}, "effect"),
        ({"progress_check": "missing"}, "progress_check"),
    ],
)
def test_invalid_transaction_contract(reply_model, change, diagnostic):
    reply_model["behaviors"]["BEH-REPLY"]["transaction"].update(change)
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(reply_model))


@pytest.mark.parametrize(
    "order,matching",
    [("in_order", "fifo"), ("out_of_order", "reference"), ("per_id", "id")],
)
def test_transaction_without_a_deadline_does_not_invent_one(
    reply_model, order, matching
):
    rule = reply_model["behaviors"]["BEH-REPLY"]
    transaction = rule["transaction"]
    transaction.update(
        order=order,
        match=matching,
        latency={"min_cycles": 0, "assumptions": "允许阻塞"},
    )
    if matching != "id":
        del transaction["request_keys"], transaction["response_keys"]
    del transaction["cancel"]
    rule["timing"] = "按协议交付"
    rule["checks"]["deadline"]["compare"] = "停止时列出尚在途的请求，不自设超时"
    raw = json.dumps(reply_model)
    plan = render_views(parse_model(raw), raw)["Reply_verification_plan_zh.md"]
    assert "最早第 0 拍，未规定上限" in plan and "- 撤销：" not in plan


def test_shared_and_overlapping_sources_link_to_exact_behaviors():
    raw = MODEL.read_text()
    model = parse_model(raw)
    write, reset = model.sources["SRC-WRITE"], model.sources["SRC-RESET"]
    assert write.covers(14) and reset.covers(14)
    assert write.covers(15) and not reset.covers(15)
    assert not write.covers(10)
    views = render_views(model, raw)
    trace = views["GenericBlock_trace.md"].splitlines()
    source = next(line for line in trace if 'id="SRC-WRITE"' in line)
    assert "GenericBlock.sv：8–9、11–16" in source
    assert "#BEH-CLEAR" not in source
    for name in ("BEH-LOAD", "BEH-HOLD"):
        assert f"[{name}](#{name})" in source
        row = next(line for line in trace if f'id="{name}"' in line)
        assert "[SRC-WRITE](#SRC-WRITE)" in row
    plan = views["GenericBlock_verification_plan_zh.md"]
    checks = plan.split("## 正确性检查")[1].split("\n## ")[0]
    assert checks.count("[SRC-WRITE](GenericBlock_trace.md#SRC-WRITE)") == 2


def test_coverage_basis_is_navigable_in_both_directions():
    raw = MODEL.read_text()
    model = parse_model(raw)
    views = render_views(model, raw)
    plan = views["GenericBlock_verification_plan_zh.md"]
    rows = views["GenericBlock_trace.md"].splitlines()

    def trace(key):
        return next(line for line in rows if f'id="{key}"' in line)

    for name, record in (model.coverpoints | model.crosses).items():
        section = plan.split(f"### {name} · ", 1)[1].split("\n### ", 1)[0]
        assert f"统计理由：{record.rationale}" in section
        for key in record.sources + record.behaviors:
            assert f"[{key}](GenericBlock_trace.md#{key})" in section
            assert f"[{key}](#{key})" in trace(name)
            reverse_link = f"[{name}](GenericBlock_verification_plan_zh.md#{name})"
            assert reverse_link in trace(key)
    assert "参与交叉：[CROSS-CMD]" in plan
    assert "#CROSS-CMD)" in trace("CP-RESET")
    assert "#CP-SEQUENCE.first)" in trace("SRC-RESET")
    assert "#CP-SEQUENCE.pair)" not in trace("SRC-RESET")
    assert "[CP-SEQUENCE](#CP-SEQUENCE)、[SRC-RESET](#SRC-RESET)" in trace(
        "CP-SEQUENCE.first"
    )
    assert "补充依据：[SRC-RESET](GenericBlock_trace.md#SRC-RESET)" in plan


@pytest.mark.parametrize(
    "section,name", [("coverpoints", "CP-DATA"), ("crosses", "CROSS-CMD")]
)
@pytest.mark.parametrize(
    "change,diagnostic",
    [
        ({}, "覆盖定义缺少依据"),
        ({"sources": ["SRC-NOTES"]}, "背景资料"),
        ({"sources": ["SRC-MISSING"]}, "未定义 SRC-MISSING"),
        ({"behaviors": ["BEH-MISSING"]}, "未定义 BEH-MISSING"),
        ({"sources": ["SRC-RESET", "SRC-RESET"]}, "重复引用"),
        ({"behaviors": ["BEH-LOAD", "BEH-LOAD"]}, "重复引用"),
        ({"behaviors": ["BEH-LOAD.input"]}, "behaviors"),
        ({"sources": ["SRC-WRITE"], "rationale": " "}, "rationale"),
        ({"sources": ["SRC-WRITE"], "rationale": None}, "rationale"),
    ],
)
def test_coverage_requires_valid_basis_and_rationale(section, name, change, diagnostic):
    data = json.loads(MODEL.read_text())
    data["sources"]["SRC-NOTES"] = {
        **data["sources"]["SRC-WRITE"],
        "path": "notes.md",
        "kind": "reference",
    }
    owner = data[section][name]
    owner.update(sources=[], behaviors=[])
    owner.update(change)
    if owner["rationale"] is None:
        del owner["rationale"]
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(data))


def test_coverage_citing_a_behavior_does_not_schedule_its_check():
    data = json.loads(MODEL.read_text())
    data["behaviors"]["BEH-OTHER"] = {**data["behaviors"]["BEH-LOAD"], "checks": {}}
    data["coverpoints"]["CP-DATA"]["behaviors"].append("BEH-OTHER")
    with pytest.raises(ValueError, match="BEH-OTHER: 没有验证目标"):
        parse_model(json.dumps(data))


def test_counted_cross_bin_may_add_a_verified_source(capture, tmp_path):
    path = tmp_path / "outputs" / MODEL.name
    data = json.loads(path.read_text())
    source = data["sources"]["SRC-PRIORITY"] = {
        **data["sources"]["SRC-RESET"],
        "ranges": [[12, 14]],
    }
    slot = data["crosses"]["CROSS-CMD"]["bins"]["both"]
    slot["sources"] = ["SRC-PRIORITY"]
    path.write_text(json.dumps(data))
    assert capture("validate")["ok"]
    source["ranges"] = [[999, 999]]
    path.write_text(json.dumps(data))
    result = capture("validate")
    assert not result["ok"] and "SRC-PRIORITY: 引用了第 999 行" in result["error"]
    source.update(kind="reference", path="notes.md")
    with pytest.raises(ValueError, match="CROSS-CMD.both: 背景资料"):
        parse_model(json.dumps(data))
    slot["sources"] = ["SRC-MISSING"]
    with pytest.raises(ValueError, match="CROSS-CMD.both: 未定义 SRC-MISSING"):
        parse_model(json.dumps(data))
    slot["reason"] = "不能用计数档表示排除"
    with pytest.raises(ValueError, match="不填排除理由 reason"):
        parse_model(json.dumps(data))


@pytest.mark.parametrize("copy", [False, True])
def test_same_location_cannot_be_renamed_for_another_conclusion(
    copy, capture, tmp_path
):
    path = tmp_path / "outputs" / MODEL.name
    data = json.loads(path.read_text())
    source = data["sources"]["SRC-WRITE"]
    if copy:
        source["path"] = "outputs/evidence/GenericBlock.sv"
        path.write_text(json.dumps(data))
        assert capture("validate")["ok"]
    data["sources"]["SRC-HOLD"] = {
        **source,
        "path": "inputs/GenericBlock/GenericBlock.sv",
        "basis": "禁止写入时没有赋值。",
    }
    data["behaviors"]["BEH-HOLD"]["sources"] = ["SRC-HOLD"]
    path.write_text(json.dumps(data))
    result = capture("render")
    assert not result["ok"] and "SRC-HOLD 与 SRC-WRITE" in result["error"]
    assert "复用 SRC-WRITE" in result["error"]


def test_source_identity_uses_location_not_text_or_document_label():
    data = json.loads(MODEL.read_text())
    spec = {
        "kind": "spec",
        "path": "spec.md",
        "sha256": "a" * 64,
        "ranges": [[1, 1]],
        "locator": "复位",
        "basis": "复位优先。",
    }
    data["sources"]["SRC-SPEC"] = spec
    other = {**spec, "path": "notes.md", "kind": "reference", "locator": "优先"}
    data["sources"]["SRC-NOTES"] = other
    data["behaviors"]["BEH-CLEAR"]["sources"].extend(["SRC-SPEC", "SRC-NOTES"])
    parse_model(json.dumps(data))
    other["path"] = spec["path"]
    with pytest.raises(ValueError, match="复用 SRC-SPEC"):
        parse_model(json.dumps(data))
    other["sha256"] = "b" * 64
    with pytest.raises(ValueError, match="摘要不一致"):
        parse_model(json.dumps(data))


@pytest.mark.parametrize(
    "ranges",
    [
        [],
        [15, 15],
        [[1]],
        [[1, 2, 3]],
        [[0, 1]],
        [[True, 1]],
        [["1", 1]],
        [[15, 14]],
        [[15, 15], [8, 9]],
        [[8, 9], [9, 16]],
        [[8, 9], [10, 16]],
    ],
)
def test_source_ranges_must_have_one_unambiguous_spelling(ranges):
    data = json.loads(MODEL.read_text())
    data["sources"]["SRC-WRITE"]["ranges"] = ranges
    with pytest.raises(ValueError, match="ranges"):
        parse_model(json.dumps(data))


def test_grouped_bins_keep_independent_plan_references():
    raw = MODEL.read_text()
    model = parse_model(raw)
    assert len(list(model.obligations())) == 5
    index = model.plan_index()
    assert len(index) == 8
    group = ("TP-UPDATE", "SCN-PAIR", "BEH-LOAD.input")
    refs = {"CROSS-CMD.write", "CP-DATA.low", "CP-DATA.high", "CP-SEQUENCE.pair"}
    assert {key[3] for key in index if key[:3] == group} == refs
    plan = render_views(model, raw)["GenericBlock_verification_plan_zh.md"]
    goals = plan.split('id="TP-UPDATE"')[1].split('id="TP-RESET"')[0]
    assert goals.count("(#SCN-PAIR)") == goals.count("(#BEH-LOAD.input)") == 1
    assert all(goals.count(f"(#{ref})") == 1 for ref in refs)
    assert "CP-SEQUENCE.first" not in goals
    review = plan.split("## 附录：候选评审")[1]
    assert "(#CP-SEQUENCE.pair)" in review and "(#CP-DATA.low)" not in review
    data = json.loads(raw)
    data["testpoints"]["TP-UPDATE"]["bindings"][0]["bins"].reverse()
    data["reviews"][0]["plan"]["bins"] = ["CP-DATA.low", "CP-SEQUENCE.pair"]
    assert parse_model(json.dumps(data)).plan_index() == index


@pytest.mark.parametrize(
    "change,diagnostic",
    [
        ("duplicate", "分档不能重复"),
        ("split", "重复关联"),
        ("scalar", "bins"),
        ("unknown", "未定义 CP-DATA.missing"),
        ("unbound", "未引用：CP-DATA.high"),
        ("ignored", "忽略或非法分档"),
        ("illegal", "忽略或非法分档"),
        ("mixed_review", "同一目标"),
        ("missing_review", "同一目标"),
        ("duplicate_review", "分档不能重复"),
    ],
)
def test_grouped_bins_reject_inconsistent_coverage(change, diagnostic):
    data = json.loads(MODEL.read_text())
    bindings = data["testpoints"]["TP-UPDATE"]["bindings"]
    binding = bindings[0]
    bins = binding["bins"]
    review = data["reviews"][0]["plan"]
    if change == "duplicate":
        bins.append(bins[0])
    elif change == "split":
        bindings.append({**binding, "bins": [bins.pop()]})
    elif change == "scalar":
        binding["bins"] = bins[0]
    elif change == "unknown":
        bins.append("CP-DATA.missing")
    elif change == "unbound":
        bins.remove("CP-DATA.high")
    elif change in {"ignored", "illegal"}:
        slot = data["coverpoints"]["CP-DATA"]["bins"]["high"]
        del slot["at_least"]
        slot.update(
            policy="ignore" if change == "ignored" else "illegal",
            reason="该配置禁止高半区写入",
            sources=["SRC-WRITE"],
        )
    elif change == "mixed_review":
        review["bins"].append("CP-SEQUENCE.first")
    elif change == "missing_review":
        del review["bins"]
    elif change == "duplicate_review":
        review["bins"] *= 2
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(data))


def test_plan_index_distinguishes_unmeasured_and_pending_checks():
    data = json.loads(MODEL.read_text())
    data["issues"]["OPEN-SAMPLE"] = {
        "question": "何时统计？",
        "impact": "覆盖条件待定",
        "resolve": "核实采样时刻",
    }
    data["testpoints"]["TP-REVIEW"] = {
        "goal": "审阅复位与写入规则",
        "method": "review",
        "priority": "P1",
        "bindings": [
            {"check": "BEH-CLEAR.zero"},
            {"check": "BEH-LOAD.input", "coverage_issues": ["OPEN-SAMPLE"]},
        ],
    }
    index = parse_model(json.dumps(data)).plan_index()
    assert ("TP-REVIEW", None, "BEH-CLEAR.zero", None, None) in index
    assert ("TP-REVIEW", None, "BEH-LOAD.input", None, "OPEN-SAMPLE") in index
    assert ("TP-REVIEW", None, "BEH-LOAD.input", None, None) not in index
    data["testpoints"]["TP-REVIEW"]["bindings"].append({"check": "BEH-LOAD.input"})
    with pytest.raises(ValueError, match="重复关联"):
        parse_model(json.dumps(data))


def test_documented_mixed_binding_indexes_each_requirement_once(reply_model):
    proposal = (ROOT / "docs/verification_organization_v2.md").read_text()
    section = proposal.split('<a id="pending-coverage"></a>')[1]
    reply_model.update(json.loads(section.split("```json\n")[1].split("```")[0]))
    model = parse_model(json.dumps(reply_model))
    assert len(list(model.obligations())) == 2
    key = ("TP-REPLY", "SCN-REPLY", "BEH-REPLY.deadline")
    index = model.plan_index()
    assert {ref[3:] for ref in index if ref[:3] == key} == {
        ("CP-LATENCY.early", None),
        ("CP-LATENCY.middle", None),
        ("CP-LATENCY.last", None),
        (None, "OPEN-ID"),
        (None, "OPEN-DEPTH"),
    }
    rows = reply_model["testpoints"]["TP-REPLY"]["bindings"]
    rows[1]["coverage_issues"].reverse()
    assert parse_model(json.dumps(reply_model)).plan_index() == index
    rows.append({**rows[1], "bins": [], "coverage_issues": ["OPEN-ID"]})
    rows[1]["coverage_issues"] = ["OPEN-DEPTH"]
    with pytest.raises(ValueError, match="重复关联"):
        parse_model(json.dumps(reply_model))


@pytest.mark.parametrize(
    "issues,diagnostic",
    [
        ("OPEN-SAMPLE", "coverage_issues"),
        (["OPEN-SAMPLE", "OPEN-SAMPLE"], "未决问题不能重复"),
        (["OPEN-SAMPLE"], "未定义 OPEN-SAMPLE"),
    ],
)
def test_coverage_issues_require_distinct_defined_ids(issues, diagnostic):
    data = json.loads(MODEL.read_text())
    data["testpoints"]["TP-UPDATE"]["bindings"][0]["coverage_issues"] = issues
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(data))


def test_plan_links_select_only_requirements_of_one_binding():
    data = json.loads(MODEL.read_text())
    for key, target in (("OPEN-DATA", "TP-UPDATE"), ("OPEN-RESET", "TP-RESET")):
        data["issues"][key] = {
            "question": "如何划分数据区间？",
            "impact": "统计范围待定",
            "resolve": "核对分档边界",
        }
        rows = data["testpoints"][target]["bindings"]
        binding = next(row for row in rows if row["scenario"] == "SCN-PAIR")
        binding["coverage_issues"] = [key]
    review = data["reviews"][0]["plan"]
    index = parse_model(json.dumps(data)).plan_index()
    review["coverage_issues"] = ["OPEN-DATA"]
    assert parse_model(json.dumps(data)).plan_index() == index
    del review["bins"]
    assert parse_model(json.dumps(data)).plan_index() == index
    for invalid in ([], ["OPEN-RESET"], ["OPEN-DATA", "OPEN-RESET"]):
        review["coverage_issues"] = invalid
        with pytest.raises(ValueError, match="同一目标"):
            parse_model(json.dumps(data))


def test_check_methods_are_local_and_traceable():
    data = json.loads(MODEL.read_text())
    methods = {
        "BEH-LOAD": "输出等于写入沿采到的输入",
        "BEH-HOLD": "输出等于沿前保存值",
    }
    bindings = []
    for behavior, compare in methods.items():
        data["behaviors"][behavior]["checks"]["property"] = {
            "sample": "满足行为条件的上升沿更新后",
            "observe": "data_out",
            "compare": compare,
        }
        bindings.append({"check": f"{behavior}.property"})
    data["testpoints"]["TP-PROPERTIES"] = {
        "goal": "证明写入与保持规则",
        "method": "formal",
        "priority": "P1",
        "bindings": bindings,
    }
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    model = parse_model(raw)
    assert model.model_dump(exclude_unset=True) == data
    views = render_views(model, raw)
    plan = views["GenericBlock_verification_plan_zh.md"]
    trace = views["GenericBlock_trace.md"]
    design = views["GenericBlock_design_document_zh.md"]
    assert "property" not in design
    for behavior, compare in methods.items():
        ref = f"{behavior}.property"
        assert plan.count(f'id="{ref}"') == 1
        assert f"[{ref}](#{ref})" in plan
        assert compare in plan.split(f'id="{ref}"')[1].split("### ")[0]
        assert compare not in design
        entry = next(line for line in trace.splitlines() if f'id="{ref}"' in line)
        number = int(re.search(r"json#L(\d+)", entry)[1])
        method_start = raw.index('"property":', raw.index(f'"{behavior}":'))
        assert number == raw.count("\n", 0, method_start) + 1
        assert f"zh.md#{behavior})" in entry and f"zh.md#{ref})" in entry
    data["reviews"][0]["plan"]["check"] = "BEH-LOAD.property"
    with pytest.raises(ValueError, match="同一目标"):
        parse_model(json.dumps(data))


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


def test_design_is_a_reading_path_with_direct_record_links():
    data = json.loads(MODEL.read_text())
    data["features"]["FEAT-UPDATE"]["highlights"] = ["BEH-LOAD"]
    data["behaviors"]["BEH-HOLD"]["issues"] = ["OPEN-HOLD"]
    data["issues"]["OPEN-HOLD"] = {
        "question": "暂停时能否换数据？",
        "impact": "影响上游接线",
        "resolve": "由接口负责人确认",
    }
    for indent in (2, 4):
        raw = json.dumps(data, indent=indent, ensure_ascii=False)
        views = render_views(parse_model(raw), raw)
        design = views["GenericBlock_design_document_zh.md"]
        plan = views["GenericBlock_verification_plan_zh.md"]
        trace = views["GenericBlock_trace.md"]
        assert re.findall(r"^# (.+)$", design, re.MULTILINE) == [
            "概览",
            "功能说明",
            "接口描述、时钟与复位",
        ]
        assert not markdown_heading_spacing_errors(design)
        assert "### 功能和特性描述" in design and "### 接口和数据流" in design
        assert data["baseline"] not in design and "inputs/" not in design
        assert not re.search(r"(?:TP|BEH|SRC|OPEN)-", re.sub(r"<[^>]+>", "", design))
        assert "保持原值" not in design and "保持原值" in plan
        assert "暂停时能否换数据？" in design
        assert "GenericBlock_design_document_zh.md#BEH-HOLD)" not in plan
        assert "GenericBlock_trace.md#BEH-HOLD)" in plan
        assert "BEH-HOLD" in trace and "#FEAT-UPDATE" in trace
        for view, label, key in (
            (design, "reset=0，enable=1", "BEH-LOAD"),
            (design, r"data\_in", "data_in"),
            (design, "暂停时能否换数据？", "OPEN-HOLD"),
            (design, "端口与位宽", "ports"),
            (design, "设计依据", "sources"),
            (plan, "保持原值", "BEH-HOLD"),
        ):
            matches = re.findall(
                re.escape(f"[{label}]({MODEL.name}#L") + r"(\d+)\)", view
            )
            assert matches and all(
                f'"{key}":' in raw.splitlines()[int(line) - 1] for line in matches
            )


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
    data = json.loads(path.read_text())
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
        data["reviews"][0]["plan"]["behavior"] = "BEH-LOAD"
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
        json.dumps(data)
        if change != "duplicate"
        else '{"version":9,' + json.dumps(data)[1:]
    )
    result = capture("render")
    assert not result["ok"] and result["error_code"] and result["next_action"]
    assert not list(path.parent.glob("*.md"))


def test_formal_and_open_are_not_fake_simulation():
    data = json.loads(MODEL.read_text())
    data["reviews"] = []
    data["scenario_reviews"] = []
    data["scenarios"] = data["coverpoints"] = data["crosses"] = {}
    data["testpoints"] = {
        "TP-HOLD": {
            "goal": "保持",
            "method": "formal",
            "priority": "P1",
            "bindings": [{"check": "BEH-HOLD.previous"}],
        }
    }
    for name in ("BEH-LOAD", "BEH-CLEAR"):
        data["behaviors"][name]["checks"] = {}
    with pytest.raises(ValueError, match="没有验证目标"):
        parse_model(json.dumps(data))
    data["issues"] = {
        "OPEN-TIME": {
            "question": "输入稳定多久？",
            "impact": "写入条件不明",
            "resolve": "确认时序",
        }
    }
    for name in ("BEH-LOAD", "BEH-CLEAR"):
        data["behaviors"][name]["issues"] = ["OPEN-TIME"]
    raw = json.dumps(data, indent=2)
    views = render_views(parse_model(raw), raw)
    assert "输入稳定多久？" in views["GenericBlock_design_document_zh.md"]
    plan = views["GenericBlock_verification_plan_zh.md"]
    assert "形式化" in plan and "## 正确性检查" in plan
    assert "## 功能覆盖点与分档" not in plan


def test_candidates_follow_direct_writes_not_names_or_fifo(capture, tmp_path):
    path = tmp_path / "outputs" / MODEL.name
    filled = path.read_bytes()
    report = capture("init")
    assert path.read_bytes() == filled
    assert report["candidate_count"] == 4
    assert {item["pair"] for item in report["candidates"]} == {
        item["pair"] for item in json.loads(filled)["reviews"]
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
    skeleton = json.loads(path.read_bytes())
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
        assert write_candidates(header + statement + " endmodule", "Block", ports) == []
    text = header + "always_ff @(posedge clock) if (busy) result <= irq; endmodule"
    assert {item["pair"] for item in write_candidates(text, "Block", ports)} == {
        "register_load.back_to_back",
        "register_hold.unselected_change",
    }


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
    skeleton = json.loads((tmp_path / "outputs/Clues_model.json").read_text())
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
    ],
)
def test_candidate_reviews_cannot_disappear_or_claim_an_unrelated_row(
    change, diagnostic, capture, tmp_path
):
    path = tmp_path / "outputs" / MODEL.name
    data = json.loads(path.read_bytes())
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
        review["plan"]["scenario"] = "SCN-HOLD"
    elif change == "no_issue":
        review.pop("plan")
        review["decision"] = "unknown"
    elif change == "two_answers":
        review["decision"] = "excluded"
    elif change == "unrelated":
        data["behaviors"]["BEH-LOAD"]["ports"].remove("data_out")
    path.write_text(json.dumps(data))
    result = capture("render")
    assert not result["ok"] and diagnostic in result["error"], result
    assert not list(path.parent.glob("*.md"))


def test_investigation_and_coverage_gap_do_not_invent_obligations(capture, tmp_path):
    path = tmp_path / "outputs" / MODEL.name
    data = json.loads(path.read_bytes())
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
    data["reviews"][-1]["plan"]["coverage_issues"] = ["OPEN-SAMPLE"]
    review = data["reviews"][0]
    review.pop("plan")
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
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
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
        parse_model(json.dumps(data))
    issue["scenario"] = "SCN-PROBE"
    issue.pop("observe")
    with pytest.raises(ValueError, match="observe"):
        parse_model(json.dumps(data))


def test_conflict_requires_two_independent_sources_and_displays_both():
    data = json.loads(MODEL.read_text())
    data["behaviors"]["BEH-CLEAR"]["issues"] = ["OPEN-PRIORITY"]
    issue = {
        "kind": "conflict",
        "sources": ["SRC-RESET"],
        "question": "谁优先？",
        "impact": "冲突条件下的判据待定",
        "resolve": "核对同一配置的优先级表",
    }
    data["issues"]["OPEN-PRIORITY"] = issue
    with pytest.raises(ValueError, match="独立规格与实现"):
        parse_model(json.dumps(data))
    issue["sources"].append("SRC-SPEC")
    data["sources"]["SRC-SPEC"] = {
        **data["sources"]["SRC-RESET"],
        "kind": "spec",
        "path": "spec.md",
        "basis": "同时请求时写入优先。",
    }
    with pytest.raises(ValueError, match="独立规格与实现"):
        parse_model(json.dumps(data))
    data["sources"]["SRC-SPEC"]["sha256"] = "a" * 64
    data["sources"]["SRC-SPEC"]["kind"] = "reference"
    with pytest.raises(ValueError, match="独立规格与实现"):
        parse_model(json.dumps(data))
    data["sources"]["SRC-SPEC"]["kind"] = "standard"
    parse_model(json.dumps(data))
    data["sources"]["SRC-SPEC"]["kind"] = "spec"
    raw = json.dumps(data)
    views = render_views(parse_model(raw), raw)
    plan = views["GenericBlock_verification_plan_zh.md"]
    assert (
        "规格与实现冲突" in plan
        and "规格 [SRC-SPEC]" in plan
        and "实现 [SRC-RESET]" in plan
    )
    assert (
        "同时请求时写入优先" in plan
        and "#OPEN-PRIORITY" in views["GenericBlock_design_document_zh.md"]
    )


def test_scenario_summary_does_not_multiply_targets_and_bins():
    raw = MODEL.read_text()
    plan = render_views(parse_model(raw), raw)["GenericBlock_verification_plan_zh.md"]
    body = plan.split('id="SCN-PAIR"')[1].split('id="SCN-HOLD"')[0]
    update, reset = [line for line in body.splitlines() if line.startswith("- [TP-")]
    assert (
        "TP-UPDATE" in update
        and "CP-SEQUENCE.pair" in update
        and "CP-SEQUENCE.first" not in update
    )
    assert (
        "TP-RESET" in reset
        and "CP-SEQUENCE.first" in reset
        and "CP-SEQUENCE.pair" not in reset
    )
    assert "实现建议（未执行）" in plan


def test_check_and_coverpoint_can_observe_the_same_signal():
    data = json.loads(MODEL.read_text())
    data["coverpoints"]["CP-OUTPUT"] = {
        "behaviors": ["BEH-LOAD"],
        "rationale": "确认输出曾离开复位值。",
        "sample": data["behaviors"]["BEH-LOAD"]["checks"]["input"]["sample"],
        "expression": "data_out",
        "bins": {
            "nonzero": {
                "label": "输出非零",
                "match": {"kind": "range", "low": 1, "high": 4294967295},
                "at_least": 1,
            }
        },
    }
    data["testpoints"]["TP-UPDATE"]["bindings"][0]["bins"].append("CP-OUTPUT.nonzero")
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    plan = render_views(parse_model(raw), raw)["GenericBlock_verification_plan_zh.md"]
    goals, details = plan.split("## 正确性检查")
    checks, coverage = details.split("## 功能覆盖点与分档")
    assert "| 正确性检查 | 覆盖分档（命中条件） |" in goals
    assert any(
        "(#BEH-LOAD.input)" in line and "[输出非零](#CP-OUTPUT.nonzero)" in line
        for line in goals.splitlines()
    )
    assert "逐位比较" in checks and "逐位比较" not in coverage
    assert r"统计对象：data\_out" in coverage
    assert "### CP-OUTPUT · 1 个普通分档" in coverage
    assert "输出非零" in coverage and "输出非零" not in checks


def test_cross_and_its_axes_disambiguate_repeated_bin_captions():
    data = json.loads(MODEL.read_text())
    data["coverpoints"]["CP-RESET"]["bins"]["asserted"]["label"] = "有效"
    data["coverpoints"]["CP-ENABLE"]["bins"]["enabled"]["label"] = "有效"
    data["crosses"]["CROSS-CMD"]["bins"]["reset"]["label"] = "复位请求"
    data["crosses"]["CROSS-CMD"]["bins"]["both"]["label"] = "复位请求"
    raw = json.dumps(data)
    plan = render_views(parse_model(raw), raw)["GenericBlock_verification_plan_zh.md"]
    matrix = plan.split("### CROSS-CMD · 4 个交叉分档")[1]
    assert "[有效（CP-RESET.asserted）](#CP-RESET.asserted)" in matrix
    assert "[有效（CP-ENABLE.enabled）](#CP-ENABLE.enabled)" in matrix
    for ref in ("CROSS-CMD.reset", "CROSS-CMD.both"):
        assert f"[复位请求（{ref}）](GenericBlock_trace.md#{ref})" in matrix
        assert f"[复位请求（{ref}）](#{ref})" in plan


def test_documented_bin_examples_match_the_coverage_tables():
    guide = (get_plugin().root / "guide_doc/verification_model.md").read_text()
    example = guide.split('<a id="bin-examples"></a>')[1].split("```json\n")[1]
    data = json.loads(example.split("```")[0])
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
    proposal = (ROOT / "docs/verification_organization_v2.md").read_text()
    section = proposal.split('<a id="bin-examples"></a>')[1].split("\n### ", 2)[1]
    for name in slots:
        assert f"`{name}`" in section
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


def test_cross_matrix_and_transition_table_link_the_same_obligations():
    raw = MODEL.read_text()
    plan = render_views(parse_model(raw), raw)["GenericBlock_verification_plan_zh.md"]
    assert "交叉分档（Cross Bin）" in plan and "时序分档（Transition Bin）" in plan
    assert "已列出 4/4 个组合" in plan and "不是实测覆盖率" in plan
    assert "| reset ＼ enable |" in plan and "[禁止写入](#CP-ENABLE.disabled)" in plan
    assert "[复位与写入同时请求](#CROSS-CMD.both)" in plan
    assert "[复位与写入同时请求](GenericBlock_trace.md#CROSS-CMD.both)" in plan
    assert "仅在以下条件同时成立时采样：reset=0 且 enable=1" in plan
    assert '| Value → Value | "01" → "01" | 两次 data\\_in 不同' in plan
    assert '| Set → Value | {"10", "11"} → "01"' in plan


def test_selective_cross_groups_alternatives_and_combines_gates():
    data = json.loads(MODEL.read_text())
    data["crosses"]["CROSS-PAIR"] = {
        "behaviors": ["BEH-LOAD"],
        "rationale": "确认第二次写入时数据仍然有效。",
        "points": ["CP-ENABLE", "CP-SEQUENCE", "CP-DATA"],
        "mode": "selective",
        "scope": "仅看连续写入的第二个数据，不区分高低半区。",
        "iff": "输入已知",
        "bins": {
            "pair": {
                "label": "连续写入",
                "at_least": 3,
                "combinations": [
                    ["CP-ENABLE.enabled", "CP-SEQUENCE.pair", ref]
                    for ref in ("CP-DATA.low", "CP-DATA.high")
                ],
            }
        },
    }
    data["testpoints"]["TP-UPDATE"]["bindings"][0]["bins"].append("CROSS-PAIR.pair")
    raw = json.dumps(data)
    plan = render_views(parse_model(raw), raw)["GenericBlock_verification_plan_zh.md"]
    assert "选择性交叉" in plan and "已列出 2/8 个组合" in plan
    assert "reset=0 且 enable=1；输入已知" in plan and "最后一步" in plan
    assert "共用一个计数门槛" in plan and "至少 3 次" in plan
    assert "[写入低半区数据](#CP-DATA.low) 或 " in plan


def test_exclusions_are_traceable_not_obligations():
    data = json.loads(MODEL.read_text())
    data["coverpoints"]["CP-OP"] = {
        "sources": ["SRC-WRITE"],
        "rationale": "区分普通操作和保留编码。",
        "expression": "示例编码",
        "sample": "每个 clock 上升沿",
        "bins": {
            "normal": {
                "label": "普通操作",
                "match": {"kind": "wildcard", "pattern": "0?"},
                "at_least": 1,
            },
            "reserved": {
                "label": "其他编码",
                "match": {"kind": "default"},
                "policy": "illegal",
                "reason": "保留编码",
                "sources": ["SRC-WRITE"],
            },
        },
    }
    data["crosses"]["CROSS-OP"] = {
        "sources": ["SRC-RESET"],
        "rationale": "区分复位期间的无效操作。",
        "points": ["CP-RESET", "CP-OP"],
        "mode": "selective",
        "scope": "仅关心复位期间",
        "bins": {
            "unused": {
                "label": "无效请求",
                "policy": "ignore",
                "reason": "复位丢弃操作",
                "sources": ["SRC-RESET"],
                "combinations": [["CP-RESET.asserted", "CP-OP.normal"]],
            }
        },
    }
    data["testpoints"]["TP-UPDATE"]["bindings"][0]["bins"].append("CP-OP.normal")
    raw = json.dumps(data)
    views = render_views(parse_model(raw), raw)
    plan = views["GenericBlock_verification_plan_zh.md"]
    assert "`0?`" in plan and "未匹配其他单次采样分档" in plan
    assert "非法，命中须报告：保留编码" in plan and "未选" in plan
    assert "忽略：复位丢弃操作（[SRC-RESET](GenericBlock_trace.md#SRC-RESET)）" in plan
    trace = views["GenericBlock_trace.md"]
    assert "#CROSS-OP.unused" in next(
        line for line in trace.splitlines() if 'id="SRC-RESET"' in line
    )
    assert "待规划" not in plan


def test_full_cross_accounts_for_grouped_exclusions_without_counting_them():
    data = json.loads(MODEL.read_text())
    slots = data["crosses"]["CROSS-CMD"]["bins"]
    excluded = slots.pop("reset")["combinations"] + slots.pop("both")["combinations"]
    slots["reset_phase"] = {
        "label": "不统计复位阶段的写入",
        "policy": "ignore",
        "reason": "复位优先，复位期间不接收数据",
        "sources": ["SRC-RESET"],
        "combinations": excluded,
    }
    rows = data["testpoints"]["TP-RESET"]["bindings"]
    rows[0]["bins"] = ["CP-RESET.asserted"]
    del rows[1]["bins"]
    for review in data["reviews"]:
        if review["pair"] == "reset_value.simultaneous":
            del review["plan"]["bins"]
    raw = json.dumps(data)
    plan = render_views(parse_model(raw), raw)["GenericBlock_verification_plan_zh.md"]
    cross = plan.split("## 交叉覆盖")[1]
    assert "已列出 4/4" in cross and "共用一个计数门槛" not in cross
    assert cross.count("至少 1 次") == 2 and "忽略：复位优先" in cross
    del rows[0]["bins"]
    with pytest.raises(ValueError, match="未引用：CP-RESET.asserted"):
        parse_model(json.dumps(data))


@pytest.mark.parametrize("threshold", [None, 0, -1, True, 1.5, "1"])
def test_counted_bins_require_a_positive_integer(threshold):
    data = json.loads(MODEL.read_text())
    slot = data["coverpoints"]["CP-RESET"]["bins"]["asserted"]
    if threshold is None:
        del slot["at_least"]
    else:
        slot["at_least"] = threshold
    with pytest.raises(ValueError, match="at_least"):
        parse_model(json.dumps(data))


def test_transition_does_not_depend_on_set_member_order():
    data = json.loads(MODEL.read_text())
    slots = data["coverpoints"]["CP-SEQUENCE"]["bins"]
    slots["pair"]["match"] = json.loads(json.dumps(slots["first"]["match"]))
    slots["pair"]["match"]["steps"][0]["values"].reverse()
    with pytest.raises(ValueError, match="重复的时序分档"):
        parse_model(json.dumps(data))


def test_transition_wildcards_share_the_coverpoint_width():
    data = json.loads(MODEL.read_text())
    match = data["coverpoints"]["CP-SEQUENCE"]["bins"]["pair"]["match"]
    match["steps"] = [
        {"kind": "wildcard", "pattern": pattern} for pattern in ("0?", "1??")
    ]
    with pytest.raises(ValueError, match="等宽"):
        parse_model(json.dumps(data))


@pytest.mark.parametrize(
    "change,diagnostic",
    [
        ("missing", "完整交叉缺少 1 个组合"),
        ("duplicate", "重复的交叉组合"),
        ("short", "每个维度选一个分档"),
        ("order", "不属于该维度"),
        ("unknown", "未定义 CP-UNKNOWN"),
        ("same", "维度不能重复"),
        ("sample", "相同的 sample"),
        ("scope", "scope"),
        ("group", "只对应一个组合"),
        ("excluded_axis", "可计数分档"),
        ("nested", "不属于该维度"),
        ("unbound", "未引用：CROSS-CMD.both"),
    ],
)
def test_cross_structure_and_completeness(change, diagnostic):
    data = json.loads(MODEL.read_text())
    cross = data["crosses"]["CROSS-CMD"]
    slots = cross["bins"]
    choices = slots["both"]["combinations"]
    if change == "missing":
        del slots["both"]
    elif change == "duplicate":
        slots["both"]["combinations"] = slots["write"]["combinations"]
    elif change == "short":
        choices[0].pop()
    elif change == "order":
        choices[0].reverse()
    elif change == "unknown":
        cross["points"][0] = "CP-UNKNOWN"
    elif change == "same":
        cross["points"][0] = "CP-ENABLE"
    elif change == "sample":
        data["coverpoints"]["CP-RESET"]["sample"] = "下降沿"
    elif change == "scope":
        cross["mode"] = "selective"
    elif change == "group":
        choices.extend(slots.pop("reset")["combinations"])
    elif change == "excluded_axis":
        slot = data["coverpoints"]["CP-ENABLE"]["bins"]["disabled"]
        del slot["at_least"]
        slot.update(policy="ignore", reason="排除", sources=["SRC-WRITE"])
    elif change == "nested":
        choices[0][0] = "CROSS-CMD.idle"
    elif change == "unbound":
        row = data["testpoints"]["TP-RESET"]["bindings"][1]
        del row["bins"]
        for review in data["reviews"]:
            if review["pair"] == "reset_value.simultaneous":
                del review["plan"]["bins"]
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(data))


def test_large_full_cross_reports_only_a_bounded_sample_of_missing_tuples():
    data = json.loads(MODEL.read_text())
    points = [f"CP-BIT-{number}" for number in range(32)]
    data["coverpoints"].update(dict.fromkeys(points, data["coverpoints"]["CP-ENABLE"]))
    data["crosses"]["CROSS-WORD"] = {
        "behaviors": ["BEH-LOAD"],
        "rationale": "逐位列出全部组合。",
        "points": points,
        "mode": "full",
        "bins": {
            "zero": {
                "label": "全零",
                "at_least": 1,
                "combinations": [[point + ".disabled" for point in points]],
            }
        },
    }
    with pytest.raises(ValueError, match="缺少 4294967295 个组合") as error:
        parse_model(json.dumps(data))
    assert str(error.value).count("CP-BIT-0.disabled") == 3


@pytest.mark.parametrize("policy", ["ignore", "illegal"])
@pytest.mark.parametrize(
    "change,diagnostic",
    [
        ("threshold", "不填 at_least"),
        ("reason", "reason"),
        ("sources", "sources"),
        ("unknown", "未定义 SRC-UNKNOWN"),
        ("target", "不能作为命中目标"),
    ],
)
def test_exclusions_need_evidence_and_cannot_be_targets(policy, change, diagnostic):
    data = json.loads(MODEL.read_text())
    slot = data["crosses"]["CROSS-CMD"]["bins"]["both"]
    slot.update(policy=policy, reason="测试理由", sources=["SRC-RESET"])
    if change != "threshold":
        del slot["at_least"]
    if change in {"reason", "sources"}:
        del slot[change]
    elif change == "unknown":
        slot["sources"] = ["SRC-UNKNOWN"]
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(data))


@pytest.mark.parametrize(
    "match,diagnostic",
    [
        ({"kind": "range", "low": 1, "high": 0}, "low <= high"),
        ({"kind": "set", "values": [1, 1]}, "取值不能重复"),
        ({"kind": "set", "values": [1, 2147483648]}, "取值重叠"),
        ({"kind": "value", "value": 4294967295}, "取值重叠"),
        ({"kind": "transition", "steps": [{"kind": "value", "value": 1}]}, "steps"),
        ({"kind": "wildcard", "pattern": "X0"}, "pattern"),
        ({"kind": "default"}, "default"),
    ],
)
def test_invalid_bin_matches(match, diagnostic):
    data = json.loads(MODEL.read_text())
    data["coverpoints"]["CP-DATA"]["bins"]["low"]["match"] = match
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(data))


@pytest.mark.parametrize("pattern,diagnostic", [("?0", "重叠"), ("1??", "等宽")])
def test_wildcard_partition(pattern, diagnostic):
    data = json.loads(MODEL.read_text())
    slots = data["coverpoints"]["CP-DATA"]["bins"]
    slots["low"]["match"] = {"kind": "wildcard", "pattern": "0?"}
    slots["high"]["match"] = {"kind": "wildcard", "pattern": pattern}
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(json.dumps(data))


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
    data = json.loads(MODEL.read_text())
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
        (folder / MODEL.name).write_text(json.dumps(data, ensure_ascii=False, indent=2))
        return run_model(
            tmp_path, "GenericBlock", "Generic", "outputs", generic=True, action=action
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
def test_model_agent_round_trip(workspace, kind, enabled, monkeypatch):
    """Real stage selection, resources, tools and gates without a live LLM."""
    from ucagent import VerifyAgent
    from ucagent.core.plugins import (
        collect_plugin_resources,
        load_plugin,
        resolve_workflow_ref,
    )
    from ucagent.runtime.host import RuntimeHost

    loaded = load_plugin(str(ROOT))
    selector = f"rtl2spec:{kind}-verification-model"
    selected = resolve_workflow_ref([loaded], selector)
    docs, skills = collect_plugin_resources([loaded], selected)
    monkeypatch.setenv("RTL2SPEC_CONFIG", "TestConfig")
    monkeypatch.setenv("XIANGSHAN_CONFIG", "TestConfig")
    if kind == "generic":
        inputs = workspace / "inputs/Sbuffer"
        inputs.mkdir(parents=True)
        (inputs / "Sbuffer.sv").write_text(RTL)
    prefix = "generic_" if kind == "generic" else ""
    output = "runs/records"
    agent = VerifyAgent(
        workspace=str(workspace),
        dut_name="Sbuffer",
        output=output,
        cfg_override=[
            {"common.agent.backend.key_name": "blank"},
            {"common.agent.langfuse.enable": False},
            {"skill.use_skill": enabled},
        ],
        no_embed_tools=True,
        no_history=True,
        plugins=[loaded],
        plugin_guide_doc_paths=[str(path) for path in docs],
        plugin_skill_paths=skills,
        workflow_config_file=str(selected[1].config_file),
        applications=[selector],
        template_context_factory=selected[1].template_context_factory,
    )
    try:
        command = next(
            tool for tool in agent.test_tools if tool.name == "RTL2SpecCommand"
        )
        assert len(agent.stage_manager.stages) == 3
        assert not skills
        assert "model.json" in agent.cfg.mission.prompt.system
        assert "finalize" not in agent.cfg.mission.prompt.system
        if not enabled:
            assert not (workspace / ".ucagent/skills").exists()
        for number, stage in enumerate(agent.stage_manager.stages):
            stage.need_pass_llm_suggestion = False
            assert not stage.skill_list
            assert "guide_doc/verification_model.md" in stage.reference_files
            for reference in stage.reference_files:
                agent.tool_read_text.invoke({"path": reference})
            assert not stage.do_check(is_complete=True)[0]
            for action in (("evidence", "ports"), ("model_init",), ("model_render",))[
                number
            ]:
                assert prefix + action in " ".join(agent.cfg.stage[number].task)
                result = command._run(prefix + action, "Sbuffer", config="TestConfig")
                assert result["ok"], result
            if number == 1:
                assert not stage.do_check(is_complete=True)[0]
                path = workspace / output / "Sbuffer_model.json"
                data = json.loads(path.read_text())
                assert data["version"] == 9 and data["crosses"] == {}
                assert result["coverage_candidates"] == []
                assert "coverage_candidates" in " ".join(agent.cfg.stage[number].task)
                assert "rationale" in " ".join(agent.cfg.stage[number].task)
                assert "ranges" in " ".join(agent.cfg.stage[number].task)
                assert data["sources"]["SRC-RTL"]["ranges"] == [[1, 1]]
                assert "bins" in " ".join(agent.cfg.stage[number].task)
                assert "coverage_issues" in " ".join(agent.cfg.stage[number].task)
                assert "功能域" in " ".join(agent.cfg.stage[number].task)
                assert "一档或多档" in " ".join(agent.cfg.stage[number].task)
                assert "checks" not in data
                for ref in ("BEH.CHK", "CP.BIN", "CROSS.BIN"):
                    assert ref in " ".join(agent.cfg.stage[number].task)
                assert data["reviews"] == [] and result["candidate_count"] == 0
                data.update(overview="组合直连", clock_reset="不依赖时钟与复位")
                data["features"]["FEAT-COPY"] = {
                    "title": "透传",
                    "summary": "数据直接转发，不缓存。",
                    "highlights": ["BEH-COPY"],
                    "flow": "上游改变 io_data，待组合逻辑稳定后下游读取 io_result。",
                }
                data["connections"]["接口"] = "上游驱动 io_data，下游读取 io_result。"
                for name, port in data["ports"].items():
                    port.update(group="接口", domain="组合", description=name)
                data["sources"]["SRC-RTL"].update(ranges=[[8, 8]], basis="连续赋值")
                data["scope_exclusions"] = [
                    {
                        "sources": ["SRC-RTL"],
                        "ports": ["clock", "reset"],
                        "reason": "纯组合透传不使用时钟和复位",
                    }
                ]
                data["behaviors"]["BEH-COPY"] = {
                    "feature": "FEAT-COPY",
                    "flow": "输入直达输出",
                    "when": "输入稳定",
                    "expect": "输出等于输入",
                    "timing": "组合稳定后",
                    "ports": ["io_data", "io_result"],
                    "sources": ["SRC-RTL"],
                    "checks": {
                        "input": {
                            "sample": "组合稳定后",
                            "observe": "io_result",
                            "compare": "等于 io_data",
                        }
                    },
                }
                data["testpoints"]["TP-COPY"] = {
                    "goal": "核实连接",
                    "priority": "P1",
                    "method": "review",
                    "bindings": [{"check": "BEH-COPY.input"}],
                }
                path.write_text(json.dumps(data, ensure_ascii=False))
            passed, result = stage.do_check(is_complete=True)
            assert passed, result
            stage.meta_set_journal("Verified current stage records.")
            result = agent.stage_manager.complete(timeout=30)
            assert result["complete"], result
        assert agent.stage_manager.all_completed
    finally:
        host = RuntimeHost(agent)
        host.start()
        host.request_shutdown()
        assert host.wait(5)["instance"] == "closed"
