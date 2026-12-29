"""Check distinct restored stage gates against actual files and controlled receipts."""

from copy import deepcopy
from pathlib import Path
from shutil import copytree

import pytest

from toffee_ut.workspace.specifications import read_spec
from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.verification_report.summary import summarize
from toffee_ut.checkers import ToffeeUTChecker, ToffeeUTExecutionBatchChecker, ToffeeUTSourceBatchChecker
from toffee_ut.workspace.paths import digest, write_json
from toffee_ut.workspace.project_setup import inspect_inputs
from toffee_ut.plugin import get_plugin
from toffee_ut.simulation.pytest_runner import run_tests
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import LoadedPlugin, create_plugin_checker_registry
from ucagent.core.stage.vstage import get_root_stage
from ucagent.core.tools.fileops import ReadTextFile
from ucagent.util.functions import copy_skill_files


def prepare_design(project, contract_writer):
    """Attach one real fixture source to each original function group and checkpoint."""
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


@pytest.mark.parametrize("phase,summary", [
    ("groups", "[FG: 1]"), ("points", "[FC: 1]"), ("checkpoints", "[CK: 1]"),
    ("refine", "[场景: 1 | 矩阵: 1]"), ("templates", "[场景: 1 | 模板文件: 1]"),
])
def test_stage_counts_survive_restore_without_reading_artifacts(
        project, contract_writer, attach_batch_checker, phase, summary, monkeypatch):
    """Render accepted audit counts from the snapshot and drop them on revalidation."""
    root = prepare_design(project, contract_writer)
    checker = attach_batch_checker(ToffeeUTChecker(phase, dut="Block"))
    stage = checker.get_stage()
    assert summary not in stage.title()
    assert checker.do_check(is_complete=True)[0]
    assert summary in stage.title()
    stage.is_complete = True
    checker.stage_manager.save_stage_info()
    saved = checker.stage_manager.ucagent_info["stages_info"][str(checker.stage_manager.stage_index)]
    stage.meta_data = deepcopy(saved["meta_data"])
    restored = attach_batch_checker(ToffeeUTChecker(phase, dut="Block"))
    before = deepcopy(stage.meta_data)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", lambda *a, **kw: pytest.fail("stage display read an artifact"))
        for _ in range(3):
            assert summary in stage.title()
    assert stage.meta_data == before
    (root / "docs/spec/design/Block.md").write_text("incomplete")
    (root / "docs/spec/verification/Block.md").write_text("incomplete")
    stage.invalidate_acceptance()
    restored.on_init()
    assert not restored.do_check()[0]
    assert summary not in stage.title()


def test_original_design_gates_are_separate_and_fingerprint_current_sources(project, contract_writer, attach_batch_checker):
    """A typed fixture can progress through each gate, but cannot invent missing line mapping."""
    root = project / "ut_project"
    inventory = inspect_inputs(project, "Block", documents=["inputs/interface.md"],
                               rtl_dirs=["inputs/Block.sv"], mode="provided")
    write_json(root / "results/input_inventory.json", inventory)
    assert audit_project(project, "Block", phase="requirements")["ok"]
    assert audit_project(project, "Block", phase="dut")["ok"]
    path = root / 'docs/spec/design/Block.md'
    design = read_spec(path, 'design', 'Block')
    del design['behavior_groups']
    contract_writer(path, design)
    assert "behavior_groups" in audit_project(project, "Block", phase="groups")["error"]
    root = prepare_design(project, contract_writer)
    for phase in ("groups", "points", "checkpoints", "refine"):
        assert audit_project(project, "Block", phase=phase)["ok"], phase
    design = root / "docs/spec/design/Block.md"
    inventory["documents"][design.relative_to(project).as_posix()] = digest(design)
    write_json(root / "results/input_inventory.json", inventory)
    assert not audit_project(project, "Block", phase="line_map")["ok"]
    input_file = project / "inputs/interface.md"
    contract_writer(root / "docs/spec/verification/Block-line-map.md", {
        "kind": "line_map", "dut": "Block",
        "sources": [{"path": "inputs/interface.md",
                     "lines": [{"start": 1, "end": len(input_file.read_text().splitlines()),
                                "checkpoint": "C1"}]}]})
    assert not audit_project(project, "Block", phase="line_map")["ok"]
    checker = ToffeeUTSourceBatchChecker("line_map", dut="Block")
    attach_batch_checker(checker)
    assert checker.do_check()[0]
    assert audit_project(project, "Block", phase="line_map")["ok"]
    assert checker._current_items() == (["inputs/interface.md"], ["inputs/interface.md"])
    input_file.write_text(input_file.read_text() + "New requirement not mapped\n")
    result = audit_project(project, "Block", phase="line_map")
    assert not result["ok"] and "inputs/interface.md" in result["error"]
    assert '重新启动任务' in result['next_action'] and 'inspect' not in result['next_action']
    passed, result = checker.do_check()
    assert not passed and '重新启动任务' in result['next_action']


