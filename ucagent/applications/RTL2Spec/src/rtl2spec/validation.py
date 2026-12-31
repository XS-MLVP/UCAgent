"""Check template structure, evidence and current artifact integrity."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .evidence import local_path, validate_evidence
from .generic_evidence import validate_generic_evidence
from .expert_review import bundle_name, validate_bundle
from .figures import design_figures, check_plan, inline_diagrams
from .delivery import ModelViewError
from ._standard import authored_body, load_package, plan_audit
from .sketches import reference_sketches
from .contracts import contract_rows, validate_contract, ID_RE
from .review import ACCEPTANCE_START, ACCEPTANCE_END, validate_review, validate_acceptance
from .sv_frontend import port_shape
from .interface_definitions import DefinitionError
from . import specifications
from .documents import (
    QUALITY_TEMPLATE,
    FIELDS,
    METADATA_RE,
    RELATED_SOURCES_END,
    RELATED_SOURCES_START,
    artifact_paths,
    template_version,
    prose_text,
    validate_structure,
    signal_port_rows,
    markdown_rows,
    document_sections,
    markdown_tokens,
    model_navigation,
)


def validate_quality_report(text: str) -> list[dict]:
    """Require the review report's independent audit sections before review/final."""
    errors = []
    headings = document_sections(text)
    report_title, *required = document_sections(QUALITY_TEMPLATE.read_text(encoding="utf-8"))
    title = report_title["title"]
    top_level = [section for section in headings if section["level"] == 1]
    if len(top_level) != 1 or top_level[0]["title"] != title or headings[0] != top_level[0]:
        errors.append({"rule": "QUALITY_REPORT_TITLE", "error": "quality report must start with its single canonical level-one title; follow guide_doc/quality_review_guide.md"})
    lines = text.splitlines()
    previous_line = -1
    for expected in required:
        matches = [
            item for item in headings
            if item["title"] == expected["title"] and item["level"] == 2
        ]
        if len(matches) > 1:
            errors.append({"rule": "QUALITY_REPORT_DUPLICATE", "error": f"quality report repeats section '{expected['title']}'"})
            continue
        section = matches[0] if matches else None
        if section is None:
            errors.append({"rule": "QUALITY_REPORT_SECTION", "error": f"quality report is missing section '{expected['title']}'"})
            continue
        if section["line"] <= previous_line:
            errors.append({"rule": "QUALITY_REPORT_ORDER", "error": f"quality report sections are out of order at '{expected['title']}'"})
        previous_line = section["line"]
        index = headings.index(section)
        end = next((candidate["line"] - 1 for candidate in headings[index + 1:] if candidate["level"] <= section["level"]), len(lines))
        body = "\n".join(lines[section["line"]:end])
        visible = prose_text(body)
        meaningful = [
            line.strip() for line in visible.splitlines()
            if line.strip() and not line.lstrip().startswith("|")
            and not re.match(r"^#{1,6}\s", line.lstrip())
            and not re.fullmatch(r"[-:| ]+", line.strip())
        ]
        has_data = any(not row["header"] and any(cell.strip() for cell in row["cells"])
                       for row in markdown_rows(visible))
        if not meaningful and not has_data:
            errors.append({"rule": "QUALITY_REPORT_CONTENT", "error": f"quality report section '{expected['title']}' needs findings or an explicit limitation"})
    return errors


def validate_ports(text: str, ports: list[dict]) -> list[dict]:
    """Require exactly one correctly sized/directed 端口明细 row per actual port."""
    expected = {p["name"]: p for p in ports}
    seen = set()
    errors = []
    for row in signal_port_rows(text):
        name, _, _, _, direction, width, _ = [cell.strip("` ") for cell in row["cells"]]
        issue = None
        if name not in expected:
            issue = f"RTL port not present: {name}"
        elif name in seen:
            issue = f"duplicate RTL port mapping: {name}"
        else:
            shape = port_shape(expected[name])
            if f'{direction}/{width}' != shape:
                issue = f"RTL direction/width contradicts ports.csv for {name}; expected {shape}"
            seen.add(name)
        if issue:
            errors.append({"error": issue, "line": row["line"] + 1})
    missing = sorted(expected.keys() - seen)
    if missing:
        errors.append({"error": "unmapped RTL ports", "count": len(missing), "ports": missing[:12]})
    for error in errors:
        error["next_action"] = "Reconcile 端口明细 with evidence/ports.csv; use the ports action to regenerate its scaffold."
    return errors


