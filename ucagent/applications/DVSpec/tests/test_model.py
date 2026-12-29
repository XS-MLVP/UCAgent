"""Check the portable model, field reference and generated Markdown without RTL2Spec."""

import json
import re
from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from dvspec import SPEC
from dvspec.model_views import design_scaffold, is_generated, render_views
from dvspec.model_yaml import dump_model, load_yaml_record
from dvspec.planning import plan_audit
from dvspec.verification_model import Bin, VerificationModel, draft_model, parse_model

from ucagent.util.markdown import markdown_heading_spacing_errors

MODEL = SPEC / "Model/example/GenericBlock_model.yaml"
VERIFICATION = SPEC / "Verification/README.md"
EXAMPLE = MODEL.parent / "inputs/GenericBlock"


def test_plan_audit_counts_distinct_outputs_and_separates_observation_from_scope():
    data = load_yaml_record(MODEL.read_text())
    complete = plan_audit(parse_model(dump_model(data)))
    assert complete['status'] == 'accounted'
    assert complete['in_scope_outputs'] == complete['checked_outputs'] == 1
    assert complete['implementation_only']['count'] == 3
    data['ports']['debug'] = dict(data['ports']['data_out'])
    data['behaviors']['BEH-CLEAR']['ports'].append('debug')
    del data['testpoints']['TP-UPDATE']['prerequisites']
    data['testpoints']['TP-RESET']['prerequisites'] = dict(
        scope='integration', observation='internal', internal_signals=['内部复位事件'],
        environment=['上游产生同步复位'], assumptions=['输入稳定'])
    model = parse_model(dump_model(data))
    report = plan_audit(model, limit=1)
    assert report['status'] == 'partial' and report['unchecked_outputs'] == 1
    assert report['unchecked_by_group']['数据通路']['examples'] == ['debug']
    assert report['unspecified_prerequisites']['examples'] == ['TP-UPDATE']
    assert report['internal_observation']['examples'] == report['integration']['examples'] == ['TP-RESET']
    assert report['implementation_only']['count'] == 3 and len(report['implementation_only']['examples']) == 1
    plan = render_views(model, dump_model(data))['GenericBlock_verification_plan_zh.md']
    assert '实施前提待确认' in plan and '系统联调，内部观测' in plan and '上游产生同步复位' in plan


def test_plan_audit_does_not_transfer_a_comparison_between_behaviors():
    data = load_yaml_record(MODEL.read_text())
    del data['behaviors']['BEH-CLEAR']['checks']['zero']['checked_ports']
    data['reviews'] = []
    report = plan_audit(parse_model(dump_model(data)))
    assert report['checked_outputs'] == 1 and report['unchecked_outputs'] == 0
    assert report['status'] == 'partial'
    assert report['unchecked_by_behavior']['examples'] == [dict(behavior='BEH-CLEAR', count=1, examples=['data_out'])]


def test_binding_subsets_and_complete_prerequisite_override():
    data = load_yaml_record(MODEL.read_text())
    data['ports']['debug'] = dict(data['ports']['data_out'])
    behavior = data['behaviors']['BEH-CLEAR']
    behavior['ports'].append('debug')
    behavior['checks']['zero']['checked_ports'].append('debug')
    target = data['testpoints']['TP-RESET']
    target['prerequisites']['assumptions'] = ['默认外部条件']
    target['bindings'][0].update(checked_ports=['data_out'], prerequisites={
        'scope': 'integration', 'observation': 'internal', 'internal_signals': ['内部清零脉冲'], 'environment': ['复位控制器']})
    model = parse_model(dump_model(data))
    first, second, _ = model.testpoints['TP-RESET'].bindings
    assert model.effective_checked_ports(first) == ['data_out']
    assert model.effective_checked_ports(second) == ['data_out', 'debug']
    assert model.effective_prerequisites('TP-RESET', first).assumptions == []
    assert model.effective_prerequisites('TP-RESET', second).assumptions == ['默认外部条件']
    assert plan_audit(model)['internal_observation']['examples'] == ['TP-RESET']
    target['bindings'][1]['checked_ports'] = ['data_out']
    raw = dump_model(data)
    model = parse_model(raw)
    assert plan_audit(model)['unchecked_outputs'] == 1
    plan = render_views(model, raw)['GenericBlock_verification_plan_zh.md']
    assert '本项比较 1 个端口' in plan and '本项：系统联调，内部观测' in plan
    target['bindings'][1]['checked_ports'] = ['debug']
    with pytest.raises(ValueError, match='direct.*checked_ports'):
        parse_model(dump_model(data))


