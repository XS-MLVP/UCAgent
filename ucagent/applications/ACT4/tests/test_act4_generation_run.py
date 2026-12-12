"""Prove ISA-first mixed-source generation, baseline integrity and integrated repair evidence."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

import pytest
import yaml

from ucagent_act4.attribution import SOURCE_COMMENT
from ucagent_act4.checkers.act4_generation_run_checker import ACT4GenerationRunChecker
from ucagent_act4.checkers.act4_generation_completion_checker import ACT4GenerationCompletionChecker, AREAS
from ucagent_act4.checkers.act4_asset_checklist_checker import ACT4AssetChecklistChecker, source_state
from ucagent_act4.checkers.act4_generation_review_checker import ACT4GenerationReviewChecker
from ucagent_act4.checkers import act4_generation_run_checker as generation_run
from ucagent_act4.finding_acceptance import check_finding_plan
from ucagent_act4.generation_run import clone_source_snapshot, git_source_files, import_receipt, replace_snapshot_file, reserve_build_workdir
from ucagent_act4.plugin import get_plugin
from ucagent_act4.resources import git_text
from ucagent.util.functions import chmode_ro_by_pattern, chmode_rw
from ucagent_act4.run_config import ASSET_TYPES, resolve_run_config
from test_act4_review_checker import ReviewHarness
from test_act4_review_checker import isolate_optional_simulators as isolate_optional_simulators


class GenerationHarness(ReviewHarness):
    """Extend the real review fixture with policy-driven import and a writable generation tree."""

    def __init__(self, root: Path, policies=None, has_spec=True, partial_ids=(), extra_reference=False):
        """Prepare clean external ACT sources and an independently accepted ISA design."""
        workspace = root / "workspace"
        workspace.mkdir()
        super().__init__(workspace, accept_plan=False)
        upstream = root / "upstream"
        self.source.rename(upstream)
        self.source = workspace / "act4-inputs"
        guide = get_plugin().root / "guide_doc/act4_extension_review_guide.md"
        plan = yaml.safe_load(re.findall(r"```yaml\n(.*?)```", guide.read_text(), re.DOTALL)[-1])
        (workspace / "isa-fixture.adoc").write_text(plan["requirements"][0]["basis"][0]["quote"] + "\n" + ("Another supported configuration.\n" if extra_reference else ""))
        if extra_reference:
            plan["reference_scope"]["isa-fixture.adoc"]["excluded_reason"] = "Second configuration initially outside the selected scope"
            plan["source_reviews"].append({"source": "excluded:isa-fixture.adoc:2-2", "requirements": [],
                "reason": "Second configuration initially considered outside scope", "basis": [{"path": "isa-references/isa-fixture.adoc",
                "lines": [2, 2], "quote": "Another supported configuration.", "observation": "Additional configuration"}]})
        if not has_spec:
            plan.update(reference_files=[], reference_scope={}, requirements=[], source_reviews=[],
                        limitations=["No ISA source selected for this limited static-review fixture"])
        self.settings = resolve_run_config({"schema_version": 1, "suite": "H", "workflow": "privileged-suite-generation",
            "workspace": str(workspace), "output": "reports", "target_context": plan["target_context"],
            "upstream": {"act4_root": str(upstream)}, "assets": policies or {}, "accepted_partial_findings": list(partial_ids)}, root)
        self.scope["reference_files"] = plan["reference_files"]
        self.scope["reference_scope"] = plan["reference_scope"]
        self.write("scope.yaml", self.scope)
        self.write("isa-plan.yaml", plan)
        passed, result = self.checker("plan").do_check(is_complete=True)
        assert passed, result
        self.selection = {"schema_version": 1, "suite": "H", "repositories": {}, "assets": {
            name: {"files": [], "reason": "Determine applicability against the independent fixture requirement", "requirements": [item["id"] for item in plan["requirements"]]}
            for name in ASSET_TYPES}}
        self.selection["assets"]["tests"]["files"] = [{"repository": "act4", "path": "generators/H.py", "local_path": None}]
        self.inputs = self.output.parent / "asset-inputs"
        self.inputs.mkdir()

    def checker(self, phase):
        """Construct the actual generation-integrated review gate."""
        checker = ACT4GenerationReviewChecker(phase, "H", "reports/intermediate/H/review", "reports/intermediate/H/review-results",
            act4_root="act4-inputs", generation_root="riscv-arch-test", cfg={"act4_run": self.settings})
        return self.attach_review(checker)

    def run_checker(self, phase="inputs"):
        """Use the same frozen configuration for source selection and final delivery."""
        checker = ACT4GenerationRunChecker("H", "reports", phase, cfg={"act4_run": self.settings})
        return checker.set_workspace(str(self.root)).set_stage_manager(self.manager)

    def import_sources(self):
        """Execute source import rather than manufacturing an import receipt."""
        (self.inputs / "selection.yaml").write_text(yaml.safe_dump(self.selection))
        return self.run_checker().do_check(action="import")

    def freeze_review_plan(self):
        """Bind the fixture's reviewed source to a real finding-plan revision before final review."""
        base = self.output.parent.relative_to(self.root).as_posix()
        source = 'riscv-arch-test/generators/H.py'
        plan = {'schema_version': 1, 'suite': 'H', 'requested_scope': 'Native fixture source review',
                'items': [{'id': area, 'area': area, 'action': 'reuse', 'scope': 'Inspect the fixture source',
                           'rationale': 'Review the imported fixture', 'artifacts': [source],
                           'checks': [{'argv': [sys.executable, '-m', 'py_compile', source], 'cwd': '.', 'inputs': [source]}]}
                          for area in sorted(AREAS)],
                'finding_checks': {'F1': {'item': 'generator', 'kind': 'artifact', 'configs': [], 'cases': []}}}
        (self.output.parent / 'completion_plan.yaml').write_text(yaml.safe_dump(plan))
        (self.output.parent / 'asset_contract.yaml').write_text('suite: H\nvalidation_configs: []\n')
        checker = ACT4GenerationCompletionChecker('H', base + '/completion_plan.yaml', base + '/inputs',
                                                   base + '/completion-validation', base + '/environment', review_dir=base + '/review')
        checker.set_workspace(str(self.root)).set_stage_manager(self.manager)
        check_finding_plan(checker, plan, checker.review_dir, verify=False, freeze=True)