def validate(
    root: Path,
    module: str,
    config: str,
    phase: str = "final",
    *,
    generic: bool = False,
    output_dir: str = "outputs",
    check_acceptance_record: bool = True,
    export_figures: bool = False,
    analysis: bool = False,
) -> dict:
    """Validate current phase artifacts; the publisher may check final content before issuing a receipt."""
    errors: list[dict] = []
    warnings: list[str] = []
    details = {}
    artifact = f"{output_dir}/evidence/manifest.json"
    metadata_action = "generic_metadata" if generic else "metadata"
    try:
        source_field = "source_baseline" if generic else "xiangshan_commit"
        if generic:
            manifest, ports = validate_generic_evidence(root, module, config, output_dir)
        else:
            from .evidence import XIANGSHAN_SCHEMA_VERSION

            manifest, ports = validate_evidence(root, module, config, output_dir,
                                               expected_schema=XIANGSHAN_SCHEMA_VERSION if analysis else 2)
        if 'initial_specifications' in manifest:
            entries = specifications.records(root, manifest['initial_specifications']['index_sha256'])
            skipped = [item['input'] for item in entries if item['status'] != 'text']
            if skipped:
                warnings.append(f'初始资料中 {len(skipped)} 份为空或无法读取，未用于判定：{skipped[:5]}。可另供文字版。')
        if manifest["generation_status"] == "partial":
            warnings.append(
                "RTL generation was partial; document the downstream failure and limit conclusions to the available module RTL."
            )
        if phase != "evidence":
            from .model_workflow import candidate_notice, output_families, verified_model

            artifact = f"{output_dir}/{module}_model.yaml"
            model, _, extraction = verified_model(root, output_dir, manifest, ports)
            planning = plan_audit(model)
            details.update(extraction=extraction, planning=planning, unchecked_families=output_families(ports, model))
            if csr := extraction.get('csr'):
                warnings.append(f"CSR 仅核对本次识别的 {csr['candidates']} 个编号候选与字段分区。"
                                f"排除 {csr['excluded']} 个编号、{csr['unchecked_fields']} 个字段；复核非直接译码、排除理由和字段语义。")
            if extraction['status'] != 'matched':
                warnings.append(candidate_notice(extraction))
            if unresolved := extraction.get('instance_outputs', {}).get('unresolved', {}).get('count'):
                warnings.append(f"{unresolved} 条实例连接路径尚未追到局部赋值，核对 extraction.instance_outputs.unresolved 的断点及实际方向。")
            if planning['implementation_only']['count']:
                warnings.append(f"{planning['implementation_only']['count']} 个行为没有独立规格或适用标准依据，不能证明规格符合性。")
            if planning['unchecked_outputs']:
                warnings.append(f"{planning['unchecked_outputs']} 个范围内输出或双向端口未声明比较判据，核对 planning.unchecked_by_group 和 unchecked_families。")
            if planning['unchecked_by_behavior']['count']:
                warnings.append(f"{planning['unchecked_by_behavior']['count']} 个行为有关联但未直接比较的输出。核对 planning.unchecked_by_behavior，区分观察条件和判错对象。")
            if planning['unspecified_prerequisites']['count']:
                warnings.append(f"{planning['unspecified_prerequisites']['count']} 个目标的实施前提待确认，核对 prerequisites。")
            if planning['issues']['count']:
                warnings.append(f"模型有 {planning['issues']['count']} 个未决问题，{planning['issue_only_ports']['count']} 个端口仅关联 OPEN。")
            paths = artifact_paths(root, module, output_dir)
            for path in paths:
                if not path.is_file():
                    artifact = str(path.relative_to(root))
                    scaffold = "generic_scaffold" if generic else "scaffold"
                    raise ValueError(f"Missing required document: {artifact}; run {scaffold} to create missing drafts, complete them, then run {metadata_action}")
            current_template = template_version()
            texts = [path.read_text(encoding='utf-8') for path in paths]
            from .review import behavior_ids

            artifact = str(paths[0].relative_to(root))
            identifiers = set(behavior_ids(texts[0]))
            if identifiers != model.behaviors.keys():
                errors.append({'artifact': artifact, 'rule': 'MODEL_BEHAVIOR', 'error': f'设计与模型的行为不一致，逐项核对四级标题：{sorted(identifiers ^ model.behaviors.keys())[:10]}', 'next_action': '按 guide_doc/design_document_guide.md 修正行为标题并重新执行 metadata。'})
            if model_navigation(texts[0], model) != texts[0]:
                errors.append({'artifact': artifact, 'rule': 'MODEL_LINK', 'error': '设计文档的模型链接已过期', 'next_action': f'按 guide_doc/design_document_guide.md 核对标题，运行 {metadata_action}。'})
            for row in signal_port_rows(texts[0]):
                name, group, _, _, _, _, domain = [cell.strip('` ') for cell in row['cells']]
                port = model.ports.get(name)
                if port and (port.group, port.domain) != (group, domain):
                    errors.append({'artifact': artifact, 'rule': 'MODEL_PORT',
                                   'error': f'{name}: 按模型 ports 核对逻辑接口 {port.group} 和时钟域 {port.domain}'})
            figures = []
            for index, path in enumerate(paths):
                artifact = str(path.relative_to(root))
                text = texts[index]
                tokens = markdown_tokens(text)
                try:
                    if index == 0:
                        figures = design_figures(text, tokens, root=root, manifest=manifest)
                        sketches = reference_sketches(text, tokens)
                        inline_diagrams(path.parent, text, tokens, figures, sketches, check=True)
                    elif index == 1:
                        check_plan(tokens, figures)
                        continue
                except ValueError as exc:
                    errors.append({'artifact': artifact, 'rule': 'FIGURE_CONTRACT', 'error': str(exc),
                                   'next_action': '按 guide_doc/design_document_guide.md 核对图源、短图注和附录“图示依据”，修正后重新 Check。'})
                # Template comments are authoring constraints and must not leak
                # into a formal artifact. Keep only the tool-owned metadata and
                # related-source markers that are required for auditability.
                comments = METADATA_RE.sub("", authored_body(text) if index == 0 else text)
                if index == 0 and model.csr_views:
                    comments = comments.replace('<!-- dvspec-csr:start -->', '').replace('<!-- dvspec-csr:end -->', '')
                comments = comments.replace(RELATED_SOURCES_START, "")
                comments = comments.replace(RELATED_SOURCES_END, "")
                comments = comments.replace(ACCEPTANCE_START, "").replace(ACCEPTANCE_END, "")
                if "<!--" in comments:
                    errors.append(
                        {
                            "artifact": artifact,
                            "error": "formal artifact contains HTML comments; remove template/generation comments",
                            "next_action": "Delete authoring comments from this artifact, preserving the audit markers added by the tool.",
                        }
                    )
                if index < 2:
                    errors.extend(
                        {"artifact": artifact, **issue}
                        for issue in validate_structure(text, module)
                    )
                elif phase in {"review", "final"}:
                    errors.extend(
                        {
                            "artifact": artifact,
                            **issue,
                            "next_action": "Complete the canonical quality report sections using guide_doc/quality_review_guide.md, then rerun Check.",
                        }
                        for issue in validate_quality_report(text)
                    )
                visible = re.sub(r"<!--.*?-->", "", text, flags=re.S)
                content = "\n".join(
                    line
                    for line in visible.splitlines()
                    if line.strip()
                    and not re.match(r"^\s*(?:#{1,6}\s|[-|: ]+$|```|~~~)", line)
                )
                if not content.strip():
                    errors.append(
                        {
                            "artifact": artifact,
                            "error": "file has no substantive content; write the required artifact",
                        }
                    )
                markers = METADATA_RE.findall(text)
                if len(markers) != 1:
                    errors.append(
                        {
                            "artifact": artifact,
                            "error": f'run RTL2SpecCommand(action="{metadata_action}") to add one current metadata record',
                        }
                    )
                else:
                    metadata = json.loads(markers[0])
                    expected = {
                        key: manifest[key]
                        for key in (
                            "module",
                            "config",
                            source_field,
                            "rtl_sha256",
                            "generation_status",
                        )
                    }
                    expected.update(template_version=current_template)
                    if not isinstance(metadata, dict) or any(
                        metadata.get(key) != value
                        for key, value in expected.items()
                    ):
                        errors.append(
                            {
                                "artifact": artifact,
                                "error": "metadata differs from the current template or verified RTL; review inputs and rerun metadata",
                            }
                        )
                # Optional visible metadata must not contradict the verified facts.
                for key, labels in FIELDS.items():
                    if key == "date":
                        continue
                    expected_value = (
                        current_template
                        if key == "template_version"
                        else str(
                            manifest[source_field]
                            if key == "source_baseline"
                            else manifest[key]
                        )
                    )
                    for label in labels:
                        cells = re.findall(
                            rf"^\s*\|\s*{re.escape(label)}\s*\|\s*(.*?)\s*\|\s*$",
                            visible,
                            re.M,
                        )
                        for cell in cells:
                            tokens = (
                                re.findall(r"v\d+\.\d+\.\d+", cell)
                                if key == "template_version"
                                else [cell]
                            )
                            if not tokens or any(
                                not re.search(
                                    rf"(?<![\w.]){re.escape(expected_value)}(?![\w.])",
                                    token,
                                    re.I if key == "generation_status" else 0,
                                )
                                for token in tokens
                            ):
                                errors.append(
                                    {
                                        "artifact": artifact,
                                        "error": f"{key} contradicts verified metadata; run metadata after reviewing the inputs",
                                    }
                                )
                prose = prose_text(visible)
                for raw in re.findall(r"\[[^\]]*\]\((<[^>]+>|[^)]+)\)", prose):
                    raw = raw.strip("<>")
                    link = urlsplit(raw)
                    if link.scheme or link.netloc or not link.path:
                        continue
                    target = local_path(root, path.parent / unquote(link.path))
                    if not target.exists():
                        errors.append(
                            {"artifact": artifact, "error": f"broken local link: {raw}"}
                        )
                    elif (
                        re.fullmatch(r"L[1-9][0-9]*", link.fragment)
                        and target.is_file()
                    ):
                        if int(link.fragment[1:]) > len(
                            target.read_text(
                                encoding="utf-8", errors="replace"
                            ).splitlines()
                        ):
                            errors.append(
                                {
                                    "artifact": artifact,
                                    "error": f"line reference out of range: {raw}",
                                }
                            )
            artifact = str(paths[0].relative_to(root))
            prose = prose_text(texts[0] + "\n\n" + texts[1])
            related_sources = manifest["related_sources"]
            related_ids = {source["evidence_id"] for source in related_sources}
            errors.extend(validate_contract(root, module, manifest, ports, texts[0], texts[2], output_dir, figures=figures, model=model))
            design_rows = contract_rows(texts[0])
            counts = [row for row in design_rows['control'] if row['cells'][0] == '设计图数']
            if [row['cells'][1] for row in counts] != [str(len(figures))]:
                errors.append({'artifact': artifact, 'rule': 'FIGURE_COUNT', 'line': counts[0]['line'] if counts else 1,
                               'error': f'范围与文档控制 must have one 设计图数 row counting only the {len(figures)} evidence-linked figures',
                               'next_action': 'Reconcile the figure sources and captions, exclude 待专家补图 and references, then update 设计图数 and rerun Check.'})
            cited_rows = design_rows['evidence']
            definitions = {row['cells'][0] for row in cited_rows}
            unknown_related = sorted(
                tag
                for tag in set(ID_RE.findall(prose))
                if tag.startswith("E-REL-") and tag not in related_ids
            )
            if unknown_related:
                errors.append(
                    {
                        "artifact": artifact,
                        "error": f"unrecorded related source evidence: {', '.join(unknown_related[:12])}",
                        "next_action": "Record each cited related module with related_sources, or remove the unsupported E-REL citation.",
                    }
                )
            citation_lines = prose_text(texts[0]).splitlines()
            for row in cited_rows:
                citation_lines[row["line"] - 1] = ""
            citation_text = "\n".join(citation_lines)
            report_text = texts[2]
            for source in related_sources:
                evidence_id = source["evidence_id"]
                cited_by_body = bool(
                    re.search(rf"\b{re.escape(evidence_id)}\b", citation_text)
                )
                # A related source may have been read for context and retained
                # in the run report without supporting a final document claim.
                # Only a source cited by the document body must be defined in
                # the design evidence index; the report remains the complete read-source audit.
                if cited_by_body and evidence_id not in definitions:
                    errors.append(
                        {
                            "artifact": artifact,
                            "error": f"cited related source evidence {evidence_id} is missing from the design evidence index",
                            "next_action": "Add the cited source path and hash to the evidence table in the design evidence index.",
                        }
                    )
                elif cited_by_body:
                    rows = [row["cells"] for row in cited_rows
                            if row["cells"][0].strip("` ") == evidence_id]
                    if not any(source["path"] in " ".join(row) and source["sha256"] in " ".join(row) for row in rows):
                        errors.append({"artifact": artifact,
                                       "error": f"{evidence_id}: evidence row must identify its own registered path and source hash",
                                       "next_action": f"Correct the evidence row in the design evidence index, then run {metadata_action}."})
                if not (
                    RELATED_SOURCES_START in report_text
                    and RELATED_SOURCES_END in report_text
                    and all(
                        str(source[field]) in report_text
                        for field in ("evidence_id", "module", "path", "sha256")
                    )
                ):
                    errors.append(
                        {
                            "artifact": str(paths[2].relative_to(root)),
                            "error": f"quality report does not list related source {evidence_id}",
                            "next_action": f'Run RTL2SpecCommand(action="{metadata_action}") after recording related sources to refresh the report section.',
                        }
                    )
            errors.extend({"artifact": artifact, **issue} for issue in validate_ports(texts[0], ports))
            if 'initial_specifications' in manifest:
                active = {row['cells'][0] for row in design_rows['open'] if row['cells'][4] in {'Open', 'Deferred'}}
                initial = {key: source for key, source in model.sources.items() if source.path.startswith('initial-spec/')}
                issues = {key: item.kind for key, item in model.issues.items()
                          if item.kind in {'conflict', 'unspecified'} or initial.keys() & set(item.sources)}
                details['specification_review'] = {
                    'files': {status: sum(item['status'] == status for item in entries)
                              for status in ('text', 'empty', 'unreadable')},
                    'sources': {kind: sum(source.kind == kind for source in initial.values())
                                for kind in ('spec', 'standard', 'reference')},
                    'issues': {kind: sum(value == kind for value in issues.values())
                               for kind in ('question', 'conflict', 'unspecified')},
                }
                for name in sorted(issues.keys() - active):
                    errors.append({'artifact': str(paths[0].relative_to(root)), 'rule': 'INITIAL_SPEC_ISSUE',
                                   'error': f'{name} 在模型中未解决，设计附录没有对应的活动问题',
                                   'next_action': f'在附录中用同一编号说明差异及影响，状态填 Open 或 Deferred，再运行 {metadata_action}。'})
            if phase == "final" and manifest.get("generation_status") == "partial":
                open_rows = design_rows["open"]
                partial_open = next(
                    (row for row in open_rows if row["cells"][0] == "OPEN-GENERATION-PARTIAL"),
                    None,
                )
                if partial_open is None or partial_open["cells"][4] not in {"Open", "Deferred"}:
                    errors.append({
                        "artifact": artifact,
                        "rule": "PARTIAL_SIGNOFF",
                        "error": "partial RTL generation cannot reach final without OPEN-GENERATION-PARTIAL in Open or Deferred state",
                        "next_action": "Add OPEN-GENERATION-PARTIAL with the failed generation scope and constrained conclusion, then rerun Check.",
                    })
            if phase in {"review", "final"}:
                artifact = f"{output_dir}/semantic_review.json"
                review = validate_review(root, module, manifest, output_dir, ports=ports, model=model)
                details['source_review'] = review
                if review['no_deterministic_fact'] or review['open_count']:
                    warnings.append(f"{review['no_deterministic_fact']} 个行为没有确定性赋值事实，复核中仍开放 {review['open_count']} 项。")
            if not errors:
                artifact = str(paths[0].relative_to(root))
                try:
                    load_package(paths[0].parent, module, config)
                except ValueError as exc:
                    errors.append({'artifact': artifact, 'rule': 'MODEL_PACKAGE', 'error': str(exc),
                                   'next_action': f'Reconcile the design with the YAML, run {metadata_action} and review again.'})
            if phase == "final" and check_acceptance_record:
                artifact = f"{output_dir}/validation.json"
                validate_acceptance(root, module, config, output_dir, expected_checks={
                    'ok': True, 'phase': phase, 'warnings': warnings[:10], **details,
                })
                artifact = f"{output_dir}/{bundle_name(module)}"
                validate_bundle(root, module, output_dir, export_figures=export_figures)

    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as exc:
        issue = {"artifact": artifact, "error": str(exc)}
        action_prefix = "generic_" if generic else ""
        if isinstance(exc, DefinitionError):
            issue.update(artifact=exc.artifact, next_action='Ask the user to confirm the indicated input and configuration. Restore the captured definition or start with a corrected definition and an empty output directory.')
        elif isinstance(exc, ModelViewError):
            issue.update(artifact=f'{output_dir}/{exc.filename}', next_action=f'保留手改内容并移回模型，运行 {action_prefix}model_render 后重新检查。')
        elif artifact == f"{output_dir}/{module}_model.yaml":
            issue['next_action'] = f'对照 guide_doc/verification_model.md 修订 YAML，运行 {action_prefix}model_render 后重新检查。'
        elif artifact == f"{output_dir}/semantic_review.json":
            issue["next_action"] = (
                f"Run RTL2SpecCommand(action='{action_prefix}review', module='{module}', config='{config}') "
                "to prepare the current baseline; repair the listed BEH-*/check using guide_doc/source_review_guide.md and the actual source, then rerun Check."
            )
            if analysis:
                issue['next_action'] += ' See guide_doc/fmagent_analysis_guide.md for public state and reset records.'
        elif artifact in {f"{output_dir}/validation.json", f"{output_dir}/{bundle_name(module)}"}:
            issue["next_action"] = (
                f"Run RTL2SpecCommand(action='{action_prefix}finalize', module='{module}', config='{config}') "
                "to validate and publish current acceptance; resolve any reported review failures, then rerun Complete."
            )
        errors.append(issue)
    result = {"ok": not errors, "phase": phase, "warnings": warnings[:10], **details}
    if errors:
        result.update(
            error_code="SPEC_ARTIFACT_INVALID",
            error=errors[0]["error"],
            artifact=errors[0]["artifact"],
            observed=errors[:12],
            error_count=len(errors),
            next_action=errors[0].get(
                "next_action",
                "Repair the listed artifacts. Use RTL2SpecCommand evidence or metadata as directed, then rerun Check.",
            ),
        )
    return result
