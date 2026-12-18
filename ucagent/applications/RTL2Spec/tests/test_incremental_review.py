"""Preserve unaffected review answers while invalidating changed semantic dependencies."""

import json
from pathlib import Path

import pytest

from rtl2spec import review
from rtl2spec.contracts import contract_rows
from rtl2spec.documents import artifact_paths, document_sections


FIXTURE = Path(__file__).parent / "fixtures/Sbuffer_design_document_zh.md"


def second_behavior(text: str, body: str = "Independent behavior.") -> str:
    """Insert a separate behavior before the next canonical top-level section."""
    sections = document_sections(text)
    first = next(i for i, s in enumerate(sections) if s["title"].startswith("P-FORWARD"))
    next_heading = "# " + next(s["title"] for s in sections[first + 1:] if s["level"] == 1)
    text = text.replace('| P-FORWARD | E-RTL-01 |', '| P-FORWARD | E-RTL-01 |\n| P-SECOND | E-RTL-01 |', 1)
    return text.replace(next_heading, "#### P-SECOND：第二条流程\n\n" + body + "\n\n" + next_heading)


def test_basis_revisions_invalidate_only_their_owner():
    text = second_behavior(FIXTURE.read_text())
    before = review.behavior_fingerprints(text, review.behavior_ids(text))
    changed = text.replace('| P-SECOND | E-RTL-01 |', '| P-SECOND | E-RTL-02 |')
    after = review.behavior_fingerprints(changed, list(before))
    assert before['P-SECOND'] != after['P-SECOND']
    assert before['P-FORWARD'] == after['P-FORWARD']


def test_figure_qualifiers_invalidate_only_the_illustrated_behavior():
    text = second_behavior(FIXTURE.read_text())
    before = review.behavior_fingerprints(text, review.behavior_ids(text))
    changed = text.replace('| 输入组合传播稳定后 |', '| 仅限采样前稳定的输入 |')
    after = review.behavior_fingerprints(changed, list(before))
    assert before['P-FORWARD'] != after['P-FORWARD']
    assert before['P-SECOND'] == after['P-SECOND']


@pytest.mark.parametrize('phrase', ['不改变位序', '两侧没有握手信号'])
def test_shared_component_edits_affect_its_flows_only(phrase):
    text = second_behavior(FIXTURE.read_text())
    chapter = '# 接口描述、时钟与复位'
    other = """## 独立控制通路

### 功能和特性描述

独立转发控制信息。

### 接口和数据流

控制源向消费者提供控制信息。

#### P-CONTROL：控制转发

**驱动**：控制输入稳定。

**观察**：读取当前控制值。

"""
    text = text.replace(chapter, other + chapter)
    identifiers = review.behavior_ids(text)
    assert identifiers == ['P-FORWARD', 'P-SECOND', 'P-CONTROL']
    before = review.behavior_fingerprints(text, identifiers)
    after = review.behavior_fingerprints(text.replace(phrase, '新约束'), identifiers)
    assert {name for name in identifiers if before[name] != after[name]} == {'P-FORWARD', 'P-SECOND'}


def test_grouped_behavior_fingerprints_stop_at_siblings():
    text = second_behavior(FIXTURE.read_text())
    identifiers = review.behavior_ids(text)
    assert identifiers == ['P-FORWARD', 'P-SECOND']
    before = review.behavior_fingerprints(text, identifiers)
    after = review.behavior_fingerprints(text.replace('Independent behavior.', 'Changed.'), identifiers)
    assert before['P-FORWARD'] == after['P-FORWARD']
    assert before['P-SECOND'] != after['P-SECOND']


def test_changing_one_behavior_preserves_the_other_fingerprint():
    """An isolated body edit must not trigger a review of an unrelated P-* section."""
    text = second_behavior(FIXTURE.read_text() + "\n\n" + FIXTURE.with_name("Sbuffer_verification_plan_zh.md").read_text())
    before = review.behavior_fingerprints(text, ["P-FORWARD", "P-SECOND"])
    after = review.behavior_fingerprints(text.replace("Independent behavior.", "Changed behavior."), list(before))
    assert before["P-FORWARD"] == after["P-FORWARD"]
    assert before["P-SECOND"] != after["P-SECOND"]


@pytest.mark.parametrize("table", ["interfaces", "scope", "open", "environment"])
def test_shared_contract_edits_invalidate_all_behaviors(table):
    """Interface, configuration and environment assumptions affect every behavior review."""
    text = second_behavior(FIXTURE.read_text() + "\n\n" + FIXTURE.with_name("Sbuffer_verification_plan_zh.md").read_text())
    if table == "environment":
        before = review.behavior_fingerprints(text, ["P-FORWARD", "P-SECOND"])
        marker = text.index("\n# ")
        changed = text[:marker] + "\n\nGlobal sampling assumption: wait for stable inputs.\n" + text[marker:]
        after = review.behavior_fingerprints(changed, list(before))
        assert all(before[p] != after[p] for p in before)
        return
    rows = contract_rows(text)
    assert rows[table]
    lines = text.splitlines()
    line = rows[table][0]["line"] - 1
    lines[line] = lines[line].replace(" |", " revised |", 1)
    before = review.behavior_fingerprints(text, ["P-FORWARD", "P-SECOND"])
    after = review.behavior_fingerprints("\n".join(lines), list(before))
    assert all(before[p] != after[p] for p in before)