def test_import_waits_for_independent_plan_and_freezes_selection(tmp_path):
    """Deny premature discovery and detect edits to both immutable baselines and selection."""
    harness = GenerationHarness(tmp_path)
    key = "act4_review:reports/intermediate/H/review:H"
    state = harness.data.pop(key)
    assert not harness.run_checker().do_check(action="discover")[0]
    harness.data[key] = state
    assert harness.run_checker().do_check(action="discover")[0]
    passed, result = harness.import_sources()
    assert passed, result
    assert harness.run_checker().do_check(is_complete=True)[0]
    selection = harness.inputs / "selection.yaml"
    selection.write_text(selection.read_text() + "\n")
    assert not harness.run_checker().do_check()[0]


def test_native_workdir_is_checkout_local_and_tracked_changes_remain_visible(tmp_path):
    """Keep ordinary sources and tracked build-root edits/deletions in every source gate."""
    harness = GenerationHarness(tmp_path)
    upstream = Path(harness.settings['upstream']['act4_root'])
    tracked = ('work_itgen_H/edit.S', 'work_itgen_H/delete.S')
    (upstream / 'work_itgen_H').mkdir()
    for name in tracked:
        (upstream / name).write_text('tracked\n')
    git_text(upstream, 'add', '--', *tracked)
    git_text(upstream, 'commit', '-m', 'Track inputs in build directory')
    passed, result = harness.import_sources()
    assert passed, result
    working = harness.root / 'riscv-arch-test'
    initial = source_state(working)['files']
    (working / tracked[0]).write_text('changed\n')
    (working / tracked[1]).unlink()
    other = ('generators/new.S', 'work_itgen_H2/a.sig', 'sub/work_itgen_H/a.sig')
    product = 'work_itgen_H/a.sig'
    for name in (*other, product):
        (working / name).parent.mkdir(parents=True, exist_ok=True)
        (working / name).write_bytes(b'retained')
    assert set(git_source_files(working)).issuperset((*other, *tracked))
    assert product not in git_source_files(working)
    current = source_state(working)['files']
    assert {name for name in initial.keys() | current.keys() if initial.get(name) != current.get(name)} == {*other, *tracked}
    for checkout in (upstream, harness.source):
        assert '/work_itgen_H/' not in (checkout / '.git/info/exclude').read_text().splitlines()


def test_reserved_untracked_import_is_rejected_before_publication(tmp_path):
    """Never let the build-root rule silently discard an explicitly imported overlay."""
    local = tmp_path / 'local'
    local.mkdir()
    (local / 'H.py').write_text('fixture\n')
    harness = GenerationHarness(tmp_path, {'tests': {'source': 'local', 'path': str(local)}})
    harness.selection['assets']['tests']['files'][0].update(path='work_itgen_H/H.py', local_path='H.py')
    passed, result = harness.import_sources()
    assert not passed and 'overlaps reserved build directory' in result['error']
    assert not (harness.inputs / 'receipt.json').exists() and not (harness.root / 'riscv-arch-test').exists()


