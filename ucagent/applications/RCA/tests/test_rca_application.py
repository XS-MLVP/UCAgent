"""Regressions found while auditing historical RTL experiments."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ucagent import resolve_agent_config
from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.plugins import LoadedPlugin
from ucagent.core.backends import get_backend
from ucagent.core.multi_agent.super_agent.contracts import DelegationSettings, load_settings
from ucagent.util.config import get_config
from rca import evidence_workflows
from rca.claim_review import AuditPlan, Review, adjudicate, inventory
from rca.plugin import get_plugin, WORKFLOWS
from rca.validation import attempts, load_cases, subject_fields
from rca.validation.junit import compare_junit
from rca.case_review import first_failure


def test_application():
    plugin = get_plugin()
    assert plugin.name == "rca"
    assert plugin.default_workflow_name == "review"
    assert [w.name for w in plugin.workflows] == ["audit", "validate-fix", *WORKFLOWS]
    assert all(w.config_file.is_relative_to(plugin.root) and w.config_file.exists() for w in plugin.workflows)


@pytest.mark.parametrize("mode,results", [("audit", "bug-review"), ("validate-fix", "repair-validation")])
def test_codex_evidence_tool_scope(tmp_path, monkeypatch, mode, results):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    report = tmp_path / "ut_project" / "results" / results / "case"
    monkeypatch.setattr(
        evidence_workflows, "bind", lambda *args: (report, {"plan": {"waveforms": False}}, "binding")
    )
    cfg = resolve_task_configuration(
        str(tmp_path),
        "Demo",
        output="ut_project",
        plugins=[LoadedPlugin(get_plugin(), "rca", "test")],
        applications=["rca:" + mode],
        cfg_override={
            "common.agent.backend.key_name": "codex",
            "common.agent.openai.model_name": "fixture-model",
            "common.agent.openai.reasoning_effort": "high",
        },
    ).cfg
    resolved = resolve_agent_config(cfg)
    assert resolved.get_value("agent.backend.key_name") == "codex"
    assert resolved.get_value("tools.mcp_only") is True
    names = resolved.get_value("tools.selected_tools")
    assert {"ReviewEvidence", "Check"} <= set(names)
    assert not {"EditTextFile", "RunBashCommand", "BuildToffeeDUT", "ReviewUTCase"} & set(names)

    owner = SimpleNamespace(
        workspace=tmp_path, is_break=lambda: False, test_tools=[SimpleNamespace(name=name) for name in names]
    )
    owner.execution_session = SimpleNamespace(directory=tmp_path / "managed-session")
    backend = get_backend(owner, resolved)
    backend.executable = "true"
    backend.init()
    try:
        backend.endpoint = {"url": "http://127.0.0.1:6789/mcp", "token": ""}
        server = backend._context()["server_name"]

        def probe(argv, env):
            if argv[1:] == ["debug", "models", "--bundled"]:
                return {
                    "models": [
                        {
                            "slug": "fixture-model",
                            "tool_mode": "code_mode_only",
                            "multi_agent_version": "v2",
                            "apply_patch_tool_type": "freeform",
                            "experimental_supported_tools": ["clock"],
                            "supports_search_tool": True,
                        }
                    ]
                }
            return [{"name": server, "enabled": True}] if "-c" in argv else []

        monkeypatch.setattr(backend, "_capture", probe)
        backend.prepare()
        argv = backend.build_argv()
        assert 'sandbox_mode="read-only"' in argv
        assert 'approval_policy="never"' in argv
        assert "features.shell_tool=false" in argv
        assert 'web_search="disabled"' in argv
        assert 'model_reasoning_effort="high"' in argv
        if "default_profile" in DelegationSettings.model_fields:
            prefix = f"mcp_servers.{server}.tools."
            exposed = {arg[len(prefix) :].split(".")[0] for arg in argv if arg.startswith(prefix)}
            assert exposed == set(names)
            assert "features.multi_agent=false" in argv
            assert "features.apply_patch_freeform=false" in argv
            return
        allowlist = next(arg for arg in argv if ".enabled_tools=" in arg)
        assert json.loads(allowlist.split("=", 1)[1]) == names
        catalog = next(arg for arg in argv if arg.startswith("model_catalog_json="))
        model = json.loads(Path(json.loads(catalog.split("=", 1)[1])).read_text())["models"][0]
        assert model == {
            "slug": "fixture-model",
            "experimental_supported_tools": [],
            "supports_search_tool": False,
        }
    finally:
        backend.close()


def test_free_text_inventory(tmp_path):
    document = tmp_path / "report.md"
    document.write_text("BUG-1 reset mismatch\n~~~\nBUG-2 example\n~~~\n## Claim 3 stall\n")
    plan = AuditPlan(review_id="input", documents=[document.name], specifications=[])
    facts = inventory(tmp_path, "ut_project", "Demo", plan)
    assert [s["line"] for s in facts["files"][document.name]["sections"]] == [1, 5]
    claim = dict(
        claim_id="C1",
        sources=[dict(path=document.name, line=1, quote="reset mismatch")],
        spec=[],
        expected="1",
        observed="0",
        stimulus="reset",
        fixture="unknown",
        oracle="unknown",
        sampling="unknown",
        case_refs=[],
        decision="inconclusive",
        rationale="Missing original run",
        gaps=["history"],
        next_action="Reproduce",
    )
    with pytest.raises(ValueError, match="section"):
        adjudicate(tmp_path, facts, Review(claims=[claim]))
    review = Review(claims=[claim], excluded_sections={"report.md#5": "unrelated module"})
    assert adjudicate(tmp_path, facts, review)["status"] == "historical_only"
    empty = Review(claims=[], excluded={document.name: "sample report only"})
    assert adjudicate(tmp_path, facts, empty)["review"]["claims"] == []
    (tmp_path / "spec.md").write_bytes(document.read_bytes())
    with pytest.raises(ValueError, match="duplicates"):
        inventory(tmp_path, "ut_project", "Demo", plan.model_copy(update={"specifications": ["spec.md"]}))


def test_markdown_triage_preserves_pending_decision(tmp_path):
    (tmp_path / "report.md").write_text(
        "Report introduction\n## Findings\nObserved reset mismatch\n```python\n# example heading\n```\n"
    )
    (tmp_path / "replay.xml").write_text("<failure>reset mismatch</failure>\n")
    plan = AuditPlan(
        review_id="batch",
        documents=["report.md"],
        specifications=[],
        observations=["replay.xml"],
        markdown_sections=True,
        triage=True,
    )
    facts = inventory(tmp_path, "ut_project", "Demo", plan)
    assert [section["line"] for section in facts["files"]["report.md"]["sections"]] == [1, 2]
    claim = dict(
        claim_id="C1",
        sources=[dict(path="report.md", line=3, quote="Observed reset mismatch")],
        spec=[],
        expected="1",
        observed="0",
        stimulus="reset",
        fixture="recorded",
        oracle="reset rule",
        sampling="after reset",
        case_refs=[],
        decision="inconclusive",
        rationale="Unsigned external replay",
        gaps=["signed native CASE"],
        next_action="Repeat under managed runtime",
    )
    data = dict(claims=[claim], excluded_sections={"report.md#1": "Document introduction"})
    with pytest.raises(ValueError, match="cover every inconclusive claim"):
        adjudicate(tmp_path, facts, Review(**data))
    citation = dict(path="replay.xml", line=1, quote="reset mismatch")
    group = dict(
        group_id="G1",
        claim_ids=["C1"],
        disposition="supported_candidate",
        mechanism="Reset mismatch",
        evidence=[citation],
        gaps=["signed native CASE"],
    )
    record = adjudicate(tmp_path, facts, Review(**data, triage_groups=[group]))
    assert record["triage_summary"]["supported_candidate"] == 1
    assert record["review"]["claims"][0]["decision"] == "inconclusive"
    assert not record["attribution"]
    with pytest.raises(ValueError, match="Citation mismatch"):
        adjudicate(
            tmp_path, facts, Review(**data, triage_groups=[{**group, "evidence": [{**citation, "line": 2}]}])
        )


@pytest.mark.parametrize("name", ["GT-RTL-0001", "PGT-abc"])
def test_reserved_subjects(name):
    with pytest.raises(ValueError):
        subject_fields(dict(identity_kind="review_root", repair_subject_id=name))


def test_process_identity_vs_hardware_address():
    message = "E   assert bus == 0x1000\nE    + where 1 = <dut.XPin object at 0x7f00>.value"
    assert first_failure(message) == first_failure(message.replace("0x7f00", "0x7ff1"))
    assert first_failure(message) != first_failure(message.replace("0x1000", "0x2000"))


def test_external_target_still_fails(tmp_path):
    original, candidate = tmp_path / "clean.xml", tmp_path / "candidate.xml"
    suite = (
        '<testsuite tests="2"><testcase classname="tests.test_a" name="test_a[x::y]">'
        '<failure message="reset mismatch"/></testcase>'
        '<testcase classname="tests.test_a" name="test_control"/></testsuite>'
    )
    original.write_text(suite)
    candidate.write_text(suite)
    result = compare_junit(
        original,
        candidate,
        triggers=["tests/test_a.py::test_a[x::y]"],
        controls=["tests/test_a.py::test_control"],
    )
    assert result["grade"] == "external"
    assert result["comparison"]["status"] == "regression_requires_adjudication"
    candidate.write_text(suite.replace('tests="2"', 'tests="3"'))
    with pytest.raises(ValueError, match="count"):
        load_cases(candidate)


def test_missing_expected_exception_remains_blocking(tmp_path):
    original, candidate = tmp_path / "original.xml", tmp_path / "patched.xml"
    suite = (
        '<testsuite><testcase classname="m" name="target">{}</testcase>'
        '<testcase classname="m" name="guard"/>'
        '<testcase classname="m" name="inverse">{}</testcase></testsuite>'
    )
    original.write_text(suite.format('<failure message="bad value"/>', ""))
    candidate.write_text(suite.format("", '<failure message="Failed: DID NOT RAISE AssertionError"/>'))
    verdict = compare_junit(original, candidate, triggers=["m::target"], controls=["m::guard"])["comparison"]
    assert verdict["oracle_suspects"] == verdict["new_failures"] == ["m::inverse"]
    assert not verdict["confirmation_eligible"]


def test_stall_counts_distinct_patches(tmp_path, monkeypatch):
    native = SimpleNamespace(workspace=tmp_path, request=SimpleNamespace(batch_size=5))
    record = dict(
        status="repair_retry",
        targeted={},
        full={},
        confirmation_eligible=False,
        start={"attempt": "000003"},
        patch_sha256="b",
    )
    for number in ("000001", "000002"):
        folder = tmp_path / number / "report"
        folder.mkdir(parents=True)
        (folder / "evidence.json").touch()
    hashes = {"000001": "a", "000002": "a"}
    monkeypatch.setattr(
        attempts, "read", lambda _, path: dict(record, patch_sha256=hashes[path.parents[1].name])
    )
    assert attempts.lifecycle(native, tmp_path, record) == "repair_retry"
    hashes["000002"] = "c"
    assert attempts.lifecycle(native, tmp_path, record) == "repair_stalled"


@pytest.mark.parametrize("mode", ["audit", "validate-fix"])
def test_native_delegation_settings(tmp_path, mode, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    workflow = next(w for w in get_plugin().workflows if w.name == mode)
    cfg = get_config(workspace=str(tmp_path), workflow_config_file=str(workflow.config_file))
    cfg.un_freeze()
    modern = "default_profile" in DelegationSettings.model_fields
    cfg.set_value("runtime_options.agent_mode", "multi")
    cfg.set_value("agent_run.agent_role" if modern else "agent_run.role", "super")
    evidence_workflows.configure_delegation(cfg, mode, True)
    settings = load_settings(cfg, tmp_path)
    profiles = settings.profiles if modern else settings.roles
    default = settings.default_profile if modern else settings.default_role
    assert default == ("rca_initial_a" if mode == "audit" else "rca_validator")
    assert {k for k, v in profiles.items() if "ReviewEvidence" in v.allowed_tools} == {
        "rca_publisher" if mode == "audit" else default
    }
    if mode == "audit":
        assert len(profiles) == 7
        for role in "abc":
            assert profiles["rca_initial_" + role].allowed_tools == ["InitialEvidence"]
        assert profiles["rca_reviewer"].allowed_tools == ["InspectEvidence"]
        for k in ["rca_investigator", "rca_challenger"]:
            assert "WaveInfo" in profiles[k].allowed_tools
    for v in profiles.values():
        assert not {"RunBashCommand", "EditTextFile", "BuildToffeeDUT"} & set(v.allowed_tools)


def test_inspect_only_rejects_publish():
    with pytest.raises(ValueError):
        evidence_workflows.InspectArgs(action="publish")


@pytest.mark.parametrize("mode", ["review", "group", "trial", "replay", "reproduce"])
def test_retention_is_bound_when_rendering_the_native_workflow(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    def resolve(**overrides):
        return resolve_task_configuration(
            str(tmp_path),
            "Core",
            output="ut_project",
            plugins=[LoadedPlugin(get_plugin(), "rca", "test")],
            applications=["rca:" + mode],
            cfg_override={"common.agent.backend.key_name": "codex", **overrides},
        ).cfg

    assert resolve().get_value("runtime_options.ut_preserve_runs") is True
    with pytest.raises((ValueError, RuntimeError), match="ut_preserve_runs"):
        resolve(**{"runtime_options.ut_preserve_runs": False})
