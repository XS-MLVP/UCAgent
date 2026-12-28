"""Check the functional-coverage model gates, their shared batch evidence and stage ordering."""

import json
from pathlib import Path

import pytest

from toffee_ut.workspace.specifications import read_spec
from toffee_ut.workspace.testbench_analysis import coverage_implementation
from toffee_ut.workspace.paths import digest, write_json
from toffee_ut.checkers.rules import coverage_model, line_coverage
from toffee_ut.checkers.project_audit import StageCheckContext


def prepare_design(project, contract_writer):
    """Attach one behavior group and one checkpoint to the fixture requirement."""
    root = project / "ut_project"
    design_path = root / "docs/spec/design/Block.md"
    design = read_spec(design_path, "design", "Block")
    design["behavior_groups"] = [{"id": "G1", "behavior": "Input identity",
                                  "source": "inputs/interface.md", "responsibility": "Block",
                                  "requirements": ["R1"]}]
    design["checkpoints"] = [{"id": "C1", "requirement": "R1",
                              "stimulus": "Offer one input", "observation": "Accepted response",
                              "comparison": "Compare input identity with output"}]
    contract_writer(design_path, design)
    return root


def make_ctx(project, phase, *, thresholds=None, line_coverage_required=False):
    """Build the integration context exactly as the stage and tool entrypoints do."""
    return StageCheckContext(str(project), "ut_project", "Block", phase,
                             line_coverage_required=line_coverage_required, thresholds=thresholds, seed=17)


def write_model(root, description):
    """Write a small CoverGroupDef model whose point description names a checkpoint."""
    path = root / "testbenches/block/coverage.py"
    path.write_text('"""Coverage model for the controlled fixture."""\n'
                    "from toffee import Bin, CoverGroupDef, CoverPointDef\n\n"
                    f'POINT = CoverPointDef("value", {{"one": Bin.values(1)}}, description="{description}")\n'
                    'GROUP = CoverGroupDef("checks", (POINT,))\n')
    return path


def write_wiring(root, source):
    """Write a non-executed verification source that declares a sampling entry."""
    path = root / "testbenches/block/env.py"
    path.write_text(source)
    return path


def test_coverage_batch_items_share_exact_evidence_with_both_gates(project, contract_writer):
    """A stray module string and global sampling cannot independently prove a checkpoint."""
    root = prepare_design(project, contract_writer)
    model = write_model(root, "response identity; [C1] is deferred")
    model.write_text(model.read_text().replace(
        "from toffee import Bin, CoverGroupDef, CoverPointDef",
        'from toffee import Bin, CoverGroupDef, CoverPointDef\n\nCHECKPOINT_NOTE = "C1"'))
    items = coverage_model.coverage_batch_items(make_ctx(project, "coverage_checks"))
    assert items["source"] == ["C1"] and items["generated"] == [] and items["missing"] == ["C1"]

    groups = coverage_model.coverage_groups(make_ctx(project, "coverage_groups"))
    assert groups["ok"] and groups["phase"] == "coverage_groups"
    points = coverage_model.coverage_points(make_ctx(project, "coverage_points"))
    assert not points["ok"] and points["error_code"] == "UT_COVERAGE_CHECKPOINTS_MISSING"
    assert points["observed"]["missing_checkpoints"] == ["C1"]
    assert "description" in points["next_action"] and "[CK-A, CK-B]" in points["next_action"]

    checks = coverage_model.coverage_checks(make_ctx(project, "coverage_checks"))
    integration = coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))
    assert checks["phase"] == "coverage_checks" and integration["phase"] == "coverage_integration"
    assert {checks["error_code"], integration["error_code"]} == {"UT_COVERAGE_CHECKPOINTS_MISSING"}

    write_model(root, "[C1] identity")
    definition = coverage_model.coverage_points(make_ctx(project, "coverage_points"))
    assert definition["ok"]
    unwired = coverage_model.coverage_batch_items(make_ctx(project, "coverage_checks"))
    assert unwired["generated"] == ["C1"] and unwired["missing"] == []
    assert coverage_model.coverage_checks(make_ctx(project, "coverage_checks"))["ok"]
    rejected = coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))
    assert not rejected["ok"] and rejected["error_code"] == "UT_COVERAGE_SAMPLING_UNWIRED"
    write_wiring(root, 'def not_yet_implemented(')
    assert make_ctx(project, "coverage_checks").check()["ok"]