@pytest.mark.parametrize('unsafe', ['symlink', 'hardlink', 'info'])
def test_build_workdir_rule_never_writes_through_linked_metadata(tmp_path, unsafe):
    """Reject aliased Git metadata and do not alter unrelated workflows or external files."""
    working = tmp_path / 'checkout'
    info = working / '.git/info'
    info.mkdir(parents=True)
    outside = tmp_path / 'outside'
    outside.mkdir()
    original = outside / 'exclude'
    original.write_bytes(b'existing rule')
    if unsafe == 'info':
        info.rmdir()
        info.symlink_to(outside, target_is_directory=True)
    elif unsafe == 'symlink':
        (info / 'exclude').symlink_to(original)
    else:
        os.link(original, info / 'exclude')
    settings = {'suite': 'H', 'workflow': 'unprivileged-suite-generation'}
    reserve_build_workdir(working, settings, {'files': {}})
    settings['workflow'] = 'privileged-suite-generation'
    with pytest.raises((OSError, ValueError)):
        reserve_build_workdir(working, settings, {'files': {}})
    assert original.read_bytes() == b'existing rule'


def test_resume_removes_stale_build_products_only_from_review_candidate(tmp_path, monkeypatch):
    """Reconcile a previously polluted candidate while retaining evidence and gating real edits."""
    harness = GenerationHarness(tmp_path)
    assert harness.import_sources()[0]
    harness.audit()
    assert harness.checker('audit').do_check(is_complete=True)[0]
    working = harness.root / 'riscv-arch-test'
    product = 'work_itgen_H/build/example.sig'
    (working / product).parent.mkdir(parents=True)
    (working / product).write_bytes(b'actual runtime output')
    exclude = working / '.git/info/exclude'
    exclude.write_bytes(b'# retained local rule')
    with monkeypatch.context() as previous:
        previous.setattr('ucagent_act4.generation_run.reserve_build_workdir', lambda *args: None)
        passed, result = harness.checker('repair').do_check()
        assert not passed and product in result['error']
    candidate = harness.output / 'candidate'
    assert (candidate / product).is_file()
    (working / 'unapproved.S').write_text('undeclared\n')
    passed, result = harness.checker('repair').do_check()
    assert not passed and 'unapproved.S' in result['error'] and product not in result['error']
    (working / 'unapproved.S').unlink()
    (working / 'generators/H.py').write_text('"""Native H generator fixture."""\nVALUE = 2\n')
    passed, result = harness.checker('repair').do_check()
    assert passed and result['changed_paths'] == ['generators/H.py'], result
    assert exclude.read_bytes() == b'# retained local rule\n/work_itgen_H/\n'
    assert (working / product).read_bytes() == b'actual runtime output' and not (candidate / product).exists()


def test_import_rejects_selection_changed_while_sources_are_cloned(tmp_path, monkeypatch):
    """The frozen receipt must describe the exact selection used to build source snapshots."""
    harness = GenerationHarness(tmp_path)
    original_clone = generation_run.clone_local

    def mutate_selection(source, target, *args, **kwargs):
        """Change the public selection after its parsed snapshot has entered import."""
        original_clone(source, target, *args, **kwargs)
        if target.name == "baseline-act4":
            selection_path = harness.inputs / "selection.yaml"
            selection = yaml.safe_load(selection_path.read_text())
            selection["assets"]["tests"]["files"] = []
            selection_path.write_text(yaml.safe_dump(selection))

    monkeypatch.setattr(generation_run, "clone_local", mutate_selection)
    passed, result = harness.import_sources()
    assert not passed and "changed during import" in result["error"]
    assert not (harness.root / "riscv-arch-test").exists()
    assert not (harness.inputs / "receipt.json").exists()


def test_dependency_repository_id_is_rejected_before_import_when_noncanonical(tmp_path):
    """Use the same lowercase dependency-ID contract during import and checklist planning."""
    harness = GenerationHarness(tmp_path)
    harness.selection["repositories"] = {"Sail": "intermediate/H/dependency-sources/Sail"}
    passed, result = harness.import_sources()
    assert not passed and "Dependency repository IDs must match" in result["error"]


def test_restart_with_protected_import(tmp_path):
    """Preserve source identities and patch modes across protection both before and after review."""
    harness = GenerationHarness(tmp_path)
    assert harness.import_sources()[0]
    protected = chmode_ro_by_pattern(str(harness.root), ['act4-inputs'])
    try:
        review = harness.audit()
        assert harness.checker('audit').do_check(is_complete=True)[0]
        source = harness.source / 'generators/H.py'
        original = import_receipt(harness.root, harness.settings, harness.data.get)['repositories']['act4']['baseline_state']['files']['generators/H.py']
        assert (harness.output / 'baseline/generators/H.py').stat().st_mode & 0o777 == original['mode']
        assert source.stat().st_mode & 0o777 == 0o444
        assert review['changes']
        passed, result = harness.checker('repair').do_check()
        assert passed, result
        source.chmod(0o555)
        with pytest.raises(ValueError, match='baseline changed'):
            import_receipt(harness.root, harness.settings, harness.data.get)
        source.chmod(0o644)
        source.write_text('different bytes')
        source.chmod(0o444)
        with pytest.raises(ValueError, match='baseline changed'):
            import_receipt(harness.root, harness.settings, harness.data.get)
    finally:
        chmode_rw(protected)


@pytest.mark.parametrize('protect_before_audit', [False, True])
def test_protected_reference_keeps_import_identity_across_restart(tmp_path, protect_before_audit):
    """Freeze the same reference identity whether the read-only policy starts before or after audit."""
    harness = GenerationHarness(tmp_path)
    assert harness.import_sources()[0]
    name = 'act4-inputs/README.md'
    source = harness.root / name
    mode = source.stat().st_mode & 0o777
    external = harness.root / 'extra-reference.txt'
    external.write_text('External context\n')
    for reference in (name, external.name):
        harness.scope['reference_files'].append(reference)
        harness.scope['reference_scope'][reference] = {'reviewed_lines': [[1, len((harness.root / reference).read_text().splitlines())]], 'excluded_reason': ''}
    harness.write('scope.yaml', harness.scope)
    if not protect_before_audit:
        passed, result = harness.checker('audit').do_check()
        assert passed, result
    protected = chmode_ro_by_pattern(str(harness.root), ['act4-inputs'])
    try:
        passed, result = harness.checker('audit').do_check()
        assert passed, result
        baseline = harness.output / 'baseline.json'
        frozen = harness.output / 'references' / name
        assert json.loads(baseline.read_bytes())['references'][name]['mode'] == mode
        assert frozen.stat().st_mode & 0o777 == mode
        assert source.stat().st_mode & 0o777 == 0o444 | (mode & 0o111)
        before = baseline.read_bytes()
        external.chmod(external.stat().st_mode ^ 0o100)
        passed, result = harness.checker('repair').do_check()
        assert not passed and result['error_code'] == 'act4_review_baseline'
        external.chmod(external.stat().st_mode ^ 0o100)
        frozen.write_text('Changed frozen reference\n')
        passed, result = harness.checker('repair').do_check()
        assert not passed and 'Frozen reference inputs changed' in result['error']
        assert baseline.read_bytes() == before
    finally:
        chmode_rw(protected)


def test_validation_overlay_preserves_protected_import(tmp_path):
    """Cloning restores recorded modes; edits, additions and removals affect only the candidate."""
    harness = GenerationHarness(tmp_path)
    assert harness.import_sources()[0]
    protected = chmode_ro_by_pattern(str(harness.root), ['act4-inputs'])
    try:
        record = import_receipt(harness.root, harness.settings, harness.data.get)['repositories']['act4']
        files = record['baseline_state']['files']
        native = 'generators/H.py'
        original = harness.source / native
        candidate = tmp_path / 'candidate'
        clone_source_snapshot(harness.source, candidate, tmp_path, time.monotonic() + 60, baseline_files=files)
        target = candidate / native
        assert target.read_bytes() == original.read_bytes()
        assert target.stat().st_mode & 0o777 == files[native]['mode']
        assert original.stat().st_mode & 0o777 == 0o444
        target.chmod(0o444)
        old = tmp_path / 'old'
        old.hardlink_to(target)
        new = tmp_path / 'replacement'
        new.write_bytes(b'reviewed suite source')
        new.chmod(0o755)
        for destination in (target, candidate / 'extra' / 'new'):
            replace_snapshot_file(new, destination)
            assert destination.read_bytes() == new.read_bytes()
            assert destination.stat().st_mode & 0o777 == 0o755
            replace_snapshot_file(None, destination)
            assert not destination.exists()
        assert old.read_bytes() == original.read_bytes() and old.stat().st_mode & 0o777 == 0o444
        assert import_receipt(harness.root, harness.settings, harness.data.get)['repositories']['act4'] == record
    finally:
        chmode_rw(protected)