def test_line_mapping_requires_rechecking_the_changed_input_only(project, contract_writer, attach_batch_checker):
    """Updating the inventory cannot silently bind an old mapping to a changed input."""
    root = prepare_design(project, contract_writer)
    extra = project / "inputs/addendum.md"
    extra.write_text("Additional supporting details\n")
    files = ["inputs/interface.md", "inputs/addendum.md"]
    inventory = root / "results/input_inventory.json"
    write_json(inventory, inspect_inputs(project, "Block", documents=files, rtl_dirs=["inputs/Block.sv"]))
    path = root / "docs/spec/verification/Block-line-map.md"
    entry = {"kind": "line_map", "dut": "Block", "sources": [{"path": name, "lines": [{"start": 1,
        "end": len((project / name).read_text().splitlines()), "checkpoint": "C1"}]} for name in files]}
    contract_writer(path, entry)
    checker = attach_batch_checker(ToffeeUTSourceBatchChecker("line_map", dut="Block"))
    assert checker.do_check()[0]
    extra.write_text("Additional supporting details\nA new independently mapped detail\n")
    write_json(inventory, inspect_inputs(project, "Block"))
    assert not audit_project(project, "Block", phase="line_map")["ok"]
    passed, result = checker.do_check()
    assert not passed and result["diagnostic"]["observed"]["changed_sources"] == [files[1]]
    progress = result["diagnostic"]["progress"]
    assert progress["remaining"] == 1 and progress["scope"].startswith("line_map:")
    passed, result = checker.do_check(reviewed_sources=[files[1]])
    assert not passed and "还有非空行未映射：[2]" in str(result)
    assert result["diagnostic"]["progress"] == progress
    entry["sources"][1]["lines"][0]["end"] = 2
    contract_writer(path, entry)
    assert checker.do_check(reviewed_sources=[files[1]])[0]
    assert audit_project(project, "Block", phase="line_map")["ok"]


def test_static_review_requires_every_real_rtl_file_and_candidate_disposition(project, contract_writer, attach_batch_checker):
    """Static text is a scoped hypothesis, not an invented DUT failure."""
    root = prepare_design(project, contract_writer)
    inventory = inspect_inputs(project, "Block", documents=[], rtl_dirs=["inputs/Block.sv"], mode="derive")
    write_json(root / "results/input_inventory.json", inventory)
    path = root / "docs/reviews/Block-static-review.md"
    contract_writer(path, {"kind": "static_review", "dut": "Block", "sources": [], "candidates": []})
    assert not audit_project(project, "Block", phase="static")["ok"]
    review = {"kind": "static_review", "dut": "Block",
              "sources": [{"path": "inputs/Block.sv",
                            "review": "No state transition in the controlled fixture"}], "candidates": []}
    contract_writer(path, review)
    checker = attach_batch_checker(ToffeeUTSourceBatchChecker("static", dut="Block"))
    assert checker.do_check()[0]
    assert audit_project(project, "Block", phase="static")["ok"]
    assert audit_project(project, "Block", phase="static_validation")["ok"]
    review["candidates"] = [{"id": "S1", "source": "inputs/Block.sv",
                             "line": 1, "hypothesis": "Potential incorrect output"}]
    contract_writer(path, review)
    assert not audit_project(project, "Block", phase="static_validation")["ok"]
    review["candidates"][0].update(status="unconfirmed", evidence="No RTL execution for this hypothesis")
    contract_writer(path, review)
    assert audit_project(project, "Block", phase="static_validation")["ok"]
    review["sources"][0]["review"] = ""
    contract_writer(path, review)
    assert "请描述实际审阅到的 RTL 内容" in audit_project(project, "Block", phase="static")["error"]
    review["sources"][0]["review"] = "No state transition in the controlled fixture"
    review["candidates"][0].update(status="rtl", evidence="This comment looks wrong")
    contract_writer(path, review)
    assert "WaveInfo" in audit_project(project, "Block", phase="static_validation")["error"]
    review["candidates"] = []
    review["sources"].append(dict(review["sources"][0]))
    contract_writer(path, review)
    assert "必须把每份盘点来源各列一次" in audit_project(project, "Block", phase="static")["error"]


def test_original_wrapper_coverage_and_selftest_gates_reject_pure_python_pass(project, contract_writer, checked_evidence):
    """No native fixture, coverage or stage-specific selftests may be inferred from a PASS count."""
    prepare_design(project, contract_writer)
    for phase in ("wrapper", "fixture", "bundle", "environment_impl", "coverage_groups", "coverage_points",
                  "coverage_checks", "env_selftest", "model_fixture", "api_tests"):
        result = audit_project(project, "Block", phase=phase)
        assert not result["ok"], (phase, result)
        assert result["error_code"] and result["next_action"]
    source = project / "ut_project/testbenches/block/tests/test_contract.py"
    source.write_text(source.read_text().replace('pytest.mark.scenario("S1")',
        'pytest.mark.envcheck\n@pytest.mark.scenario("S1")'))
    assert not audit_project(project, "Block", phase="env_selftest")["ok"]