@pytest.mark.parametrize('ports', [[], ['data_out', 'data_out'], ['reset']])
def test_binding_cannot_expand_or_erase_comparisons(ports):
    data = load_yaml_record(MODEL.read_text())
    data['testpoints']['TP-RESET']['bindings'][0]['checked_ports'] = ports
    with pytest.raises(ValueError, match='checked_ports'):
        parse_model(dump_model(data))


def test_multiple_candidate_links_and_indirect_observation():
    data = load_yaml_record(MODEL.read_text())
    review = data['reviews'][2]
    review['plans'].append(dict(role='direct', target='TP-RESET', **data['testpoints']['TP-RESET']['bindings'][0]))
    assert len(parse_model(dump_model(data)).reviews[2].plans) == 2
    with pytest.raises(ValueError, match='重复引用'):
        review['plans'].append(deepcopy(review['plans'][0]))
        parse_model(dump_model(data))
    review['plans'].pop()
    for link in review['plans']:
        link.update(role='indirect', via='在沿后读取寄存器副本并核对清零')
    with pytest.raises(ValueError, match='标注 direct'):
        parse_model(dump_model(data))
    del data['behaviors']['BEH-CLEAR']['checks']['zero']['checked_ports']
    with pytest.raises(ValueError, match='内部观测'):
        parse_model(dump_model(data))
    data['testpoints']['TP-RESET']['prerequisites'].update(observation='internal', internal_signals=['q'])
    assert parse_model(dump_model(data)).reviews[2].plans[1].role == 'indirect'
    review['plans'][0].update(role='condition', via='仅用来判断输出是否有效')
    raw = dump_model(data)
    plan = render_views(parse_model(raw), raw)['GenericBlock_verification_plan_zh.md']
    assert '仅作条件' in plan and '间接检查' in plan
    del review['plans'][0]['via']
    with pytest.raises(ValueError, match='via'):
        parse_model(dump_model(data))


@pytest.mark.parametrize('ports', [['reset'], ['missing'], ['data_out', 'data_out']])
def test_checked_outputs_must_be_distinct_and_belong_to_the_behavior(ports):
    data = load_yaml_record(MODEL.read_text())
    data['behaviors']['BEH-CLEAR']['checks']['zero']['checked_ports'] = ports
    with pytest.raises(ValueError, match='checked_ports'):
        parse_model(dump_model(data))


@pytest.mark.parametrize('requirements', [
    dict(scope='integration', observation='ports'), dict(scope='module', observation='internal'),
    dict(scope='module', observation='ports', internal_signals=['state']),
    dict(scope='module', observation='ports', assumptions=['stable', 'stable']),
])
def test_prerequisites_reject_incomplete_or_contradictory_declarations(requirements):
    data = load_yaml_record(MODEL.read_text())
    data['testpoints']['TP-RESET']['prerequisites'] = requirements
    with pytest.raises(ValueError, match='prerequisites'):
        parse_model(dump_model(data))


def test_standard_projects_the_published_example_without_producer_markers():
    """Reproduce the complete reference bundle with no application import or filesystem writes."""
    raw = MODEL.read_text()
    model = parse_model(raw)
    views = render_views(model, raw)
    assert set(views) == {path.name for path in MODEL.parent.glob('*.md')}
    for name, content in views.items():
        assert content == (MODEL.parent / name).read_text()
        assert is_generated(content) and 'rtl2spec' not in content.lower()
    refs = model.targets_by_ref()
    assert refs['BEH-CLEAR.zero'] == ('TP-RESET',)
    assert refs['CP-ENABLE.enabled'] == ('TP-UPDATE', 'TP-RESET')
    assert refs['CROSS-CMD.both'] == ('TP-RESET',)
    scaffold = design_scaffold(model.module, model.config)
    assert '**GenericBlock 设计文档**' in scaffold and '`Generic`' in scaffold
    assert '](GenericBlock_verification_plan_zh.md)' in scaffold
    assert '../Verification' not in scaffold and 'guide_doc/' not in scaffold
    with pytest.raises(ValueError):
        design_scaffold('../Example', model.config)
    with pytest.raises(ValueError, match='不一致'):
        render_views(model, raw.replace('config: Generic', 'config: Other'))