def test_empty_coverage_definitions_cannot_confirm_sampling(project, contract_writer):
    """Literally empty bins, groups or bind fields do not become coverage definitions or confirmed wiring."""
    root = prepare_design(project, contract_writer)
    path = root / "testbenches/block/coverage.py"
    path.write_text('"""Empty containers are not a usable coverage model."""\n'
                    "from toffee import CoverGroupDef, CoverPointDef\n\n"
                    'POINT = CoverPointDef("value", {}, description="[C1]")\n'
                    'GROUP = CoverGroupDef("checks", ())\n')
    write_wiring(root, '"""Declared bind with no sampled fields."""\n'
                       "from toffee import Execution, RisingEdge\n"
                       "from ut_project.testbenches.block.coverage import GROUP\n\n"
                       "def wire(backend, clock):\n"
                       '    group = GROUP.instantiate("checks")\n'
                       "    group.bind(trigger=RisingEdge(clock), fields={})\n"
                       "    return Execution(backend, coverage=[group])\n")
    groups = coverage_model.coverage_groups(make_ctx(project, "coverage_groups"))
    points = coverage_model.coverage_points(make_ctx(project, "coverage_points"))
    checks = coverage_model.coverage_checks(make_ctx(project, "coverage_checks"))
    assert not groups["ok"] and groups["error_code"] == "UT_COVERAGE_GROUPS_MISSING"
    assert not points["ok"] and points["error_code"] == "UT_COVERAGE_POINTS_MISSING"
    assert not checks["ok"] and checks["error_code"] == "UT_COVERAGE_POINTS_MISSING"
    integration = coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))
    assert not integration["ok"] and integration["phase"] == "coverage_integration"


def test_empty_bind_fields_do_not_confirm_sampling(project, contract_writer):
    """A bind that names no sampled field is not a confirmed coverage entry."""
    root = prepare_design(project, contract_writer)
    write_model(root, "[C1]")
    write_wiring(root, '"""Valid group but an empty field binding."""\n'
                       "from toffee import Execution, RisingEdge\n"
                       "from ut_project.testbenches.block.coverage import GROUP\n\n"
                       "def wire(backend, clock):\n"
                       '    group = GROUP.instantiate("checks")\n'
                       "    group.bind(trigger=RisingEdge(clock), fields={})\n"
                       "    return Execution(backend, coverage=[group])\n")
    result = coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))
    assert not result["ok"] and result["error_code"] == "UT_COVERAGE_SAMPLING_UNWIRED", result


def test_bind_without_any_field_is_not_confirmed_sampling(project, contract_writer):
    """Only a trigger with no fields, pins or sample does not bind any observed value."""
    root = prepare_design(project, contract_writer)
    write_model(root, "[C1]")
    write_wiring(root, '"""A trigger alone does not name a sampled field."""\n'
                       "from toffee import Execution, RisingEdge\n"
                       "from ut_project.testbenches.block.coverage import GROUP\n\n"
                       "def wire(backend, clock):\n"
                       '    group = GROUP.instantiate("checks")\n'
                       "    group.bind(trigger=RisingEdge(clock))\n"
                       "    return Execution(backend, coverage=[group])\n")
    result = coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))
    assert not result["ok"] and result["error_code"] == "UT_COVERAGE_SAMPLING_UNWIRED", result


def test_bind_return_value_keeps_the_same_coverage_group(project, contract_writer):
    """A common `wired = group.bind(...)` alias is the same group, not an unwired object."""
    root = prepare_design(project, contract_writer)
    write_model(root, "[C1]")
    write_wiring(root, '"""Use the bind return value directly in Execution."""\n'
                       "from toffee import Execution, RisingEdge\n"
                       "from ut_project.testbenches.block.coverage import GROUP\n\n"
                       "def wire(backend, clock, value):\n"
                       '    group = GROUP.instantiate("checks")\n'
                       '    wired = group.bind(trigger=RisingEdge(clock), fields={"value": value})\n'
                       "    return Execution(backend, coverage=[wired])\n")
    result = coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))
    assert result["ok"] and result["sampling"] == "confirmed", result


