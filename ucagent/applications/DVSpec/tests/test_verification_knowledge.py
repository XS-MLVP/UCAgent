"""Exercise catalog integrity, bidirectional lookup and optional plan review."""

import json
import re
from collections import Counter

import pytest
from dvspec import SPEC
from dvspec.knowledge import load_catalog, main
from dvspec.knowledge_review import review_features
from dvspec.model_yaml import dump_model, load_yaml_record

EXAMPLE = SPEC / "Extensions/knowledge_review.json"


def query(capsys, *args):
    """Capture the public machine-readable result."""
    main([*args, "--json"])
    return json.loads(capsys.readouterr().out)


def test_catalog_integrity():
    """Reject dangling, ambiguous, duplicated or incomplete definitions."""
    catalog = load_catalog()
    assert catalog["notice"].strip() and catalog["review_questions"]
    assert all(question.strip() for question in catalog["review_questions"])
    assert "\ufffd" not in json.dumps(catalog, ensure_ascii=False)
    topics = catalog["topics"]
    rules = catalog["behaviors"]
    patterns = catalog["scenarios"]
    identifiers = [*topics, *rules, *patterns]
    assert len(identifiers) == len(set(identifiers))
    assert all(re.fullmatch("[a-z][a-z0-9_]*", key) for key in identifiers)
    assert set(catalog["layers"]) == {"general", "basic", "domain", "project"}
    assert {topic["layer"] for topic in topics.values()} == set(catalog["layers"]) - {
        "general"
    }
    assert all(topic["name"].strip() for topic in topics.values())
    assert set(topics) == {topic for rule in rules.values() for topic in rule["topics"]}
    for rule in rules.values():
        layers = {topics[topic]["layer"] for topic in rule["topics"]}
        assert len(layers) == 1 and len(rule["topics"]) == len(set(rule["topics"]))
        assert "scenarios" not in rule
        for field in ("name", "applies_when", "confirm", "behavior"):
            assert rule[field].strip()
        if layers != {"basic"}:
            assert rule["source"].strip()
    for pattern in patterns.values():
        assert pattern["name"].strip() and pattern["trigger"].strip()
        assert pattern["risks"] and all(risk.strip() for risk in pattern["risks"])
    pairs = {(pair["behavior"], pair["scenario"]) for pair in catalog["bindings"]}
    assert len(pairs) == len(catalog["bindings"])
    assert {rule for rule, pattern in pairs} == set(rules)
    assert {pattern for rule, pattern in pairs} == set(patterns)
    for pair in catalog["bindings"]:
        for field in ("name", "fault", "stimulus", "sample", "coverage", "check"):
            assert pair[field].strip()
        if "requires" in pair:
            assert pair["requires"].strip()


def test_index_and_full_export(capsys):
    """The index exposes both directions; full JSON retains all definitions."""
    catalog = load_catalog()
    main([])
    text = capsys.readouterr().out
    assert catalog["review_questions"][0] in text
    assert all(key in text for key in [*catalog["behaviors"], *catalog["scenarios"]])
    assert query(capsys) == catalog


def test_transaction_patterns_distinguish_delivery_from_missing_response(capsys):
    catalog = query(capsys, "transaction")
    pairs = {
        f"{item['behavior']}.{item['scenario']}": item for item in catalog["bindings"]
    }
    assert (
        "response_match.younger_first" in pairs and "response_match.reuse_id" in pairs
    )
    assert "到期" in pairs["response_progress.deadline"]["check"]
    assert "无期限" in pairs["response_progress.wait_resume"]["check"]
    assert "重复响应" in pairs["response_match.younger_first"]["check"]
    reverse = query(capsys, "--scenario", "younger_first")
    assert {"response_match", "rob_in_order"} <= reverse["behaviors"].keys()


def test_two_way_queries_do_not_create_a_cartesian_product(capsys):
    """A shared pattern can serve several rules, but only by explicit binding."""
    forward = query(capsys, "register_load")
    assert {"back_to_back", "after_reset"} <= forward["scenarios"].keys()
    reverse = query(capsys, "--scenario", "back_to_back")
    assert {"register_load", "fifo_order", "sink_transfer"} <= reverse[
        "behaviors"
    ].keys()
    assert all(pair["scenario"] == "back_to_back" for pair in reverse["bindings"])
    assert not query(capsys, "register_hold", "--scenario", "back_to_back")["bindings"]
    assert not query(capsys, "register_hold", "--risk", "异常")["bindings"]