def test_draft_fields_match_the_standard_but_cannot_pass_validation():
    """Never publish a draft made only from the module identity and port list."""
    model = parse_model(MODEL.read_text())
    draft = draft_model(
        module=model.module, config=model.config, parameters=model.parameters,
        generation_status=model.generation_status, baseline=model.baseline,
        rtl_sha256=model.rtl_sha256, rtl_path=model.sources['SRC-RESET'].path,
        port_shapes={name: port.shape for name, port in model.ports.items()},
    )
    assert draft.keys() == VerificationModel.model_fields.keys()
    assert draft['ports']['data_in']['shape'] == 'I/32'
    with pytest.raises(ValueError, match='features'):
        parse_model(dump_model(draft))


def test_plan_example_matches_the_published_model():
    handbook = VERIFICATION.read_text()
    table = handbook.split('<a id="binding"></a>')[1].split("```yaml")[0]
    data = load_yaml_record(MODEL.read_text())
    actual = [
        tuple(re.findall(r"`([^`]+)`", line))
        for line in table.splitlines()
        if line.startswith("| `TP-")
    ]
    expected = [
        (target, item["scenario"], item["check"], *item["bins"])
        for target, point in data["testpoints"].items()
        for item in point["bindings"]
    ]
    assert sorted(actual) == sorted(expected)


@pytest.mark.parametrize("raw", [
    "", "[]", "version: [", "version: 10\n---\nversion: 10",
    "version: 10\nfeatures: {name: first, name: second}",
    "version: 10\nfeatures: &shared {}\nsources: *shared",
    "version: 10\nfeatures: {<<: {}}", "version: 10\nfeatures: !!python/object:dict {}",
    "version: 10\n1: value", "version: 10\nconfig: on", "version: 10\nconfig: 2026-01-01",
    "version: 10\nvalue: 01", "version: 10\nvalue: 0x10",
    'name: "\\uFFFD"', 'name\ufffd: broken',
])
def test_invalid_yaml_records_are_rejected(raw):
    with pytest.raises(ValueError, match="YAML"):
        load_yaml_record(raw)


@pytest.mark.parametrize(
    "name, invalid",
    [
        ("FEAT-RESET", "FEAT-Reset"),
        ("TP-RESET", "tp-reset"),
        ("BEH-CLEAR", "BEH-Clear"),
        ("zero", "ZERO"),
        ("asserted", "Asserted"),
        ("both", "BOTH"),
    ],
)
def test_identifier_case_is_enforced_even_when_references_match(name, invalid):
    raw = MODEL.read_text()
    assert raw.count(name) > 1
    with pytest.raises(ValueError, match="string_pattern_mismatch"):
        parse_model(raw.replace(name, invalid))


def test_yaml_preserves_scalar_types_and_rejects_flow_root():
    data = load_yaml_record(MODEL.read_text())
    data["terms"] = {"on": "01", "off": "2026-01-01", "null": "true"}
    assert parse_model(dump_model(data)).terms == data["terms"]
    with pytest.raises(ValueError, match="块映射"):
        parse_model(json.dumps(data))


def test_yaml_source_links_follow_quoted_keys_comments_and_folded_text():
    raw = MODEL.read_text().replace("overview: ", "overview: >-\n  描述：\n  ", 1)
    raw = raw.replace("      zero:", "      # zero: is not a field\n      'zero':")
    number = raw[:raw.index("'zero':")].count("\n") + 1
    views = render_views(parse_model(raw), raw)
    assert f"[BEH-CLEAR.zero]({MODEL.name}#L{number})" in views["GenericBlock_trace.md"]