def test_cross_module_group_factory_is_declared_and_left_to_the_run(project, contract_writer):
    """A project factory in another module is not guessed as confirmed, but it is not rejected as missing either."""
    root = prepare_design(project, contract_writer)
    write_model(root, "[C1]")
    (root / "testbenches/block/factory.py").write_text(
        '"""Factory returning one instantiated coverage group."""\n'
        "from ut_project.testbenches.block.coverage import GROUP\n\n"
        "def make_group():\n"
        '    return GROUP.instantiate("checks")\n')
    write_wiring(root, '"""Register a group produced by a cross-module factory."""\n'
                       "from toffee import Execution\n"
                       "from ut_project.testbenches.block.factory import make_group\n\n"
                       "def wire(backend):\n"
                       "    group = make_group()\n"
                       "    return Execution(backend, coverage=[group])\n")
    result = coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))
    assert result["ok"] and result["sampling"] == "declared", result
    assert "group" in result["unconfirmed"]


def test_coverage_checks_accepts_declared_sampling_without_a_run(project, contract_writer, monkeypatch):
    """Definition stages read the declared model and wiring, never a current full run."""
    root = prepare_design(project, contract_writer)
    write_model(root, "[C1]")
    write_wiring(root, '"""Sampling wiring only; this fixture is never executed."""\n'
                       "from toffee import Execution, RisingEdge\n\n"
                       "def wire(backend, clock, value, group):\n"
                       '    group.bind(trigger=RisingEdge(clock), fields={"value": value})\n'
                       "    return Execution(backend, coverage=[group])\n")
    monkeypatch.setattr("toffee_ut.verification_report.summary.current_run",
                        lambda *args, **kwargs: pytest.fail("definition stages must not read a run"))
    items = coverage_model.coverage_batch_items(make_ctx(project, "coverage_checks"))
    assert items["source"] == items["generated"] == ["C1"] and items["missing"] == []
    result = coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))
    assert result["ok"] and result["phase"] == "coverage_integration", result
    assert result["wired"] is True and result["sampling"] == "declared"
    assert result["unconfirmed"] == ["group"] and result["checkpoints"] == 1

    write_wiring(root, '"""Manual sampling from the consuming transaction path."""\n'
                       "class Observer:\n"
                       "    def observe(self, value):\n"
                       '        self.group.sample({"value": value})\n')
    assert coverage_model.coverage_checks(make_ctx(project, "coverage_checks"))["ok"]


def test_only_explicit_declarative_point_links_supply_coverage(project, contract_writer):
    """Neither a group's docstring nor an unrelated checkpoint ID can supply point credit."""
    root = prepare_design(project, contract_writer)
    path = root / "testbenches/block/coverage.py"
    path.write_text('''"""Declarative coverage model for the controlled fixture."""
from dataclasses import dataclass
import toffee.declarative as cov


@dataclass(frozen=True)
class Snapshot:
    value: int


@cov.coverpoint(description="[C1] value")
class ValuePoint(cov.CoverPoint[int]):
    zero = cov.Bin.values(0)
    one = cov.Bin.values(1)


@cov.covergroup(schema_id="block.value", contract="stable-sample/v1")
class ValueCoverage(cov.CoverGroup[Snapshot]):
    """[C1] group comment only"""
    value = ValuePoint()
''')
    write_wiring(root, '"""Register the declarative runtime with one Execution."""\n'
                       "from toffee import Execution, RisingEdge\n"
                       "from ut_project.testbenches.block.coverage import ValueCoverage\n\n"
                       "def wire(backend, clock, value):\n"
                       '    group = ValueCoverage(instance="block.value")\n'
                       '    group.bind(trigger=RisingEdge(clock), fields=[value])\n'
                       "    return Execution(backend, coverage=[group.runtime])\n")
    ctx = make_ctx(project, "coverage_integration")
    wired = coverage_model.coverage_integration(ctx)
    assert wired["ok"] and wired["sampling"] == "confirmed", wired

    model = coverage_implementation(ctx.layout)
    assert model["checkpoints"] == {"C1"}
    path.write_text(path.read_text().replace('[C1] value', '[C2] value'))
    stale = coverage_model.coverage_points(make_ctx(project, "coverage_points"))
    assert not stale["ok"] and stale["observed"]["missing_checkpoints"] == ["C1"]
    assert stale['observed']['unknown_checkpoints'] == ['C2']


