"""Task adoption and explicit stage selection without constructing or running a DUT."""

from copy import deepcopy
import json
from pathlib import Path
import re

import pytest

from toffee_ut.workflows._task_scope import stage_catalog
from toffee_ut.workspace.specifications import read_spec
from toffee_ut.checkers import ToffeeUTAdoptionChecker
from toffee_ut.plugin import get_plugin
from toffee_ut.tools import require_writable
from ucagent import VerifyAgent
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import LoadedPlugin
from ucagent.core.stage.vstage import get_root_stage
from ucagent.core.tools.fileops import ReadTextFile
from ucagent.core.workspace.assets import prepare_resources
from ucagent.runtime.host import RuntimeHost
from ucagent.util.config import Config
from ucagent.util.functions import save_ucagent_info


def prepare(tmp_path, monkeypatch, workflow="ut", **options):
    """Resolve an isolated workflow with no dependency on the operator's configuration."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return resolve_task_configuration(
        str(tmp_path), "Block", plugins=[LoadedPlugin(get_plugin(), "toffee-ut", "test")],
        applications=[f"toffee-ut:{workflow}"], cfg_override=[options])


@pytest.mark.parametrize("skills", [False, True])
def test_adoption_accepts_unregistered_project_and_has_no_execution_tools(tmp_path, monkeypatch, skills):
    """Adoption reads relevant files without demanding a schema2 suite or a full baseline."""
    root = tmp_path / "ut_project"
    root.mkdir()
    original = root / "monitor.py"
    original.write_text("# Existing partial implementation, not a native test.\n")
    result = prepare(tmp_path, monkeypatch, workflow="adopt", **{"skill.enabled": skills})
    assert result.cfg.manager_tools == [] and result.template_dir is None
    assert {"UTProject", "BuildToffeeDUT", "RunToffee", "RunBashCommand"} <= set(result.cfg.tools.ignore_tools)
    assert len(result.cfg.stage) == 3 and not (root / "workspace.json").exists()
    assert not (root / "docs").exists() and original.read_text().startswith("# Existing")
    assert result.template_context["ADOPTION_REPORT"] == "ut_project/docs/reviews/Block-adoption.md"
    assert stage_catalog()["functional_specification_review"]["parent"] == "functional_source_review"
    require_writable(str(tmp_path), result.cfg, [root / "docs/reviews/Block-adoption.md"])
    with pytest.raises(ValueError):
        require_writable(str(tmp_path), result.cfg, [original])
    registry = {checker.__name__: checker for checker in get_plugin().checkers}
    stages = get_root_stage(result.cfg, str(tmp_path), ReadTextFile(str(tmp_path)), registry).get_substages()
    assert len(stages) == 3 and stages[-1].is_hmcheck_needed()
    assert all(not stage.skill_list for stage in stages)
    save_ucagent_info(str(tmp_path), {"stage_index": 10})
    agent = VerifyAgent(workspace=str(tmp_path), dut_name="Block", output="ut_project",
        plugins=[LoadedPlugin(get_plugin(), "toffee-ut", "test")], applications=["toffee-ut:adopt"],
        cfg_override=[{"common.agent.backend.key_name": "langchain", "common.agent.langfuse.enable": False, "skill.enabled": skills}],
        no_embed_tools=True, no_history=True)
    try:
        assert agent.stage_manager.get_current_stage().name == "adoption_task_scope"
        assert not agent.stage_manager.plugin_manager_tools
        for name in ("UTProject", "BuildToffeeDUT", "RunToffee", "RunBashCommand", "WaveInfo", "CoverageInfo"):
            assert agent.get_tool_by_name(name) is None
        assert (tmp_path / "guide_doc/ut_adoption.md").is_file()
        if not skills:
            assert not (tmp_path / ".ucagent/skills").exists()
        assert original.read_text().startswith("# Existing")
        assert not (root / "results").exists()
    finally:
        host = RuntimeHost(agent)
        host.start()
        host.request_shutdown()
        assert host.wait(5)["instance"] == "closed"


@pytest.mark.parametrize("skills", [False, True])
def test_explicit_child_selection_does_not_run_parent_acceptance_or_siblings(tmp_path, monkeypatch, skills):
    """Selecting children across parents runs only those checks in workflow order."""
    chosen = ["functional_specification_review", "implemente_function_checks_in_batch",
              "env_fixture_implementation", "evaluate_env_fixture"]
    result = prepare(tmp_path, monkeypatch, **{
        "skill.enabled": skills, "runtime_options.ut_task": "Repair monitor sampling",
        "runtime_options.ut_task_stages": list(reversed(chosen))})
    assert len(result.cfg.stage) == 21
    assert list(stage_catalog([row.as_dict() for row in result.cfg.stage])) == list(stage_catalog())
    resources = prepare_resources(result)
    try:
        registry = {checker.__name__: checker for checker in get_plugin().checkers}
        stages = get_root_stage(result.cfg, str(tmp_path), ReadTextFile(str(tmp_path)), registry).get_substages()
        active = [stage for stage in stages if not stage.is_skipped()]
        assert [stage.name for stage in active] == chosen
        assert [stage.checker[0].phase for stage in active] == [
            "specification_review", "coverage_checks", "environment_impl", "env_selftest"]
        assert all(not stage.is_completed() for stage in stages)
        assert "Repair monitor sampling" in result.cfg.mission.prompt.system
        if not skills:
            assert not (tmp_path / ".ucagent/skills").exists()
    finally:
        resources.permissions.restore()


@pytest.mark.parametrize('skills', [False, True])
def test_text_review_requires_mapping_in_the_explicit_scope(tmp_path, monkeypatch, skills):
    """Selected text and PDF reviews both require the mapping stage."""
    review, mapping = 'functional_specification_review', 'functional_line_mapping_gap_analysis'
    options = {'runtime_options.ut_task': 'Review sources', 'skill.enabled': skills,
               'runtime_options.ut_task_stages': [review], 'runtime_options.ut_documents': ['spec.md']}
    (tmp_path / 'spec.md').write_text('The output is sampled on acceptance.\n')
    with pytest.raises(ValueError, match=mapping):
        prepare(tmp_path, monkeypatch, **options)
    for selection in ([mapping, review], ['functional_source_review']):
        options['runtime_options.ut_task_stages'] = selection
        result = prepare(tmp_path, monkeypatch, **options)
        stages = next(row for row in result.cfg.stage if row.name == 'functional_specification_analysis')
        assert [row.name for row in stages.stage[-1].stage if not row.skip] == [mapping, review]
    (tmp_path / 'spec.pdf').write_bytes(b'%PDF-1.4\n')
    options.update({'runtime_options.ut_documents': ['spec.pdf'], 'runtime_options.ut_task_stages': [review]})
    with pytest.raises(ValueError, match=mapping):
        prepare(tmp_path, monkeypatch, **options)
    options['runtime_options.ut_task_stages'] = [mapping, review]
    result = prepare(tmp_path, monkeypatch, **options)
    stages = next(row for row in result.cfg.stage if row.name == 'functional_specification_analysis')
    assert [row.name for row in stages.stage[-1].stage if not row.skip] == [mapping, review]
    assert not (tmp_path / "ut_project/results/documents").exists()


def test_task_can_select_late_stage_without_a_skip_whitelist(tmp_path, monkeypatch):
    """Selection is user scope, not certification that all omitted work is satisfied."""
    result = prepare(tmp_path, monkeypatch, **{
        "runtime_options.ut_task": "Review an existing delivery",
        "runtime_options.ut_task_stages": ["record_and_report_bugs"]})
    active = [row for row in result.cfg.stage if not row.skip]
    assert [row.name for row in active] == ['record_and_report_bugs']
    assert active[0].checker[0].args.phase == "final"


def test_selected_task_progress_follows_scope_and_only_pins_consumed_runs(project, monkeypatch, publish_full):
    """New evidence must restart isolated follow-up, not a task that produces its own full run."""
    options = {'runtime_options.ut_task': 'Check selected failures', 'runtime_options.ut_case_followup': 'reproduce',
               'runtime_options.ut_followup_cases': ['tests/test_queue.py::test_a', 'tests/test_queue.py::test_b'],
               'runtime_options.ut_task_stages': ['follow_up_failed_cases'], 'common.agent.backend.key_name': 'langchain'}

    def progress(**overrides):
        """Resolve the progress destination using the workflow's real task options."""
        return prepare(project, monkeypatch, **{**options, **overrides}).cfg.get_value('vmanager.progress_file')

    (project / 'ut_project/results').mkdir(exist_ok=True)
    for name in ('first', 'second'):
        folder = project / 'ut_project/results' / name
        folder.mkdir()
        (folder / 'cases.json').write_text(json.dumps({'cases': {
            node: {'status': 'FAIL', 'roles': [], 'selftest': False}
            for node in options['runtime_options.ut_followup_cases']}}))
    publish_full({'dut': 'Block', 'run': 'results/first', 'seed': 37})
    first = progress()
    assert progress(**{'runtime_options.ut_followup_cases': list(reversed(options['runtime_options.ut_followup_cases']))}) == first
    assert progress(**{'runtime_options.ut_followup_cases': options['runtime_options.ut_followup_cases'][:1]}) != first
    assert progress(**{'runtime_options.ut_case_followup': 'fix'}) != first
    assert progress(**{'runtime_options.ut_task': 'A different task'}) != first
    stages = ['record_and_report_bugs', 'follow_up_failed_cases']
    delivery = progress(**{'runtime_options.ut_task_stages': stages})
    assert delivery != first
    publish_full({'dut': 'Block', 'run': 'results/second', 'seed': 37})
    assert progress() != first
    assert progress(**{'runtime_options.ut_task_stages': stages[::-1]}) == delivery