def test_feature_and_target_views_share_the_same_obligations():
    data = load_yaml_record(MODEL.read_text())
    data["features"]["FEAT-UPDATE"]["highlights"] = []
    data["features"]["FEAT-REG"] = data["features"].pop("FEAT-REG")
    data["features"]["FEAT-UPDATE"]["title"] = "装入与保持"
    raw = dump_model(data)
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
    data = load_yaml_record(MODEL.read_text())
    data["features"]["FEAT-REG"]["title"] = "寄存器 / 存储"
    data["features"]["FEAT-REG"] = data["features"].pop("FEAT-REG")
    for parent, depth in [("FEAT-REG", 2), ("FEAT-UPDATE", 3)]:
        data["features"]["FEAT-RESET"]["parent"] = parent
        raw = dump_model(data)
        views = render_views(parse_model(raw), raw)
        plan = views["GenericBlock_verification_plan_zh.md"]
        assert "[L1:FEAT-REG](GenericBlock_trace.md#FEAT-REG)" in plan
        assert f"[L{depth}:FEAT-RESET](GenericBlock_trace.md#FEAT-RESET)" in plan
        assert plan.count('id="FEAT-RESET"') == 1
        assert "(#FEAT-RESET)" in plan


def test_same_scenario_can_reuse_checks_from_different_behaviors():
    data = load_yaml_record(MODEL.read_text())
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
    model = parse_model(dump_model(data))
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
    data = load_yaml_record(MODEL.read_text())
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
        parse_model(dump_model(data))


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
    data = load_yaml_record(MODEL.read_text())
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
        parse_model(dump_model(data))


def test_reference_handbook_matches_generic_block():
    handbook = VERIFICATION.read_text()
    rtl = handbook.split("```systemverilog\n")[1].split("```")[0]
    assert rtl in (EXAMPLE / "GenericBlock.sv").read_text()
    model = load_yaml_record(MODEL.read_text())
    for source in model["sources"].values():
        assert (MODEL.parent / source["path"]).read_bytes() == (EXAMPLE / "GenericBlock.sv").read_bytes()
    fragments = [
        load_yaml_record(snippet)
        for snippet in re.findall(r"```yaml\n(.*?)\n```", handbook, re.DOTALL)
    ]
    assert {"testpoints": {"TP-RESET": model["testpoints"]["TP-RESET"]}} in fragments

    def compare_fields(actual, expected):
        for key, value in actual.items():
            if isinstance(value, dict):
                compare_fields(value, expected[key])
            else:
                assert value == expected[key], key

    for fragment in fragments:
        compare_fields(fragment, model)
    assert {"features", "sources", "behaviors", "scenarios", "testpoints", "coverpoints", "crosses"} <= {
        section for fragment in fragments for section in fragment
    }


def test_reference_handbook_field_tables_follow_model_schema():
    handbook = (SPEC / "Model/README.md").read_text()
    sections = dict(
        re.findall(r'<a id="yaml-([^"]+)"></a>(.*?)(?=<a id=|\Z)', handbook, re.DOTALL)
    )
    schema = yaml.safe_load((SPEC / "Model/schema.yaml").read_text())
    assert schema == {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **VerificationModel.model_json_schema(),
        "title": "DVSpec Model",
    }
    for name, definition in {"Root": schema, **schema["$defs"]}.items():
        fields = definition["properties"]
        kind = fields.get("kind", {}).get("const")
        if kind:
            row = next(
                line
                for line in sections["match"].splitlines()
                if line.startswith(f"| `{kind}` |")
            )
            for field in fields.keys() - {"kind"}:
                assert f"`{field}`" in row, (kind, field)
            example = load_yaml_record("match: " + row.split("`")[-2])["match"]
            assert example["kind"] == kind
            Bin.model_validate(
                {
                    "label": kind,
                    "match": example,
                    "policy": "ignore",
                    "reason": "只验证匹配对象的写法",
                    "sources": ["SRC-TEST"],
                }
            )
            continue

        anchor = re.sub(r"(?<!^)([A-Z])", r"-\1", name).lower()
        section = sections["bin" if name == "CrossBin" else anchor]
        rows = {
            field: (requirement, description)
            for field, requirement, description in re.findall(
                r"^\| `([a-z0-9_]+)` \| [^|]+ \| ([^|]+) \| (.*) \|$", section, re.MULTILINE
            )
        }
        if name in {"Bin", "CrossBin"}:
            del rows["match" if name == "CrossBin" else "combinations"]
        assert rows.keys() == fields.keys(), name
        for field, spec in fields.items():
            requirement, description = rows[field]
            required = field in definition["required"]
            assert requirement.startswith("必填") == required, (name, field)
            if "default" in spec and spec["default"] is not None:
                assert f"`{spec['default']}`" in requirement, (name, field)
            for value in spec.get("enum", []):
                assert f"`{value}`" in description, (name, field, value)
            if "const" in spec:
                assert f"`{spec['const']}`" in description, (name, field)


@pytest.fixture
def reply_requirements():
    return load_yaml_record((Path(__file__).parent / "fixtures/reply_requirements.yaml").read_text())


@pytest.fixture
def reply_model(reply_requirements):
    behavior = reply_requirements["behaviors"]["BEH-REPLY"]
    points = reply_requirements["coverpoints"]
    del reply_requirements["testpoints"]["TP-REPLY"]["bindings"][1]["coverage_issues"]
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
        "version": 10,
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
        "testpoints": reply_requirements["testpoints"],
        "crosses": {},
        "issues": {},
    }


def test_inflight_example_and_navigation(reply_model):
    raw = dump_model(reply_model)
    model = parse_model(raw)
    views = render_views(model, raw)
    design = views["Reply_design_document_zh.md"]
    plan = views["Reply_verification_plan_zh.md"]
    line = raw[: raw.index("transaction:")].count("\n") + 1
    for content in (design, plan):
        assert "允许乱序完成" in content and "第 1–4 拍" in content
        assert "撤销全部旧请求" in content and "rsp\\_ready" in content
        assert (
            f"Reply_model.yaml#L{line})" in content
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

    raw = dump_model(reply_model)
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
        position = raw.index("last:", raw.index(f"{parent}:"))
        line = raw.count("\n", 0, position) + 1
        assert f"[{ref}](Reply_model.yaml#L{line})" in trace


@pytest.mark.parametrize("key", ["CP-LATENCY", "last", "deadline"])
def test_duplicate_names_in_one_scope_cannot_overwrite_definitions(reply_model, key):
    raw = re.sub(
        rf"^( +){key}:", rf"\1{key}: {{}}\n\1{key}:", dump_model(reply_model), count=1, flags=re.MULTILINE
    )
    with pytest.raises(ValueError, match=f"重复的 YAML 键：{key}"):
        parse_model(raw)


@pytest.mark.parametrize("ref", ["last", "CP-LATENCY", "CP-DMA-CH1-LATENCY.last"])
def test_binding_does_not_guess_bin_or_its_owner(reply_model, ref):
    binding = reply_model["testpoints"]["TP-REPLY"]["bindings"][1]
    binding["bins"][-1] = ref
    with pytest.raises(ValueError, match=r"bins\.2|未定义 CP-DMA-CH1-LATENCY.last"):
        parse_model(dump_model(reply_model))


@pytest.mark.parametrize("section", ["coverpoints", "crosses"])
def test_defined_coverage_owners_cannot_have_empty_bins(section):
    data = load_yaml_record(MODEL.read_text())
    owner = next(iter(data[section]))
    data[section][owner]["bins"] = {}
    with pytest.raises(ValueError, match=rf"{section}\.{owner}\.bins"):
        parse_model(dump_model(data))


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
        parse_model(dump_model(reply_model))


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
    raw = dump_model(reply_model)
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
    data = load_yaml_record(MODEL.read_text())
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
        parse_model(dump_model(data))


def test_coverage_citing_a_behavior_does_not_schedule_its_check():
    data = load_yaml_record(MODEL.read_text())
    data["behaviors"]["BEH-OTHER"] = {**data["behaviors"]["BEH-LOAD"], "checks": {}}
    data["coverpoints"]["CP-DATA"]["behaviors"].append("BEH-OTHER")
    with pytest.raises(ValueError, match="BEH-OTHER: 没有验证目标"):
        parse_model(dump_model(data))


def test_source_identity_uses_location_not_text_or_document_label():
    data = load_yaml_record(MODEL.read_text())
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
    parse_model(dump_model(data))
    other["path"] = spec["path"]
    with pytest.raises(ValueError, match="复用 SRC-SPEC"):
        parse_model(dump_model(data))
    other["sha256"] = "b" * 64
    with pytest.raises(ValueError, match="摘要不一致"):
        parse_model(dump_model(data))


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
    data = load_yaml_record(MODEL.read_text())
    data["sources"]["SRC-WRITE"]["ranges"] = ranges
    with pytest.raises(ValueError, match="ranges"):
        parse_model(dump_model(data))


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
    data = load_yaml_record(raw)
    data["testpoints"]["TP-UPDATE"]["bindings"][0]["bins"].reverse()
    data["reviews"][0]["plans"][0]["bins"] = ["CP-DATA.low", "CP-SEQUENCE.pair"]
    assert parse_model(dump_model(data)).plan_index() == index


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
    data = load_yaml_record(MODEL.read_text())
    bindings = data["testpoints"]["TP-UPDATE"]["bindings"]
    binding = bindings[0]
    bins = binding["bins"]
    review = data["reviews"][0]["plans"][0]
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
        parse_model(dump_model(data))


def test_plan_index_distinguishes_unmeasured_and_pending_checks():
    data = load_yaml_record(MODEL.read_text())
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
    index = parse_model(dump_model(data)).plan_index()
    assert ("TP-REVIEW", None, "BEH-CLEAR.zero", None, None) in index
    assert ("TP-REVIEW", None, "BEH-LOAD.input", None, "OPEN-SAMPLE") in index
    assert ("TP-REVIEW", None, "BEH-LOAD.input", None, None) not in index
    data["testpoints"]["TP-REVIEW"]["bindings"].append({"check": "BEH-LOAD.input"})
    with pytest.raises(ValueError, match="重复关联"):
        parse_model(dump_model(data))


def test_mixed_binding_indexes_each_requirement_once(reply_model, reply_requirements):
    reply_model["issues"] = reply_requirements["issues"]
    reply_model["testpoints"]["TP-REPLY"]["bindings"][1]["coverage_issues"] = list(reply_model["issues"])
    model = parse_model(dump_model(reply_model))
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
    assert parse_model(dump_model(reply_model)).plan_index() == index
    rows.append({**rows[1], "bins": [], "coverage_issues": ["OPEN-ID"]})
    rows[1]["coverage_issues"] = ["OPEN-DEPTH"]
    with pytest.raises(ValueError, match="重复关联"):
        parse_model(dump_model(reply_model))


@pytest.mark.parametrize(
    "issues,diagnostic",
    [
        ("OPEN-SAMPLE", "coverage_issues"),
        (["OPEN-SAMPLE", "OPEN-SAMPLE"], "未决问题不能重复"),
        (["OPEN-SAMPLE"], "未定义 OPEN-SAMPLE"),
    ],
)
def test_coverage_issues_require_distinct_defined_ids(issues, diagnostic):
    data = load_yaml_record(MODEL.read_text())
    data["testpoints"]["TP-UPDATE"]["bindings"][0]["coverage_issues"] = issues
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(dump_model(data))


def test_plan_links_select_only_requirements_of_one_binding():
    data = load_yaml_record(MODEL.read_text())
    for key, target in (("OPEN-DATA", "TP-UPDATE"), ("OPEN-RESET", "TP-RESET")):
        data["issues"][key] = {
            "question": "如何划分数据区间？",
            "impact": "统计范围待定",
            "resolve": "核对分档边界",
        }
        rows = data["testpoints"][target]["bindings"]
        binding = next(row for row in rows if row["scenario"] == "SCN-PAIR")
        binding["coverage_issues"] = [key]
    review = data["reviews"][0]["plans"][0]
    index = parse_model(dump_model(data)).plan_index()
    review["coverage_issues"] = ["OPEN-DATA"]
    assert parse_model(dump_model(data)).plan_index() == index
    del review["bins"]
    assert parse_model(dump_model(data)).plan_index() == index
    for invalid in ([], ["OPEN-RESET"], ["OPEN-DATA", "OPEN-RESET"]):
        review["coverage_issues"] = invalid
        with pytest.raises(ValueError, match="同一目标"):
            parse_model(dump_model(data))


def test_check_methods_are_local_and_traceable():
    data = load_yaml_record(MODEL.read_text())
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
    raw = dump_model(data)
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
        number = int(re.search(r"yaml#L(\d+)", entry)[1])
        method_start = raw.index("property:", raw.index(f"{behavior}:"))
        assert number == raw.count("\n", 0, method_start) + 1
        assert f"zh.md#{behavior})" in entry and f"zh.md#{ref})" in entry
    data["reviews"][0]["plans"][0]["check"] = "BEH-LOAD.property"
    with pytest.raises(ValueError, match="同一目标"):
        parse_model(dump_model(data))


def test_design_is_a_reading_path_with_direct_record_links():
    data = load_yaml_record(MODEL.read_text())
    data["features"]["FEAT-UPDATE"]["highlights"] = ["BEH-LOAD"]
    data["behaviors"]["BEH-HOLD"]["issues"] = ["OPEN-HOLD"]
    data["issues"]["OPEN-HOLD"] = {
        "question": "暂停时能否换数据？",
        "impact": "影响上游接线",
        "resolve": "由接口负责人确认",
    }
    for indent in (2, 4):
        raw = yaml.safe_dump(data, indent=indent, allow_unicode=True, sort_keys=False)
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
                f"{key}:" in raw.splitlines()[int(line) - 1] for line in matches
            )


