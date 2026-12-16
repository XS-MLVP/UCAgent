"""Render human delivery views from the same evidence retained in the JSON report."""

from html import escape
import json
import posixpath
from urllib.parse import quote, urlsplit


SUMMARY_START = "<!-- toffee-ut-summary:start -->"
SUMMARY_END = "<!-- toffee-ut-summary:end -->"
SUMMARY_JSON = "docs/delivery-summary.json"


def summary_block_slice(text: bytes) -> slice | None:
    """Locate the complete generated block; distinguish an unwritten report from damaged markers."""
    start, end = SUMMARY_START.encode(), SUMMARY_END.encode()
    if start not in text and end not in text:
        return None
    if text.count(start) != 1 or text.count(end) != 1 or text.index(start) > text.index(end):
        raise ValueError("汇总起止标记格式有误；只修正 SUMMARY_START 与 SUMMARY_END 两处边界，"
                         "不要改动标记之外的正文。")
    return slice(text.index(start), text.index(end) + len(end))


def machine_summary(data):
    """Serialize the complete delivery projection deterministically for publication and audit."""
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True,
                       separators=(",", ":")) + "\n").encode("utf-8")


def _text(value):
    """Keep evidence literal in Markdown text, tables, summaries and link labels."""
    if value is None:
        value = "not recorded"
    elif isinstance(value, bool):
        value = json.dumps(value)
    elif isinstance(value, dict):
        return "; ".join(f"{_text(k)}: {_text(v)}" for k, v in sorted(value.items())) or "—"
    elif isinstance(value, list):
        return ", ".join(map(_text, value)) or "—"
    return escape(str(value)).translate(str.maketrans({
        "`": "&#96;", "|": "&#124;", "[": "&#91;", "]": "&#93;",
        "*": "&#42;", "_": "&#95;", "~": "&#126;", "\\": "&#92;",
        "#": "&#35;", "\r": "&#13;", "\n": "<br>",
    }))


def _excerpt(text, limit):
    """Keep the context and terminal diagnostic in a bounded human preview."""
    if len(text) <= limit:
        return _text(text)
    half = limit // 2
    return _text(text[:half]) + " … (see cases.json) … " + _text(text[-half:])


def report_link(data, path, label=None, *, workspace=False):
    """Link workspace files and HTTP(S) sources; display malformed or external paths as text."""
    path = str(path)
    label = _text(path if label is None else label)
    if not path or path.startswith("//") or "\\" in path or any(ord(ch) < 32 for ch in path):
        return label
    try:
        url = urlsplit(path)
    except ValueError:
        return label
    if url.scheme:
        if not workspace or url.scheme not in {"http", "https"} or not url.netloc:
            return label
        target = quote(path, safe="/:?#&=%")
    else:
        provenance = data["provenance"]
        base = provenance["workspace_root"] if workspace else provenance["project_root"]
        filename, separator, fragment = path.partition("#") if workspace else (path, "", "")
        absolute = posixpath.normpath(posixpath.join(base, filename))
        if posixpath.commonpath((absolute, provenance["workspace_root"])) != provenance["workspace_root"]:
            return label
        relative = posixpath.relpath(absolute, posixpath.join(provenance["project_root"], "docs"))
        target = quote(relative, safe="/")
        if separator:
            target += "#" + quote(fragment, safe="")
    return "[" + label + "](" + target + ")"