@pytest.mark.parametrize("skills", [False, True])
def test_coverage_stage_accepts_toffee_managed_sampling(project, contract_writer, monkeypatch, skills, attach_batch_checker):
    """Run the rendered gates for a declared group with no manual sample call."""
    from toffee import CoverageDatabase

    root = prepare_design(project, contract_writer)
    bench = root / "testbenches/block"
    (bench / "coverage.py").write_text('''"""Functional coverage for a controlled framework self-check."""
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
    """Cover both observed values."""
    value = ValuePoint()
''')
    env = bench / "env.py"
    env_source = '''"""Exercise Toffee assembly with a memory backend; no native DUT is claimed."""
from types import SimpleNamespace
from toffee import ClockCycles, Execution as Run, MemoryBackend, RisingEdge
from toffee.declarative import Fields, wire
from ut_project.testbenches.block.coverage import Snapshot, ValueCoverage


async def run_observations():
    """Make two distinct values observable at stable clock edges."""
    clock = object()
    backend = MemoryBackend(clock)
    value = SimpleNamespace(value=0, width=1)
    group = ValueCoverage(instance="block.value")
    fields = Fields(Snapshot)
    group.bind(trigger=RisingEdge(clock), fields=[wire(fields.select(lambda s: s.value), value)],
               strategy="python")
    async with Run(backend, coverage=[group.runtime]):
        await ClockCycles(clock, 1)
        value.value = 1
        await ClockCycles(clock, 1)
    return group
'''
    env.write_text(env_source)
    (bench / "tests/test_contract.py").write_text('''"""Exercise actual covered samples without RTL credit."""
import pytest
from ut_project.testbenches.block.env import run_observations


@pytest.mark.asyncio
async def test_observations():
    """Check the actual group after Execution releases it."""
    group = await run_observations()
    assert group.report()["points"][0]["counts"] == {"zero": 1, "one": 1}
''')
    monkeypatch.chdir(project)
    monkeypatch.setenv("HOME", str(project / "home"))
    plugin = get_plugin()
    copytree(plugin.root / "guide_doc", project / "guide_doc")
    plugins = [LoadedPlugin(plugin, "toffee-ut", "test")]
    resolved = resolve_task_configuration(str(project), "Block", plugins=plugins, applications=["toffee-ut:ut"],
                                          cfg_override=[{"skill.use_skill": skills}])
    if skills:
        copy_skill_files(resolved.cfg, str(project), resolved.skill_paths)
    stages = get_root_stage(resolved.cfg, str(project), ReadTextFile(str(project)),
                            create_plugin_checker_registry(plugins)).get_substages()
    by_name = {stage.name: stage for stage in stages}
    stage = by_name["implemente_function_checks_in_batch"]
    assert "Execution" in "\n".join(stage.task())
    assert "guide_doc/ut_coverage.md" in stage.reference_files
    assert (project / ".ucagent/skills").exists() is skills
    for phase in ("coverage_groups", "coverage_points", "coverage_checks"):
        result = audit_project(project, "Block", phase=phase)
        assert result["ok"], result
    checker, = stage.checker
    attach_batch_checker(checker)
    passed, result = checker.do_check(is_complete=True)
    assert passed, result

    run = run_tests(project, "Block", workers=2 if skills else 1)
    assert run["ok"] and run["tests"] == {"PASS": 1}, run
    report = CoverageDatabase.read_json(root / run["coverage_reports"]["functional"]).report()
    group, = report["groups"]
    assert group["schema"]["points"][0]["description"] == "[C1] value"
    assert group["sampling_backend"] == "python"
    assert group["samples"] == 2 and group["points"][0]["counts"] == {"one": 1, "zero": 1}

    unregistered = env_source.replace("coverage=[group.runtime]", "coverage=[]")
    unbound = env_source[:env_source.index("    fields = Fields(")] + env_source[env_source.index("    async with"):]
    for missing in (unregistered, unbound):
        env.write_text(missing)
        assert checker.do_check(is_complete=True)[0]
        result = audit_project(project, "Block", phase="coverage_integration")
        assert not result["ok"] and result["error_code"] == "UT_COVERAGE_SAMPLING_UNWIRED"


def test_outcome_matrix_requires_each_scenario_and_reasoned_gap(project, contract_writer):
    """A matrix entry cannot silently omit a scenario or call an unknown status passed."""
    root = prepare_design(project, contract_writer)
    path = root / "docs/spec/verification/Block.md"
    value = read_spec(path, "verification", "Block")
    value['behavior_matrix'][0].update(outcome='failure', status='gap')
    contract_writer(path, value)
    assert "reason" in audit_project(project, "Block", phase="refine")["error"]
    value["behavior_matrix"][0]["reason"] = "Response domain not exposed; request a producer contract"
    contract_writer(path, value)
    assert audit_project(project, "Block", phase="refine")["ok"]
    value = deepcopy(value)
    value["behavior_matrix"][0]["scenario"] = "unknown"
    contract_writer(path, value)
    assert not audit_project(project, "Block", phase="refine")["ok"]


