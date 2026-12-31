"""Validate executable ACT4 guide examples against their artifact checkers."""

import json
from pathlib import Path
import re

import yaml

from workflow_support import read_workflow

from ucagent_act4.attribution import SOURCE_COMMENT
from ucagent_act4.checkers.act4_file_manifest_checker import ACT4FileManifestChecker
from ucagent_act4.checkers.act4_final_report_checker import ACT4FinalReportChecker
from ucagent_act4.checkers.act4_test_asset_checker import ACT4TestAssetChecker
from ucagent_act4.checkers import act4_asset_consistency
from ucagent_act4.plugin import get_plugin
from ucagent_act4.pr_plan import plan_entries
from ucagent_act4.test_headers import inspect_test_header


GUIDES = Path(__file__).resolve().parents[1] / "src/ucagent_act4/guide_doc"


def test_documented_pr_plan_renders_submission_messages(tmp_path: Path) -> None:
    """Validate the guide's grouped fix and independent guest return regression with the real plan parser."""
    guide = (GUIDES / 'act4_checker_guide/act4_review_package_checker.md').read_text(encoding='utf-8')
    plan = tmp_path / 'pr-series/plan.yaml'
    plan.parent.mkdir()
    plan.write_text(re.search(r'```yaml\n(.*?)```', guide, re.DOTALL).group(1), encoding='utf-8')
    paths = ['generators/H.py', 'testplans/H.yaml', 'generators/guest_return.py', 'coverpoints/H_coverage.svh']
    drafts = plan_entries(tmp_path, {'changed_paths': paths, 'findings': [{'id': 'F1', 'status': 'fixed'}],
        'source_changes': [{'issues': [issue], 'paths': [name]} for issue, name in zip(['F1', 'I2', 'I3', 'I3'], paths)]})
    assert [entry['issues'] for entry in drafts] == [['F1', 'I2'], ['I3']]
    for entry in drafts:
        assert not entry['partial'] and '\n'.join(entry['message'].decode().splitlines()[-2:]) in guide
        assert entry['review_focus']['path'] in entry['paths']
        assert entry['review_focus']['dut'] not in entry['message'].decode()


def test_shared_authoring_header_is_a_complete_native_example() -> None:
    """Keep the shared recipe executable as a full header with nested native constraints."""
    guide = (GUIDES / "act4_asset_authoring_guide.md").read_text(encoding="utf-8")
    examples = re.findall(r"```asm\n(.*?)```", guide, re.DOTALL)
    assert len(examples) == 1
    result = inspect_test_header(examples[0], "documented-example.S")
    assert not result["findings"], result
    assert SOURCE_COMMENT in guide.splitlines() and SOURCE_COMMENT not in examples[0]
    template = GUIDES / 'design/privileged_test_generator.md'
    assert SOURCE_COMMENT in template.read_text(encoding='utf-8').splitlines()
    assert result["metadata"]["REQUIRED_EXTENSIONS"][-1] == ["Sm", "U"]
    assert result["metadata"]["params"]["NUM_PMP_ENTRIES"] == ">0"


def test_all_workflows_expose_shared_guidance_without_skills() -> None:
    """Share the task contract while keeping the independent review plan free of asset guidance."""
    shared = "guide_doc/act4_asset_authoring_guide.md"
    for workflow in get_plugin().workflows:
        config = read_workflow(workflow.config_file)
        assert any(shared in stage.get("reference_files", []) for stage in config["stage"])
        recommendations = [stage for stage in config["stage"] if stage.get("skill_list")]
        assert all(stage["force_use_skill"] is False and shared in stage["reference_files"] for stage in recommendations)
        assert bool(recommendations) == bool(workflow.skill_paths) == workflow.name.endswith("suite-generation")
        assert (workflow.guide_doc_paths[0] / "design/native_asset_design_example.md").is_file()
        if workflow.name.endswith("suite-generation"):
            plan = next(stage for stage in config["stage"] if stage["name"] == "review_plan")
            assert shared not in plan["reference_files"]


def test_runtime_heading_spacing() -> None:
    """Keep runtime Markdown headings separated even inside fenced examples."""
    violations = []
    for path in (path for folder in (GUIDES, GUIDES.parent / 'skills', GUIDES.parent / 'templates') for path in folder.rglob('*.md')):
        lines = path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if re.match(r"^#{1,6}\s", line) and (index == 0 or lines[index - 1].strip()):
                violations.append(f"{path.relative_to(GUIDES.parent)}:{index + 1}")
    assert not violations, violations


