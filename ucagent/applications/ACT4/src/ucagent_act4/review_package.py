"""Publish the compact, offline expert handoff from a completed ACT4 generation run."""

import hashlib
import json
from pathlib import Path
import posixpath
import tempfile
from urllib.parse import quote, unquote, urlsplit
import zipfile

from markdown_it import MarkdownIt

from .pr_series import draft_series
from .xiangshan_bundle import safe_path, sha256


def link_index(root, reports, members, required):
    """Index local Markdown destinations without changing signed report bytes or copying raw evidence."""
    parser = MarkdownIt('commonmark').enable('table')
    rows = ['\n# Evidence links\n', 'Paths are relative to the extracted package or the original output directory. SHA-256 identifies workspace-only files at packaging time.']
    hashes = {}
    for report, text in reports.items():
        targets = set()
        for token in parser.parse(text):
            for child in token.children or []:
                if child.type not in {'link_open', 'image'}:
                    continue
                url = urlsplit(child.attrGet('href') or child.attrGet('src') or '')
                if url.scheme or url.netloc or not url.path:
                    continue
                target = posixpath.normpath(posixpath.join(posixpath.dirname(report), unquote(url.path)))
                safe_path(root, target)
                targets.add(target)
        rows.append(f'\n## {report}\n')
        for target in sorted(targets):
            display = quote(target, safe='/._-')
            if target in members or any(name.startswith(target + '/') for name in members):
                rows.append(f'- Offline: [{display}]({display})')
            elif target in required or target.startswith('prs/') or report == 'README.md':
                raise ValueError(f'{report}: required offline link is not in the package: {target}')
            else:
                path = safe_path(root, target)
                if target not in hashes:
                    hashes[target] = sha256(path) if path.is_file() else 'directory' if path.is_dir() else 'not present'
                rows.append(f'- Workspace only: `{display}` — {hashes[target]}')
    return '\n'.join(rows) + '\n'


