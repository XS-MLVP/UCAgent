"""Prepare independently applicable ACT4 PR drafts and prove they reproduce the accepted contribution."""

import hashlib
import json
import re
import tempfile
from pathlib import Path

from .attribution import SOURCE_MARKER
from .generation_run import accepted_design, render_report_section
from .mutation import verified_mutations
from .pr_plan import build_prs
from .review_focus import expert_review_focus
from .xiangshan_bundle import safe_path, sha256


def validation_summary(results):
    """Show reproduced same-bin gains and limitations separately from coverage collection."""
    entries = []
    for result in results:
        entry = f'{result["name"]}: {result["status"]}'
        cautions = [f'{suite}: {check["status"]}' for suite, check in result.get('bin_checks', {}).items()
                    if check['status'] != 'compared']
        if cautions:
            entry += f" (bin comparison: {', '.join(cautions)})"
        gains = [f'{suite}: +{check["gained"]}' for suite, check in result.get('bin_checks', {}).items() if check.get('gained')]
        if gains:
            entry += f" (same-bin gains: {', '.join(gains)})"
        entries.append(entry)
    return ', '.join(entries)


def draft_series(workspace, output, suite, get_value, *, prepare):
    """Render the verified PR index before report hashing or recheck it for publication."""
    root = safe_path(workspace, output)
    prefix = f'intermediate/{suite}/'
    base = safe_path(root, prefix)
    review = safe_path(base, 'review/final-accepted.json').read_bytes()
    review_digest = hashlib.sha256(review).hexdigest()
    if review_digest != get_value(f'act4_review:{output}/{prefix}review:{suite}', {}).get('final_snapshot'):
        raise ValueError('review/final-accepted.json changed; complete review_repair before preparing expert review')
    accepted = json.loads(review)
    design_digest = sha256(safe_path(base, 'review/isa-plan-accepted.json'))
    design = accepted_design(workspace, output, suite, get_value)
    requirements = {item['id']: item for item in design['plan']['requirements']}
    provenance = json.loads(safe_path(base, 'asset-inputs/receipt.json').read_bytes())['repositories']['act4']
    native = json.loads(safe_path(base, 'native-validation/receipt.json').read_bytes())
    drafts, marked_paths = build_prs(base, accepted, safe_path(workspace, provenance['baseline']), safe_path(root, 'changes.patch'))
    fingerprints = {draft['label']: draft['sha256'] for draft in drafts}
    basis = native['basis']
    if (basis.get('pr_patches') != fingerprints or native.get('validation_complete') is not True
            or basis.get('pr_issues') != {draft['label']: sorted(draft['issues']) for draft in drafts}
            or (drafts and (basis.get('head') != provenance['upstream_head'] or basis.get('pr_base') not in {'imported', 'upstream'}))
            or set(native['prs']) != (set(fingerprints) if len(drafts) > 1 else set())):
        raise ValueError('PR patches lack current validation; return to validate_native_contribution and validate the split')
    for label, record in [('Combined contribution', native), *native['prs'].items()]:
        if not record['results'] or any(row['status'] not in {'passed', 'coverage_unavailable'} for row in record['results']):
            raise ValueError(f'{label}: incomplete native results; validate this split before publishing')
    section = ['## Reading guide', '', ('Start with [Executive conclusion](#executive-conclusion) for the target and result. '
               'Use [Expert review focus](#expert-review-focus) to locate the critical edits, ISA Manual passages and DUT checks. '
               'Review each claim, patch and validation scope in the [PR index](#pr-index). Check [Mutation testing](#mutation-testing) '
               'for errors caught only by the new tests. Before citing results, check '
               '[Coverage scope](#coverage-scope), [Limitations and non-claims](#limitations-and-non-claims) and [Reproduction](#reproduction). '
               'A model pass is not a DUT pass, coverage readback is not coverage closure, and review readiness is not upstream approval.'),
               '', *expert_review_focus(base, prefix, drafts, accepted, design, requirements), '## PR index', '']
    if drafts:
        section += [f'Each PR was checked separately on the same imported baseline (upstream `{provenance["upstream_head"]}`). '
                    'Numbers identify drafts, not prerequisites. The [aggregate diff](changes.patch) '
                    'reproduces all changes; do not apply it again. Revalidate on the submission branch if the base or patch changes.', '']
        if basis['pr_base'] == 'imported':
            section += ['**Local inputs included.** These patches are relative to the imported inputs, not verified against clean upstream. '
                        'Recreate and validate the intended change on upstream before submitting.', '']
        else:
            section += ['**Clean upstream base.** Use a clean branch at the revision above. Set `PR` to the absolute path of the '
                        'chosen `prs/PR-NN` directory. After review, apply only that patch:', '',
                        '```sh', 'git apply --check --index "$PR/changes.patch" && git apply --index "$PR/changes.patch"',
                        'git diff --cached', '```', '',
                        ('Confirm the agreed upstream issue, attribution and test evidence. After expert approval, replace the pending '
                        'line in a **copy** of the message with the agreed `Reviewed-by: Name <email>` trailer. Sign the reviewed '
                        'change yourself with `git commit -s -S -F reviewed-message.md`. Do not submit other drafts with it.'), '']
        section += ['Test changes: check the intended bin hits and runs on Sail and a second model. '
                    'Validated configurations: ' + ', '.join(f'`{config}`' for config in basis['validation_configs']) + '.', '']
        findings = {item['id']: item for item in accepted['findings']}
        for draft in drafts:
            label, issues, size = draft['label'], draft['issues'], draft['size']
            patch_name, message_name = f'prs/{label}/changes.patch', f'prs/{label}/message.md'
            section += [f'### {label}: {draft["title"]}', '', f'[Patch]({patch_name}) · [Submission message]({message_name}) · {size}.', '']
            for issue in issues:
                if issue in findings:
                    finding = findings[issue]
                    evidence = f'{finding["problem"]} — {finding["status"]}: {finding["reason"]}'
                    if finding['status'] != 'fixed':
                        evidence += f' Next action: {finding.get("next_action") or "See the accepted review."}'
                    evidence += f' [Detailed finding]({prefix}review-results/final.md#finding-{issue}).'
                    source_link = prefix + 'review/final-accepted.json'
                else:
                    source_link = prefix + 'review/isa-plan-accepted.json'
                    evidence = requirements[issue]['requirement']
                section += [f'[{issue} evidence]({source_link}): {" ".join(evidence.split())}', '']
            results = native['prs'][label]['results'] if len(drafts) > 1 else native['results']
            status = validation_summary(results)
            section += [f'[Standalone native validation]({prefix}native-validation/receipt.json) · `{label}`: {status}.', '',
                        f'Patch SHA-256: `{draft["sha256"]}`.', '']
            if sum(map(int, re.findall(r'(\d+) (?:insertion|deletion)', size))) >= 100:
                section += ['Review size: aim for fewer than 100 changed lines. Keep implementation and regression tests together.', '']
        combined = validation_summary(native['results'])
        section += ['### Combined contribution', '', f'[Combined native validation]({prefix}native-validation/receipt.json): {combined}.', '']
        if native.get('coverage_closure', {}).get('status') in {'limited', 'unverified'}:
            section += [f"Change coverage: **{native['coverage_closure']['status']}**. Check intended bins in "
                        '[Coverage scope](#coverage-scope) before submission.', '']
    else:
        section.append('No ACT4 source changes: no upstream PR is proposed. See the asset checklist for reused inputs or independent dependency patches.')

    hashes = sync_drafts(root, drafts, prepare=False)
    mutations, digest = verified_mutations(base, drafts, get_value)
    mutation_path = prefix + 'mutation/receipt.json'
    section += ['', '## Mutation testing', '', (f'[Fault descriptions, ELF results and log hashes]({mutation_path}). '
                'Both original and PR tests must pass on unmodified Spike. Only an original pass and a PR self-check failure '
                'on the same injected fault count as a new detection. This is not a DUT result.'), '']
    if not drafts:
        section += ['Not applicable: no ACT4 PR. Separate shared dependency repairs do not require injection.', '']
    for label, record in mutations.items():
        if 'exemption' in record:
            section += [f'- **{label}**: exempt — shared `repair_only` repairs only.', '']
            continue
        faults = record['faults']
        gained = sum(fault['outcome'] == 'new_detection' for fault in faults)
        section += [f'### {label} — {gained}/{len(faults)} new detections', '',
                    f'`{record["config"]}` · Clean ELF passes: baseline {len(record["baseline"])}, PR {len(record["candidate"])}.', '']
        for fault in faults:
            spec = fault['spec']
            failed = next((row for row in fault['candidate'] if row['result'] == 'failed'), None)
            before = 'FAIL' if any(row['result'] == 'failed' for row in fault['baseline']) else 'PASS'
            activations = [sum(bool(row['activation']) for row in fault[side]) for side in ('baseline', 'candidate')]
            section.append(f'- **{fault["outcome"]}**: `{spec["instruction"]}` {spec["effect"]} when '
                           f'`({spec["field"]} & {spec["mask"]:#x}) == {spec["value"]:#x}`. {spec["reason"]} '
                           f'Mutant baseline → PR: {before} → {"FAIL" if failed else "PASS"}. '
                           f'ELFs triggering the fault: {activations[0]} → {activations[1]}.')
            if failed:
                pc, operand = failed['activation']
                section[-1] += f' Example: `{failed["elf"]}`, first injection at PC `{pc}`, operand `{operand}`.'
                if 'test_info' in failed:
                    section[-1] += f' Failing check: `{failed["test_info"]}`.'
                if 'mismatch' in failed:
                    mismatch = failed['mismatch']
                    section[-1] += f' Actual `{mismatch["actual"]}`, expected `{mismatch["expected"]}`.'
        section.append('')
    section += ['', '## Source attribution review', '']
    if marked_paths:
        section += [f'These reviewed ACT4 files contain `{SOURCE_MARKER}` (ACT4-relative paths; see `sources/` in the review package):', '',
                    *(f'- `{name}`' for name in marked_paths), '',
                    'Before submission, decide **per file** from the final contribution: keep `Generated by UCAgent` if UCAgent was the primary author, '
                    'or `Assisted by UCAgent` if a human was the primary author and used UCAgent assistance. Keep the application link. '
                    'Make the choice on the submission branch and revalidate the changed patch; this package records the reviewed draft.']
    else:
        section.append(f'No reviewed ACT4 source file contains `{SOURCE_MARKER}`; no attribution choice is needed.')

    report_path = safe_path(root, 'final.md')
    report_bytes = report_path.read_bytes()
    report = report_bytes.decode('utf-8').replace('\r\n', '\n')
    start, end = '<!-- ACT4 pr_series -->', '<!-- /ACT4 pr_series -->'
    if not re.match(r'\A\s*# [^\n]+\n\s*' + re.escape(start) + r'\n', report) or report.count(start) != 1 or report.count(end) != 1:
        raise ValueError(f'final.md: put the {start} and {end} marker lines directly after the report title')
    content = '\n'.join(section).strip()
    expected_section = f'{start}\n\n{content}\n\n{end}'
    if prepare:
        report = render_report_section(report_path, 'pr_series', content)
    if expected_section not in report:
        raise ValueError('final.md: refresh the PR reading guide and evidence index before packaging')
    hashes[mutation_path] = digest
    hashes[prefix + 'review/final-accepted.json'] = review_digest
    hashes[prefix + 'review/isa-plan-accepted.json'] = design_digest
    if not prepare:
        hashes['final.md'] = hashlib.sha256(report_bytes).hexdigest()
    return hashes


