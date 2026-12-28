"""Batch authoring preserves user work, exact coverage evidence and optional Skill behavior."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
import yaml

from ucagent import Config
from ucagent.core.tools.skill import RunSkillScript
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util.config import save_runtime_config
from toffee_ut.workspace import batch_writes as artifact_batch
from toffee_ut.workspace.specifications import read_spec
from toffee_ut.simulation.native_coverage import coverage_data
from toffee_ut.workspace.paths import digest, source_identity
from toffee_ut.tools import UTBatchWrite


PACKAGE = Path(__file__).resolve().parents[2] / 'src/toffee_ut'


@pytest.fixture
def writer(project):
    """Use the production tool with project-local write authority and no Skill directory."""
    return UTBatchWrite(workspace=str(project), project='ut_project', dut='Block',
                        cfg=Config({'write_dirs': ['ut_project'], 'un_write_dirs': [], 'runtime_options': {}}))


def apply(writer, request):
    """Apply exactly the previewed request and assert both operation results."""
    preview = writer.invoke(request)
    assert preview['ok'], preview
    result = writer.invoke({**request, 'action': 'apply', 'expected_sha256': preview['current_sha256']})
    assert result['ok'], result
    return result


def test_upsert_preserves_other_blocks_prose_crlf_and_is_idempotent(project, writer):
    """A repeated batch is a no-op; updating one list preserves unrelated text byte-for-byte."""
    path = project / 'ut_project/docs/spec/design/Block.md'
    data = read_spec(path, 'design', 'Block')
    original = path.read_text().replace('\nrequirements:', '\nnotes: "Keep  exact quoting" # comment\nrequirements:')
    original += '\n## Commentary\n\nKeep this discussion.\n\n```yaml\nkind: design\ndut: Other\nrequirements: []\n```\n'
    path.write_bytes(original.replace('\n', '\r\n').encode())
    row = {**data['requirements'][0], 'statement': 'An explicitly amended requirement'}
    request = {'kind': 'design', 'updates': [{'section': 'requirements', 'items': [row]}]}
    preview = writer.invoke(request)
    assert preview['ok'] and path.read_bytes() == original.replace('\n', '\r\n').encode()
    result = apply(writer, request)
    assert result['updates'] == {'added': 0, 'updated': 1, 'unchanged': 0}
    saved = path.read_bytes()
    assert b'notes: "Keep  exact quoting" # comment\r\n' in saved
    assert original.split('\n## Commentary')[1].replace('\n', '\r\n').encode() in saved
    assert b'\n' not in saved.replace(b'\r\n', b'')
    assert read_spec(path, 'design', 'Block')['requirements'] == [row]
    result = apply(writer, request)
    assert not result['changed'] and not result['written'] and saved == path.read_bytes()


@pytest.mark.parametrize('kind,updates,section,expected', [
    ('design', [{'section': 'lemma_dispositions', 'items': [{'id': 'L-HS-EXACT-01', 'status': 'APPLIES',
                 'targets': ['Block'], 'evidence': 'Issued requests need one reply'}]}], 'lemma_dispositions', 1),
    ('verification', [{'section': 'checkpoints', 'items': [{'id': 'C2', 'lemma': 'L-HS-EXACT-01', 'target': 'Block',
                       'stimulus': 'Issue two requests', 'observation': 'Reply IDs', 'comparison': 'One per ID'}]}], 'checkpoints', 1),
    ('verification', [{'section': 'behavior_matrix', 'items': [{'id': 'M1', 'checkpoint': 'C1', 'scenario': 'S1', 'outcome': 'reply', 'status': 'planned'}]}], 'behavior_matrix', 1),
    ('line_map', [{'section': 'sources', 'items': [{'path': 'inputs/interface.md', 'lines': [{'start': 1, 'end': 3, 'checkpoint': 'C1'}]}]}], 'sources', 1),
    ('static_review', [{'section': 'sources', 'items': [{'path': 'inputs/Block.sv', 'review': 'Inspected fixture'}]}, {'section': 'candidates', 'items': []}], 'sources', 1),
    ('stage_evidence', [{'section': 'reviews.random', 'fields': {'source': 'inputs/interface.md', 'observation': 'Reviewed deterministic scenario', 'next_action': 'Keep directed cases'}}, {'section': 'reviews.random.strategies', 'items': [{'scenario': 'S1', 'status': 'not-applicable', 'reason': 'Exhaustive one-bit domain'}]}], 'reviews', 1),
    ('handoff_inventory', [{'section': 'metadata', 'fields': {'run': 'results/example', 'schema_version': 2, 'scope_review': 'Reviewed remaining work'}}, {'section': 'items', 'items': []}], 'items', 0),
])
def test_supported_artifacts_create_valid_typed_fences(project, writer, kind, updates, section, expected):
    """Each supported artifact remains readable by the existing canonical reader."""
    result = apply(writer, {'kind': kind, 'updates': updates})
    path = project / result['path']
    data = read_spec(path, kind, 'Block')
    assert len(data[section]) == expected
    assert path.read_text().startswith('\n# ')


def test_nested_update_preserves_sibling_reviews_and_complete_records(project, writer, contract_writer):
    """Updating a random strategy does not rewrite other phases or truncate the strategy list."""
    path = project / 'ut_project/docs/reviews/Block-stage-evidence.md'
    contract_writer(path, {'kind': 'stage_evidence', 'dut': 'Block', 'reviews': {
        'refine_tests': {'observation': 'Keep verbatim'}, 'random': {'strategies': [
            {'scenario': 'S1', 'status': 'tested', 'nodeid': 'tests/a.py::test_a'},
            {'scenario': 'S2', 'status': 'not-applicable', 'reason': 'Only one value'}]},
        'review': {'observation': 'Also unchanged'}}})
    before = path.read_text()
    apply(writer, {'kind': 'stage_evidence', 'updates': [{'section': 'reviews.random.strategies', 'items': [
        {'scenario': 'S1', 'status': 'not-applicable', 'reason': 'All values now enumerated'}]}]})
    data = read_spec(path, 'stage_evidence', 'Block')
    assert len(data['reviews']['random']['strategies']) == 2
    assert 'nodeid' not in data['reviews']['random']['strategies'][0]
    assert before.split('  random:')[0] == path.read_text().split('  random:')[0]
    assert before.split('  review:')[1] == path.read_text().split('  review:')[1]


@pytest.mark.parametrize('updates', [
    [{'section': 'requirements', 'items': [{'id': 'R2'}, {'id': 'R2'}]}],
    [{'section': 'requirements', 'items': [{'id': ''}]}],
    [{'section': 'requirements', 'items': [{'id': 42}]}],
    [{'section': 'receipt', 'fields': {'run': 'invented'}}],
    [{'section': 'requirements', 'fields': {'id': 'R2'}}],
])
def test_malformed_batches_leave_original_bytes(project, writer, updates):
    """Reject ambiguous identities and unsupported targets before any part of a batch is written."""
    path = project / 'ut_project/docs/spec/design/Block.md'
    before = path.read_bytes()
    result = writer.invoke({'kind': 'design', 'updates': updates})
    assert not result['ok'] and path.read_bytes() == before


def test_expected_version_and_concurrent_edit_fail_without_overwrite(project, writer, monkeypatch):
    """An edit after preview or during publication is preserved, never rolled back."""
    path = project / 'ut_project/docs/spec/design/Block.md'
    request = {'kind': 'design', 'updates': [{'section': 'checkpoints', 'items': [{'id': 'C1'}]}]}
    preview = writer.invoke(request)
    path.write_text(path.read_text() + '\nNew user prose.\n')
    changed = path.read_bytes()
    result = writer.invoke({**request, 'action': 'apply', 'expected_sha256': preview['current_sha256']})
    assert not result['ok'] and path.read_bytes() == changed
    preview = writer.invoke(request)
    real_fsync = artifact_batch.os.fsync

    def concurrent_write(fd):
        """Model an external editor that does not participate in the batch writer's lock."""
        real_fsync(fd)
        path.write_text(path.read_text() + '\nConcurrent user prose.\n')

    monkeypatch.setattr(artifact_batch.os, 'fsync', concurrent_write)
    result = writer.invoke({**request, 'action': 'apply', 'expected_sha256': preview['current_sha256']})
    assert not result['ok'] and path.read_bytes() == changed + b'\nConcurrent user prose.\n'
    assert not list(path.parent.glob('.ut-batch-*'))