def test_formal_and_open_are_not_fake_simulation():
    data = load_yaml_record(MODEL.read_text())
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
        parse_model(dump_model(data))
    data["issues"] = {
        "OPEN-TIME": {
            "question": "输入稳定多久？",
            "impact": "写入条件不明",
            "resolve": "确认时序",
        }
    }
    for name in ("BEH-LOAD", "BEH-CLEAR"):
        data["behaviors"][name]["issues"] = ["OPEN-TIME"]
    raw = dump_model(data)
    views = render_views(parse_model(raw), raw)
    assert "输入稳定多久？" in views["GenericBlock_design_document_zh.md"]
    plan = views["GenericBlock_verification_plan_zh.md"]
    assert "形式化" in plan and "## 正确性检查" in plan
    assert "## 功能覆盖点与分档" not in plan


def test_conflict_requires_two_independent_sources_and_displays_both():
    data = load_yaml_record(MODEL.read_text())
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
        parse_model(dump_model(data))
    issue["sources"].append("SRC-SPEC")
    data["sources"]["SRC-SPEC"] = {
        **data["sources"]["SRC-RESET"],
        "kind": "spec",
        "path": "spec.md",
        "basis": "同时请求时写入优先。",
    }
    with pytest.raises(ValueError, match="独立规格与实现"):
        parse_model(dump_model(data))
    data["sources"]["SRC-SPEC"]["sha256"] = "a" * 64
    data["sources"]["SRC-SPEC"]["kind"] = "reference"
    with pytest.raises(ValueError, match="独立规格与实现"):
        parse_model(dump_model(data))
    data["sources"]["SRC-SPEC"]["kind"] = "standard"
    parse_model(dump_model(data))
    data["sources"]["SRC-SPEC"]["kind"] = "spec"
    raw = dump_model(data)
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
    data = load_yaml_record(MODEL.read_text())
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
    raw = dump_model(data)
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
    data = load_yaml_record(MODEL.read_text())
    data["coverpoints"]["CP-RESET"]["bins"]["asserted"]["label"] = "有效"
    data["coverpoints"]["CP-ENABLE"]["bins"]["enabled"]["label"] = "有效"
    data["crosses"]["CROSS-CMD"]["bins"]["reset"]["label"] = "复位请求"
    data["crosses"]["CROSS-CMD"]["bins"]["both"]["label"] = "复位请求"
    raw = dump_model(data)
    plan = render_views(parse_model(raw), raw)["GenericBlock_verification_plan_zh.md"]
    matrix = plan.split("### CROSS-CMD · 4 个交叉分档")[1]
    assert "[有效（CP-RESET.asserted）](#CP-RESET.asserted)" in matrix
    assert "[有效（CP-ENABLE.enabled）](#CP-ENABLE.enabled)" in matrix
    for ref in ("CROSS-CMD.reset", "CROSS-CMD.both"):
        assert f"[复位请求（{ref}）](GenericBlock_trace.md#{ref})" in matrix
        assert f"[复位请求（{ref}）](#{ref})" in plan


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
    data = load_yaml_record(MODEL.read_text())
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
    raw = dump_model(data)
    plan = render_views(parse_model(raw), raw)["GenericBlock_verification_plan_zh.md"]
    assert "选择性交叉" in plan and "已列出 2/8 个组合" in plan
    assert "reset=0 且 enable=1；输入已知" in plan and "最后一步" in plan
    assert "共用一个计数门槛" in plan and "至少 3 次" in plan
    assert "[写入低半区数据](#CP-DATA.low) 或 " in plan