def test_coverage_gates_keep_their_stage_order(project, contract_writer):
    """Each gate names its own phase and repair action before the batch reconciliation."""
    root = prepare_design(project, contract_writer)
    missing = coverage_model.coverage_groups(make_ctx(project, "coverage_groups"))
    assert not missing["ok"] and missing["phase"] == "coverage_groups"
    assert missing["error_code"] == "UT_COVERAGE_GROUPS_MISSING"
    assert missing["artifact"].endswith("testbenches/block/coverage.py")

    write_model(root, "[C1]")
    points = coverage_model.coverage_points(make_ctx(project, "coverage_points"))
    assert points["ok"] and points["phase"] == "coverage_points"
    checks = coverage_model.coverage_checks(make_ctx(project, "coverage_checks"))
    assert checks["ok"] and checks["phase"] == "coverage_checks"
    integration = coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))
    assert not integration["ok"] and integration["phase"] == "coverage_integration"
    assert integration["error_code"] == "UT_COVERAGE_SAMPLING_UNWIRED"
    assert coverage_model.coverage_groups(make_ctx(project, "coverage_groups"))["ok"]


@pytest.mark.parametrize("phase", ["coverage_groups", "coverage_points", "coverage_checks", "coverage_integration"])
def test_context_dispatch_reaches_every_configured_coverage_phase(project, contract_writer, phase):
    """Each coverage rule resolves by its existing phase name and reports that same phase."""
    root = prepare_design(project, contract_writer)
    write_model(root, "[C1]")
    write_wiring(root, '"""Structural sampling entry for the parent integration gate."""\n'
                       "from toffee import Execution, RisingEdge\n\n"
                       "def wire(backend, clock, value, group):\n"
                       '    group.bind(trigger=RisingEdge(clock), fields={"value": value})\n'
                       "    return Execution(backend, coverage=[group])\n")
    result = make_ctx(project, phase).check()
    assert result["ok"] and result["phase"] == phase, result


def integration_result(project, contract_writer, wiring):
    """Write one model and verification source, then run the parent integration gate."""
    root = prepare_design(project, contract_writer)
    write_model(root, "[C1]")
    write_wiring(root, wiring)
    return coverage_model.coverage_integration(make_ctx(project, "coverage_integration"))


@pytest.mark.parametrize("wiring", [
    '"""Unrelated standard-library sampling."""\n'
    "import random\n\n"
    "def pick():\n"
    "    return random.sample(range(8), 2)\n",
    '"""Unrelated seeded generator sampling."""\n'
    "import random\n\n"
    "def pick(seed):\n"
    "    rng = random.Random(seed)\n"
    "    return rng.sample(range(8), 2)\n",
    '"""Unrelated local object with a sample method."""\n'
    "def pick(picker):\n"
    "    return picker.sample(3)\n",
    '"""A helper that exposes instantiate() without a coverage declaration."""\n'
    "def build(factory):\n"
    '    item = factory.instantiate("checks")\n'
    '    item.sample({"value": 1})\n',
    '"""An unrelated object is bound and another object is registered."""\n'
    "from toffee import Execution\n\n"
    "def wire(backend, executor, clock, fields):\n"
    "    executor.bind(trigger=clock, fields=fields)\n"
    "    return Execution(backend, coverage=[object()])\n",
    '"""An unrelated generator stored on an observer."""\n'
    "import random\n\n"
    "class Observer:\n"
    "    def __init__(self, seed):\n"
    "        self.rng = random.Random(seed)\n"
    "    def pick(self):\n"
    "        return self.rng.sample(range(8), 2)\n",
])
def test_only_declared_coverage_groups_can_provide_a_sampling_entry(project, contract_writer, wiring):
    """A name, method or constructor outside the coverage model never wires the declared groups."""
    result = integration_result(project, contract_writer, wiring)
    assert not result["ok"], result
    assert result["error_code"] == "UT_COVERAGE_SAMPLING_UNWIRED"
    assert result["observed"]["sampling"] == "missing"