def test_union_filter_and_check_context(capsys):
    """Preserve prerequisites and keep behavior-specific checks distinct."""
    result = query(capsys, "reset", "fifo", "fifo_reset", "--risk", "恢复")
    assert [pair["behavior"] for pair in result["bindings"]].count("fifo_reset") == 1
    result = query(capsys, "fifo", "--scenario", "full_exchange")
    assert {"fifo_level", "fifo_order"} <= result["behaviors"].keys()
    assert len({pair["check"] for pair in result["bindings"]}) >= 2
    main(["fifo", "--scenario", "full_exchange"])
    text = capsys.readouterr().out
    for pair in result["bindings"]:
        for field in ("requires", "fault", "stimulus", "sample", "coverage", "check"):
            assert pair[field] in text


def test_layer_scope_and_cross_topic_risk(capsys):
    """Patterns are independent; a generic query does not assume a project."""
    general = query(capsys, "--layer", "general", "--risk", "等待")
    assert "stall_flush" in general["scenarios"]
    assert not general["behaviors"] and not general["bindings"]
    result = query(capsys, "--risk", "连续操作")
    assert {"register_load", "sink_transfer"} <= result["behaviors"].keys()
    assert all("连续操作" in item["risks"] for item in result["scenarios"].values())
    domain = query(capsys, "--layer", "domain")
    assert {"tlul", "rob", "sv39"} <= domain["topics"].keys()
    assert "xs_ctrlblock" not in domain["topics"]
    project = query(capsys, "--layer", "project")
    assert "DefaultConfig" in project["behaviors"]["xs_redirect_select"]["applies_when"]


def test_risk_queries_separate_attempts_acceptance_and_inflight_work(capsys):
    result = query(capsys, "transaction")
    pairs = {item["scenario"]: item for item in result["bindings"]}
    assert "不以 B 被接受" in pairs["request_while_busy"]["sample"]
    assert "不预设" in pairs["reset_inflight"]["check"]
    assert not query(capsys, "fsm", "--scenario", "reset_inflight")["bindings"]
    for topic, scenario in [
        ("fsm", "state_edge"),
        ("power", "wake_resume"),
        ("configuration", "config_sweep"),
    ]:
        assert len(query(capsys, topic, "--scenario", scenario)["bindings"]) == 1


@pytest.mark.parametrize(
    "args",
    [
        ["fifo", "unknown"],
        ["--risk", "unknown"],
        ["--scenario", "unknown"],
        ["fifo", "--layer", "general"],
        ["--plan", "missing"],
        ["--review", str(EXAMPLE), "--risk", "恢复"],
    ],
)
def test_invalid_queries_do_not_return_partial_results(args, capsys):
    """Do not silently hide missing candidates or filtered review obligations."""
    with pytest.raises(SystemExit) as error:
        main([*args, "--json"])
    assert error.value.code == 2
    output = capsys.readouterr()
    assert not output.out and output.err


@pytest.fixture
def example_plan(tmp_path):
    """Use the same canonical records as the linked example."""
    plan = tmp_path / "GenericBlock_model.yaml"
    plan.write_bytes((SPEC / "Model/example/GenericBlock_model.yaml").read_bytes())
    return plan


def test_documented_review_exposes_missing_consecutive_binding(example_plan, capsys):
    """No execution status follows from correct links or a declared mapping."""
    report = query(capsys, "--review", str(EXAMPLE))
    assert not report["plan_checked"]
    assert {row["status"] for row in report["items"]} == {"applicable", "excluded"}
    report = query(capsys, "--review", str(EXAMPLE), "--plan", str(example_plan))
    statuses = {row["target"]: row["status"] for row in report["items"]}
    assert Counter(statuses.values()) == {"excluded": 1, "linked": 5}
    assert statuses["fifo_reset.after_reset"] == "excluded"
    data = json.loads(EXAMPLE.read_text())
    del data["features"]["使能写入和保持"]["decisions"]["register_load.back_to_back"][
        "plan"
    ]
    missing = review_features(load_catalog(), data, example_plan)
    assert [
        item["target"] for item in missing["items"] if item["status"] == "unplanned"
    ] == ["register_load.back_to_back"]
    data["config"] = "Other"
    with pytest.raises(ValueError, match="配置"):
        review_features(load_catalog(), data, example_plan)