@pytest.mark.parametrize("enabled", [False, True])
def test_optional_original_stages_remain_present_and_explicit(project, monkeypatch, enabled):
    """Model, Mock, line coverage and human approval are optional, never removed."""
    monkeypatch.chdir(project)
    monkeypatch.setenv("HOME", str(project / "home"))
    flags = {f"runtime_options.{name}": enabled for name in (
        "ut_reference_model", "ut_mock_components", "ut_line_coverage",
        "ut_human_env_spec_review", "ut_human_env_review")}
    result = resolve_task_configuration(str(project), "Block", plugins=[LoadedPlugin(get_plugin(), "toffee-ut", "test")],
                                        applications=["toffee-ut:ut"], cfg_override=[flags])
    stages = {stage.name: stage for stage in result.cfg.stage}
    assert stages["reference_model_implementation"].skip is not enabled
    assert stages["reference_model_fixture_imp"].skip is not enabled
    assert stages["line_coverage_analysis_and_improvement"].skip is not enabled
    env = {stage.name: stage for stage in stages["test_environment_implementation"].stage}
    for name in ("mock_design_and_implementation", "mock_fixture_implementation",
                 "mock_functional_test", "human_check_env_specification",
                 "human_check_env_implementation"):
        assert env[name].skip is not enabled
    assert env["mock_functional_test"].stage[0].skip is not enabled
    for name in ("human_check_env_specification", "human_check_env_implementation"):
        assert [gate.clss for gate in env[name].checker] == ["ToffeeUTEnvironmentChecker", "HumanChecker"]
    assert not stages["static_bug_analysis"].has_attr("skip")


@pytest.mark.parametrize("value", [None, 1, "true", [], {}])
def test_optional_stage_flags_reject_ambiguous_types(project, monkeypatch, value):
    """Invalid booleans must not silently enable or disable original stages."""
    monkeypatch.chdir(project)
    monkeypatch.setenv("HOME", str(project / "home"))
    with pytest.raises(ValueError, match="ut_mock_components must be true or false"):
        resolve_task_configuration(str(project), "Block", plugins=[LoadedPlugin(get_plugin(), "toffee-ut", "test")],
                                   applications=["toffee-ut:ut"], cfg_override=[{"runtime_options.ut_mock_components": value}])


def test_invalid_saved_batch_progress_is_explained_in_chinese(project, contract_writer, attach_batch_checker):
    """A damaged checkpoint keeps the raw framework detail but explains the repair in Chinese."""
    contract_writer(project / "ut_project/docs/reviews/Block-static-review.md", {
        "kind": "static_review", "dut": "Block", "sources": [], "candidates": []})
    checker = attach_batch_checker(ToffeeUTSourceBatchChecker("static", dut="Block", batch_size=1))
    checker.batch_task.checkpoint_error = {
        "error_code": "BATCH_CHECKPOINT_INVALID",
        "error": "The persisted batch checkpoint is invalid: checker_name must be 'ToffeeUTSourceBatchChecker'.",
        "observed": {"stage": "static", "batch": "static", "unknown_tasks": ["forged"]},
        "expected": "The checkpoint metadata and four task lists must match the current checker.",
        "next_action": "Ask an operator to repair the saved progress."}
    passed, result = checker.do_check()
    assert not passed
    diagnostic = result["diagnostic"]
    assert diagnostic["error_code"] == "BATCH_CHECKPOINT_INVALID"
    assert "与当前任务不符" in diagnostic["error"]
    assert "负责人" in diagnostic["next_action"]
    assert diagnostic["detail"].startswith("The persisted batch checkpoint")
    assert diagnostic["observed"]["unknown_tasks"] == ["forged"]


def test_static_batch_tracks_each_source_without_trusting_old_progress(project, contract_writer, attach_batch_checker):
    """A reviewed first RTL file cannot stand in for another or for changed input bytes."""
    second = project / "inputs/Other.sv"
    second.write_text("// Second source for the original static-analysis batch.\n")
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json", inspect_inputs(
        project, "Block", documents=[], rtl_dirs=["inputs/Block.sv", "inputs/Other.sv"], mode="derive"))
    review_path = root / "docs/reviews/Block-static-review.md"
    row = {"path": "inputs/Block.sv",
           "review": "No state transition in first source; no actual DUT assertion"}
    review = {"kind": "static_review", "dut": "Block", "sources": [row], "candidates": []}
    contract_writer(review_path, review)
    checker = ToffeeUTSourceBatchChecker(phase="static", project="ut_project", dut="Block", batch_size=1)
    attach_batch_checker(checker)
    passed, progress = checker.do_check(is_complete=True)
    assert not passed and "Other.sv" in str(progress)
    assert checker._current_items()[1] == ["inputs/Block.sv"]
    assert "[文件: 1/2 | 本批: 0/1]" in checker.get_stage().title()
    review["sources"].append({"path": "inputs/Other.sv",
                              "review": "Inspected the second source independently"})
    contract_writer(review_path, review)
    assert checker.do_check(is_complete=True)[0]
    assert "[文件: 2/2 | 疑点: 0]" in checker.get_stage().title()
    second.write_text(second.read_text() + "// Source changed after review.\n")
    result = checker.do_check(is_complete=True)
    assert not result[0] and "UTProject(action='inspect')" in result[1]['next_action']
    assert "文件:" not in checker.get_stage().title()
    write_json(root / "results/input_inventory.json", inspect_inputs(project, "Block"))
    resumed = attach_batch_checker(ToffeeUTSourceBatchChecker("static", dut="Block", batch_size=1))
    assert resumed._current_items()[1] == ["inputs/Block.sv"]
    passed, result = resumed.do_check()
    assert not passed and result["diagnostic"]["observed"]["changed_sources"] == ["inputs/Other.sv"]
    assert not audit_project(project, "Block", phase="static_validation")["ok"]
    assert not resumed.do_check(reviewed_sources=["inputs/Missing.sv"])[0]
    assert resumed.do_check(reviewed_sources=["inputs/Other.sv"])[0]
    assert audit_project(project, "Block", phase="static_validation")["ok"]