def sync_drafts(root, drafts, *, prepare):
    """Publish the native-validated draft bytes before injection and recheck them at delivery."""
    products = {f'prs/{draft["label"]}/{name}': draft[key] for draft in drafts
                for name, key in [('changes.patch', 'patch'), ('message.md', 'message')]}
    draft_dir = safe_path(root, 'prs')
    existing = set()
    if draft_dir.exists():
        for path in draft_dir.iterdir():
            if not re.fullmatch(r'PR-\d{2,}', path.name) or path.is_symlink() or not path.is_dir():
                raise ValueError(f'Unexpected entry {path} in generated prs directory; move it outside the delivery')
            for artifact in path.iterdir():
                if artifact.name not in {'changes.patch', 'message.md'} or artifact.is_symlink() or not artifact.is_file():
                    raise ValueError(f'Unexpected PR draft artifact: {artifact}')
                existing.add(artifact.relative_to(root).as_posix())
    if prepare:
        for name, data in products.items():
            destination = safe_path(root, name)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists() or destination.read_bytes() != data:
                with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
                    stream.write(data)
                Path(stream.name).replace(destination)
        for name in existing - products.keys():
            safe_path(root, name).unlink()
        if draft_dir.exists():
            for path in draft_dir.iterdir():
                if not any(path.iterdir()):
                    path.rmdir()
    elif existing != products.keys():
        raise ValueError('prs/: draft inventory differs from the plan; repeat validate_native_contribution')
    if not prepare:
        for name, data in products.items():
            if safe_path(root, name).read_bytes() != data:
                raise ValueError(f'{name}: draft changed; repeat validate_native_contribution and mutation testing')
    return {name: hashlib.sha256(data).hexdigest() for name, data in products.items()}
