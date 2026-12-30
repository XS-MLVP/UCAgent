import pytest
from rca.claim_review.probes import generate_pairs
from rca.claim_review.supplements import check_groups
from rca import evidence_workflows as ew


def test_pre_request_interventions():
    pairs = generate_pairs(65, 6, [-5, -2, -1], [1, 3], width=12)
    assert len(pairs) == 12
    for pair in pairs:
        a, b = pair["reference"], pair["perturbation"]
        assert len(b) == 2 and a.items() <= b.items()
        assert all(t < 0 and x % 64 == 1 for t, x in b.items())
        assert len(set(b.values())) == 2


@pytest.mark.parametrize(
    "times,masks",
    [
        ([-1], [1]),
        ([-1, 0], [1]),
        ([-1, -1], [1]),
        ([-1, -2], [0]),
        ([-1, -2], [64]),
        ([-1, -2], range(1, 14)),
    ],
)
def test_invalid_probe(times, masks):
    with pytest.raises(ValueError):
        generate_pairs(65, 6, times, masks, width=12)


def test_dynamic_static_opposition():
    items = [
        dict(item=k, parts=[dict(i=1, result=v, conflict=False)])
        for k, v in [("D01", "rtl"), ("S02", "refuted")]
    ]
    group = dict(driver="x", obligation="y", members=["D01-1", "S02-1"])
    (row,) = check_groups(items, [group])
    assert row["cross_opposition"] and row["status"] == "conflict"
    items[1]["parts"][0].update(result="rtl", conflict=True)
    (row,) = check_groups(items, [group])
    assert not row["cross_opposition"] and row["status"] == "conflict"
    with pytest.raises(ValueError):
        check_groups(items, [group, group])


def test_original_cannot_read_supplement(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ew, "bound", lambda *args: (None, dict(schema=9, plan={"intent_supplement": {"x": 1}}))
    )
    tool = ew.InitialEvidence(workspace=str(tmp_path), project="ut_project", dut="Demo", cfg=None)
    with pytest.raises(ValueError, match="separate original"):
        tool._run()
