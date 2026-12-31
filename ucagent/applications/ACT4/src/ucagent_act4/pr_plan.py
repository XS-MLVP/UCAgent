"""Build each PR against the imported ACT4 snapshot, never against another PR."""

from collections import Counter
import hashlib
import os
import subprocess
import tempfile

import yaml

from .attribution import SOURCE_MARKER
from .pr_message import render_pr_message
from .run_config import RunConfigLoader
from .xiangshan_bundle import safe_path


def plan_entries(base, accepted):
    """Bind each claim to reviewed paths and account for each accepted source change."""
    plan_path = safe_path(base, 'pr-series/plan.yaml')
    changed = set(accepted['changed_paths'])
    if not changed and not plan_path.exists():
        return []
    if not plan_path.is_file():
        raise ValueError(f'Create {plan_path} with one independent draft per behavior before native validation')
    plan = yaml.load(plan_path.read_bytes(), Loader=RunConfigLoader)
    if not isinstance(plan, dict) or set(plan) != {'prs'} or not isinstance(plan['prs'], list) or bool(plan['prs']) != bool(changed):
        raise ValueError(f'{plan_path}: list focused prs for changed source only; no changes means no PRs')
    if not changed:
        return []
    scopes = {}
    for change in accepted['source_changes']:
        for issue in change['issues']:
            scopes.setdefault(issue, set()).update(change['paths'])
    required = {item['id'] for item in accepted['findings'] if item['status'] == 'fixed' and item['id'] in scopes}
    addressed, titles, owners = {}, {}, {}
    drafts = []
    for number, entry in enumerate(plan['prs'], 1):
        label = f'PR-{number:02d}'
        context = f'{label} in pr-series/plan.yaml'
        fields = {'issues', 'title', 'body', 'paths', 'review_focus'}
        if not isinstance(entry, dict) or not fields <= entry.keys() or entry.keys() - fields - {'partial'}:
            raise ValueError(f'{context}: require issues, title, body, paths and review_focus; optional partial')
        message = render_pr_message(entry['title'], entry['body'], context)
        title = entry['title'].strip().casefold()
        if title in titles:
            raise ValueError(f'{context}: title repeats {titles[title]}; describe each independent claim or combine the same fix')
        titles[title] = label
        for field, allowed in (('issues', scopes), ('paths', changed)):
            values = entry[field]
            if (not isinstance(values, list) or not values or not all(isinstance(value, str) and value in allowed for value in values)
                    or len(values) != len(set(values))):
                raise ValueError(f'{context}: {field} must select distinct accepted entries from {sorted(allowed)[:30]}')
        paths = set(entry['paths'])
        issues = entry['issues']
        if not paths <= set().union(*(scopes[issue] for issue in issues)) or any(not paths & scopes[issue] for issue in issues):
            raise ValueError(f'{context}: match issues and paths to review/final-accepted.json source_changes')
        focus = entry['review_focus']
        if not isinstance(focus, dict) or set(focus) != {'path', 'check', 'dut'} or focus['path'] not in entry['paths']:
            raise ValueError(f'{context}: review_focus needs path (one of this PR’s paths), check and dut')
        for field in ('check', 'dut'):
            text = focus[field]
            if (not isinstance(text, str) or not text.strip() or len(text.splitlines()) != 1
                    or text.strip().casefold() in {'todo', 'tbd', 'n/a', '[to fill]'}):
                raise ValueError(f'{context}: write one concrete review question in review_focus.{field}')
        if focus['check'].strip().casefold() == focus['dut'].strip().casefold():
            raise ValueError(f'{context}: distinguish the patch check from the DUT behavior in review_focus.dut')
        for issue in issues:
            addressed.setdefault(issue, set()).update(paths & scopes[issue])
        partial = entry.get('partial', False)
        if type(partial) is not bool:
            raise ValueError(f'{context}: partial must be a boolean')
        for name in entry['paths']:
            if name in owners and not (partial and owners[name][1]):
                raise ValueError(f'{context}: {name} already assigned to {owners[name][0]}; keep one behavior together '
                                 'or supply independent partial patches for every owner of this file')
            owners[name] = (label, partial)
        drafts.append({'label': label, 'issues': issues, 'paths': entry['paths'], 'title': entry['title'].strip(),
                       'message': message.encode(), 'partial': partial, 'review_focus': focus})
    if required - addressed.keys():
        raise ValueError(f'pr-series/plan.yaml: assign remaining fixed source findings to focused PRs: {sorted(required - addressed.keys())}')
    for change in accepted['source_changes']:
        missing = set(change['paths']).difference(*(addressed.get(issue, set()) for issue in change['issues']))
        if missing:
            raise ValueError(f'pr-series/plan.yaml: assign {sorted(missing)} to a draft for the reviewed change {change["issues"]}')
    return drafts