def test_bound_group_registered_by_identity_is_confirmed_with_keyword_options(project, contract_writer):
    """The same instantiated group is bound through **options and handed to Execution."""
    result = integration_result(
        project, contract_writer,
        '"""One group bound with keyword options and registered by identity."""\n'
        "from toffee import Execution, RisingEdge\n\n"
        "def wire(backend, clock, value):\n"
        '    group = GROUP.instantiate("checks")\n'
        '    options = {"trigger": RisingEdge(clock), "fields": {"value": value}}\n'
        "    group.bind(**options)\n"
        "    return Execution(backend, coverage=[group])\n")
    assert result["ok"] and result["wired"] is True and result["sampling"] == "confirmed", result


def test_bind_and_registration_must_name_the_same_group(project, contract_writer):
    """Binding one instance and registering another does not sample the declared model."""
    result = integration_result(
        project, contract_writer,
        '"""Bind one group and register a different one."""\n'
        "from toffee import Execution, RisingEdge\n\n"
        "def wire(backend, clock, value):\n"
        '    group = GROUP.instantiate("checks")\n'
        '    other = GROUP.instantiate("other")\n'
        '    group.bind(trigger=RisingEdge(clock), fields={"value": value})\n'
        "    return Execution(backend, coverage=[other])\n")
    assert not result["ok"] and result["error_code"] == "UT_COVERAGE_SAMPLING_UNWIRED", result


def test_manual_sampling_on_an_unresolved_attribute_is_declared_not_confirmed(project, contract_writer):
    """A self attribute sampling call is a static interface only until the run confirms it."""
    result = integration_result(
        project, contract_writer,
        '"""Manual sampling from the consuming transaction path."""\n'
        "class Observer:\n"
        "    def observe(self, value):\n"
        '        self.group.sample({"value": value})\n')
    assert result["ok"] and result["wired"] is True and result["sampling"] == "declared", result
    assert result["unconfirmed"] == ["group"]


def test_manual_sampling_on_a_declared_group_is_confirmed(project, contract_writer):
    """A sample() call on a group instantiated from the model is tied to that group."""
    result = integration_result(
        project, contract_writer,
        '"""Manual sampling of a group instantiated from the model."""\n'
        "def observe(value):\n"
        '    group = GROUP.instantiate("checks")\n'
        '    group.sample({"value": value})\n')
    assert result["ok"] and result["wired"] is True and result["sampling"] == "confirmed", result


def test_untyped_parameter_snapshot_sample_is_reported_as_an_interface(project, contract_writer):
    """A snapshot call on a helper parameter is declared, not silently confirmed or rejected."""
    result = integration_result(
        project, contract_writer,
        '"""Manual sampling delegated to a helper."""\n'
        "def observe(group, snapshot):\n"
        "    group.sample(snapshot)\n")
    assert result["ok"] and result["wired"] is True and result["sampling"] == "declared", result
    assert result["unconfirmed"] == ["group"]


def test_callback_sampling_on_a_declared_group_is_confirmed(project, contract_writer):
    """Passing the sample method of a declared group as a callback keeps the same identity."""
    result = integration_result(
        project, contract_writer,
        '"""Hand the group sample method to an observer callback."""\n'
        "def observe(callback):\n"
        '    group = GROUP.instantiate("checks")\n'
        "    callback(group.sample)\n")
    assert result["ok"] and result["sampling"] == "confirmed", result


def test_group_stored_on_self_is_confirmed(project, contract_writer):
    """A group instance assigned to self keeps its identity in a later sampling method."""
    result = integration_result(
        project, contract_writer,
        '"""Store the instantiated group on the observer, then sample it."""\n'
        "class Observer:\n"
        "    def __init__(self):\n"
        '        self.group = GROUP.instantiate("checks")\n'
        "    def observe(self, value):\n"
        '        self.group.sample({"value": value})\n')
    assert result["ok"] and result["sampling"] == "confirmed", result


def test_group_from_an_opaque_factory_on_self_is_declared(project, contract_writer):
    """A group built by an external helper is reported as a static interface only."""
    result = integration_result(
        project, contract_writer,
        '"""The helper owns the group construction; only the interface is visible here."""\n'
        "def build_group():\n"
        "    ...\n\n"
        "class Observer:\n"
        "    def __init__(self):\n"
        "        self.group = build_group()\n"
        "    def observe(self, value):\n"
        '        self.group.sample({"value": value})\n')
    assert result["ok"] and result["sampling"] == "declared", result
    assert result["unconfirmed"] == ["group"]