def render_summary(data):
    """Render the owned Markdown block, indexing full evidence instead of inlining it."""
    cases = data["case_details"]
    contracts = data["contracts"]
    provenance = data["provenance"]
    issues = data["issues"]
    issue_problems = data.get("issue_problems", [])
    case_ids = {node: index for index, node in enumerate(sorted(cases), 1)}

    def case_refs(nodes):
        """Point table cells at exact run-local cases without repeating long nodeids."""
        return ", ".join(f"[C{case_ids[node]}](#case-{case_ids[node]})" for node in nodes) or "—"

    lines = [SUMMARY_START, "", "## ToffeeUT result", "",
             f"**Delivery status: {_text(data['status'])}**", "",
             f"- Run: {report_link(data, data['run'])}",
             f"- Full selection: {_text(data['full_selection'])}; requested seed: {_text(data['requested_seed'])}",
             "- Full machine evidence: " + report_link(data, SUMMARY_JSON, "delivery-summary.json"), "",
             "Counts are exact pytest nodeids. Non-selftest means functional-candidate selection, "
             "not proof of implementation or checking. Exit code 0 and coverage hits are not hardware PASS.", "",
             "| Case population | Total | Raw outcomes |", "|---|---:|---|"]
    for population in ("all", "functional", "selftest"):
        counts = data["case_counts"][population]
        lines.append(f"| {_text(population)} | {_text(counts['total'])} | {_text(counts['outcomes'])} |")
    progress = data['progress']
    percent = f"{progress['percent']:.2f}%" if progress['planned'] else '—'
    reports = {f"BUG-{issue['bug']}-CASE-{issue['case']}": issue['path'] for issue in issues if 'bug' in issue}
    coverage = data['functional_coverage']
    lines.extend(['', '### FG / FC / CK verification progress', '',
                  f"FG: {progress['groups']}; FC: {progress['functions']}; CK: {progress['checkpoints']} "
                  f"({_text(progress['checkpoint_results'])}).", '',
                  f"**Compared: {progress['compared']} / {progress['planned']} planned ({percent})** · "
                  f"{_text(progress['cell_results'])}. Each cell counts once, including failures.", '',
                  '| FG | FC | CK | Check | Compared / planned | Result | Toffee coverage | Failed CASEs |',
                  '|---|---|---|---|---:|---|---|---|'])
    details = []
    for key, point in sorted(data['checkpoints'].items(), key=lambda p: (p[1]['group'], p[1]['requirement'], p[0])):
        links = []
        for item in point['coverage']:
            label = f"{item['instance']} / {item['item']}"
            if item['bin']:
                label += ' / ' + item['bin']
            if not item['hit']:
                label += ' (unhit)'
            links.append(report_link(data, coverage['report'], label))
        related = ', '.join(report_link(data, reports[c], c) for c in point['cases'])
        if point['unmapped_failures']:
            review = 'Review same-scenario failures without a failed cell: ' + case_refs(point['unmapped_failures'])
            related = f'{related}; {review}' if related else review
        ratio = f"{point['compared']} / {point['planned']}" if point['planned'] else '—'
        lines.append('| ' + ' | '.join((_text(point['group']), _text(point['requirement']), _text(key),
                     _excerpt(point['comparison'], 160), ratio, point['status'], ', '.join(links) or '—',
                     related or '—')) + ' |')
        details.extend(['', f"<details><summary>{_text(key)} · {_text(point['results'])}</summary>", '',
                        '| Scenario | Cell | Outcome | Plan | Comparisons |', '|---|---|---|---|---|'])
        for cell in point['cells']:
            row = data['matrix'][cell]
            results = ', '.join(case_refs([node]) + ': ' + _text(result)
                                for node, result in sorted(row['comparisons'].items()))
            plan = row['status'] if row['status'] == 'planned' else row['status'] + ': ' + row['reason']
            values = (row['scenario'], cell, row['outcome'], plan)
            details.append('| ' + ' | '.join(map(_text, values)) + ' | ' + (results or '—') + ' |')
        details.extend(['', '</details>'])
    lines.extend(details)
    lines.extend(["", "### Scope and evidence gaps", ""])
    gaps = [(title, data[field]) for title, field in (
        ("Problems", "problems"), ("Missing scenarios", "missing_scenarios"),
        ("Unconfirmed requirements", "unconfirmed_requirements"), ("Scope exclusions", "scope_exclusions"),
        ("Static candidates", "static_candidates")) if data[field]]
    lines.extend(f"- {title}: {_text(value)}" for title, value in gaps)
    matrix_gaps = data.get("matrix_gaps", [])
    if matrix_gaps:
        lines.append("- Mandatory matrix gaps: " + _text(matrix_gaps))
    if data["unregistered_cases"]:
        lines.append("- Cases missing native registration: " + case_refs(data["unregistered_cases"]))
    if not gaps and not matrix_gaps and not data["unregistered_cases"]:
        lines.append("No missing scenarios, unresolved scope or registration problems listed.")
    native = data["native_coverage"]
    score = f"{coverage['coverage']:.2f}%" if coverage.get('coverage') is not None else '—'
    lines.extend(["", f"Toffee functional coverage: {score}. Coverage checks met: {_text(coverage['covered'])}. "
                  f"Native coverage required: {_text(native['required'])}; review state: {_text(native['review']['state'])}.",
                   "", "| Native metric | Collection | Hit / found | Zero points | Raw | Effective | Justified | Optional gaps | Target |",
                   "|---|---|---:|---:|---:|---:|---:|---:|---|"])
    for metric in ("line", "branch", "toggle"):
        row = native[metric]
        policy = native["targets"][metric]
        raw, effective = row["coverage"], policy["effective_coverage"]
        threshold = policy["threshold"]
        goal = "—" if threshold is None else f"{threshold:g}% ({_text(policy['state'])})"
        lines.append("| " + " | ".join((metric, _text(row["state"]), f"{row['hit']} / {row['found']}",
                     str(row["found"] - row["hit"]), f"{raw:.2f}%" if raw is not None else "—",
                     f"{effective:.2f}%" if effective is not None else "—", str(policy["justified_points"]),
                     str(policy["optional_points"]), goal)) + " |")
    artifacts = dict.fromkeys([*data["coverage_artifacts"], *native.get("artifacts", [])])
    if artifacts:
        lines.extend(["", "Coverage artifacts: " + "; ".join(report_link(data, path) for path in artifacts)])
    lines.extend(["", "### Scenario-to-case traceability", "",
                  "Each row is a planned contract. Matches are non-selftest cases with a tagged, passed/failed "
                  "call phase, not proof of native execution or field checking. Raw outcomes are not requirement "
                  "verdicts; rows can share nodeids.", "",
                  "Maintained contracts: " + report_link(data, contracts["design_path"], "design") + "; "
                  + report_link(data, contracts["verification_path"], "verification") + "; "
                  + report_link(data, "docs/reviews/", "manual reviews") + ".", "",
                  "| Scenario | Requirement / basis | Source | Scope / reason | Call-phase cases | Raw outcomes |",
                  "|---|---|---|---|---|---|"])
    for scenario, contract in sorted(contracts["scenarios"].items()):
        observed = data["scenarios"][scenario]
        requirement = contracts["requirements"][contract["requirement"]]
        scope = _text(contract["status"])
        if contract.get("reason"):
            scope += " / " + _text(contract["reason"])
        lines.append("| " + " | ".join((_text(scenario), _text(contract["requirement"]) + " / "
                     + _text(requirement["basis"]), report_link(data, requirement["source"], workspace=True), scope,
                     case_refs(observed["nodeids"]) if observed["nodeids"] else "No matching call-phase candidates recorded",
                     _text(observed["outcomes"]))) + " |")
    lines.extend(["", "### Bug / issue records", "",
                  f"Failed case count: {len(data['failing_nodes'])}. Current-run issue record count: {len(issues)}."])
    if issues:
        lines.extend(["", "BUG numbers group suspected-related cases; sharing a BUG number is not a root-cause "
                      "claim and is not an independent root-cause count. Each current failing nodeid owns one "
                      "open CASE report.", "",
                      "| Maintained issue | BUG / CASE | Classification | State | Source requirement | Cases |",
                      "|---|---|---|---|---|---|"])
        for issue in issues:
            identity = " / ".join(value for value in (issue.get("bug"), issue.get("case")) if value) or "—"
            lines.append("| " + " | ".join((report_link(data, issue["path"]), _text(identity),
                         _text(issue["classification"]), _text(issue["state"]),
                         _text(issue.get("requirement")), case_refs(issue["nodeids"]))) + " |")
    if issue_problems:
        lines.extend(["", "Failing-node case report diagnostics (triage/final remain closed):", ""])
        lines.extend("- " + _text(problem) for problem in issue_problems)
    if data["unclassified_failures"]:
        lines.extend(["", "Unattributed failing cases: " + case_refs(data["unclassified_failures"])])
    conflicts = data.get("targeted_conflicts", [])
    if conflicts:
        lines.extend(["", "Conflicting targeted runs: each current recorded targeted result below shares the full "
                      "run's source, native build and seed. It is not part of the full statistics and blocks a "
                      "PASS claim until one recorded full result covers the same selection.", ""])
        lines.extend("- " + _text(row["nodeid"]) + " — " + _text(row["status"]) + " in "
                     + report_link(data, row["run"]) + "; full " + _text(row["full_status"]) + " in "
                     + report_link(data, row["full_run"]) for row in conflicts)
    if data['rca_warnings']:
        lines.extend(['', 'Ignored RCA annotations: ' + _text(data['rca_warnings'][:12])])
    if data['rca']:
        lines.extend(['', '### Cross-CASE hypotheses (optional RCA)', '',
                      '| ID | Related CASEs | Failed checks | Hypothesis | Evidence and limits | Next experiment |',
                      '|---|---|---|---|---|---|'])
        for key, row in sorted(data['rca'].items()):
            links = ', '.join(report_link(data, reports[c], c) for c in row['related_cases'])
            lines.append('| ' + ' | '.join((_text(key), links, _text(row['failed_checks']), _text(row['hypothesis']),
                                             _text(row['evidence']), _text(row['next_action']))) + ' |')
    lines.extend(["", "### Detailed cases", "",
                  "Look up the exact nodeid in " + report_link(data, data['run'] + '/cases.json', 'cases.json')
                  + " for full phase fields, capture text and truncation counts. Scenario tags refer to the "
                  "planned contracts above. Implementation status, oracle independence, accepted stimulus and "
                  "per-UID completion are not established by this run receipt. Captured messages are not parsed "
                  "into comparisons, completion or effective seed evidence. Waveform links do not prove analysis "
                  "or continued file availability.", ""])
    for node, index in case_ids.items():
        case = cases[node]
        lines.extend([f'<a id="case-{index}"></a>', "",
                      f"<details><summary>C{index} · {_text(case['status'])} · {_text(node)}</summary>", "",
                      f"- selftest: {_text(case['selftest'])}; roles: {_text(case.get('roles'))}; "
                      f"scenario tags: {_text(case['scenarios'])}",
                      "- declared_native_seed: " + _text(case.get("declared_native_seed"))
                      + "; effective native seed: not proved by receipt."])
        for identity in case.get("native_duts", []):
            builds = [build["build_id"] for build in provenance["native_builds"] if identity in build["native_duts"]]
            lines.append("- Native DUT: " + _text(identity) + "; matching build IDs: " + _text(builds))
        if not case.get("native_duts"):
            lines.append("- No native DUT registered; no native execution credit inferred.")
        for wave in case.get("waveforms", []):
            lines.append("- Waveform: " + report_link(data, wave["path"]) + "; DUT: " + _text(wave["native_dut"]))
        if case.get("waveform_errors"):
            lines.append("- Waveform capture diagnostics: " + _text(case["waveform_errors"]))
        associated = [report_link(data, issue["path"]) for issue in issues if node in issue["nodeids"]]
        if associated:
            lines.append("- Associated issues: " + "; ".join(associated))
        lines.extend(["", "| Phase | Outcome | Duration (s) | wasxfail |", "|---|---|---:|---|"])
        for phase in ("setup", "call", "teardown"):
            row = case["phases"].get(phase, {})
            lines.append("| " + " | ".join(_text(value) for value in (
                phase, row.get("outcome"), row.get("duration"), row.get("wasxfail"))) + " |")
        for phase in ("setup", "call", "teardown"):
            row = case["phases"].get(phase, {})
            if row.get("failure"):
                lines.extend(["", f"**{_text(phase)} failure:** " + _excerpt(row["failure"], 600)])
            if row.get("uncertain"):
                lines.extend(["", f"**{_text(phase)} uncertainty:** " + _text(row["uncertain"])])
            if "captured_diagnostics" in row:
                capture = row["captured_diagnostics"]
                sections = capture["sections"]
                lines.extend(["", f"**{_text(phase)} — runtime captured diagnostics, not independent proof:** "
                              f"{len(sections)} retained sections; omitted_sections: {_text(capture['omitted_sections'])}; "
                              f"omitted_chars: {_text(capture['omitted_chars'])}."])
                if sections:
                    part = sections[0]
                    lines.append("First section preview (" + _text(part['name']) + "; retained/original chars: "
                                 + _text(part['retained_chars']) + "/" + _text(part['original_chars'])
                                 + "; truncated at capture: " + _text(part['truncated']) + "): " + _excerpt(part['text'], 320))
        lines.extend(["", "</details>", ""])
    lines.extend(["### Run provenance and original artifacts", "",
                  "- Recorded runtime: " + _text(provenance["runtime"]),
                  "- Recorded selection: " + _text(provenance["selection"]),
                  f"- Recorded exit code: {_text(provenance['returncode'])} (not a hardware verdict)",
                  "- Source-map identity: " + _text(provenance["source_identity"]), "",
                  "The receipt and manifest retain source hashes and build identities. Equal requested or declared "
                  "seeds do not establish identical native stimulus across versions.", ""])
    lines.extend("- " + report_link(data, path) for path in provenance["raw_artifacts"])
    lines.extend(["", SUMMARY_END])
    return "\n".join(lines)