@pytest.mark.parametrize("documents,needs_mapping", [
    ([], False), (["inputs/interface.md"], True), (["inputs/interface.pdf"], True),
    (["inputs/interface.pdf", "inputs/interface.md"], True),
])
def test_line_mapping_then_specification_review(project, monkeypatch, documents, needs_mapping):
    """Keep a separate review step even when mapping is inapplicable."""
    monkeypatch.chdir(project)
    monkeypatch.setenv("HOME", str(project / "home"))
    (project / "inputs/interface.pdf").write_bytes(b"%PDF-1.4\n")
    plugins = [LoadedPlugin(get_plugin(), "toffee-ut", "test")]
    result = resolve_task_configuration(str(project), "Block", plugins=plugins,
                                        applications=["toffee-ut:ut"],
                                        cfg_override=[{"skill.use_skill": False,
                                                       "runtime_options.ut_documents": documents,
                                                       "runtime_options.ut_rtl_dirs": ["inputs/Block.sv"]}])
    stages = get_root_stage(result.cfg, str(project), ReadTextFile(str(project)),
                            create_plugin_checker_registry(plugins)).get_substages()
    mapping = next(stage for stage in stages if stage.name == "functional_line_mapping_gap_analysis")
    index = stages.index(mapping)
    review = stages[index + 1]
    assert mapping.prefix == "3.4.1" and review.prefix == "3.4.2"
    assert mapping.is_skipped() is (not needs_mapping)
    assert review.name == "functional_specification_review" and not review.is_skipped()
    assert stages[index + 2].name == "functional_specification_refine"
    config = next(stage for stage in result.cfg.stage if stage.name == "functional_specification_analysis")
    review_config = config.stage[-1].stage[-1]
    assert review_config.checker[0].args.phase == "specification_review"
    line_map = "ut_project/docs/spec/verification/Block-line-map.md"
    assert (line_map in review_config.reference_files) is needs_mapping


def test_no_document_cannot_pass_line_map_batch(project):
    """Absent text sources are rejected before unrelated design contracts load."""
    root = project / "ut_project"
    write_json(root / "results/input_inventory.json", inspect_inputs(
        project, "Block", documents=[], rtl_dirs=["inputs/Block.sv"], mode="derive"))
    (root / 'docs/spec/design/Block.md').unlink()
    checker = ToffeeUTSourceBatchChecker(phase="line_map", project="ut_project", dut="Block")
    checker.set_workspace(str(project))
    passed, feedback = checker.do_check(is_complete=True)
    assert not passed and feedback["error_code"] == "UT_LINE_MAP_NO_DOCUMENTS"


def test_case_batch_and_project_tool_use_the_same_configured_seed(
        project, checked_evidence, attach_batch_checker, monkeypatch):
    """A batch cannot retain credit from the wrong seed during Check or Complete."""
    from ucagent import Config
    from toffee_ut.tools import UTProject

    observed = []

    def receipts(workspace, project, dut, *, seed=None):
        """Expose the controlled seed-17 receipt only for its own seed or an unfiltered read."""
        observed.append(seed)
        if seed in (None, checked_evidence['record']['seed']):
            yield checked_evidence, checked_evidence['cases']['cases']

    monkeypatch.setattr('toffee_ut.checkers.rules.execution.current_case_runs', receipts)
    cfg = Config({'runtime_options': {'ut_run_seed': 17}})
    checker = attach_batch_checker(ToffeeUTExecutionBatchChecker('case_batch', dut='Block', cfg=cfg))
    tool = UTProject(workspace=str(project), project='ut_project', dut='Block', cfg=cfg)
    for seed, expected in ((17, True), (23, False), (17, True)):
        cfg.set_value('runtime_options.ut_run_seed', seed)
        observed.clear()
        assert tool.invoke({'action': 'audit', 'phase': 'case_batch'})['ok'] is expected
        assert checker.do_check()[0] is expected
        assert checker.do_check(is_complete=True)[0] is expected
        assert set(observed) == {seed}