def test_annotation_references_do_not_declare_a_coverage_model(project, contract_writer):
    """Naming CoverGroupDef and CoverPointDef in a signature is not a definition."""
    root = prepare_design(project, contract_writer)
    (root / "testbenches/block/coverage.py").write_text(
        '"""Only names the Toffee types in a stub signature."""\n'
        "from toffee import Bin, CoverGroupDef, CoverPointDef\n\n\n"
        "def preview() -> tuple[CoverGroupDef, CoverPointDef]:\n"
        '    """Return the model types once implemented."""\n'
        "    raise NotImplementedError\n")
    groups = coverage_model.coverage_groups(make_ctx(project, "coverage_groups"))
    assert not groups["ok"] and groups["error_code"] == "UT_COVERAGE_GROUPS_MISSING", groups
    points = coverage_model.coverage_points(make_ctx(project, "coverage_points"))
    assert not points["ok"] and points["error_code"] == "UT_COVERAGE_POINTS_MISSING", points


def test_intermediate_project_base_class_still_declares_a_coverage_group(project, contract_writer):
    """A group class may reach a Toffee base through one project base class."""
    root = prepare_design(project, contract_writer)
    (root / "testbenches/block/coverage.py").write_text('''"""Declarative coverage through a local base class."""
from dataclasses import dataclass
import toffee.declarative as cov


@dataclass(frozen=True)
class Snapshot:
    value: int


@cov.coverpoint(description="[C1]")
class ValuePoint(cov.CoverPoint[int]):
    zero = cov.Bin.values(0)


class Base(cov.CoverGroup[Snapshot]):
    """Base for the registered group."""


class ValueCoverage(Base):
    value = ValuePoint()
''')
    groups = coverage_model.coverage_groups(make_ctx(project, "coverage_groups"))
    assert groups["ok"], groups
    points = coverage_model.coverage_points(make_ctx(project, "coverage_points"))
    assert points["ok"], points


def test_refine_tests_uses_runtime_functional_coverage_and_review(
    project, checked_evidence, contract_writer,
):
    """Definition success cannot stand in for executed functional coverage and a linked review."""
    from toffee import Bin, CoverGroupDef, CoverPointDef, CoverageDatabase

    root = prepare_design(project, contract_writer)
    write_model(root, "[C1]")
    write_wiring(root, '"""Sampling wiring only; this fixture is never executed."""\n'
                       "from toffee import Execution\n\n"
                       "def wire(backend, group):\n"
                       "    return Execution(backend, coverage=[group])\n")
    ctx = make_ctx(project, "refine_tests")

    missing = coverage_model.refine_tests(ctx)
    assert not missing["ok"] and missing["error_code"] == "UT_REFINE_REVIEW_MISSING"
    assert missing["observed"]["run"] == checked_evidence["record"]["run"]

    review = {"kind": "stage_evidence", "dut": "Block", "reviews": {"refine_tests": {
        "source": "inputs/interface.md", "run": checked_evidence["record"]["run"],
        "observation": "Checked the actual assertion and completion obligation for the active scenario",
        "next_action": "Keep the functional coverage and review current"}}}
    contract_writer(root / "docs/reviews/Block-stage-evidence.md", review)
    assert coverage_model.refine_tests(ctx)["ok"]

    review["reviews"]["refine_tests"]["run"] = "results/other"
    contract_writer(root / "docs/reviews/Block-stage-evidence.md", review)
    stale = coverage_model.refine_tests(ctx)
    assert not stale["ok"] and stale["error_code"] == "UT_REFINE_REVIEW_STALE"

    artifact = next(row for row in checked_evidence["manifest"]["artifacts"] if row["kind"] == "functional")
    coverage = CoverGroupDef("checks", (CoverPointDef("value", {"one": Bin.values(1)}),))
    CoverageDatabase([coverage.instantiate("unit-audit-only", capture=False)]).write_json(Path(artifact["path"]))
    artifact["sha256"] = digest(Path(artifact["path"]))
    review["reviews"]["refine_tests"]["run"] = checked_evidence["record"]["run"]
    contract_writer(root / "docs/reviews/Block-stage-evidence.md", review)
    blocked = coverage_model.refine_tests(ctx)
    assert not blocked["ok"] and blocked["error_code"] == "UT_FUNCTIONAL_COVERAGE_INCOMPLETE"