def test_missing_local_source_requires_generation_not_upstream_reuse(tmp_path):
    """An explicit local-missing policy cannot silently classify a bundled upstream file as reused."""
    empty = tmp_path / "empty-local"
    empty.mkdir()
    harness = GenerationHarness(tmp_path, {"tests": {"source": "local", "path": str(empty), "on_missing": "generate"}})
    harness.selection["assets"]["tests"]["files"] = []
    passed, result = harness.import_sources()
    assert passed, result
    plan_path = harness.output.parent / "asset_checklist.yaml"
    plan_path.write_text(yaml.safe_dump({"schema_version": 1, "suite": "H", "repositories": {"act4": "riscv-arch-test"},
                                         "items": [{"category": category, "action": "reuse"} for category in ASSET_TYPES]}))
    checker = ACT4AssetChecklistChecker("H", "reports/intermediate/H/asset_checklist.yaml",
        "reports/intermediate/H/inputs", "reports/intermediate/H/environment", "reports/intermediate/H/asset-validation",
        "reports/dependency-patches", phase="plan", cfg={"act4_run": harness.settings})
    checker.set_workspace(str(harness.root)).set_stage_manager(harness.manager)
    passed, result = checker.do_check()
    assert not passed and "missing; generate a new asset" in result["error"]


def test_absent_shared_input_needs_no_fabricated_isa_link(tmp_path):
    """Import a suite without fake obligations, source files or a working dependency fork."""
    harness = GenerationHarness(tmp_path)
    harness.selection["assets"]["norm_rules"].update(files=[], requirements=[], reason="No suite-specific rules selected; use frozen specification")
    passed, report = harness.import_sources()
    assert passed, report
    assert report["policies"]["norm_rules"]["on_missing"] == "report" and set(report["sources"]) == {"act4"}


def test_missing_local_shared_input_cannot_fall_back_to_upstream(tmp_path):
    """A missing local rules file can be reported, never silently borrowed from the ACT checkout."""
    local = tmp_path / "empty-local"
    local.mkdir()
    harness = GenerationHarness(tmp_path, {"norm_rules": {"source": "local", "path": str(local), "on_missing": "report"}})
    harness.selection["assets"]["norm_rules"].update(files=[], requirements=[])
    passed, result = harness.import_sources()
    assert passed, result
    (harness.output.parent / "asset_checklist.yaml").write_text(yaml.safe_dump({"schema_version": 1, "suite": "H", "repositories": {"act4": "riscv-arch-test"},
                                                                          "items": [{"category": "norm_rules", "action": "reference"}]}))
    checker = ACT4AssetChecklistChecker("H", "reports/intermediate/H/asset_checklist.yaml", "reports/intermediate/H/inputs", "reports/intermediate/H/environment",
                                        "reports/intermediate/H/asset-validation", "reports/dependency-patches", cfg={"act4_run": harness.settings})
    passed, result = checker.set_workspace(str(harness.root)).set_stage_manager(harness.manager).do_check()
    assert not passed and "local shared input is absent" in result["error"]


@pytest.mark.parametrize("patch", [False, True])
def test_local_sources_and_patch_only_outputs(tmp_path, patch):
    """Reconstruct selected native sources without modifying originals or silently importing other categories."""
    local = tmp_path / "previous"
    local.mkdir()
    harness = GenerationHarness(tmp_path, {"tests": {"source": "local", "path": str(local)}})
    source = Path(harness.settings["upstream"]["act4_root"])
    item = harness.selection["assets"]["tests"]["files"][0]
    if patch:
        (source / "generators/H.py").write_text('"""Native H generator fixture."""\nVALUE = 4\n')
        (source / "README.md").write_text("Unselected documentation change\n")
        (local / "changes.patch").write_text(git_text(source, "diff", "HEAD") + "\n")
        subprocess.run(["git", "-C", str(source), "restore", "."], check=True)
        item.update(local_path="changes.patch", patch_base=git_text(source, "rev-parse", "HEAD"))
    else:
        (local / "H.py").write_text('"""Native H generator fixture."""\nVALUE = 4\n')
        item["local_path"] = "H.py"
    passed, result = harness.import_sources()
    assert passed, result
    assert "VALUE = 4" in (harness.source / "generators/H.py").read_text()
    assert "VALUE = 4" in (harness.root / "riscv-arch-test/generators/H.py").read_text()
    assert "Unselected" not in (harness.source / "README.md").read_text()
    original = local / item["local_path"]
    original.write_text(original.read_text() + "\n")
    passed, result = harness.run_checker().do_check()
    assert not passed and "local asset changed" in result["error"]


