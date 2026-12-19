"""Prepare independently applicable ACT4 PR drafts and prove they reproduce the accepted contribution."""

import hashlib
import json
from pathlib import Path
import re
import tempfile

from .attribution import SOURCE_MARKER
from .generation_run import render_report_section
from .pr_plan import build_prs
from .xiangshan_bundle import safe_path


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


def draft_series(workspace, output, suite, *, prepare):
    """Materialize drafts before report hashing, or verify the exact local artifacts for publication."""
    root = safe_path(workspace, output)
    prefix = f'intermediate/{suite}/'
    base = safe_path(root, prefix)
    accepted = json.loads(safe_path(base, 'review/final-accepted.json').read_bytes())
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
    section = ['## Reading guide', '', 'Start with [Executive conclusion](#executive-conclusion) for the target and result. '
               'Review each claim, patch and validation scope in the [PR index](#pr-index). Before citing results, check '
               '[Coverage scope](#coverage-scope), [Limitations and non-claims](#limitations-and-non-claims) and [Reproduction](#reproduction). '
               'A model pass is not a DUT pass, coverage readback is not coverage closure, and review readiness is not upstream approval.',
               '', '## PR index', '']
    products = {}
    evidence_files = set()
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
                        'Confirm the agreed upstream issue, attribution and test evidence. Sign the reviewed change yourself with '
                        '`git commit -s -S -F "$PR/message.md"`. Do not submit other drafts with it.', '']
        section += ['Test changes: check the intended bin hits and runs on Sail and a second model. '
                    'Validated configurations: ' + ', '.join(f'`{config}`' for config in basis['validation_configs']) + '.', '']
        findings = {item['id']: item for item in accepted['findings']}
        requirements = {}
        for draft in drafts:
            label, issues, size = draft['label'], draft['issues'], draft['size']
            patch_name, message_name = f'prs/{label}/changes.patch', f'prs/{label}/message.md'
            products[patch_name], products[message_name] = draft['patch'], draft['message']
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
                    if not requirements:
                        design = json.loads(safe_path(root, source_link).read_bytes())
                        requirements = {item['id']: item['requirement'] for item in design['plan']['requirements']}
                    if issue not in requirements:
                        raise ValueError(f'{label}: {issue} is neither a reviewed finding nor an accepted ISA requirement')
                    evidence = requirements[issue]
                evidence_files.add(source_link)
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
        report = render_report_section(report_path, 'pr_series', content)
    if expected_section not in report:
        raise ValueError('final.md: refresh the PR reading guide and evidence index before packaging')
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
        raise ValueError('prs/: draft inventory differs from the plan; run the final stage Check before publishing')
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in products.items()}
    if not prepare:
        hashes['final.md'] = hashlib.sha256(report_bytes).hexdigest()
    return hashes, evidence_files