def test_generated_report_heading_spacing() -> None:
    """Apply the same heading contract to generated checker Markdown reports."""
    lines = act4_asset_consistency._format_report_markdown({}).splitlines()
    for index, line in enumerate(lines):
        if re.match(r"^#{1,6}\s", line):
            assert index > 0 and not lines[index - 1].strip()


def test_manifest_guide_complete_example(tmp_path: Path) -> None:
    """Check the published baseline bytes, hashes and complete manifest together."""
    text = (GUIDES / "act4_checker_guide/act4_file_manifest_checker.md").read_text(encoding="utf-8")
    baseline, manifest = re.findall(r"```yaml\n(.*?)```", text, re.DOTALL)
    makefile = tmp_path / "riscv-arch-test/Makefile"
    makefile.parent.mkdir()
    makefile.write_text("all:\n\t@true\n", encoding="utf-8")
    makefile.chmod(0o644)
    output = tmp_path / "act4_assets"
    output.mkdir()
    (output / "artifact.txt").write_text("asset\n", encoding="utf-8")
    (output / "baseline.yaml").write_text(baseline, encoding="utf-8")
    (output / "manifest.yaml").write_text(manifest, encoding="utf-8")
    checker = ACT4FileManifestChecker(
        manifest_file="act4_assets/manifest.yaml",
        expected_suite="H",
        inventory_patterns=["act4_assets/**/*"],
    ).set_workspace(str(tmp_path))

    passed, report = checker.do_check()

    assert passed, report
    assert report["checks"]["manifested_files"] == 3


def test_final_report_guide_complete_example(tmp_path: Path) -> None:
    """Validate the entire published report using the actual final-stage gate."""
    text = (GUIDES / "act4_checker_guide/act4_final_report_checker.md").read_text(encoding="utf-8")
    report_text = re.search(r"````markdown\n(.*?)````", text, re.DOTALL).group(1)
    report_path = tmp_path / "act4_assets/final.md"
    report_path.parent.mkdir(parents=True)
    for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", report_text):
        path = report_path.parent / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n", encoding="utf-8")
    state = report_path.parent / "intermediate/H/reports/H_validation_state.yaml"
    environment_summary = tmp_path / "act4_assets/intermediate/H/environment/summary.md"
    environment_summary.parent.mkdir(parents=True, exist_ok=True)
    environment_summary.write_text("\n# Environment preparation\n\nFixture tools prepared.\n", encoding="utf-8")
    state.write_text(
        yaml.safe_dump({"contribution_ready": True, "generation_scope": {"status": "partial"}}),
        encoding="utf-8",
    )
    report_path.write_text(report_text, encoding="utf-8")
    manifest = state.parent / "H_file_manifest.yaml"
    manifest.write_text(yaml.safe_dump({"baseline": {"git_head": None}, "files": [], "contribution_set": []}), encoding="utf-8")
    workflow = read_workflow(get_plugin().workflows[0].config_file)
    gate = next(
        gate for gate in workflow["stage"][-1]["checker"]
        if gate["clss"] == "ACT4FinalReportChecker"
    )
    args = json.loads(json.dumps(gate["args"]).replace("{OUT}", "act4_assets").replace("{DUT}", "H"))

    passed, report = ACT4FinalReportChecker(**args).set_workspace(str(tmp_path)).do_check()

    assert passed, report


def test_reference_run_guide_complete_example(tmp_path: Path) -> None:
    """Check the published log, signature and results as one complete run."""
    text = (GUIDES / "act4_checker_guide/act4_test_asset_checker.md").read_text(encoding="utf-8")
    log, signature, results = re.findall(r"```(?:text|asm)\n(.*?)```", text, re.DOTALL)
    source = tmp_path / "H-00.S"
    source.write_text("generated source\n", encoding="utf-8")
    paths = []
    for suffix, content in (("sig.log", log), ("sig", signature), ("results", results)):
        path = tmp_path / f"H-00.{suffix}"
        path.write_text(content, encoding="utf-8")
        paths.append(path)
    checker = ACT4TestAssetChecker(
        require_reference_model_logs=True, require_signature_completeness=True,
    )
    findings = []

    summary = checker._check_reference_model_outputs([source], [paths[1]], [paths[2]], [paths[0]], findings)

    assert not findings, findings
    assert summary["complete_runs_checked"] == 1