def test_exclusions_are_traceable_not_obligations():
    data = load_yaml_record(MODEL.read_text())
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
    raw = dump_model(data)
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
    data = load_yaml_record(MODEL.read_text())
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
            del review["plans"][0]["bins"]
    raw = dump_model(data)
    plan = render_views(parse_model(raw), raw)["GenericBlock_verification_plan_zh.md"]
    cross = plan.split("## 交叉覆盖")[1]
    assert "已列出 4/4" in cross and "共用一个计数门槛" not in cross
    assert cross.count("至少 1 次") == 2 and "忽略：复位优先" in cross
    del rows[0]["bins"]
    with pytest.raises(ValueError, match="未引用：CP-RESET.asserted"):
        parse_model(dump_model(data))


@pytest.mark.parametrize("threshold", [None, 0, -1, True, 1.5, "1"])
def test_counted_bins_require_a_positive_integer(threshold):
    data = load_yaml_record(MODEL.read_text())
    slot = data["coverpoints"]["CP-RESET"]["bins"]["asserted"]
    if threshold is None:
        del slot["at_least"]
    else:
        slot["at_least"] = threshold
    with pytest.raises(ValueError, match="at_least"):
        parse_model(dump_model(data))


def test_transition_does_not_depend_on_set_member_order():
    data = load_yaml_record(MODEL.read_text())
    slots = data["coverpoints"]["CP-SEQUENCE"]["bins"]
    slots["pair"]["match"] = deepcopy(slots["first"]["match"])
    slots["pair"]["match"]["steps"][0]["values"].reverse()
    with pytest.raises(ValueError, match="重复的时序分档"):
        parse_model(dump_model(data))


