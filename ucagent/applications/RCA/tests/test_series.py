import json
import pytest
from ucagent import Config
from rca.plugin import configure
from rca.review import ReviewChecker
from rca.series import study, replay_review, role_names, rounds, overlap
from test_review import packet as packet, opinions, write


def install_rounds(packet):
    original = opinions(packet)
    for n in range(1, 4):
        for role, base in role_names(3, n).items():
            row = dict(original[base], role=role)
            write(packet / f"rca_output/{role}.json", row)


def test_three_round_contract_and_read_only_replay(packet):
    install_rounds(packet)
    cfg = Config(
        dict(
            runtime_options=dict(agent_mode="multi", rca_rounds=3),
            multi=dict(super=dict(delegation={}), sub=dict(profiles={})),
        )
    )
    configure(cfg, dict(DUT="Ready", WORKSPACE=str(packet), OUT="rca_output"))
    assert len(cfg.get_value("multi.super.delegation.task_contracts").as_dict()) == 9
    checker = ReviewChecker("Ready", cfg=cfg)
    checker.set_workspace(str(packet))
    passed, result = checker.do_check(is_complete=True)
    assert passed
    assert len(result["rounds"]) == 3 and len(result["comparisons"]) == 3
    assert all(pair["supported_axes"]["jaccard"] == 1 for pair in result["comparisons"])
    assert replay_review(packet, expected_rounds=3) == result
    with pytest.raises(ValueError, match="Round count"):
        replay_review(packet, expected_rounds=1)
    file = packet / "rca_output/r2_test.json"
    data = json.loads(file.read_bytes())
    data["findings"]["driver"]["state"] = "rules_out"
    write(file, data)
    assert study(packet, "Ready", 3)["comparisons"][0]["changed"] == ["driver"]
    with pytest.raises(ValueError, match="differs"):
        replay_review(packet)
    with pytest.raises(ValueError):
        study(packet, "Ready", 1)


@pytest.mark.parametrize("value", [0, False, 2, "3", 4])
def test_invalid_rounds(value):
    with pytest.raises(ValueError):
        rounds(value)


def test_missing_and_reused_panels_fail(packet):
    install_rounds(packet)
    missing = packet / "rca_output/r2_design.json"
    missing.unlink()
    with pytest.raises(ValueError):
        study(packet, "Ready", 3)
    missing.write_bytes((packet / "rca_output/r1_design.json").read_bytes())
    with pytest.raises(ValueError):
        study(packet, "Ready", 3)
    assert overlap(set(), set())["jaccard"] is None


def test_series_export_checks_ownership_provenance_and_empty_labels(tmp_path):
    from hashlib import sha256
    from rca.history import history

    path = tmp_path / "series.json"
    panels = [
        dict(
            number=i,
            sections={"s": dict(source="a" * 64, claims={"x": "rtl" if i != 2 else "test", "z": "open"})},
            families={"m": {"s": ["x"]}, "n": {"s": []}},
        )
        for i in (1, 2, 3)
    ]

    def run():
        write(path, dict(format="rca-series-v1", rounds=panels))
        return history(path, sha256(path.read_bytes()).hexdigest(), 3)

    answer = run()
    assert answer["frequency"]["families"] == {"m": 2, "n": 0}
    assert answer["comparisons"][0]["sections"]["jaccard"] == 0
    assert answer["mean_jaccard"] == {"sections": 1 / 3, "families": 1 / 3}
    assert answer["rounds"][1]["missing"] == ["n"]
    assert answer["rounds"][1]["unassigned"] == [("s", "z")]
    with pytest.raises(ValueError, match="Pin"):
        history(path, None)
    panels[1]["families"]["n"]["s"] = ["x"]
    with pytest.raises(ValueError, match="duplicate"):
        run()
    panels[1]["sections"]["s"]["source"] = "b" * 64
    with pytest.raises(ValueError, match="inventory"):
        run()