@pytest.mark.parametrize("failure", ["missing", "wrong_base", "unappliable", "duplicate", "binary"])
def test_input_failures_do_not_publish_sources(tmp_path, failure):
    """Report unresolvable local choices and patch conflicts before exposing a generation checkout."""
    local = tmp_path / "previous"
    local.mkdir()
    harness = GenerationHarness(tmp_path, {"tests": {"source": "local", "path": str(local)}})
    item = harness.selection["assets"]["tests"]["files"][0]
    if failure == "missing":
        harness.selection["assets"]["tests"]["files"] = []
    elif failure == "duplicate":
        (local / "H.py").write_text("valid source\n")
        item["local_path"] = "H.py"
        harness.selection["assets"]["testplan"]["files"] = [{**item, "local_path": None}]
    elif failure == "binary":
        (local / "H.elf").write_bytes(b"\x7fELFdata")
        item["local_path"] = "H.elf"
    else:
        (local / "changes.patch").write_text("not an applicable patch\n")
        item.update(local_path="changes.patch", patch_base="f" * 40 if failure == "wrong_base" else git_text(Path(harness.settings["upstream"]["act4_root"]), "rev-parse", "HEAD"))
    passed, result = harness.import_sources()
    assert not passed, result
    assert not (harness.root / "riscv-arch-test").exists()
    assert not (harness.inputs / "receipt.json").exists()


def test_regeneration_excludes_old_design_and_accepts_planned_changes(tmp_path):
    """Retain old bytes only for machine comparison, never as before-review source assets."""
    harness = GenerationHarness(tmp_path, {"tests": {"mode": "regenerate"}})
    passed, result = harness.import_sources()
    assert passed, result
    assert (harness.source / "generators/H.py").is_file()
    assert not (harness.root / "riscv-arch-test/generators/H.py").exists()
    passed, result = harness.checker("audit").do_check()
    assert not passed and "regenerat" in str(result).lower(), result
    harness.scope["assets"]["generators"] = []
    harness.write("scope.yaml", harness.scope)
    passed, result = harness.checker("audit").do_check()
    assert passed, result
    assert not (harness.output / "baseline/generators/H.py").exists()
    receipt = import_receipt(harness.root, harness.settings, harness.data.get)
    assert receipt["repositories"]["act4"]["removed"] == ["generators/H.py"]


def test_repair_excluded_reference_without_changing_baseline_or_fabricating_patch(tmp_path):
    """Add an omitted reference range only to after evidence and require its actual quotation."""
    harness = GenerationHarness(tmp_path, extra_reference=True)
    assert harness.import_sources()[0]
    review = harness.audit()
    review["changes"] = []
    review["findings"][0]["classification"] = "validation_gap"
    review["findings"][0]["evidence"] = ["references/isa-fixture.adoc"]
    review["semantic_review"] = harness.assess(review)
    harness.write("review.yaml", review)
    assert harness.checker("audit").do_check(is_complete=True)[0]
    harness.freeze_review_plan()
    before = (harness.output / "evidence-before.json").read_bytes()
    review["scope_repairs"] = {"F1": {"isa-fixture.adoc": [[1, 2]]}}
    harness.write("review.yaml", review)
    passed, result = harness.checker("repair").do_check(run_commands=True)
    assert not passed and "nonoverlapping" in result["error"]
    review["scope_repairs"]["F1"]["isa-fixture.adoc"] = [[2, 2]]
    harness.write("review.yaml", review)
    passed, result = harness.checker("repair").do_check(run_commands=True)
    assert passed, result
    final = {"suite": "H", "schema_version": 1, "summary": "Additional reference reviewed", "ci_passed": True,
        "remaining_risks": ["Synthetic fixture does not establish ISA completeness"], "coverage_changes": [], "traceability": [], "findings": [{"id": "F1", "status": "fixed",
        "classification": "validation_gap", "reason": "The after scope now includes the omitted section", "evidence": ["evidence-after.json"]}]}
    harness.write_final(final)
    passed, result = harness.checker("final").do_check(is_complete=True)
    assert not passed and "newly reviewed" in result["error"]
    for item in final["semantic_review"]["judgments"]:
        if item["tasks"] in (["finding:F1"], ["source:specification:isa-fixture.adoc:2-2"]):
            item.update(status="passed", confidence="confirmed", basis=[{"path": "references/isa-fixture.adoc", "lines": [2, 2],
                "quote": "Another supported configuration.", "observation": "After scope includes second configuration"}])
    harness.write("final.yaml", final)
    passed, result = harness.checker("final").do_check(is_complete=True)
    assert passed, result
    assert (harness.output / "evidence-before.json").read_bytes() == before
    assert (harness.output.parent / "review-results/changes.patch").read_bytes() == b""