@pytest.mark.parametrize("coverage,accepted", [
    ("missing", False), ("empty", False), ("below_goal", False),
    ("below_point_goal", False), ("complete", True), ("custom_goal", True),
    ("missing_checkpoints", False), ("group_count_mismatch", False), ("missing_count", False),
    ("illegal_hit", False), ("incomplete_collection", False),
])
def test_functional_coverage_goals_gate_refinement_and_delivery(
    project, checked_evidence, contract_writer, coverage, accepted, functional_report,
):
    """Real Toffee goal decisions, not case PASS totals or review prose, govern advancement."""
    from toffee import Bin, CoverGroupDef, CoverPointDef

    prepare_design(project, contract_writer)
    artifacts = checked_evidence["manifest"]["artifacts"]
    artifact, = (row for row in artifacts if row["kind"] == "functional")
    if coverage == "missing":
        artifacts.remove(artifact)
    else:
        groups = []
        if coverage != "empty":
            bins = {"zero": Bin.values(0), "one": Bin.values(1), "illegal": Bin.illegal(Bin.values(2))}
            description = "[C10] distinct ID" if coverage == "missing_checkpoints" else "[C1] identity."
            point = CoverPointDef("value", bins, description=description,
                                  goal=50 if coverage == "custom_goal" else 100)
            goal = 50 if coverage in {"below_point_goal", "custom_goal"} else 100
            group = CoverGroupDef("checks", (point,), goal=goal).instantiate(
                "block.value", capture=False, illegal_policy="record")
            group.sample({"value": 0})
            if coverage not in {"below_goal", "below_point_goal", "custom_goal"}:
                group.sample({"value": 1})
            if coverage == "illegal_hit":
                group.sample({"value": 2})
            if coverage == "incomplete_collection":
                # Reproduce the collector's capacity-exhaustion state before Toffee seals the report.
                group._collection_complete = False
            groups.append(group)
        checked_evidence["manifest"]["functional_groups"] = 2 if coverage == "group_count_mismatch" else len(groups)
        if coverage == "missing_count":
            del checked_evidence["manifest"]["functional_groups"]
        path = Path(artifact["path"])
        write_json(path, functional_report(groups))
        artifact["sha256"] = digest(path)

    run = checked_evidence["record"]["run"]
    review = {"run": run, "source": "inputs/interface.md", "observation": "All required cases executed",
              "next_action": "Review the functional coverage for this run"}
    contract_writer(project / "ut_project/docs/reviews/Block-stage-evidence.md", {
        "kind": "stage_evidence", "dut": "Block", "reviews": {"refine_tests": review, "review": review}})
    assert audit_project(project, "Block", phase="comprehensive")["ok"]
    data = summarize(project, "Block", "ut_project")
    assert data["status"] == ("PASS" if accepted else "INCOMPLETE")

    for phase in ("refine_tests", "review", "final"):
        checker = ToffeeUTChecker(phase, dut="Block").set_workspace(str(project))
        for is_complete in (False, True):
            passed, feedback = checker.do_check(is_complete=is_complete)
            assert passed is accepted, (phase, feedback)
            if not accepted:
                assert feedback["error_code"] == "UT_FUNCTIONAL_COVERAGE_INCOMPLETE"
                assert feedback["observed"]["run"] == run
                assert "RunToffee(refresh=true)" in feedback["next_action"]
                if coverage in {"missing", "empty"}:
                    assert feedback["observed"]["state"] == f"{coverage}_report"
                if coverage == "missing_count":
                    assert feedback["observed"]["state"] == "group_count_mismatch"
                if coverage in {"illegal_hit", "incomplete_collection"}:
                    assert feedback["observed"]["state"] == "invalid_collection"
                    assert feedback["observed"]["coverage"] == 100.0
                    group, = feedback["observed"]["unmet_groups"]
                    assert group["has_illegal"] is (coverage == "illegal_hit")
                    assert group["collection_complete"] is (coverage != "incomplete_collection")
                if coverage in {"missing_checkpoints", "group_count_mismatch"}:
                    assert feedback["observed"]["state"] == coverage
                    assert feedback["observed"]["coverage"] == 100.0
                if coverage == "missing_checkpoints":
                    assert feedback["observed"]["missing_checkpoints"] == ["C1"]
                if coverage in {"below_goal", "below_point_goal"}:
                    group, = feedback["observed"]["unmet_groups"]
                    assert (group["instance"], group["coverage"]) == ("block.value", 50.0)


@pytest.mark.parametrize('samples', [[], [1], [2], [0], [0, 0]],
                         ids=['empty', 'ignored', 'unmatched', 'below-at-least', 'hit'])