def test_parent_selection_respects_disabled_optional_children(tmp_path, monkeypatch):
    """Selecting a parent is not permission to activate Mock or human review branches."""
    result = prepare(tmp_path, monkeypatch, **{
        "runtime_options.ut_task": "Review the environment",
        "runtime_options.ut_task_stages": ["test_environment_implementation"]})
    parent = next(row for row in result.cfg.stage if row.name == "test_environment_implementation")
    active = [row.name for row in parent.stage if not row.skip]
    assert active == ["bundle_wrapper_design", "env_fixture_implementation", "evaluate_env_fixture"]


@pytest.mark.parametrize("options", [
    {"runtime_options.ut_task_stages": ["dut_function_understanding"]},
    {"runtime_options.ut_task_stages": []},
    {"runtime_options.ut_task_stages": "dut_function_understanding"},
    {"runtime_options.ut_task_stages": [1]},
    {"runtime_options.ut_task_stages": ["not_a_stage"]},
    {"runtime_options.ut_task_stages": ["static_bug_analysis", "static_bug_analysis"]},
    {"runtime_options.ut_task_stages": ["reference_model_implementation"]},
    {"runtime_options.ut_task": True},
])
def test_ambiguous_unknown_or_disabled_selection_is_rejected(tmp_path, monkeypatch, options):
    """Fail before execution instead of silently choosing a wider or empty scope."""
    overrides = {"runtime_options.ut_task": "Investigate current issue", **options}
    if options == {"runtime_options.ut_task_stages": ["dut_function_understanding"]}:
        overrides["runtime_options.ut_task"] = ""
    with pytest.raises((ValueError, AssertionError)):
        prepare(tmp_path, monkeypatch, **overrides)