def test_write_policy_and_symlink_targets_are_respected(project, writer):
    """Both ordinary tools and shared writer reject protected files and path aliases."""
    request = {'kind': 'design', 'updates': [{'section': 'checkpoints', 'items': []}]}
    path = project / 'ut_project/docs/spec/design/Block.md'
    writer.cfg.set_value('un_write_dirs', ['ut_project/docs/spec'])
    assert not writer.invoke(request)['ok']
    writer.cfg.set_value('un_write_dirs', [])
    original = path.read_bytes()
    other = path.with_name('Other.md')
    other.write_bytes(original)
    path.unlink()
    path.symlink_to(other)
    assert not writer.invoke(request)['ok'] and other.read_bytes() == original


@pytest.fixture
def native_request(project, writer, checked_evidence, monkeypatch):
    """Use real DAT parsing with a typed synthetic receipt, never claim a hardware run."""
    data = checked_evidence
    data['record']['line_coverage_required'] = True
    artifact = data['manifest']['artifacts'][0]
    native = Path(artifact['path'])
    native.write_bytes(b"# SystemC::Coverage-3\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x021\x01t\x02line' 1\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x022\x01t\x02branch\x01S\x023-4\x01o\x02left' 0\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x022\x01t\x02branch\x01o\x02right' 0\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x025\x01t\x02toggle\x01o\x02a[0]' 0\n"
        b"C '\x01f\x02inputs/Block.sv\x01l\x025\x01t\x02toggle\x01o\x02a[1]' 0\n")
    artifact['sha256'] = digest(native)
    monkeypatch.setattr(artifact_batch, 'current_run', lambda *args, **kwargs: deepcopy(data))
    return {'kind': 'stage_evidence', 'coverage': {'run': data['record']['run'], 'source': 'inputs/interface.md',
        'observation': 'Enumerated actual zeros; semantic analysis remains pending',
        'next_action': 'Inspect the unmet paths and construct legal tests',
        'gap_reason': 'Not yet analyzed; inspect source and independent specification before testing'}}