@pytest.mark.parametrize('scope', ['point', 'bin'])
def test_checkpoint_credit_needs_an_eligible_bin_hit(project, checked_evidence, contract_writer, samples, scope,
                                                    functional_report):
    """Neither a zero goal nor a sibling point's activity proves the tagged point was reached."""
    from toffee import Bin, CoverGroupDef, CoverPointDef

    prepare_design(project, contract_writer)
    point = CoverPointDef('value', {'zero': Bin.values(0, at_least=2), 'skip': Bin.ignore(Bin.values(1))},
                          description='[C1] value' if scope == 'point' else '[C1=zero] zero', goal=0)
    points = (point, CoverPointDef('busy', {'active': Bin.values(1)}, goal=0, description='C1 not measured here'))
    group = CoverGroupDef('idle', points, description='[C1] group only', goal=0).instantiate(
        'idle', capture=False)
    for sample in samples:
        group.sample({'value': sample, 'busy': 1})
    assert group.covered
    artifact, = (row for row in checked_evidence["manifest"]["artifacts"] if row["kind"] == "functional")
    path = Path(artifact["path"])
    write_json(path, functional_report([group]))
    artifact["sha256"] = digest(path)
    data = summarize(project, "Block", "ut_project")
    if samples == [0, 0]:
        assert data['status'] == 'PASS'
        assert data['functional_coverage']['missing_checkpoints'] == []
    else:
        assert data['status'] == 'INCOMPLETE'
        assert data['functional_coverage']['missing_checkpoints'] == ['C1']
        result = audit_project(project, 'Block', phase='refine_tests')
        assert result['observed']['missing_checkpoints'] == ['C1']
        assert 'at_least' in result['next_action']


@pytest.mark.parametrize('link,missing', [('shared', False), ('cross', False), ('bin', True), ('diagnostic', True)])
def test_coverage_links_preserve_item_scope_and_independent_progress(project, checked_evidence, contract_writer, link,
                                                                   missing, functional_report):
    """Share measurements across CKs, but never substitute sibling bins or diagnostic telemetry."""
    from toffee import Bin, CoverGroupDef, CoverPointDef, CrossDef

    root = prepare_design(project, contract_writer)
    design_path = root / 'docs/spec/design/Block.md'
    design = read_spec(design_path, 'design', 'Block')
    design['checkpoints'].extend({**design['checkpoints'][0], 'id': key} for key in ('C2', 'C3'))
    contract_writer(design_path, design)
    plan_path = root / 'docs/spec/verification/Block.md'
    plan = read_spec(plan_path, 'verification', 'Block')
    cell = plan['behavior_matrix'][0]
    plan['behavior_matrix'].extend([{**cell, 'id': 'M2', 'checkpoint': 'C2'},
                                    {**cell, 'id': 'M3', 'checkpoint': 'C3', 'status': 'na', 'reason': 'Other mode'}])
    contract_writer(plan_path, plan)
    case, = checked_evidence['cases']['cases'].values()
    case['phases']['call']['comparisons']['M2'] = 'PASS'
    desc = {'shared': '[C1, C2]', 'bin': '[C1, C2=one]'}.get(link, '[C1]')
    points = (CoverPointDef('x', {'zero': Bin.values(0), 'one': Bin.values(1)}, goal=50, description=desc),
              CoverPointDef('y', {'on': Bin.values(1)}, weight=0, description='[C2]' if link == 'diagnostic' else ''))
    cross = CrossDef('xy', ('x', 'y'), include=(('zero', 'on'),), description='[C2]' if link == 'cross' else '')
    group = CoverGroupDef('input', points, crosses=(cross,), goal=50).instantiate('request', capture=False)
    group.sample({'x': 0, 'y': 1})
    assert group.covered
    artifact, = (row for row in checked_evidence['manifest']['artifacts'] if row['kind'] == 'functional')
    write_json(artifact['path'], functional_report([group]))
    artifact['sha256'] = digest(artifact['path'])
    data = summarize(project, 'Block', 'ut_project')
    assert data['functional_coverage']['missing_checkpoints'] == (['C2'] if missing else [])
    assert data['progress']['cell_results'] == {'PASS': 2} and data['progress']['percent'] == 100
    assert data['checkpoints']['C3']['status'] == 'EXCLUDED'
    assert data['checkpoints']['C2']['status'] == ('INCOMPLETE' if missing else 'PASS')
    if link == 'cross':
        assert data['checkpoints']['C2']['coverage'][0]['item'] == 'xy'


@pytest.mark.parametrize("damage,message", [
    ("duplicate", "必须且只能标识一个功能覆盖率数据库"),
    ("malformed", "无法读取功能覆盖率数据"),
    ("changed", "原生覆盖工件与运行记录不一致"),
])
def test_refinement_rejects_invalid_functional_coverage_artifacts(project, checked_evidence, damage, message):
    """Do not accept an ambiguous, unparsable, or mismatched report from the full run."""
    artifacts = checked_evidence["manifest"]["artifacts"]
    artifact, = (row for row in artifacts if row["kind"] == "functional")
    path = Path(artifact["path"])
    if damage == "duplicate":
        artifacts.append(dict(artifact))
    elif damage == "malformed":
        path.write_text("[]")
        artifact["sha256"] = digest(path)
    else:
        path.write_bytes(path.read_bytes() + b"\n")
    result = audit_project(project, "Block", phase="refine_tests")
    assert not result["ok"] and message in result["error"], result