def test_missing_scope_and_decisions_are_not_silently_ignored():
    """Keep two interfaces independent even when they select the same topic."""
    inventory = {
        "module": "device",
        "config": "Generic",
        "features": {
            "first": {
                "topics": ["handshake"],
                "decisions": {
                    "source_hold.wait_resume": {
                        "applicable": False,
                        "basis": "receiver",
                    }
                },
            },
            "second": {
                "topics": ["handshake"],
                "required_scenarios": ["wraparound", "custom"],
            },
            "special": {"topics": ["unknown", "register"]},
            "explicit": {"topics": []},
        },
    }
    report = review_features(load_catalog(), inventory)
    statuses = {
        (row["feature"], row["target"]): row["status"] for row in report["items"]
    }
    assert statuses["first", "source_hold.wait_resume"] == "excluded"
    assert statuses["second", "source_hold.wait_resume"] == "pending"
    assert (
        statuses["second", "wraparound"] == statuses["second", "custom"] == "no_binding"
    )
    assert statuses["special", "unknown"] == statuses["explicit", "—"] == "unmapped"


@pytest.mark.parametrize(
    "field,other",
    [
        ("scenario", "SCN-RESET"),
        ("bins", ["CROSS-CMD.reset"]),
        ("bins", ["CROSS-CMD.both", "CROSS-CMD.reset"]),
        ("check", "BEH-LOAD.input"),
        ("target", "TP-UPDATE"),
    ],
)
def test_plan_links_require_the_same_binding(example_plan, field, other):
    """Every individual ID exists, but not in this combination."""
    data = json.loads(EXAMPLE.read_text())
    data["features"]["同步复位"]["decisions"]["reset_value.simultaneous"]["plan"][
        field
    ] = other
    report = review_features(load_catalog(), data, example_plan)
    targets = {item["target"]: item["status"] for item in report["items"]}
    assert targets["reset_value.simultaneous"] == "broken_link"


@pytest.mark.parametrize(
    "decision",
    [
        {"applicable": False, "basis": "  "},
        {"applicable": "false", "basis": "no register"},
        {
            "applicable": False,
            "basis": "no register",
            "plan": {
                "target": "TP-WRITE",
                "check": "BEH-WRITE.input",
            },
        },
    ],
)
def test_invalid_decisions_cannot_exclude_work(decision):
    """Exclusions need an explicit boolean and a nonempty basis."""
    data = {
        "module": "device",
        "config": "Generic",
        "features": {
            "write": {
                "topics": ["register"],
                "decisions": {"register_load.back_to_back": decision},
            }
        },
    }
    with pytest.raises(ValueError):
        review_features(load_catalog(), data)


def test_ambiguous_or_unrelated_decisions_are_rejected(tmp_path, capsys):
    """Do not let duplicate keys or stale assumptions override a feature."""
    review = tmp_path / "review.json"
    review.write_text('{"module":"first", "module":"second", "features":{}}')
    with pytest.raises(SystemExit):
        main(["--review", str(review)])
    assert "重复" in capsys.readouterr().err
    data = json.loads(EXAMPLE.read_text())
    data["features"]["同步复位"]["topics"] = ["fifo"]
    with pytest.raises(ValueError, match="reset_value"):
        review_features(load_catalog(), data)


def test_unusable_plan_is_not_reported_as_a_successful_review(example_plan, capsys):
    """Reject duplicates, dangling references and incomplete inputs."""
    plan = load_yaml_record(example_plan.read_text())
    del plan["behaviors"]["BEH-CLEAR"]["checks"]["zero"]
    for content in (dump_model(plan), "version: 10\nversion: 10", "[", "[]"):
        example_plan.write_text(content)
        with pytest.raises(SystemExit) as error:
            main(["--review", str(EXAMPLE), "--plan", str(example_plan), "--json"])
        assert error.value.code == 2
        assert not capsys.readouterr().out