@pytest.mark.parametrize('disabled', ['config', 'receipt'])
def test_disabled_line_coverage_rejects_batch_without_writes(project, writer, checked_evidence, native_request, disabled):
    """A batch cannot create a required review for disabled or unrequested coverage."""
    writer.cfg.set_value('runtime_options.ut_line_coverage', disabled != 'config')
    checked_evidence['record']['line_coverage_required'] = disabled != 'receipt'
    for action in ('preview', 'apply'):
        result = writer.invoke({**native_request, 'action': action, 'expected_sha256': 'missing'})
        assert not result['ok'] and 'Omit coverage' in result['error'], result
    assert not (project / 'ut_project/docs/reviews/Block-stage-evidence.md').exists()


def test_coverage_expands_exact_zeros_preserves_source_identity_and_gaps(project, writer, checked_evidence, native_request):
    """Actual line projection and grouped branches/toggles are written without tests or new inputs."""
    before = source_identity(project / 'ut_project', project)
    result = apply(writer, native_request)
    assert result['coverage']['entries'] == 5
    assert result['coverage']['seeded_gap_points'] == 7
    assert result['coverage']['review_state'] == 'gaps'
    checked = coverage_data(project, 'ut_project', 'Block', checked_evidence)['review']
    assert checked['unreviewed_total'] == 0 and checked['gap_points'] == 7
    assert checked['issue_kind'] == 'coverage_gaps'
    assert source_identity(project / 'ut_project', project) == before
    result = apply(writer, native_request)
    assert not result['changed'] and result['coverage']['seeded_gap_points'] == 0


def test_coverage_partial_then_rule_updates_without_forging_exclusions(project, writer, checked_evidence, native_request):
    """Unknown points remain unreviewed without an explicit pending reason; one-point edits split groups."""
    partial = deepcopy(native_request)
    partial['coverage'].pop('gap_reason')
    result = apply(writer, partial)
    assert result['coverage']['unreviewed_total'] == 7
    apply(writer, native_request)
    point = '\x01f\x02inputs/Block.sv\x01l\x025\x01t\x02toggle\x01o\x02a[0]'
    native_request['coverage']['rules'] = [{'metric': 'toggle', 'build': 'unit-only', 'source': 'inputs/Block.sv',
        'line': 5, 'point': point, 'status': 'justified', 'reason': 'Fixture contract explicitly ties bit zero low'}]
    result = apply(writer, native_request)
    assert result['coverage']['entries'] == 6
    data = coverage_data(project, 'ut_project', 'Block', checked_evidence)
    assert data['review']['unreviewed_total'] == 0 and data['review']['gap_points'] == 6
    assert data['targets']['toggle']['justified_points'] == 1
    assert data['review']['state'] == 'gaps'


def test_coverage_changed_run_requires_explicit_reset_and_no_automatic_justification(project, writer, checked_evidence, native_request):
    """An old-run exclusion cannot spread silently to a changed zero set."""
    apply(writer, native_request)
    path = project / 'ut_project/docs/reviews/Block-stage-evidence.md'
    path.write_text(path.read_text().replace(checked_evidence['record']['run'], 'results/previous'))
    before = path.read_bytes()
    assert not writer.invoke(native_request)['ok'] and path.read_bytes() == before
    native_request['coverage']['reset'] = True
    result = apply(writer, native_request)
    assert result['coverage']['reset_entries'] == 5
    assert result['coverage']['by_status'] == {'gap': 5}