def test_transition_wildcards_share_the_coverpoint_width():
    data = load_yaml_record(MODEL.read_text())
    match = data["coverpoints"]["CP-SEQUENCE"]["bins"]["pair"]["match"]
    match["steps"] = [
        {"kind": "wildcard", "pattern": pattern} for pattern in ("0?", "1??")
    ]
    with pytest.raises(ValueError, match="等宽"):
        parse_model(dump_model(data))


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
    data = load_yaml_record(MODEL.read_text())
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
                del review["plans"][0]["bins"]
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(dump_model(data))


def test_large_full_cross_reports_only_a_bounded_sample_of_missing_tuples():
    data = load_yaml_record(MODEL.read_text())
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
        parse_model(dump_model(data))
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
    data = load_yaml_record(MODEL.read_text())
    slot = data["crosses"]["CROSS-CMD"]["bins"]["both"]
    slot.update(policy=policy, reason="测试理由", sources=["SRC-RESET"])
    if change != "threshold":
        del slot["at_least"]
    if change in {"reason", "sources"}:
        del slot[change]
    elif change == "unknown":
        slot["sources"] = ["SRC-UNKNOWN"]
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(dump_model(data))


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
    data = load_yaml_record(MODEL.read_text())
    data["coverpoints"]["CP-DATA"]["bins"]["low"]["match"] = match
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(dump_model(data))


@pytest.mark.parametrize("pattern,diagnostic", [("?0", "重叠"), ("1??", "等宽")])
def test_wildcard_partition(pattern, diagnostic):
    data = load_yaml_record(MODEL.read_text())
    slots = data["coverpoints"]["CP-DATA"]["bins"]
    slots["low"]["match"] = {"kind": "wildcard", "pattern": "0?"}
    slots["high"]["match"] = {"kind": "wildcard", "pattern": pattern}
    with pytest.raises(ValueError, match=diagnostic):
        parse_model(dump_model(data))
