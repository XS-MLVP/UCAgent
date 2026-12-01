"""Exercise the offline expert delivery contract for completed generation runs."""

import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from ucagent_act4.checkers.act4_review_package_checker import ACT4ReviewPackageChecker


@pytest.fixture
def inputs(tmp_path):
    """Create a custom output path with reviewed changes, a deletion and a dependency."""
    output = Path('runs/assets')
    root = tmp_path / output
    base = root / 'intermediate/H'
    checkout = tmp_path / 'riscv-arch-test'
    checkout.mkdir()
    (checkout / 'generator.py').write_text('current code')
    digest = hashlib.sha256(b'current code').hexdigest()
    for name in ('review-results/final.md', 'asset-inputs/selection.yaml', 'asset-inputs/policies.md',
                 'asset-validation/checklist.md', 'completion-validation/receipt.json', 'environment/summary.md',
                 'reports/design_review.md', 'review/baseline/large.elf', 'native-validation/raw.dat'):
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    (root / 'final.md').write_text('scope and limitations')
    (root / 'changes.patch').write_bytes(b'patch')
    patches = root / 'dependency-patches'
    patches.mkdir()
    (patches / 'model.patch').write_bytes(b'dependency')
    (patches / 'stale.patch').write_text('unreviewed')
    (base / 'review/final-accepted.json').write_text(json.dumps({
        'patch_sha256': hashlib.sha256(b'patch').hexdigest(),
        'report_sha256': hashlib.sha256(b'review-results/final.md').hexdigest(),
        'changed_paths': ['generator.py', 'gone.S']}))
    (base / 'native-validation/receipt.json').write_text(json.dumps({'basis': {
        'sources': {'generator.py': digest, 'gone.S': None}}}))
    (base / 'asset-validation/receipt.json').write_text(json.dumps({'evidence': {
        (output / 'dependency-patches/model.patch').as_posix(): {'sha256': hashlib.sha256(b'dependency').hexdigest()}}}))
    checker = ACT4ReviewPackageChecker('H', output.as_posix()).set_workspace(str(tmp_path))
    return root, base, checkout, checker


def test_review_package_is_scoped_reproducible_and_readable(inputs):
    """Bundle reviewed source bytes, accepted patch content and readable reports, not work trees."""
    root, _, _, checker = inputs
    ok, result = checker.do_check()
    assert ok, result
    package = Path(result['archive'])
    assert package == root / 'H-expert-review.zip'
    snapshot = package.read_bytes()
    with zipfile.ZipFile(package) as archive:
        members = set(archive.namelist())
        assert archive.testzip() is None
        assert {'sources/generator.py', 'dependency-patches/model.patch', 'final.md', 'changes.patch',
                'intermediate/H/review-results/final.md', 'intermediate/H/reports/design_review.md'} <= members
        assert archive.read('sources/generator.py') == b'current code'
        assert archive.read('intermediate/H/review-results/changes.patch') == archive.read('changes.patch') == b'patch'
        assert not any(name.endswith(('stale.patch', 'gone.S', '.dat', '.elf', '.zip')) for name in members)
        assert b'gone.S' in archive.read('README.md')
        sums = archive.read('SHA256SUMS').decode().splitlines()
        assert set(sums) == {f'{hashlib.sha256(archive.read(name)).hexdigest()}  {name}'
                             for name in members - {'SHA256SUMS'}}
    ok, result = checker.do_check(is_complete=True)
    assert ok, result
    assert package.read_bytes() == snapshot


def test_review_package_empty_contribution(inputs):
    """A genuine no-change review does not require sources or invent a patch."""
    root, base, _, checker = inputs
    accepted = base / 'review/final-accepted.json'
    data = json.loads(accepted.read_bytes())
    accepted.write_text(json.dumps({**data, 'changed_paths': [], 'patch_sha256': hashlib.sha256(b'').hexdigest()}))
    (root / 'changes.patch').write_bytes(b'')
    (base / 'asset-validation/receipt.json').write_text('{"evidence":{}}')
    ok, result = checker.do_check(is_complete=True)
    assert ok, result
    with zipfile.ZipFile(result['archive']) as archive:
        assert archive.read('changes.patch') == b''
        assert not any(name.startswith(('sources/', 'dependency-patches/')) for name in archive.namelist())


@pytest.mark.parametrize('problem', ['source', 'patch', 'dependency', 'deletion', 'report', 'symlink', 'traversal'])
def test_invalid_inputs_do_not_publish_or_replace_archive(inputs, problem):
    """Identify the offending artifact and never leave a partial or invalid replacement ZIP."""
    root, base, checkout, checker = inputs
    ok, result = checker.do_check()
    assert ok, result
    archive = Path(result['archive'])
    previous = archive.read_bytes()
    if problem == 'traversal':
        target = base / 'review/final-accepted.json'
        target.write_text(json.dumps({**json.loads(target.read_bytes()), 'changed_paths': ['../outside']}))
        expected = '../outside'
    else:
        path = {'source': checkout / 'generator.py', 'patch': root / 'changes.patch',
                'dependency': root / 'dependency-patches/model.patch', 'deletion': checkout / 'gone.S',
                'report': root / 'final.md', 'symlink': base / 'environment/summary.md'}[problem]
        expected = path.name
        if problem == 'report':
            path.unlink()
        elif problem == 'symlink':
            path.unlink()
            path.symlink_to(root / 'final.md')
        else:
            path.write_bytes(b'unverified')
    ok, result = checker.do_check(is_complete=True)
    assert not ok and result['error_code'] == 'act4_review_package' and expected in result['error']
    assert archive.read_bytes() == previous
    assert not list(root.glob('.expert-review-*'))