@pytest.mark.parametrize('failure', ['unknown', 'overlap', 'tampered', 'wrong_run', 'missing_metric'])
def test_coverage_rejects_bad_evidence_and_scopes_without_writing(project, writer, checked_evidence, native_request, failure):
    """No empty rule, overlapping rule, fabricated run or altered counter reaches a document."""
    rule = {'metric': 'line', 'build': 'unit-only', 'source': 'inputs/Block.sv', 'line': 2,
            'status': 'gap', 'reason': 'Need a legal branch stimulus'}
    if failure == 'unknown':
        rule['line'] = 999
    if failure in ('unknown', 'overlap'):
        native_request['coverage']['rules'] = [rule] * (2 if failure == 'overlap' else 1)
    native = Path(checked_evidence['manifest']['artifacts'][0]['path'])
    if failure == 'tampered':
        native.write_bytes(native.read_bytes() + b'# altered\n')
    if failure == 'missing_metric':
        native.write_bytes(b'# SystemC::Coverage-3\n')
        checked_evidence['manifest']['artifacts'][0]['sha256'] = digest(native)
    if failure == 'wrong_run':
        native_request['coverage']['run'] = 'results/not-current'
    result = writer.invoke(native_request)
    assert not result['ok'], result
    assert not (project / 'ut_project/docs/reviews/Block-stage-evidence.md').exists()


def test_large_coverage_batch_returns_bounded_results(project, writer, checked_evidence, native_request, coverage_stress):
    """The complete review goes to disk even when its rows would overflow the tool response."""
    lines = 32_000 if coverage_stress else 512
    artifact = checked_evidence['manifest']['artifacts'][0]
    native = Path(artifact['path'])
    native.write_text(f"# SystemC::Coverage-3\nC '\x01f\x02inputs/Block.sv\x01l\x021\x01t\x02line\x01S\x022-{lines}' 0\n")
    artifact['sha256'] = digest(native)
    result = apply(writer, native_request)
    assert result['coverage']['entries'] == lines and len(json.dumps(result)) < 3500
    path = project / result['path']
    assert len(read_spec(path, 'stage_evidence', 'Block')['reviews']['line_coverage']['uncovered']) == lines
    assert coverage_data(project, 'ut_project', 'Block', checked_evidence)['review']['unreviewed_total'] == 0


def test_mcp_schema_exposes_bulk_contract(writer):
    """The ordinary tool exposes the same typed operation without injected MCP arguments."""
    schema = to_mcp_tool(writer).parameters
    assert schema['additionalProperties'] is False
    assert '$ref' not in json.dumps(schema)
    assert {'kind', 'updates', 'coverage', 'expected_sha256'} <= schema['properties'].keys()


def test_skill_script_and_tool_share_behavior_and_caller_permissions(project, writer, monkeypatch):
    """The real copied script uses the runner's import paths and cannot widen worker authority."""
    skill = 'ext/toffee-ut/artifact-batch-writing'
    destination = project / '.ucagent/skills' / skill
    shutil.copytree(PACKAGE / 'skills/artifact-batch-writing', destination, ignore=shutil.ignore_patterns('__pycache__'))
    cfg = Config({'runtime_options': {}})
    cfg.__dict__['_temp_cfg'] = {'DUT': 'Block', 'OUT': 'ut_project'}
    save_runtime_config(str(project), cfg, plugin_python_paths=[str(PACKAGE.parent)])
    request = {'kind': 'design', 'updates': [{'section': 'checkpoints', 'items': [{'id': 'C1'}]}]}
    path = project / 'ut_project/docs/reviews/batch.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(request))
    agent = SimpleNamespace(cfg=writer.cfg, test_tools=[writer])
    runner = RunSkillScript(workspace=str(project)).bind(agent)
    preview = json.loads(runner._run([[skill, 'write_batch.py', '--request ut_project/docs/reviews/batch.json']]))
    assert preview == writer.invoke(request)
    applied = json.loads(runner._run([[skill, 'write_batch.py', '--request ut_project/docs/reviews/batch.json --action apply --expected-sha256 ' + preview['current_sha256']]]))
    assert applied['ok'] and applied['written']
    before = (project / applied['path']).read_bytes()
    agent.file_access_policy = lambda: {'write_dirs': ['ut_project/docs/reviews'], 'un_write_dirs': []}
    assert 'Command failed' in runner._run([[skill, 'write_batch.py', '--request ut_project/docs/reviews/batch.json']])
    assert (project / applied['path']).read_bytes() == before
    del agent.file_access_policy
    agent.test_tools = []
    monkeypatch.setenv('UCAGENT_SKILL_CONTEXT', json.dumps({'tools': ['UTBatchWrite'], 'write_dirs': ['ut_project'], 'un_write_dirs': []}))
    assert 'Command failed' in runner._run([[skill, 'write_batch.py', '--request ut_project/docs/reviews/batch.json']])