def test_final_review_identifies_current_unclassified_tests(project, checked_evidence, contract_writer, monkeypatch):
    """The review gate names the current run and cases instead of a generic evidence error."""
    root = prepare_design(project, contract_writer)
    run = checked_evidence["record"]["run"]
    contract_writer(root / "docs/reviews/Block-stage-evidence.md", {
        "kind": "stage_evidence", "dut": "Block", "reviews": {"review": {
             "source": "inputs/interface.md", "run": run,
            "observation": "One failure needs a case report", "next_action": "Review this run"}}})
    node = "testbenches/block/tests/test_contract.py::test_value"
    monkeypatch.setattr("toffee_ut.verification_report.summary.delivery_data", lambda *args, **kwargs: {
        "run": run, "issue_problems": [], "problems": [], "unclassified_failures": [node]})

    result = audit_project(project, "Block", phase="review")
    assert not result["ok"] and result["error_code"] == "UT_TRIAGE_UNCLASSIFIED_FAILURES"
    assert result["observed"] == {"run": run, "count": 1, "nodeids": [node]}
    assert "case" in result["next_action"].lower()


def test_native_line_gap_and_random_seed_require_exact_run_evidence(project, checked_evidence, contract_writer, monkeypatch):
    """A controlled receipt tests gate logic, not native hardware or waveform proof."""
    root = prepare_design(project, contract_writer)
    checked_evidence['record']['line_coverage_required'] = True
    monkeypatch.setattr("toffee_ut.checkers.rules.line_coverage.current_run", lambda *args, **kwargs: checked_evidence)
    review_file = root / "docs/reviews/Block-stage-evidence.md"
    artifact = checked_evidence["manifest"]["artifacts"][0]
    native = Path(artifact["path"])
    native.write_bytes(b"# SystemC::Coverage-3\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x021\x01t\x02line' 0\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x022\x01t\x02line' 1\n")
    artifact["sha256"] = digest(native)
    review = {"kind": "stage_evidence", "dut": "Block", "reviews": {
         "line_coverage": {"source": "inputs/interface.md",
                          "run": checked_evidence["record"]["run"],
                          "observation": "Line one is not reached in this fixture",
                          "next_action": "Determine whether the line is a legal DUT obligation",
                          "uncovered": []}}}
    contract_writer(review_file, review)
    feedback = audit_project(project, "Block", phase="line_coverage")
    assert feedback["issue_kind"] == "review_incomplete"
    assert feedback["observed"]["unreviewed"]["line"] == 1
    error = feedback["error"]
    assert "原生零点没有审阅" in error and "line" in error and "inputs/Block.sv" in error
    review["reviews"]["line_coverage"]["uncovered"] = [{"source": "inputs/Block.sv",
        "line": 1, "status": "gap", "reason": "Add a legal directed stimulus and rerun"}]
    contract_writer(review_file, review)
    assert not audit_project(project, "Block", phase="line_coverage")["ok"]
    review["reviews"]["line_coverage"]["uncovered"][0].update(status="justified", reason="Independent fixture contract excludes this path")
    contract_writer(review_file, review)
    assert audit_project(project, "Block", phase="line_coverage")["ok"]
    review["reviews"]["random"] = {"source": "inputs/interface.md",
        "observation": "Random test may explore identities", "next_action": "Confirm native argv seed",
        "strategies": [{"scenario": "S1", "status": "tested",
                         "nodeid": "testbenches/block/tests/test_contract.py::test_value"}]}
    contract_writer(review_file, review)
    assert not audit_project(project, "Block", phase="random")["ok"]
    case = next(iter(checked_evidence["cases"]["cases"].values()))
    case["roles"] = ["random"]
    case["declared_native_seed"] = checked_evidence["record"]["seed"]
    assert audit_project(project, "Block", phase="random")["ok"]
    review["reviews"]["review"] = {"source": "inputs/interface.md", "run": checked_evidence["record"]["run"],
                                   "observation": "Combined random and coverage review", "next_action": "Publish the report"}
    contract_writer(review_file, review)
    result = audit_project(project, "Block", phase="review", random_required=True)
    assert result["ok"], result
    case["declared_native_seed"] += 1
    assert not audit_project(project, "Block", phase="random")["ok"]
    combined = audit_project(project, "Block", phase="review", random_required=True)
    assert not combined["ok"] and combined["error_code"] == "UT_REVIEW_RANDOM_INCOMPLETE"
    assert combined["observed"]["phase"] == "random"



def test_fresh_run_manifests_preserve_unresolved_coverage_failure_count():
    """New run receipts for unchanged uncovered groups still reach the stagnation threshold."""
    from toffee_ut.checkers.rules.coverage_model import functional_coverage_blocker
    from ucagent.core.stage.vmanager import StageManager

    manager = StageManager.__new__(StageManager)
    manager.cfg = None
    for index in range(12):
        diagnostic = functional_coverage_blocker({
            "run": f"results/full-{index}",
            "functional_coverage": {"covered": False, "coverage": 0, "groups": [
                {"covered": False, "instance": "block.value", "coverage": 0}]}}, "ut_project", "final")
        result = manager._escalate_repeated_failure(0, diagnostic)
    assert result["repeat_failure_count"] == 12
    assert result["artifact"] == "ut_project/results/full-11/manifest.json"