def build_prs(base, accepted, baseline, aggregate, *, sources=None, modes=None):
    """Check exact standalone patch bytes and their union without touching the source checkout."""
    contents = aggregate.read_bytes()
    if hashlib.sha256(contents).hexdigest() != accepted['patch_sha256'] or bool(contents) != bool(accepted['changed_paths']):
        raise ValueError('changes.patch differs from the accepted review; restore the reviewed patch')
    drafts = plan_entries(base, accepted)
    if not drafts:
        return [], []
    with tempfile.TemporaryDirectory(prefix='act4-pr-index-') as directory:
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, LC_ALL='C')

        def git(*args, data=None, ok_codes=(0,)):
            """Run Git only in the isolated index and identify the failing patch on error."""
            result = subprocess.run(['git', '--literal-pathspecs', *args], cwd=directory, env=env,
                                    input=data, capture_output=True, timeout=60)
            if result.returncode not in ok_codes:
                raise ValueError(f'{context}: {result.stderr.decode(errors="replace")[:800]}')
            return result.stdout

        def apply(tree, patch):
            """Replay one patch from the specified tree and return the resulting tree ID."""
            git('read-tree', tree)
            git('apply', '--cached', '--whitespace=nowarn', '-', data=patch)
            return git('write-tree').decode().strip()

        def edits(tree, name):
            """Keep additions and removals distinct even when identical lines move between behaviors."""
            diff = git('diff', '--no-renames', '--no-color', '--unified=0', '--binary', original, tree, '--', name)
            if b'\nGIT binary patch\n' in diff:
                return Counter([diff])
            body = diff.partition(b'\n@@ ')[2].partition(b'\n')[2]
            return Counter(line for line in body.split(b'\n') if line.startswith((b'+', b'-')))

        context = 'changes.patch against imported baseline'
        git('init', '--quiet', '--template=')
        for name in sorted(accepted['changed_paths']):
            source = safe_path(baseline, name)
            if source.exists():
                blob = git('hash-object', '-w', '--stdin', data=source.read_bytes()).decode().strip()
                mode = '100755' if source.stat().st_mode & 0o100 else '100644'
                git('update-index', '--add', '--cacheinfo', mode, blob, name)
        original = git('write-tree').decode().strip()
        target = apply(original, contents)
        if sources is not None:
            for name in accepted['changed_paths']:
                record = git('ls-tree', '-z', target, '--', name)
                digest = hashlib.sha256(git('show', f'{target}:{name}')).hexdigest() if record else None
                if (name not in sources or digest != sources[name]
                        or (record and record.startswith(b'100755 ') != bool(modes[name] & 0o100))):
                    raise ValueError(f'changes.patch: {name} does not match the native contribution; repeat review_repair')
        combined = original
        remaining = {}
        for draft in drafts:
            label, paths = draft['label'], draft['paths']
            context = f'{label} on the imported baseline; include its prerequisites in this PR'
            if draft['partial']:
                patch = safe_path(base, f'pr-series/{label}.patch').read_bytes()
            else:
                patch = git('diff', '--binary', '--no-renames', original, target, '--', *paths)
            standalone = apply(original, patch)
            names = git('diff', '--no-renames', '--name-only', '-z', original, standalone).decode().split('\0')[:-1]
            if set(names) != set(paths):
                raise ValueError(f'{label}: patch changed {names[:30]}, expected {paths[:30]}')
            if draft['partial']:
                for name in paths:
                    permissions = [git('ls-tree', '-z', tree, '--', name).split(b' ', 1)[0]
                                   for tree in (original, standalone, target)]
                    if name not in remaining:
                        remaining[name] = edits(target, name)
                    selected = edits(standalone, name)
                    if permissions[1] not in (permissions[0], permissions[2]) or selected - remaining[name]:
                        raise ValueError(f'{label}: {name} contains a temporary edit or mode; split only reviewed edits')
                    remaining[name].subtract(selected)
                patch = git('diff', '--binary', '--no-renames', original, standalone)
                if apply(original, patch) != standalone:
                    raise ValueError(f'{label}: exported patch differs from the independent draft')
            draft.update(patch=patch, sha256=hashlib.sha256(patch).hexdigest(),
                         size=git('diff', '--no-renames', '--shortstat', original, standalone).decode().strip())
            context = f'{label} conflicts with other drafts; regroup overlapping edits in pr-series/plan.yaml'
            combined = apply(combined, patch)
        if combined != target:
            missed = git('diff', '--name-only', '--no-renames', combined, target).decode().splitlines()
            raise ValueError(f'PRs do not reproduce changes.patch; regroup or reassign paths: {missed[:30]}')
        if any(draft['partial'] for draft in drafts):
            combined = original
            for draft in reversed(drafts):
                context = f"{draft['label']} conflicts in reverse order; regroup overlapping edits"
                combined = apply(combined, draft['patch'])
            if combined != target:
                raise ValueError('Reverse replay differs from changes.patch; regroup order-dependent edits')
        marker_line = f'^[[:blank:]]*#[[:blank:]]+{SOURCE_MARKER}([^[:alnum:]_]|$)'
        matches = git('grep', '--cached', '-I', '-l', '-z', '-E', '-e', marker_line, ok_codes=(0, 1))
        return drafts, sorted(filter(None, matches.decode().split('\0')))
