"""Bind source-review records and final acceptance receipts to current artifacts."""

from __future__ import annotations

import json
import re
import os
import tempfile
import hashlib
from io import StringIO
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

from ._standard import DESIGN_TEMPLATE, MODEL_VERSION, authored_body
from . import specifications
from .documents import (ARTIFACT_TEXT, MODEL_ANCHORS, artifact_paths, diagram_paths, document_sections, function_components,
                        template_version, markdown_tokens)
from .evidence import XIANGSHAN_SCHEMA_VERSION, digest, local_path, output_root, read_json, receipt, validate_evidence
from .generic_evidence import validate_generic_evidence
from .expert_review import publish_bundle, workspace_file
from .contracts import contract_rows, ids as reference_ids, ID_RE, source_locations
from .sv_frontend import assignment_facts, expression_tokens, observe_reset
from .fmagent_workflow import ANALYSIS_WORKFLOW, FMAgentAnalysisSettings

ASPECTS = (
    "acceptance", "storage_backpressure", "bypass", "configuration",
    "reset_recovery", "assumptions", "verification_plan",
)
ACCEPTANCE_START = "<!-- rtl2spec-acceptance:start -->"
ACCEPTANCE_END = "<!-- rtl2spec-acceptance:end -->"
REVIEW_SCHEMA_VERSION = 5
FACT_ROLES = ('trigger', 'data', 'timing', 'cancellation', 'reset')
ACCEPTANCE_FIELDS = {'schema_version', 'module', 'config', 'model_version', 'tool_sha256', 'workflow',
                     'plugin_version', 'template_version', 'completed_at', 'checks', 'semantic_proof',
                     'simulation', 'formal', 'coverage', 'artifact_sha256'}


def check_fields(record, allowed, location):
    if unexpected := record.keys() - allowed:
        raise ValueError(f'{location}: 删除未定义或不适用字段 {sorted(unexpected)[:5]}，按交付字段表核对记录')


def tool_snapshot() -> dict[str, str]:
    """Fingerprint both packages' Python sources independently of checkout paths."""
    result = {}
    for name, folder in [('dvspec', DESIGN_TEMPLATE.parents[2]), ('rtl2spec', Path(__file__).parent)]:
        entries = {path.name: digest(path) for path in sorted(folder.glob('*.py'))}
        result[name] = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    return result


def write_record(path: Path, value: dict | str, *, expected_bytes: bytes | None,
                 before_publish: Callable[[], None] | None = None) -> None:
    """Publish staged JSON or text after checking its prior content and optional input guard."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            if isinstance(value, str):
                stream.write(value)
            else:
                json.dump(value, stream, indent=2, ensure_ascii=False)
                stream.write("\n")
        # Compare after serialization to preserve answers edited while a large
        # review was being encoded, including files created by another writer.
        if before_publish is not None:
            before_publish()
        if (path.read_bytes() if path.exists() else None) != expected_bytes:
            raise ValueError(f"{path}: record changed while publishing; preserve edits and retry")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def behavior_ids(text: str) -> list[str]:
    """Extract actual BEH-* heading definitions, excluding prose and examples."""
    return [match.group() for component in function_components(document_sections(text)) for section in component
            if section["level"] == 4
            and (match := re.match(r"BEH-[A-Z0-9]+(?:-[A-Z0-9]+)*", section["title"]))]


def review_behavior_ids(design: Path, text: str) -> list[str]:
    """Require unambiguous behavior keys before preparing or verifying review records."""
    identifiers = behavior_ids(text)
    if not identifiers or len(identifiers) != len(set(identifiers)):
        raise ValueError(f'{design}: 在各组件的“接口和数据流”下用四级标题定义全篇唯一的 BEH-*，再生成复核记录。')
    return identifiers


def document_projection(text: str) -> list:
    """Project Markdown content without source-line positions or blank-line formatting."""
    projection = []
    for token in markdown_tokens(text):
        if token.type == "html_block" and "<!-- rtl2spec:" in token.content:
            continue
        if token.type == "inline":
            content = [(child.type, child.tag, child.content, child.attrs) for child in token.children or []]
        else:
            content = token.content
        projection.append((token.type, token.tag, content, token.info, token.attrs))
    return projection


def behavior_fingerprints(text: str, ids: list[str]) -> dict[str, str]:
    """Bind each BEH-* to its body, referenced behaviors/entities and shared context."""
    text = MODEL_ANCHORS.sub('\n\n', authored_body(text))
    lines = text.splitlines()
    shared = list(lines)
    sections = document_sections(text)
    entities = {}
    contexts = {}
    for component in function_components(sections):
        flows = [item for item in component if item['level'] == 4 and item['title'].startswith('BEH-')]
        if not flows:
            continue
        start, end = component[0]['line'] - 1, flows[0]['line'] - 1
        context = '\n'.join(lines[start:end])
        shared[start:end] = [''] * (end - start)
        for flow in flows:
            contexts[flow['line']] = context
    for index, section in enumerate(sections):
        match = re.match(r"BEH-[A-Z0-9]+(?:-[A-Z0-9]+)*", section["title"])
        if match is None or section['level'] != 4:
            continue
        start = section["line"] - 1
        end = next((s["line"] - 1 for s in sections[index + 1:] if s["level"] <= section['level']), len(lines))
        entities[match.group()] = '\n'.join([contexts.get(section['line'], ''), *lines[start:end]])
        shared[start:end] = [""] * (end - start)
    tables = contract_rows(text)
    rows = []
    for key in ("basis", "figures", "open", "evidence"):
        for row in tables[key]:
            cells = row["cells"]
            owner = cells[0]
            rows.append((owner, key, cells))
            # Review answers may cite any OPEN-* item, so the open-items table
            # is shared context even without an explicit BEH-* body reference.
            if key != "open":
                shared[row["line"] - 1] = ""
    # Date updates are authoring metadata, while module/config/interface/state
    # rows remain part of the shared semantics for every behavior.
    for index, line in enumerate(shared):
        if line.startswith("<!-- rtl2spec:"):
            shared[index] = ""
        elif any(re.match(r"^\s*\|\s*" + re.escape(label) + r"\s*\|", line)
                 for label in ARTIFACT_TEXT["metadata_fields"]["date"]):
            shared[index] = ""
    common = document_projection("\n".join(shared))
    result = {}
    for identifier in ids:
        references = set(ID_RE.findall(entities[identifier]))
        selected_rows = []
        selected_entities = {}
        changed = True
        while changed:
            changed = False
            for row_index, (owner, key, cells) in enumerate(rows):
                if row_index in selected_rows:
                    continue
                if owner in references or references & reference_ids(" ".join(cells), "BEH"):
                    selected_rows.append(row_index)
                    references.update(item for item in ID_RE.findall(" ".join(cells)) if not item.startswith("BEH-"))
                    changed = True
            for name, section_text in entities.items():
                if name != identifier and name in references and name not in selected_entities:
                    selected_entities[name] = document_projection(section_text)
                    references.update(ID_RE.findall(section_text))
                    changed = True
        payload = {"behavior": document_projection(entities[identifier]), "shared": common,
                   "rows": [(rows[i][1], rows[i][2]) for i in sorted(selected_rows)],
                   "entities": selected_entities}
        result[identifier] = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return result


def assignment_projection(fact: dict) -> dict:
    """Normalize assignment fields as HDL tokens without changing guard order or polarity."""
    return {"lhs": expression_tokens(fact["lhs"]), "rhs": expression_tokens(fact["rhs"]),
            "operator": fact["operator"], "process": fact["process"],
            "event": expression_tokens(fact["event"], event=True) if fact["event"] is not None else None,
            "guards": [(expression_tokens(g["condition"]), g["branch"]) for g in fact["guards"]]}


def _ranges_overlap(left_start: int, left_end: int, right_start: int, right_end: int) -> bool:
    """Return whether two inclusive source ranges share at least one physical line."""
    return max(left_start, right_start) <= min(left_end, right_end)


def validate_behavior_facts(root: Path, behaviors: list[dict], baseline: dict, target: Path,
                            open_states: dict[str, str] | None = None,
                            evidence_ranges: dict[str, list[tuple[str, int, int]]] | None = None,
                            check_ranges: dict[str, dict[str, list[tuple[str, int, int]]]] | None = None,
                            *, analysis: bool = False, source_modules: dict[str, str] | None = None,
                            source_views: dict[str, str] | None = None, csr_view: str | None = None) -> None:
    """Validate exact assignment guards/events against parsed HDL, never prose or comments."""
    require_open_reference = open_states is not None
    open_states = open_states or {}
    inventories = {}
    for behavior in behaviors:
        label = f"{behavior.get('id', '<unknown>')}/facts"
        # Every review needs source linkage, including behaviors for which no
        # supported assignment fact can be extracted.
        if check_ranges is not None and evidence_ranges is not None:
            for aspect, ranges in check_ranges.get(behavior.get("id"), {}).items():
                for path, start, end in ranges:
                    if not any(
                        (source_views or {}).get(evidence_path, evidence_path) == (source_views or {}).get(path, path)
                        and _ranges_overlap(start, end, evidence_start, evidence_end)
                        for evidence_path, evidence_start, evidence_end in evidence_ranges.get(behavior.get("id"), [])
                    ):
                        raise ValueError(f"{target}: {behavior.get('id', '<unknown>')}/{aspect}: review evidence must overlap an E-* range in the matching 行为依据 row")
        facts = behavior.get("facts")
        status = behavior.get("fact_status")
        if status == "no_deterministic_fact":
            reason = behavior.get("fact_reason")
            if facts != [] or not isinstance(reason, str) or not reason.strip() or re.search(r"\b(?:TODO|TBD)\b", reason):
                raise ValueError(f"{target}: {label}: provide facts=[] and a concrete fact_reason")
            open_ids = reference_ids(reason, "OPEN")
            if require_open_reference and (len(open_ids) != 1 or open_states.get(next(iter(open_ids), "")) not in {"Open", "Deferred"}):
                raise ValueError(
                    f"{target}: {label}: no_deterministic_fact must cite exactly one OPEN-* item whose status is Open or Deferred"
                )
            continue
        if status != "asserted" or not isinstance(facts, list) or not facts:
            raise ValueError(f"{target}: {label}: provide asserted assignment facts or explain no_deterministic_fact")
        for index, fact in enumerate(facts):
            location = f"{target}: {label}[{index}]"
            required = {"kind", "lhs", "rhs", "operator", "process", "event", "guards", "evidence", "supports"}
            if not isinstance(fact, dict) or set(fact) != required or fact["kind"] != "assignment":
                raise ValueError(f"{location}: expected an assignment with lhs/rhs/operator/process/event/guards/evidence/supports")
            roles = fact['supports']
            if (not isinstance(roles, list) or not roles or any(role not in FACT_ROLES for role in roles)
                    or len(set(roles)) != len(roles)):
                raise ValueError(f"{location}: supports 须列出不重复的局部证据用途：{', '.join(FACT_ROLES)}")
            if 'timing' in roles and not fact['event']:
                raise ValueError(f"{location}: timing 须给出实际采样事件；组合赋值不能证明采样时序")
            if (not isinstance(fact["operator"], str) or fact["operator"] not in {"=", "<="}
                    or not isinstance(fact["process"], str) or fact["process"] not in {"continuous", "always", "always_ff", "always_comb", "always_latch"}
                    or not isinstance(fact["lhs"], str) or not fact["lhs"].strip()
                    or not isinstance(fact["rhs"], str) or not fact["rhs"].strip()
                    or (fact["event"] is not None and (not isinstance(fact["event"], str) or not fact["event"].strip()))):
                raise ValueError(f"{location}: invalid assignment expression, process, operator or event")
            guards = fact["guards"]
            if not isinstance(guards, list) or any(
                not isinstance(g, dict) or set(g) != {"condition", "branch"}
                or not isinstance(g["condition"], str) or not g["condition"].strip()
                or not isinstance(g["branch"], str) or g["branch"] not in {"then", "else"} for g in guards
            ):
                raise ValueError(f"{location}: guards must list each enclosing condition and then/else branch in outer-to-inner order")
            try:
                expected = assignment_projection(fact)
            except ValueError as exc:
                raise ValueError(f"{location}: invalid HDL expression or event; copy each lhs/rhs/condition and event from the cited RTL without extra statements") from exc
            evidence = fact["evidence"]
            if not isinstance(evidence, list) or not evidence:
                raise ValueError(f"{location}: cite at least one complete RTL assignment range")
            if evidence_ranges is not None and not evidence_ranges.get(behavior.get("id")):
                raise ValueError(f"{location}: asserted facts require an E-* citation in the matching 行为依据 row")
            for item in evidence:
                if not isinstance(item, dict) or not isinstance(item.get("path"), str) or item["path"] not in baseline["sources"]:
                    raise ValueError(f"{location}: cite captured RTL or a registered source")
                check_fields(item, {'path', 'start_line', 'end_line'}, f'{location}/evidence')
                path = item["path"]
                if Path(path).suffix.lower() not in {".sv", ".v", ".vh", ".svh"}:
                    raise ValueError(f"{location}: facts require HDL evidence; cite the captured RTL view")
                view = (source_views or {}).get(path, path)
                if view not in inventories:
                    text = local_path(root, view).read_text(encoding="utf-8")
                    try:
                        inventories[view] = (text.splitlines(), [
                            {**candidate, "projection": assignment_projection(candidate)}
                            for candidate in assignment_facts(text, (source_modules or {}).get(path, baseline['module']),
                                                              analysis=analysis, captured_children=view == csr_view)
                        ])
                    except ValueError as exc:
                        raise ValueError(f"{location}: cannot extract assignment facts from {path}: {str(exc)[:2000]}") from exc
                lines, candidates = inventories[view]
                start, end = item.get("start_line"), item.get("end_line")
                if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines) or end - start >= 100:
                    raise ValueError(f"{location}: cite 1 to 100 existing source lines")
                matched = False
                for candidate in candidates:
                    if candidate["projection"] == expected and start <= candidate["start_line"] <= candidate["end_line"] <= end:
                        matched = True
                        break
                if not matched:
                    raise ValueError(f"{location}: assignment, guard or event contradicts the cited RTL; repair the fact and cite its entire assignment")
                if evidence_ranges is not None and not any(
                    (source_views or {}).get(evidence_path, evidence_path) == (source_views or {}).get(path, path)
                    and _ranges_overlap(start, end, evidence_start, evidence_end)
                    for evidence_path, evidence_start, evidence_end in evidence_ranges[behavior.get("id")]
                ):
                    raise ValueError(f"{location}: fact evidence must overlap the source range of an E-* in the matching 行为依据 row")


def review_sources(root: Path, manifest: dict, output_dir: str) -> dict[str, str]:
    """Bind review evidence to the checked manifest, rejecting files changed after validation."""
    sources = {f"{output_dir}/evidence/{manifest['module']}.sv": manifest["rtl_sha256"]}
    if 'csr_sha256' in manifest:
        sources[f"{output_dir}/evidence/{manifest['module']}.csr.sv"] = manifest['csr_sha256']
    sources.update((item["path"], item["sha256"]) for item in manifest["related_sources"])
    sources.update(specifications.documents(root, manifest))
    if "source_baseline" in manifest:
        sources[manifest["rtl_source"]] = manifest["rtl_sha256"]
    if manifest.get('schema_version') != XIANGSHAN_SCHEMA_VERSION:
        sources[f"{output_dir}/evidence/{manifest['module']}.preprocessed.sv"] = manifest["preprocessed_sha256"]
    else:
        for record in manifest['modules']:
            sources[f'{output_dir}/evidence/{record["rtl_source"]}'] = record['rtl_sha256']
            sources[f'{output_dir}/evidence/{record["rtl_name"]}.preprocessed.sv'] = record['preprocessed_sha256']
    for name, expected in sources.items():
        if digest(local_path(root, name)) != expected:
            raise ValueError(f"Source changed while preparing or validating review: {name}; restore the captured evidence or regenerate it in a fresh output directory")
    return sources


def model_bindings(model):
    """Keep the target, scenario, check and its own bins together in every review."""
    bindings = {name: [] for name in model.behaviors}
    for target, row in model.obligations():
        requirements = model.effective_prerequisites(target, row)
        bindings[row.behavior_id].append({"target": target, **row.model_dump(exclude_defaults=True),
                                          "checked_ports": model.effective_checked_ports(row),
                                          "prerequisites": requirements.model_dump() if requirements else None})
    return bindings


def model_hashes(root, folder, module):
    return {name: digest(local_path(root, folder / name))
            for name in (f"{module}_model.yaml", f"{module}_trace.md")}


def prepare_review(root: Path, module: str, config: str, *, generic: bool = False,
                   output_dir: str = "outputs", analysis: FMAgentAnalysisSettings | None = None) -> dict:
    """Refresh the review baseline and preserve answers for unchanged behaviors."""
    folder = output_root(root, output_dir)
    manifest_path = local_path(root, folder / "evidence/manifest.json")
    manifest_hash = digest(manifest_path)
    if generic:
        manifest, ports = validate_generic_evidence(root, module, config, output_dir)
    else:
        manifest, ports = validate_evidence(root, module, config, output_dir,
                                           expected_schema=XIANGSHAN_SCHEMA_VERSION if analysis else 2)
    design, plan, _ = artifact_paths(root, module, output_dir)
    target = local_path(root, folder / "semantic_review.json")
    previous_bytes = target.read_bytes() if target.exists() else None
    design_text = design.read_bytes().decode("utf-8")
    plan_text = plan.read_bytes().decode("utf-8")
    ids = review_behavior_ids(design, design_text)
    from .model_workflow import verified_model

    hashes = model_hashes(root, folder, module)
    model, _, _ = verified_model(root, output_dir, manifest, ports)
    bindings = model_bindings(model)
    if set(ids) != bindings.keys():
        raise ValueError(f'{design}: 核对模型与四级标题的 BEH 编号：{sorted(set(ids) ^ bindings.keys())[:10]}')
    fingerprints = behavior_fingerprints(design_text, ids)
    baseline = {
        "module": module, "config": config, "document_sha256": hashlib.sha256(design_text.encode()).hexdigest(),
        "verification_plan_sha256": hashlib.sha256(plan_text.encode()).hexdigest(),
        "model_files": hashes,
        "manifest_sha256": manifest_hash,
        "sources": review_sources(root, manifest, output_dir),
        "behavior_fingerprints": fingerprints,
    }
    response = {}
    state_records = {}
    if analysis is not None:
        from .review_states import state_baseline

        view = f'{output_dir}/evidence/{module}.preprocessed.sv'
        observation = observe_reset(local_path(root, view).read_text(encoding='utf-8'), module, ports, view,
                                    analysis.review_reset_port)
        action = 'Read guide_doc/fmagent_analysis_guide.md and check the reset observation against the cited RTL.'
        if analysis.review_states:
            baseline.update(state_baseline(design_text, analysis.review_reset_port))
            state_records['states'] = []
            if observation['has_reset_port']:
                action += ' Complete the public states records in semantic_review.json.'
            else:
                observation['state_check_skipped'] = f'No input named {analysis.review_reset_port!r} in captured RTL.'
        response.update(reset_observation=observation, next_action=action)
    previous_baseline = {}
    previous_behaviors = {}
    same_states = False
    if previous_bytes is not None:
        previous = json.loads(previous_bytes)
        if not isinstance(previous, dict):
            raise ValueError(f"{target}: expected a review JSON object; repair the review before retrying")
        previous_baseline = previous.get("baseline")
        records = previous.get("behaviors")
        if previous.get("schema_version") != REVIEW_SCHEMA_VERSION or not isinstance(previous_baseline, dict):
            raise ValueError(f"{target}: expected schema_version={REVIEW_SCHEMA_VERSION}; remove the invalid review record and run review")
        if analysis is not None:
            receipt(root, previous_baseline)
            previous_baseline.pop('signature')
        previous_fingerprints = previous_baseline.get("behavior_fingerprints")
        if (not isinstance(records, list) or any(not isinstance(item, dict) or not isinstance(item.get("id"), str) for item in records)
                or len({item["id"] for item in records}) != len(records)
                or not isinstance(previous_fingerprints, dict)
                or {item["id"] for item in records} != set(previous_fingerprints)
                or any(item.get("fingerprint") != previous_fingerprints[item["id"]] for item in records)):
            raise ValueError(f"{target}: expected unique behavior records matching the baseline fingerprints; repair their IDs/fingerprints before running review")
        previous_behaviors = {item["id"]: item for item in records}
        same_states = ('states' not in state_records or isinstance(previous.get('states'), list))
        if previous_baseline == baseline and same_states:
            return {"ok": True, "artifact": str(target.relative_to(root)), "preserved": True,
                    "preserved_behaviors": len(ids), "changed_behaviors": [], "changed_count": 0, **response}
    manifest_unchanged = (
        previous_baseline.get("module") == module
        and previous_baseline.get("config") == config
        and previous_baseline.get("manifest_sha256") == baseline["manifest_sha256"]
        and previous_baseline.get("sources") == baseline["sources"]
        and previous_baseline.get("model_files") == hashes
    )

    behaviors = []
    preserved = 0
    changed = []
    for identifier in ids:
        old = previous_behaviors.get(identifier)
        if manifest_unchanged and old is not None and old.get("fingerprint") == fingerprints[identifier]:
            behaviors.append(old)
            preserved += 1
        else:
            changed.append(identifier)
            behaviors.append({"id": identifier, "fingerprint": fingerprints[identifier],
                              "fact_status": "pending", "facts": [], "checks": {
                                  aspect: {"status": "pending", "conclusion": "", "evidence": [],
                                           **({"bindings": bindings[identifier]} if aspect == "verification_plan" else {})}
                                  for aspect in ASPECTS
                              }})
    value = {
        "schema_version": REVIEW_SCHEMA_VERSION,
        "baseline": receipt(root, baseline, sign=True) if analysis is not None else baseline,
        "behaviors": behaviors, **state_records,
    }
    if ('states' in state_records and manifest_unchanged and same_states
            and all(previous_baseline.get(key) == baseline[key] for key in ('state_fingerprint', 'state_reset_port'))):
        value['states'] = previous['states']
    if (digest(design) != baseline["document_sha256"] or digest(plan) != baseline["verification_plan_sha256"] or digest(manifest_path) != manifest_hash
            or review_sources(root, manifest, output_dir) != baseline["sources"]
            or model_hashes(root, folder, module) != hashes
            or (target.read_bytes() if target.exists() else None) != previous_bytes):
        raise ValueError("Design, manifest, source or review changed while preparing review; preserve edits and retry review")
    write_record(target, value, expected_bytes=previous_bytes)
    return {"ok": True, "artifact": str(target.relative_to(root)), "behaviors": len(ids),
            "preserved_behaviors": preserved,
            "changed_behaviors": changed[:12], "changed_count": len(changed),
            "next_action": f"Read {target.relative_to(root)} for all pending BEH-* items, then guide_doc/source_review_guide.md and the cited RTL; complete their structured facts and review checks."
                           + (' ' + response['next_action'] if response else ''),
            **({'reset_observation': response['reset_observation']} if response else {})}


def validate_review(root: Path, module: str, manifest: dict, output_dir: str, *, ports: list[dict], model=None) -> dict:
    """Check review coverage, source locations and freshness without claiming semantic proof."""
    folder = output_root(root, output_dir)
    target = local_path(root, folder / "semantic_review.json")
    value = read_json(target)
    design, plan, _ = artifact_paths(root, module, output_dir)
    design_text = design.read_text(encoding="utf-8")
    baseline = value.get("baseline")
    if value.get("schema_version") != REVIEW_SCHEMA_VERSION or not isinstance(baseline, dict):
        raise ValueError(f"{target}: expected schema_version={REVIEW_SCHEMA_VERSION} and a tool-created baseline; run review")
    analysis = manifest['schema_version'] == XIANGSHAN_SCHEMA_VERSION
    if analysis:
        receipt(root, baseline)
        baseline.pop('signature')
    check_states = analysis and 'state_fingerprint' in baseline
    check_fields(value, {'schema_version', 'baseline', 'behaviors'} | ({'states'} if check_states else set()), target)
    ids = review_behavior_ids(design, design_text)
    if model is None:
        from .model_workflow import verified_model

        model, _, _ = verified_model(root, output_dir, manifest, ports)
    bindings = model_bindings(model)
    if set(ids) != bindings.keys():
        raise ValueError(f'{design}: 设计四级标题与模型 BEH 不一致，请修订后重新复核')
    fingerprints = behavior_fingerprints(design_text, ids)
    expected = {"module": module, "config": manifest["config"], "document_sha256": digest(design),
                "verification_plan_sha256": digest(plan), "model_files": model_hashes(root, folder, module),
                "manifest_sha256": digest(local_path(root, folder / "evidence/manifest.json")),
                "sources": review_sources(root, manifest, output_dir),
                "behavior_fingerprints": fingerprints}
    if check_states:
        from .review_states import state_baseline, validate_states

        expected.update(state_baseline(design_text, baseline['state_reset_port']))
    if baseline != expected:
        raise ValueError(f"{target}: stale review after document/source changes; run review to refresh changed behaviors")
    behaviors = value.get("behaviors")
    if (not isinstance(behaviors, list) or any(not isinstance(b, dict) for b in behaviors)
            or sorted(b.get("id", "") for b in behaviors) != sorted(ids)):
        raise ValueError(f"{target}: behaviors must contain each current BEH-* exactly once")
    for behavior in behaviors:
        fields = {'id', 'fingerprint', 'checks', 'fact_status', 'facts'}
        if behavior.get('fact_status') == 'no_deterministic_fact':
            fields.add('fact_reason')
        check_fields(behavior, fields, f"{target}: {behavior['id']}")
        if behavior.get("fingerprint") != fingerprints.get(behavior.get("id")):
            raise ValueError(f"{target}: {behavior.get('id', '<unknown>')} is missing its current dependency fingerprint; run review")
        checks = behavior.get("checks")
        if not isinstance(checks, dict) or set(checks) != set(ASPECTS):
            raise ValueError(f"{target}: {behavior['id']} must contain exactly these checks: {', '.join(ASPECTS)}")
    tables = contract_rows(design_text)
    open_states = {row['cells'][0]: row['cells'][4] for row in tables['open']}
    evidence_rows = {}
    for row in tables['evidence']:
        evidence_id = row['cells'][0]
        evidence_rows[evidence_id] = source_locations(
            row['source_cells'][2], root / f"{output_dir}/{module}_design_document_zh.md", root
        )
    from .model_workflow import source_aliases

    aliases = source_aliases(manifest, output_dir)
    behavior_evidence = {}
    behavior_check_ranges = {}
    citations = {row['cells'][0]: reference_ids(row['cells'][1], 'E') for row in tables['basis']}
    if len(citations) != len(tables['basis']) or set(citations) != set(ids):
        raise ValueError(f'{design}: 在附录“行为依据”中为每个 BEH-* 填写唯一一行对应的 E-*，再重新复核。')
    for behavior in behaviors:
        identifier = behavior['id']
        cited = citations[identifier]
        ranges = [location for evidence_id in cited for location in evidence_rows.get(evidence_id, [])]
        sources = [model.sources[key] for key in model.behaviors[identifier].sources]
        implementation = [item for item in sources if item.kind == "implementation"]
        if implementation or behavior.get("fact_status") == "asserted":
            ranges = [(path, max(start, first), min(end, last))
                      for path, start, end in ranges for item in implementation
                      if aliases.get(path, path) == aliases.get(item.path, item.path)
                      for first, last in item.ranges if _ranges_overlap(start, end, first, last)]
            if not ranges:
                raise ValueError(f"{identifier}: 行为依据的 E-* 与模型中实现 SRC-* 必须引用相交的源码范围")
        behavior_evidence[identifier] = ranges
        checks = behavior['checks']
        behavior_check_ranges[identifier] = {
            aspect: [
                (item.get('path'), item.get('start_line'), item.get('end_line'))
                for item in check.get('evidence', [])
                if isinstance(item, dict) and isinstance(item.get('path'), str)
                and type(item.get('start_line')) is int and type(item.get('end_line')) is int
            ]
            for aspect, check in checks.items() if isinstance(check, dict)
        }
    source_modules = {f'{output_dir}/evidence/{item["rtl_name"]}{suffix}': item['rtl_name']
                      for item in manifest['modules'] for suffix in ('.sv', '.preprocessed.sv')} if analysis else None
    captured_modules = [item['rtl_name'] for item in manifest['modules']] if analysis else [module]
    views = {f'{output_dir}/evidence/{name}.sv': f'{output_dir}/evidence/{name}.preprocessed.sv'
             for name in captured_modules if 'source_baseline' not in manifest}
    validate_behavior_facts(root, behaviors, baseline, target, open_states, behavior_evidence, behavior_check_ranges,
                            analysis=analysis, source_modules=source_modules, source_views=views,
                            csr_view=f'{output_dir}/evidence/{module}.csr.sv' if 'csr_sha256' in manifest else None)
    if check_states:
        validate_states(root, module, output_dir, baseline, design, design_text, target, value.get('states'), ports,
                        source_modules)
    source_lines = {}
    open_checks = []
    for behavior in behaviors:
        for aspect, check in behavior["checks"].items():
            location = f"{target}: {behavior['id']}/{aspect}"
            if not isinstance(check, dict) or check.get("status") not in ("reviewed", "not_applicable", "open"):
                raise ValueError(f"{location}: review the source and use reviewed, not_applicable or open")
            fields = {'status', 'conclusion', 'evidence'}
            if aspect == 'verification_plan':
                fields.add('bindings')
            if check['status'] == 'open':
                fields.add('open_id')
            check_fields(check, fields, location)
            conclusion = check.get("conclusion")
            if not isinstance(conclusion, str) or not conclusion.strip() or re.search(r"\b(?:TODO|TBD)\b", conclusion):
                raise ValueError(f"{location}: provide a concrete conclusion or an inapplicability reason")
            if check["status"] == "open":
                open_id = check.get("open_id", "")
                if not isinstance(open_id, str) or open_states.get(open_id) not in {"Open", "Deferred"}:
                    raise ValueError(f"{location}: name an Open/Deferred OPEN-* item defined in the open-items table")
                open_checks.append({"behavior": behavior["id"], "aspect": aspect, "issue": open_id})
            evidence = check.get("evidence")
            if not isinstance(evidence, list) or not evidence:
                raise ValueError(f"{location}: cite at least one registered source path and line range")
            for item in evidence:
                if not isinstance(item, dict) or not isinstance(item.get('path'), str) or item['path'] not in baseline["sources"]:
                    raise ValueError(f"{location}: evidence path must be captured RTL or a registered related source")
                check_fields(item, {'path', 'start_line', 'end_line'}, f'{location}/evidence')
                start, end = item.get("start_line"), item.get("end_line")
                view = views.get(item['path'], item['path'])
                if view not in source_lines:
                    source_lines[view] = local_path(root, view).read_text(encoding="utf-8").splitlines()
                lines = source_lines[view]
                if (type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines)
                        or end - start >= 100 or not any(line.strip() for line in lines[start - 1:end])):
                    raise ValueError(f"{location}: invalid or empty source range; cite 1 to 100 existing lines")
            if aspect == "verification_plan":
                if check.get("bindings") != bindings[behavior["id"]]:
                    raise ValueError(f"{location}: bindings 必须与当前模型的目标、场景、检查、分档、有效端口及前提完全一致；重新执行 review")
                if not check["bindings"] and check["status"] == "reviewed":
                    raise ValueError(f"{location}: 尚无关联的验证目标，请说明不适用原因或登记 OPEN")
    asserted = sum(behavior['fact_status'] == 'asserted' for behavior in behaviors)
    facts = [fact for behavior in behaviors for fact in behavior['facts']]
    return {
        'behaviors': len(behaviors), 'asserted': asserted, 'no_deterministic_fact': len(behaviors) - asserted,
        'local_assignments': len(facts),
        'supports': {role: sum(role in fact['supports'] for fact in facts) for role in FACT_ROLES},
        'open_count': len(open_checks), 'first_open': open_checks[:8],
    }


def acceptance_hashes(root: Path, module: str, output_dir: str) -> dict[str, str]:
    """Hash the model, delivered documents, index, review and captured evidence."""
    folder = output_root(root, output_dir)
    paths = [*artifact_paths(root, module, output_dir), local_path(root, folder / "semantic_review.json")]
    paths.extend(folder / name for name in (f"{module}_model.yaml", f"{module}_trace.md"))
    paths.extend(path for path in diagram_paths(paths[0]) if path.is_file())
    evidence = local_path(root, folder / 'evidence')
    scaffold = evidence / 'ports.md'
    if scaffold.is_symlink():
        raise ValueError(f'Unsafe expert review path: {scaffold}')
    paths.extend(path for path in evidence.rglob('*') if path != scaffold and path.is_file())
    return {str(path.relative_to(folder)): digest(local_path(root, path)) for path in sorted(paths)}


def finalize(root: Path, module: str, config: str, *, generic: bool = False,
             output_dir: str = "outputs", analysis: bool = False, export_figures: bool = False) -> dict:
    """Run acceptance once and publish the report block and final artifact hashes."""
    from .validation import validate
    from . import __version__

    folder = output_root(root, output_dir)
    report = workspace_file(root, f"{output_dir}/{module}_document_quality_review.md")
    target = workspace_file(root, f"{output_dir}/validation.json")
    binding = workspace_file(root, f"{output_dir}/expert_review.json")
    previous_binding = binding.read_bytes() if binding.exists() else None
    previous_receipt = target.read_bytes() if target.exists() else None
    before = acceptance_hashes(root, module, output_dir)
    original = report.read_bytes()
    report_name = str(report.relative_to(folder))
    if hashlib.sha256(original).hexdigest() != before[report_name]:
        raise ValueError("Artifacts changed during final validation; preserve edits and rerun finalize")
    result = validate(root, module, config, "final", generic=generic, output_dir=output_dir,
                      check_acceptance_record=False, analysis=analysis)
    if not result["ok"]:
        return result
    if acceptance_hashes(root, module, output_dir) != before:
        raise ValueError("Artifacts changed during final validation; preserve edits and rerun finalize")
    block = [ACCEPTANCE_START, "", "## " + ARTIFACT_TEXT["acceptance_title"], "",
             ARTIFACT_TEXT["acceptance_scope"], "",
             "| " + " | ".join(ARTIFACT_TEXT["acceptance_header"]) + " |", "| --- | --- | --- |"]
    block.extend("| " + " | ".join(row) + " |" for row in ARTIFACT_TEXT["acceptance_rows"])
    planning, extraction, review = result['planning'], result['extraction'], result['source_review']
    block += ["", "以下为本次分析和计划的范围，不是实测覆盖率。", "",
              f"- 赋值提取：{extraction['assignment_count'] if extraction['assignment_count'] is not None else '未知'} 条；知识库匹配：{extraction['status']}。",
              f"- 有局部赋值依据的行为：{review['asserted']}/{review['behaviors']}；复核中仍开放 {review['open_count']} 项。局部赋值不证明完整行为。",
              f"- 仅有实现依据的行为：{planning['implementation_only']['count']}；未决问题：{planning['issues']['count']}。",
              f"- 已声明比较的输出及双向端口：{planning['checked_outputs']}/{planning['in_scope_outputs']}；仅关联未决问题的端口：{planning['issue_only_ports']['count']}。",
              f"- 有关联输出未直接比较的行为：{planning['unchecked_by_behavior']['count']}；有待核对通道的接口族：{result['unchecked_families']['count']}。",
              f"- 实施前提待确认：{planning['unspecified_prerequisites']['count']} 个目标；需要内部观测：{planning['internal_observation']['count']}；需要联调：{planning['integration']['count']}。"]
    block.extend(["", ACCEPTANCE_END])
    updated = re.sub(re.escape(ACCEPTANCE_START) + r".*?" + re.escape(ACCEPTANCE_END), "", original.decode("utf-8"), flags=re.S).rstrip()
    published_report = updated + "\n\n" + "\n".join(block) + "\n"
    expected = before

    def check_artifacts() -> None:
        """Reject input changes after checks, including edits made while staging a publication."""
        if acceptance_hashes(root, module, output_dir) != expected:
            raise ValueError("Artifacts changed while publishing acceptance; preserve edits and rerun finalize")

    write_record(report, published_report, expected_bytes=original, before_publish=check_artifacts)
    expected = {**before, report_name: hashlib.sha256(published_report.encode("utf-8")).hexdigest()}
    check_artifacts()
    record = {
        "schema_version": 2, "module": module, "config": config,
        "model_version": MODEL_VERSION, "tool_sha256": tool_snapshot(),
        "workflow": ANALYSIS_WORKFLOW if analysis else "generic-design-document" if generic else "xiangshan-design-document",
        "plugin_version": __version__, "template_version": template_version(),
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "checks": result, "semantic_proof": "Unrun", "simulation": "Unrun", "formal": "Unrun", "coverage": "Unrun",
        "artifact_sha256": expected,
    }
    serialization = StringIO()
    json.dump(record, serialization, indent=2, ensure_ascii=False)
    accepted = serialization.getvalue() + "\n"

    def check_publication() -> None:
        check_artifacts()
        if (target.read_bytes() if target.exists() else None) != previous_receipt:
            raise ValueError(f"{target}: receipt changed during finalization; preserve edits and retry")

    check_publication()
    bundle = publish_bundle(root, module, output_dir, accepted.encode('utf-8'), check_publication,
                            export_figures=export_figures)
    write_record(binding, bundle, expected_bytes=previous_binding, before_publish=check_publication)
    write_record(target, accepted, expected_bytes=previous_receipt, before_publish=check_artifacts)
    check_artifacts()
    return {**result, "artifact": str(target.relative_to(root)),
            "expert_review_zip": bundle["archive"], "expert_review_sha256": bundle["archive_sha256"]}


def validate_acceptance(root: Path, module: str, config: str, output_dir: str, *, expected_checks=None) -> None:
    """Match the completed document checks and artifact hashes to this task."""
    target = local_path(root, output_root(root, output_dir) / "validation.json")
    value = read_json(target)
    from . import __version__

    check_fields(value, ACCEPTANCE_FIELDS, target)
    if missing := ACCEPTANCE_FIELDS - value.keys():
        raise ValueError(f"{target}: missing {sorted(missing)}; run finalize")
    if (value.get("schema_version"), value.get("module"), value.get("config")) != (2, module, config):
        raise ValueError(f"{target}: wrong acceptance identity; run finalize")
    if value.get('model_version') != MODEL_VERSION or value.get('tool_sha256') != tool_snapshot():
        raise ValueError(f"{target}: model version or tool source changed; review changes and run finalize")
    checks = value.get("checks")
    if (not isinstance(checks, dict) or checks.get("ok") is not True or checks.get("phase") != "final"
            or any(value.get(field) != "Unrun" for field in ("semantic_proof", "simulation", "formal", "coverage"))):
        raise ValueError(f"{target}: expected successful final document checks only; run finalize")
    if expected_checks is not None and checks != expected_checks:
        raise ValueError(f"{target}: planning or source review summary differs from live evidence; run finalize")
    if value.get("plugin_version") != __version__ or value.get("template_version") != template_version():
        raise ValueError(f"{target}: acceptance uses a different plugin/template version; review changes and run finalize")
    if value.get("artifact_sha256") != acceptance_hashes(root, module, output_dir):
        raise ValueError(f"{target}: stale acceptance after artifact changes; review changes and run finalize")
    specifications.verify_binding(root, read_json(local_path(root, target.parent / 'evidence/manifest.json')))