def test_invalid_later_update_aborts_the_whole_batch(project, writer):
    """An earlier valid change is never published if a later record is malformed."""
    path = project / 'ut_project/docs/spec/design/Block.md'
    before = path.read_bytes()
    result = writer.invoke({'kind': 'design', 'updates': [
        {'section': 'checkpoints', 'items': [{'id': 'C1'}]},
        {'section': 'requirements', 'items': [{'id': 'R2'}, {'id': 'R2'}]}]})
    assert not result['ok'] and path.read_bytes() == before


@pytest.mark.parametrize('bad_yaml', [
    'kind: design\ndut: Block\nrequirements: []\nrequirements: []\n',
    'kind: design\ndut: Block\nrequirements: [{id: R1}, {id: R1}]\n',
])
def test_duplicate_existing_data_is_not_silently_normalized(project, writer, bad_yaml):
    """Preexisting duplicate keys or IDs require repair, not last-write-wins normalization."""
    path = project / 'ut_project/docs/spec/design/Block.md'
    path.write_text('\n# Contract\n\n```yaml\n' + bad_yaml + '```\n')
    before = path.read_bytes()
    result = writer.invoke({'kind': 'design', 'updates': [{'section': 'requirements', 'items': [{'id': 'R2'}]}]})
    assert not result['ok'] and path.read_bytes() == before


def test_readonly_draft_coverage_validation_does_not_replace_the_file(project, writer, checked_evidence, native_request):
    """Preview validates a proposed in-memory review while the on-disk review stays unchanged."""
    apply(writer, native_request)
    path = project / 'ut_project/docs/reviews/Block-stage-evidence.md'
    before = path.read_bytes()
    native_request['coverage']['rules'] = [{'metric': 'line', 'build': 'unit-only', 'source': 'inputs/Block.sv',
        'line': 2, 'end_line': 4, 'status': 'optional', 'reason': 'Optional fixture debug span per independent contract'}]
    result = writer.invoke(native_request)
    assert result['ok'] and result['coverage']['by_status']['optional'] == 3
    assert path.read_bytes() == before
    assert coverage_data(project, 'ut_project', 'Block', checked_evidence)['review']['gap_points'] == 7


def test_full_run_changes_during_apply_preserve_review(project, writer, checked_evidence, native_request, monkeypatch):
    """A new full between reading counters and publishing invalidates the batch."""
    request = deepcopy(native_request)
    preview = writer.invoke(request)
    calls = []

    def changed_run(*args, **kwargs):
        """Switch the recorded full pointer after the initial read."""
        data = deepcopy(checked_evidence)
        calls.append(True)
        if len(calls) > 1:
            data['record']['run'] = 'results/concurrent-full'
        return data

    monkeypatch.setattr(artifact_batch, 'current_run', changed_run)
    result = writer.invoke({**request, 'action': 'apply', 'expected_sha256': preview['current_sha256']})
    assert not result['ok'] and 'full run changed' in result['error']
    assert not (project / 'ut_project/docs/reviews/Block-stage-evidence.md').exists()


def test_multiple_builds_and_overlapping_source_lines_stay_distinct(project, writer, checked_evidence, native_request):
    """One build's rule cannot silently justify another build's identical source positions."""
    first = checked_evidence['manifest']['artifacts'][0]
    second = deepcopy(first)
    path = Path(first['path']).with_name('other-build.dat')
    path.write_bytes(Path(first['path']).read_bytes())
    second.update(path=str(path), sha256=digest(path))
    second['build']['build_id'] = 'other-build'
    checked_evidence['manifest']['artifacts'].append(second)
    native_request['coverage']['rules'] = [{'metric': 'line', 'build': 'unit-only', 'source': 'inputs/Block.sv',
        'line': 2, 'end_line': 4, 'status': 'justified', 'reason': 'Specific build ties this fixture path off'}]
    result = apply(writer, native_request)
    assert result['coverage']['entries'] == 10
    data = coverage_data(project, 'ut_project', 'Block', checked_evidence)
    assert data['review']['unreviewed_total'] == 0
    assert data['review']['gap_points'] == 11
    assert data['targets']['line']['justified_points'] == 3
