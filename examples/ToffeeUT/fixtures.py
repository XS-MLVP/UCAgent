"""Reuse Toffee's DUT registration and capture for the directed examples."""

from importlib import import_module
import json
from pathlib import Path

import pytest
from toffee import Bin, CoverGroupDef, CoverPointDef, Scoreboard


@pytest.fixture
def native_dut(request, toffee_register_dut, toffee_ut_sim_args):
    """Register an isolated Picker instance before writes, clocks or reset."""
    metadata = json.loads(Path(__file__).with_name("workspace.json").read_text())
    dut_name, = metadata["duts"]
    dut_class = getattr(import_module(f"ut_project.dut.{dut_name}"), f"DUT{dut_name}")
    seed = request.config.getoption("toffee_ut_seed")
    seed_args = {"vcs": [f"+ntb_random_seed={seed}"], "verilator": [f"+verilator+seed+{seed}"]}
    args = seed_args.get(dut_class.SIMULATOR, [])
    dut = dut_class(*toffee_ut_sim_args(dut_class, *args))
    try:
        toffee_register_dut(dut)
        if args:
            request.node.user_properties.append(("toffee_ut_seed", seed))
        yield dut
    finally:
        dut.Finish()


@pytest.fixture
def verify(request, ut_check):
    """Sample exact directed scenarios and compare independent outputs with Toffee."""
    scoreboard = Scoreboard("directed example")
    bins = {name: Bin.values(i) for i, name in enumerate(request.module.CATEGORIES)}
    point = CoverPointDef("stimulus", bins, description="[CK-RESULT] stimulus at comparison")
    coverage = CoverGroupDef("directed", (point,)).instantiate("scenario")

    def compare(actual, expected, category=None):
        """Count the observation and check it with the expected logical value."""
        if category is not None:
            coverage.sample({"stimulus": request.module.CATEGORIES.index(category)})
            return ut_check(f"M-{category}", expected=expected, actual=actual)
        scoreboard.check(expected=expected, actual=actual)

    return compare