def test_handoff_checks_only_task_scope_and_relevant_local_assets(tmp_path, contract_writer):
    """Missing suite results are not a blocker to a truthful task handoff."""
    root = tmp_path / "ut_project"
    root.mkdir()
    (root / "monitor.py").write_text("# Existing code under investigation.\n")
    path = root / "docs/reviews/Block-adoption.md"
    data = {"kind": "task_adoption", "dut": "Block", "project": "ut_project",
            "task": "Repair monitor", "acceptance": ["Relevant controls detect dropped events"],
            "out_of_scope": ["Full DUT acceptance"],
            "assets": [{"path": "ut_project/monitor.py", "use": "repair", "note": "No execution claim"}],
            "dependencies": [], "selected_stages": ["env_fixture_implementation", "evaluate_env_fixture"],
            "revalidation": ["Run affected controls after the implementation changes"]}
    contract_writer(path, data)
    for phase in ("task", "inventory", "handoff"):
        checker = ToffeeUTAdoptionChecker(phase, dut="Block").set_workspace(str(tmp_path))
        passed, result = checker.do_check(is_complete=True)
        assert passed and "not stage completion" in result["note"]
    for change in ({"selected_stages": ["missing"]}, {"acceptance": []}, {"project": "another"},
                   {"assets": [{"path": "../outside.py", "use": "reuse", "note": "Unsafe"}]}):
        contract_writer(path, {**deepcopy(data), **change})
        passed, result = checker.do_check(is_complete=True)
        assert not passed and result["error_code"] == "UT_ADOPTION_INVALID"
    contract_writer(path, {**data, "assets": [], "dependencies": ["Need the user's monitor source"]})
    assert checker.do_check()[0]
    contract_writer(path, data)
    checker.cfg = Config({"runtime_options": {"ut_task": data["task"],
                                              "ut_task_stages": data["selected_stages"]}})
    assert checker.do_check()[0]
    for change in ({"task": "A different task"}, {"selected_stages": ["static_bug_analysis"]}):
        contract_writer(path, {**data, **change})
        passed, result = checker.do_check()
        assert not passed and "不一致" in result["error"]
        assert result["impact"] and result["next_action"]
    assert not (root / "results").exists() and not (root / "workspace.json").exists()


def test_complete_adoption_guide_example_matches_the_parser(tmp_path):
    """The canonical example is a valid complete handoff, not a fragment to invent around."""
    package = Path(__file__).resolve().parents[2] / "src/toffee_ut"
    text = (package / "guide_doc/ut_adoption.md").read_text()
    example = re.search(r"````markdown\n(.*?)^````$", text, re.M | re.S)[1]
    path = tmp_path / "ut_project/docs/reviews/Queue-adoption.md"
    path.parent.mkdir(parents=True)
    path.write_text(example)
    value = read_spec(path, "task_adoption", "Queue")
    for asset in value["assets"]:
        source = tmp_path / asset["path"]
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text("# Canonical handoff asset, not a real DUT.\n")
    checker = ToffeeUTAdoptionChecker("handoff", dut="Queue").set_workspace(str(tmp_path))
    assert checker.do_check()[0]