@pytest.mark.parametrize("modify,partial", [(False, False), (False, True), (True, False)])
def test_integrated_review_uses_generated_sources_and_empty_patch(tmp_path, modify, partial):
    """Drive real before/after review over an imported baseline, including a no-change result."""
    harness = GenerationHarness(tmp_path, partial_ids=["F1"] if partial else [])
    assert harness.import_sources()[0]
    review = harness.audit()
    if not modify:
        review["changes"] = []
        harness.write("review.yaml", review)
    else:
        (harness.root / "riscv-arch-test/generators/H.py").write_text('"""Native H generator fixture."""\nVALUE = 2\n')
    assert harness.checker("audit").do_check(is_complete=True)[0]
    harness.freeze_review_plan()
    passed, result = harness.checker("repair").do_check(run_commands=True)
    assert passed, result
    harness.write_final({"schema_version": 1, "suite": "H", "summary": "Validated fixture source disposition",
        "findings": [{"id": "F1", "status": "fixed" if modify else "deferred", "reason": "Fixture disposition", "next_action": "Inspect the remaining fixture semantic gap", "evidence": ["evidence-after.json"]}],
        "ci_passed": True, "remaining_risks": ["Synthetic fixture does not prove ISA semantics"], "coverage_changes": [], "traceability": []})
    if modify:
        plan_key = 'act4_finding_plan:reports/intermediate/H/review'
        pin = harness.data.pop(plan_key)
        passed, result = harness.checker('final').do_check(is_complete=True)
        assert not passed and 'Complete plan_missing_capabilities' in result['error']
        harness.data[plan_key] = pin
        candidate = harness.output / "candidate/generators/H.py"
        candidate.write_text('"""Native H generator fixture."""\nVALUE = 3\n')
        passed, result = harness.checker("final").do_check(is_complete=True)
        assert not passed and "candidate" in result["error"].lower()
        candidate.write_bytes((harness.root / "riscv-arch-test/generators/H.py").read_bytes())
    elif not partial:
        passed, result = harness.checker("final").do_check(is_complete=True)
        assert not passed and result["error_code"] == "act4_local_repair_required"
        assert result["observed"]["items"][0]["id"] == "F1" and result["observed"]["items"][0]["paths"]
        final = yaml.safe_load((harness.output / "final.yaml").read_bytes())
        finding = final["findings"][0]
        blocker, basis = finding["blocker"], finding["investigation"][0]["basis"]
        blocker["stop_reason"] = "budget_exhausted"
        for resource in ("tokens", "seconds", "experiments"):
            blocker["budget"] = {"resource": resource, "limit": 1, "consumed": 1, "basis": basis}
            harness.write("final.yaml", final)
            passed, result = harness.checker("final").do_check(is_complete=True)
            assert not passed and resource.rstrip("s") in result["error"].lower(), result
        blocker.pop("budget")
        blocker.update(stop_reason="external_dependency", owner="upstream", alternatives=[
            {"route": route, "status": "ruled_out", "result": "Fixture input is absent on this route", "basis": basis}
            for route in ("suite_local", "positive_subset", "native_entrypoint", "validation_only")])
        harness.write("final.yaml", final)
        passed, result = harness.checker("final").do_check(is_complete=True)
        assert passed, result
        return
    passed, result = harness.checker("final").do_check(is_complete=True)
    assert passed, result
    patch = harness.output.parent / "review-results/changes.patch"
    if modify:
        reuse = json.loads((harness.output / "reuse-final.json").read_bytes())["judgments"]
        assert set(reuse) == {"source:specification:isa-fixture.adoc:1-1"}
    assert bool(patch.read_text()) is modify
    accepted = json.loads((harness.output / "final-accepted.json").read_text())
    assert accepted["summary"] == "Validated fixture source disposition"
    assert accepted['source_changes'] == ([{'issues': ['F1'], 'paths': ['generators/H.py'],
                                           'action': review['changes'][0]['action']}] if modify else [])
    assert accepted['findings'][0]['problem'] == review['findings'][0]['problem']
    items = [{"id": category, "category": category, "action": "reuse", "required": True,
              "scope": "Fixture native source", "reason": "Preserve selected baseline", "repository": "act4",
              "artifacts": ["riscv-arch-test/generators/H.py"], "report": None, "oracle": None,
              "checks": [{"kind": "inspect", "argv": [sys.executable, "check.py"], "cwd": "riscv-arch-test",
                          "inputs": ["riscv-arch-test/generators/H.py"], "outputs": {"result.txt": "text"}, "exit_code": 0, "diagnostic": None}]}
             for category in ASSET_TYPES]
    (harness.output.parent / "asset_checklist.yaml").write_text(yaml.safe_dump({"schema_version": 1, "suite": "H",
        "repositories": {"act4": "riscv-arch-test"}, "items": items}))
    report = harness.root / "reports/final.md"
    report.write_text("\n# Result\n\n" + accepted["summary"] + "\n\n[Review](intermediate/H/review-results/final.md)\n")
    assert not harness.run_checker("final").do_check()[0]
    table = (harness.inputs / "policies.md").read_text()
    outcome = "complete; fixed: 1; local pending: 0" if modify else "partial; fixed: 0; local pending: 1"
    assert f"Finding scope: {outcome}; external pending: 0." in table.splitlines()
    report.write_text(report.read_text() + table)
    passed, result = harness.run_checker("final").do_check(is_complete=True)
    assert passed, result
    assert (harness.root / "reports/changes.patch").read_bytes() == patch.read_bytes()
    review_report = harness.output.parent / "review-results/final.md"
    assert '<a id="finding-F1"></a>' in review_report.read_text()
    review_report.write_text("")
    passed, result = harness.run_checker("final").do_check(is_complete=True)
    assert not passed and "review report changed" in result["error"]
    report.write_text(report.read_text().replace(table, "\n```markdown\n" + table + "```\n"))
    assert not harness.run_checker("final").do_check()[0]
    (harness.root / "riscv-arch-test/generators/H.py").write_text("changed after verification\n")
    assert not harness.checker("final").do_check(is_complete=True)[0]


