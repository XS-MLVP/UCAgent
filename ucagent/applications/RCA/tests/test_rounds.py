from itertools import product
import pytest

from rca.rounds import RoundPlan


def test_default_and_three(tmp_path):
    assert RoundPlan(("Core",)).keys == ("1/Core",)
    plan = RoundPlan(("Core", "Bus"), 3).register(tmp_path)
    expected = [f"{n}/{dut}" for n, dut in product(range(1, 4), ("Core", "Bus"))]
    assert RoundPlan.read(tmp_path) == plan
    assert plan.keys == tuple(expected)
    plan.check(expected)
    for invalid in (expected[:-1], expected + ["1/Bus"], expected + ["4/Bus"]):
        with pytest.raises(ValueError):
            plan.check(invalid)
    with pytest.raises(ValueError, match="changed"):
        RoundPlan(plan.units).register(tmp_path)
    assert plan.register(tmp_path) == plan


@pytest.mark.parametrize(
    "units,n", [(("Top",), 2), (("Top",), True), ((), 1), (("A", "A"), 3), (("../Top",), 1)]
)
def test_invalid_selection(units, n):
    with pytest.raises(ValueError):
        RoundPlan(units, n)


def test_no_relabel(tmp_path):
    (tmp_path / "1").mkdir()
    with pytest.raises(ValueError, match="relabel"):
        RoundPlan(("Top",)).register(tmp_path)