@pytest.mark.parametrize("table", ["plan", "coverage", "properties", "evidence", "ck_trace"])
def test_indirect_table_dependency_only_invalidates_its_behavior(table):
    """Changing a linked CK/COV/E definition invalidates its owner without editing its body."""
    text = second_behavior(FIXTURE.read_text() + "\n\n" + FIXTURE.with_name("Sbuffer_verification_plan_zh.md").read_text())
    text = text.replace('| P-SECOND | E-RTL-01 |', '| P-SECOND | E-RTL-02 |')
    text = text.replace('| `组合转发` |', '| `组合转发` |\n| E-RTL-02 | RTL | `outputs/evidence/Sbuffer.sv:5` | fixture | 输入 |', 1)
    rows = contract_rows(text)
    lines = text.splitlines()
    line = rows[table][0]["line"] - 1
    lines[line] = lines[line].replace(" |", " revised |", 1)
    before = review.behavior_fingerprints(text, ["P-FORWARD", "P-SECOND"])
    after = review.behavior_fingerprints("\n".join(lines), list(before))
    assert before["P-FORWARD"] != after["P-FORWARD"]
    assert before["P-SECOND"] == after["P-SECOND"]


def test_case_and_direct_behavior_dependencies_are_transitive():
    """A directly referenced behavior carries its body and linked scenario dependencies."""
    text = second_behavior(FIXTURE.read_text() + "\n\n" + FIXTURE.with_name("Sbuffer_verification_plan_zh.md").read_text(), "This behavior depends on P-FORWARD.")
    before = review.behavior_fingerprints(text, ["P-FORWARD", "P-SECOND"])
    after = review.behavior_fingerprints(text.replace("#### P-FORWARD", "#### P-FORWARD revised"), list(before))
    assert all(before[p] != after[p] for p in before)
    case = next(s["title"] for s in document_sections(text) if s["title"].startswith("CASE-"))
    after = review.behavior_fingerprints(text.replace("### " + case, "### " + case + " revised"), list(before))
    assert all(before[p] != after[p] for p in before)


def test_blank_lines_preserve_content_but_code_changes_do_not():
    """Ignore harmless Markdown spacing while retaining meaningful code-block contents."""
    text = second_behavior(FIXTURE.read_text() + "\n\n" + FIXTURE.with_name("Sbuffer_verification_plan_zh.md").read_text(), "Example:\n\n```text\na b\n```")
    before = review.behavior_fingerprints(text, ["P-FORWARD", "P-SECOND"])
    after = review.behavior_fingerprints(text.replace("Example:\n\n", "Example:\n\n\n"), list(before))
    assert before == after
    after = review.behavior_fingerprints(text.replace("a b\n```", "ab\n```"), list(before))
    assert before["P-SECOND"] != after["P-SECOND"]


def test_prepare_preserves_unaffected_answers_and_removes_deleted_behavior(artifacts):
    """Refresh a changed P-* while retaining another record byte-for-byte, then remove deletion."""
    design, _, _ = artifact_paths(artifacts, "Sbuffer")
    initial = design.read_text()
    path = artifacts / "outputs/semantic_review.json"
    original = json.loads(path.read_text())["behaviors"][0]
    design.write_text(second_behavior(initial))
    review.prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    current = json.loads(path.read_text())
    current["behaviors"][1]["checks"]["acceptance"]["conclusion"] = "Preserve this independently authored answer."
    path.write_text(json.dumps(current))
    second = current["behaviors"][1]
    design.write_text(design.read_text().replace("#### P-FORWARD", "#### P-FORWARD revised"))
    result = review.prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    records = {b["id"]: b for b in json.loads(path.read_text())["behaviors"]}
    assert result["changed_behaviors"] == ["P-FORWARD"]
    assert result["preserved_behaviors"] == 1
    assert records["P-SECOND"] == second
    assert records["P-FORWARD"]["checks"]["acceptance"]["status"] == "pending"
    assert records["P-FORWARD"] != original
    design.write_text(initial)
    review.prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    assert [b["id"] for b in json.loads(path.read_text())["behaviors"]] == ["P-FORWARD"]


@pytest.mark.parametrize('kind', ['ck', 'case'])
def test_plan_edits_only_invalidate_dependent_behavior(artifacts, kind):
    """Refresh the plan digest independently and retain an unrelated behavior's answers."""
    design, plan, _ = artifact_paths(artifacts, 'Sbuffer')
    design.write_text(second_behavior(design.read_text()))
    review.prepare_review(artifacts, 'Sbuffer', 'DefaultConfig')
    target = artifacts / 'outputs/semantic_review.json'
    before = json.loads(target.read_bytes())
    text = plan.read_text()
    if kind == 'ck':
        row = contract_rows(text)['plan'][0]['line']
        lines = text.splitlines(keepends=True)
        lines[row - 1] = lines[row - 1].replace(' |', ' revised |', 1)
        text = ''.join(lines)
    else:
        heading = next(s['title'] for s in document_sections(text) if s['title'].startswith('CASE-'))
        text = text.replace(heading, heading + ' revised')
    plan.write_text(text)
    result = review.prepare_review(artifacts, 'Sbuffer', 'DefaultConfig')
    after = json.loads(target.read_bytes())
    assert result['changed_behaviors'] == ['P-FORWARD'] and result['preserved_behaviors'] == 1
    assert before['baseline']['document_sha256'] == after['baseline']['document_sha256']
    assert before['baseline']['verification_plan_sha256'] != after['baseline']['verification_plan_sha256']
    assert before['behaviors'][1] == after['behaviors'][1]


@pytest.mark.parametrize("defect", ["schema", "baseline", "unknown", "duplicate", "fingerprint"])
def test_invalid_previous_review_is_never_reused(artifacts, defect):
    """An incomplete baseline or inconsistent behavior identity cannot authorize reuse."""
    path = artifacts / "outputs/semantic_review.json"
    value = json.loads(path.read_text())
    if defect == "schema":
        value["schema_version"] = 0
    elif defect == "baseline":
        del value["baseline"]["behavior_fingerprints"]
    elif defect == "unknown":
        value["behaviors"][0]["id"] = "P-UNKNOWN"
    elif defect == "duplicate":
        value["behaviors"].append(value["behaviors"][0])
    else:
        value["behaviors"][0]["fingerprint"] = "forged"
    path.write_text(json.dumps(value))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        review.prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    assert path.read_bytes() == before


@pytest.mark.parametrize("target", ["design", "plan", "manifest", "source", "review"])
def test_concurrent_review_inputs_preserve_external_edit(artifacts, monkeypatch, target):
    """A changed document, source, manifest or authored answer blocks replacement of the review."""
    design, _, _ = artifact_paths(artifacts, "Sbuffer")
    design.write_text(design.read_text() + "\n\n")
    review_path = artifacts / "outputs/semantic_review.json"
    paths = {"design": design, "plan": artifact_paths(artifacts, "Sbuffer")[1], "manifest": artifacts / "outputs/evidence/manifest.json",
             "source": artifacts / "outputs/evidence/Sbuffer.sv", "review": review_path}
    before = review_path.read_bytes()
    original_sources = review.review_sources
    changed = []

    def edit_after_capture(*args, **kwargs):
        """Model an external edit after the source baseline was captured."""
        result = original_sources(*args, **kwargs)
        if not changed:
            path = paths[target]
            external = path.read_bytes() + b"\nConcurrent external edit.\n"
            path.write_bytes(external)
            changed.append(external)
        return result

    monkeypatch.setattr(review, "review_sources", edit_after_capture)
    with pytest.raises(ValueError, match="changed while preparing"):
        review.prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    assert paths[target].read_bytes() == changed[0]
    assert review_path.read_bytes() == (changed[0] if target == "review" else before)


def test_source_change_between_validation_and_baseline_is_rejected(artifacts, monkeypatch):
    """The baseline must reference the same source bytes as the checked manifest."""
    original = review.validate_evidence
    target = artifacts / "outputs/semantic_review.json"
    before = target.read_bytes()

    def edit_after_validation(*args, **kwargs):
        """Modify the source after it passed the evidence gate but before hashing the baseline."""
        result = original(*args, **kwargs)
        path = artifacts / "outputs/evidence/Sbuffer.sv"
        path.write_text(path.read_text() + "\n// External edit.\n")
        return result

    monkeypatch.setattr(review, "validate_evidence", edit_after_validation)
    with pytest.raises(ValueError, match="Source changed"):
        review.prepare_review(artifacts, "Sbuffer", "DefaultConfig")
    assert target.read_bytes() == before


@pytest.mark.parametrize("exists", [True, False])
def test_atomic_publish_preserves_edits_during_serialization(tmp_path, monkeypatch, exists):
    """A concurrently edited or created record survives even after serialization has started."""
    target = tmp_path / "semantic_review.json"
    previous = b'{"original": true}\n' if exists else None
    if previous is not None:
        target.write_bytes(previous)
    original = review.json.dump
    external = b'{"external": true}\n'

    def edit_during_encoding(*args, **kwargs):
        """Write external content after the candidate record has been encoded."""
        original(*args, **kwargs)
        target.write_bytes(external)

    monkeypatch.setattr(review.json, "dump", edit_during_encoding)
    with pytest.raises(ValueError, match="changed while publishing"):
        review.write_record(target, {"new": True}, expected_bytes=previous)
    assert target.read_bytes() == external
    assert list(tmp_path.iterdir()) == [target]