def publish_review_package(workspace: Path, output: str, suite: str, get_value) -> Path:
    """Atomically zip reviewed source bytes, patches and selected reports, never workspace trees."""
    if not suite or Path(suite).name != suite or suite in {'.', '..'}:
        raise ValueError(f'Invalid suite name: {suite!r}')
    root = safe_path(workspace, output)
    destination = safe_path(root, f'{suite}-expert-review.zip')
    prefix = f'intermediate/{suite}/'
    accepted = json.loads(safe_path(root, prefix + 'review/final-accepted.json').read_bytes())
    native = json.loads(safe_path(root, prefix + 'native-validation/receipt.json').read_bytes())
    validation = json.loads(safe_path(root, prefix + 'asset-validation/receipt.json').read_bytes())
    files = {'final.md': safe_path(root, 'final.md'), 'changes.patch': safe_path(root, 'changes.patch')}
    expected = {'changes.patch': accepted['patch_sha256'], prefix + 'review-results/final.md': accepted['report_sha256']}
    drafts = draft_series(workspace, output, suite, get_value, prepare=False)
    expected.update(drafts)
    for name in drafts:
        files[name] = safe_path(root, name)
    files[prefix + 'review-results/changes.patch'] = files['changes.patch']
    expected[prefix + 'review-results/changes.patch'] = accepted['patch_sha256']
    for name in ('review-results/final.md', 'asset-inputs/selection.yaml',
                 'asset-inputs/policies.md', 'asset-validation/checklist.md', 'asset-validation/receipt.json',
                 'native-validation/receipt.json', 'completion-validation/receipt.json', 'environment/summary.md'):
        files[prefix + name] = safe_path(root, prefix + name)
    for name in (f'reports/{suite}_validation_state.yaml', 'reports/design_review.md'):
        path = safe_path(root, prefix + name)
        if path.exists():
            files[prefix + name] = path

    deleted = []
    checkout = safe_path(workspace, 'riscv-arch-test')
    for name in accepted['changed_paths']:
        source = safe_path(checkout, name)
        digest = native['basis']['sources'][name]
        if digest is None:
            if source.exists():
                raise ValueError(f'Reviewed deletion no longer matches the checkout: {name}')
            deleted.append(name)
        else:
            files['sources/' + name] = source
            expected['sources/' + name] = digest
    patch_dir = safe_path(root, 'dependency-patches')
    for relative, facts in validation['evidence'].items():
        path = workspace / relative
        if path.parent == patch_dir and path.suffix == '.patch':
            name = 'dependency-patches/' + path.name
            files[name] = safe_path(root, name)
            expected[name] = facts['sha256']

    readme = (f'\n# {suite} expert review\n\nStart with [final.md](final.md) for scope, reproduction instructions and limitations. '
              'Use [Expert review focus](final.md#expert-review-focus) for the first file to inspect in each patch, '
              'the corresponding ISA Manual passages and proposed DUT checks. '
              f'Read the [finding-by-finding review]({prefix}review-results/final.md) for unresolved issues.\n\n'
              f'The [accepted review]({prefix}review/final-accepted.json) lists retained generator outputs and their SHA-256 hashes. '
              'Its coverage_delta records lost and gained hits on common bins, plus added and removed bin definitions, for each target. '
              'Read coverage_closure for measured hit/total, historical misses and limitations. '
              'Use coverage_opportunities to investigate remaining misses by source point and configuration, not as proven bugs. '
              'Check intended bins before submission.\n\n'
              'Use the reading guide and PR index in `final.md` to review each `prs/PR-*/changes.patch`; every patch '
              'applies independently to the same imported baseline. See **Mutation testing** for differential fault detection. '
              'The first line of `message.md` is the suggested title; the rest is the submission body. '
              '`and Reviewed by Expert [TO FILL]` is pending, not approval. Replace it only after actual review in a submission copy. '
              'The root `changes.patch` is the combined result, not an additional PR. `sources/` contains the full '
              'post-change ACT4 files for reading; an empty patch is valid. Independent validated dependency patches '
              'are in `dependency-patches/` when applicable.\n\n'
              f'See [native validation]({prefix}native-validation/receipt.json) for what actually ran. '
              'This is a review snapshot, not a runnable workspace or a new validation. Some links in original reports '
              'refer to the retained full workspace: checkouts, local inputs, tools, build products, raw logs and '
              'coverage databases are not bundled. Verify extracted files with `sha256sum -c SHA256SUMS`.\n')
    if deleted:
        readme += '\nDeleted ACT4 files (see patch):\n\n' + ''.join(f'- `{name}`\n' for name in sorted(deleted))
    readme += '\nSee the [evidence link index](LINKS.md) before following original report links: offline entries open here; workspace-only entries identify the retained evidence.\n'
    detail = prefix + 'review-results/final.md'
    report_bytes = files['final.md'].read_bytes()
    reports = {'README.md': readme, 'final.md': report_bytes.decode('utf-8'), detail: files[detail].read_text(encoding='utf-8')}
    expected['final.md'] = hashlib.sha256(report_bytes).hexdigest()
    generated = {'README.md': readme, 'LINKS.md': link_index(root, reports, set(files) | {'README.md', 'LINKS.md', 'SHA256SUMS'},
                 {'final.md', 'changes.patch', detail, prefix + 'native-validation/receipt.json', prefix + 'review/final-accepted.json'})}
    with tempfile.NamedTemporaryFile(dir=root, prefix='.expert-review-', delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            checksums = []
            for name in [*generated, *sorted(files), 'SHA256SUMS']:
                info = zipfile.ZipInfo(name)
                info.compress_type = zipfile.ZIP_DEFLATED
                digest = hashlib.sha256()
                with archive.open(info, 'w') as member:
                    if name in files:
                        path = files[name]
                        if not path.is_file():
                            raise ValueError(f'Missing regular review input: {path}')
                        with path.open('rb') as source:
                            while block := source.read(1024 * 1024):
                                member.write(block)
                                digest.update(block)
                    else:
                        data = (generated[name] if name in generated else ''.join(checksums)).encode('utf-8')
                        member.write(data)
                        digest.update(data)
                actual = digest.hexdigest()
                if name in expected and expected[name] != actual:
                    raise ValueError(f'Reviewed digest no longer matches: {name}')
                checksums.append(f'{actual}  {name}\n')
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination
