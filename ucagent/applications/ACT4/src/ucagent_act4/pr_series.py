"""Prepare issue-scoped ACT4 PR drafts and prove their ordered equivalence to the accepted contribution."""

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

import yaml

from .attribution import SOURCE_MARKER
from .generation_run import render_report_section
from .pr_message import render_pr_message
from .run_config import RunConfigLoader
from .xiangshan_bundle import safe_path, sha256


def draft_series(workspace, output, suite, *, prepare):
    """Materialize drafts before report hashing, or verify the exact local artifacts for publication."""
    root = safe_path(workspace, output)
    prefix = f'intermediate/{suite}/'
    base = safe_path(root, prefix)
    accepted = json.loads(safe_path(base, 'review/final-accepted.json').read_bytes())
    aggregate = safe_path(root, 'changes.patch')
    if sha256(aggregate) != accepted['patch_sha256']:
        raise ValueError('changes.patch differs from the accepted review; restore the reviewed patch')
    plan_path = safe_path(base, 'pr-series/plan.yaml')
    changed = set(accepted['changed_paths'])
    if changed or plan_path.exists():
        if not plan_path.is_file():
            raise ValueError(f'Create {plan_path} with one focused draft per source issue')
        plan = yaml.load(plan_path.read_bytes(), Loader=RunConfigLoader)
        if not isinstance(plan, dict) or set(plan) != {'prs'} or not isinstance(plan['prs'], list):
            raise ValueError(f'{plan_path}: expected an ordered prs list')
        entries = plan['prs']
    else:
        entries = []
    if bool(changed) != bool(entries) or bool(changed) != bool(aggregate.stat().st_size):
        raise ValueError('pr-series/plan.yaml: use nonempty PRs for the accepted changed paths only; an empty ACT4 patch has no PRs')
    section = ['## Reading guide', '', 'Start with [Executive conclusion](#executive-conclusion) for the target and result. Use the [PR index](#pr-index) '
               'to review one problem, its patch, submission message and evidence at a time. Before citing results, check [Coverage scope](#coverage-scope) '
               'and [Limitations and non-claims](#limitations-and-non-claims); use [Reproduction](#reproduction) to repeat the combined validation. '
               'A model pass is not a DUT pass, coverage readback is not coverage closure, and review readiness is not upstream approval.',
               '', '## PR index', '']
    products = {}
    evidence_files = set()
    marked_paths = []
    if entries:
        if 'source_changes' not in accepted:
            raise ValueError('review/final-accepted.json lacks accepted issue-to-path evidence; repeat review_repair before preparing PR drafts')
        provenance = json.loads(safe_path(base, 'asset-inputs/receipt.json').read_bytes())['repositories']['act4']
        baseline = safe_path(workspace, provenance['baseline'])
        scopes = {}
        for change in accepted['source_changes']:
            for issue in change['issues']:
                scopes.setdefault(issue, set()).update(change['paths'])
        findings = {item['id']: item for item in accepted['findings']}
        required = {key for key in scopes if key in findings and findings[key]['status'] == 'fixed'}
        native = json.loads(safe_path(base, 'native-validation/receipt.json').read_bytes())
        checks = {row['name']: row['status'] for row in native['results']}
        addressed = {}
        titles = {}
        section += [f'Apply drafts **in numbered order** on the imported baseline (upstream `{provenance["upstream_head"]}` '
                    'plus selected inputs). Each draft is based on its predecessors. [Aggregate diff](changes.patch) is an alternative, not another PR. '
                    'Patch application was checked for each step. Native results refer to the complete series, not standalone PR test runs.', '']
        with tempfile.TemporaryDirectory(prefix='act4-pr-index-') as directory:
            def git(*args, data=None, ok_codes=(0,)):
                """Operate only on disposable Git objects and the index, without checkout or inherited Git overrides."""
                env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
                env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, LC_ALL='C')
                result = subprocess.run(['git', '--literal-pathspecs', *args], cwd=directory, env=env,
                                        input=data, capture_output=True, timeout=60)
                if result.returncode not in ok_codes:
                    raise ValueError(f'{context}: {result.stderr.decode(errors="replace")[:800]}')
                return result.stdout

            context = 'changes.patch against imported baseline'
            git('init', '--quiet', '--template=')
            for name in sorted(changed):
                source = safe_path(baseline, name)
                if source.exists():
                    blob = git('hash-object', '-w', '--stdin', data=source.read_bytes()).decode().strip()
                    mode = '100755' if source.stat().st_mode & 0o100 else '100644'
                    git('update-index', '--add', '--cacheinfo', mode, blob, name)
            previous = git('write-tree').decode().strip()
            git('apply', '--cached', '--whitespace=nowarn', '-', data=aggregate.read_bytes())
            target = git('write-tree').decode().strip()
            git('read-tree', previous)
            for number, entry in enumerate(entries, 1):
                label = f'PR-{number:02d}'
                context = f'{label} in pr-series/plan.yaml'
                fields = {'issue', 'title', 'body', 'paths', 'checks'}
                if not isinstance(entry, dict) or not fields <= entry.keys() or entry.keys() - fields - {'partial', 'related'}:
                    raise ValueError(f'{context}: require issue, title, body, paths and checks; optional partial and related')
                issue, title, body = (entry[key] for key in ('issue', 'title', 'body'))
                if not isinstance(issue, str) or not issue.strip():
                    raise ValueError(f'{context}: give one accepted issue ID')
                message = render_pr_message(title, body, context)
                claim = title.strip().casefold()
                if claim in titles:
                    raise ValueError(f'{context}: title repeats {titles[claim]}; describe each independent claim or combine the same fix')
                titles[claim] = label
                paths, jobs = entry['paths'], entry['checks']
                for values, allowed, field in ((paths, changed, 'paths'), (jobs, checks, 'checks')):
                    if (not isinstance(values, list) or not values or not all(isinstance(value, str) and value in allowed for value in values)
                            or len(values) != len(set(values))):
                        raise ValueError(f'{context}: {field} must select distinct accepted entries from {sorted(allowed)[:30]}')
                if issue not in scopes or not set(paths) <= scopes[issue]:
                    raise ValueError(f'{context}: choose one issue and its accepted source paths from review/final-accepted.json (source_changes)')
                related = entry.get('related', [])
                root_cause = findings.get(issue, {}).get('root_cause_key')
                if (not isinstance(related, list) or not all(isinstance(key, str) and key != issue and key in required and root_cause
                        and findings[key].get('root_cause_key') == root_cause and set(paths).intersection(scopes[key]) for key in related)
                        or len(related) != len(set(related))):
                    raise ValueError(f'{context}: related findings must share the accepted root_cause_key and overlap this fix')
                if issue in findings:
                    finding = findings[issue]
                    evidence = f'{finding["problem"]} — {finding["status"]}: {finding["reason"]}'
                    if finding['status'] != 'fixed':
                        evidence += f' Next action: {finding.get("next_action") or "See the accepted review."}'
                    for key in related:
                        evidence += f' Related [{key}]({prefix}review-results/final.md#finding-{key}) (same root cause): {findings[key]["reason"]}'
                    evidence += f' [Detailed finding]({prefix}review-results/final.md#finding-{issue}).'
                    source_link = prefix + 'review/final-accepted.json'
                else:
                    source_link = prefix + 'review/isa-plan-accepted.json'
                    design = json.loads(safe_path(root, source_link).read_bytes())
                    requirements = {item['id']: item['requirement'] for item in design['plan']['requirements']}
                    if issue not in requirements:
                        raise ValueError(f'{context}: {issue} is neither a fixed finding nor an accepted ISA requirement')
                    evidence = requirements[issue]
                evidence_files.add(source_link)
                for identity in [issue, *related]:
                    addressed.setdefault(identity, set()).update(scopes[identity].intersection(paths))
                partial = entry.get('partial', False)
                if type(partial) is not bool:
                    raise ValueError(f'{context}: partial must be a boolean')
                if partial:
                    patch = safe_path(base, f'pr-series/{label}.patch').read_bytes()
                else:
                    patch = git('diff', '--binary', '--no-renames', previous, target, '--', *paths)
                if not patch.strip():
                    raise ValueError(f'{context}: empty patch; assign only remaining edits for this issue')
                git('apply', '--cached', '--whitespace=nowarn', '-', data=patch)
                current = git('write-tree').decode().strip()
                names = git('diff', '--no-renames', '--name-only', '-z', previous, current).decode().split('\0')[:-1]
                if set(names) != set(paths):
                    raise ValueError(f'{context}: patch changed {names}, expected {paths}')
                if partial:
                    for name in paths:
                        modes, counts = [], []
                        for tree in (previous, current, target):
                            record = git('ls-tree', '-z', tree, '--', name)
                            modes.append(record.split(b' ', 1)[0])
                            counts.append(Counter(git('show', f'{tree}:{name}').splitlines(keepends=True)) if record else Counter())
                        before, middle, after = counts
                        if (modes[1] not in (modes[0], modes[2]) or middle - (before | after) or (before & after) - middle):
                            raise ValueError(f'{context}: {name} introduces a temporary edit or mode outside the accepted changes; split only reviewed edits')
                size = git('diff', '--no-renames', '--shortstat', previous, current).decode().strip()
                patch_name, message_name = f'prs/{label}/changes.patch', f'prs/{label}/message.md'
                products[patch_name] = git('diff', '--binary', '--no-renames', previous, current) if partial else patch
                results = ', '.join(f'{job}: {checks[job]}' for job in jobs)
                products[message_name] = message.encode()
                section += [f'### {label}: {title.strip()}', '', f'**{issue}** · [Patch]({patch_name}) · [Submission message]({message_name})', '',
                            f'[{issue} evidence]({source_link}): {" ".join(evidence.split())}', '',
                            f'Patch replay: applied on {"the imported baseline" if number == 1 else f"PR-{number-1:02d}"}; {size}.', '',
                            f'[Combined native validation]({prefix}native-validation/receipt.json): {results}.', '']
                if sum(map(int, re.findall(r'(\d+) (?:insertion|deletion)', size))) >= 100:
                    section += ['Review size: aim for fewer than 100 changed lines. Split independent claims, but keep the tests with their behavior.', '']
                previous = current
            if previous != target:
                missed = git('diff', '--name-only', '--no-renames', previous, target).decode().splitlines()
                raise ValueError(f'PR series does not reproduce changes.patch; correct remaining differences: {missed[:30]}')
            if required - addressed.keys():
                raise ValueError(f'pr-series/plan.yaml: assign remaining fixed source findings to focused PRs: {sorted(required - addressed.keys())}')
            for change in accepted['source_changes']:
                missing = set(change['paths']).difference(*(addressed.get(issue, set()) for issue in change['issues']))
                if missing:
                    raise ValueError(f'pr-series/plan.yaml: assign {sorted(missing)} to a draft for the reviewed change {change["issues"]}')
            marker_line = f'^[[:blank:]]*#[[:blank:]]+{SOURCE_MARKER}([^[:alnum:]_]|$)'
            matches = git('grep', '--cached', '-I', '-l', '-z', '-E', '-e', marker_line, ok_codes=(0, 1))
            marked_paths = sorted(filter(None, matches.decode().split('\0')))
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