def test_refine_tests_accepts_dynamic_scenario_membership_from_the_current_run(
        project, checked_evidence, contract_writer):
    """Parameter-assigned scenario marks come from the recorded functional case, not literal source."""
    root = prepare_design(project, contract_writer)
    write_model(root, "[C1]")
    write_wiring(root, '"""Sampling wiring only; this fixture is never executed."""\n'
                       "from toffee import Execution\n\n"
                       "def wire(backend, group):\n"
                       "    return Execution(backend, coverage=[group])\n")
    path = root / "testbenches/block/tests/test_contract.py"
    path.write_text('import pytest\n'
                    '@pytest.mark.parametrize("value", [\n'
                    '    pytest.param(1, id="one", marks=pytest.mark.scenario("S1")),\n'
                    '])\n'
                    'def test_value(value):\n'
                    '    actual = int("1")\n'
                    '    assert actual == value\n')
    node = "testbenches/block/tests/test_contract.py::test_value[one]"
    original = next(iter(checked_evidence["cases"]["cases"].values()))
    checked_evidence["cases"]["cases"] = {node: original}
    review = {"kind": "stage_evidence", "dut": "Block", "reviews": {"refine_tests": {
        "source": "inputs/interface.md", "run": checked_evidence["record"]["run"],
        "observation": "Checked the actual assertion and completion obligation for the active scenario",
        "next_action": "Keep the functional coverage and review current"}}}
    contract_writer(root / "docs/reviews/Block-stage-evidence.md", review)
    ctx = make_ctx(project, "refine_tests")
    # Renaming the recorded node alone cannot transfer another node's coverage.
    assert coverage_model.refine_tests(ctx)['error_code'] == 'UT_FUNCTIONAL_COVERAGE_INCOMPLETE'
    artifact, = (a for a in checked_evidence['manifest']['artifacts'] if a['kind'] == 'functional')
    report = json.loads(Path(artifact['path']).read_bytes())
    report['test_cases'][0]['nodeid'] = node
    write_json(artifact['path'], report)
    artifact['sha256'] = digest(artifact['path'])
    assert coverage_model.refine_tests(ctx)["ok"]

    original["selftest"] = True
    selftest = coverage_model.refine_tests(ctx)
    assert not selftest["ok"] and selftest["error_code"] == "UT_REFINE_RUN_INCOMPLETE"
    assert "missing_scenarios" in selftest["observed"]["problems"]


def test_line_coverage_entry_keeps_the_existing_bounded_contract(project, monkeypatch):
    """The integration entry returns the same current-run diagnosis and success projection."""
    ctx = make_ctx(project, "line_coverage", line_coverage_required=True)

    def missing(*args, **kwargs):
        """Expose a missing full run when this phase requires coverage."""
        raise FileNotFoundError("missing latest run")

    monkeypatch.setattr(line_coverage, "current_run", missing)
    assert make_ctx(project, 'line_coverage', line_coverage_required=False).check() == {
        'ok': True, 'phase': 'line_coverage', 'required': False, 'state': 'not_required'}
    failed = line_coverage.line_coverage(ctx)
    assert failed["ok"] is False and failed["phase"] == "line_coverage"
    assert failed["error_code"] and failed["next_action"] and "RunToffee()" in failed["next_action"]

    monkeypatch.setattr(line_coverage, "current_run", lambda *args, **kwargs: {"record": {"run": "results/current"}})
    def coverage(*args, **kwargs):
        """Require explicit handoff of the stage's policy even if the record omits it."""
        assert kwargs['line_coverage_required'] is True
        return {"review": {"state": "complete"}, "targets": {"line": {"state": "met"}}}

    monkeypatch.setattr("toffee_ut.simulation.native_coverage.coverage_data", coverage)
    passed = line_coverage.line_coverage(ctx)
    assert passed["ok"] is True and passed["phase"] == "line_coverage"
    assert passed["targets"] == {"line": {"state": "met"}}
    dispatched = ctx.check()
    assert dispatched["ok"] is True and dispatched["phase"] == "line_coverage"