def test_planned_generation_does_not_require_an_invented_defect(tmp_path):
    """Authorize planned changes by accepted ISA IDs and reject invented requirement references."""
    harness = GenerationHarness(tmp_path)
    assert harness.import_sources()[0]
    review = harness.audit()
    review["changes"][0]["findings"] = []
    review["changes"][0]["requirements"] = harness.selection["assets"]["tests"]["requirements"]
    harness.write("review.yaml", review)
    passed, result = harness.checker("repair").do_check()
    assert passed, result
    review["changes"][0]["requirements"] = ["I999"]
    harness.write("review.yaml", review)
    passed, result = harness.checker("repair").do_check()
    assert not passed and "accepted ISA requirements" in result["error"]


def test_generation_review_returns_actionable_source_credit_error(tmp_path):
    harness = GenerationHarness(tmp_path)
    assert harness.import_sources()[0]
    review = harness.audit()
    native = 'generators/testgen/src/testgen/priv/extensions/New.py'
    path = harness.root / 'riscv-arch-test' / native
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('def test_generator():\n    return 42\n')
    review['changes'][0]['paths'] = [native]
    harness.write('review.yaml', review)
    passed, result = harness.checker('repair').do_check()
    assert not passed and result['error_code'] == 'act4_source_attribution', result
    assert result['artifact'] == f'riscv-arch-test/{native}'
    assert SOURCE_COMMENT in result['next_action']
    path.write_text(SOURCE_COMMENT + '\n' + path.read_text())
    passed, result = harness.checker('repair').do_check()
    assert passed, result


def test_shared_source_requires_compatible_category_policies(tmp_path):
    """Allow genuinely shared input files without allowing one category to override another."""
    harness = GenerationHarness(tmp_path)
    harness.selection["assets"]["testplan"]["files"] = [dict(harness.selection["assets"]["tests"]["files"][0])]
    passed, result = harness.import_sources()
    assert passed, result
    receipt = import_receipt(harness.root, harness.settings, harness.data.get)
    assert set(receipt["owners"]["act4:generators/H.py"]) == {"tests", "testplan"}


def test_missing_isa_retains_limited_existing_asset_review(tmp_path):
    """Do not demand invented ISA IDs merely to import and statically inspect existing sources."""
    harness = GenerationHarness(tmp_path, has_spec=False)
    passed, result = harness.import_sources()
    assert passed, result
    passed, result = harness.checker("audit").do_check()
    assert passed, result
