"""Exercise the public lookup without a project and execute its actual examples."""

import asyncio
from importlib import metadata
from importlib.resources import files
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest
import toffee
from markdown_it import MarkdownIt
from pydantic import ValidationError

from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util.config import Config
from toffee_ut.tools import ProjectArgs, UTProject
from toffee_ut.tools.toffee_api import _guide_section


@pytest.fixture
def tool(tmp_path):
    """Expose lookup before scaffolding, with no writable project or Skill directory."""
    return UTProject(workspace=str(tmp_path), project='ut_project', dut='Adder', cfg=Config({'runtime_options': {}}))


def test_api_query_is_read_only_and_uses_runner_signatures(tool, tmp_path):
    """The MCP and local paths share versioned signatures, bounded requests and no run state."""
    index = tool.invoke({'action': 'api'})
    assert index['toffee_version'] == metadata.version('uc-toffee')
    assert 'Bundle.bind' in index['topics']['ports']
    request = {'action': 'api', 'symbols': ['Bundle.bind', 'Bundle.drive', 'Scoreboard.finish', 'Scoreboard.submit']}
    result = tool.invoke(request)
    assert result == asyncio.run(to_mcp_tool(tool).run(request, context=None))
    assert result['ok'] and 'content' not in result
    assert result['signatures']['Bundle.bind']['signature'] == str(inspect.signature(toffee.Bundle.bind))
    assert result['signatures']['Scoreboard.finish']['coroutine_function']
    assert not result['signatures']['Scoreboard.submit']['coroutine_function']
    assert not tool.invoke({'action': 'inspect', 'symbols': ['Bundle']})['ok']
    assert not tool.invoke({'action': 'inspect', 'topic': 'ports'})['ok']
    assert not tool.invoke({'action': 'api', 'section': 'Bundle'})['ok']
    with pytest.raises(ValidationError):
        ProjectArgs(action='api', topic='../conftest')
    for symbols in ([], ['Bundle'] * 7, ['x' * 81]):
        with pytest.raises(ValidationError):
            ProjectArgs(action='api', symbols=symbols)
    assert not list(tmp_path.iterdir())


def test_lookup_rejects_arbitrary_names_and_keeps_valid_hits(tool):
    """An unknown or private path must not resolve via arbitrary module traversal."""
    result = tool.invoke({'action': 'api', 'symbols': ['Bundle.sampel', 'os.system', 'Bundle.__init__', 'Bundle']})
    assert result['error_code'] == 'UT_API_UNKNOWN'
    assert set(result['signatures']) == {'Bundle'}
    assert 'Bundle.sample' in result['candidates']['Bundle.sampel']
    assert result['next_action'] == 'UTProject(action="api")'


@pytest.mark.parametrize('relative', ['toffee.py', 'ut_project/toffee/__init__.py'])
def test_shadow_is_not_imported_or_hidden_by_already_loaded_module(tool, tmp_path, relative):
    """A colliding project import prevents a misleading host-only answer."""
    shadow = tmp_path / relative
    shadow.parent.mkdir(parents=True, exist_ok=True)
    shadow.write_text('raise AssertionError("project import executed")')
    result = tool.invoke({'action': 'api', 'symbols': ['Bundle']})
    assert result['error_code'] == 'UT_API_SHADOWED' and 'signatures' not in result


@pytest.mark.parametrize('version', [None, '2.3.0'])
def test_runtime_change_cannot_reuse_an_old_answer(tool, monkeypatch, version):
    """Recheck the runtime after a working lookup, including missing dependencies."""
    request = {'action': 'api', 'symbols': ['Bundle']}
    assert tool.invoke(request)['ok']
    original = metadata.version

    def changed(name):
        """Simulate removal or a downgrade in the selected environment."""
        if name == 'uc-toffee':
            if version is None:
                raise metadata.PackageNotFoundError(name)
            return version
        return original(name)

    monkeypatch.setattr(metadata, 'version', changed)
    result = tool.invoke(request)
    assert result['error_code'] == 'UT_API_RUNTIME' and 'signatures' not in result


def test_catalog_uses_installed_symbols_and_optional_pages(tool):
    """Read the runner's pages verbatim; a release without them must still provide signatures."""
    index = tool.invoke({'action': 'api'})
    for names in index['topics'].values():
        for start in range(0, len(names), 6):
            result = tool.invoke({'action': 'api', 'symbols': list(names[start:start + 6])})
            assert result['ok'], result
            assert set(result['signatures']) == set(names[start:start + 6])
    root = files(toffee)
    entry = root / 'skills/toffee/SKILL.md'
    if entry.is_file():
        guide = tool.invoke({'action': 'api', 'topic': 'index'})
        assert guide['content'] == entry.read_text(encoding='utf-8')
        assert guide['sources'] == index['sources']
        assert set(index['references']) == set(guide['sources'])
        tokens = MarkdownIt('commonmark').enable('table').parse(guide['content'])
        links = {child.attrGet('href').removeprefix('../../') for token in tokens for child in token.children or ()
                 if child.type == 'link_open' and child.attrGet('href').startswith('../../')}
        assert {'docs/zh/guides/data.md', 'docs/zh/guides/coverage.md', 'examples/transactions/scoreboard.py'} <= links
        assert links <= set(guide['sources'].values())
        for name, source in index['sources'].items():
            result = tool.invoke({'action': 'api', 'topic': name})
            assert result['ok'] and result['source'] == source
            original = (root / source).read_text(encoding='utf-8')
            if 'sections' in result:
                assert 'content' not in result
                first = tool.invoke({'action': 'api', 'topic': name, 'section': '1'})
                assert first['content'] and first['content'] in original
            else:
                assert result['content'] == original
    else:
        assert not index['references'] and not index['sources']
        assert 'symbols' in index['next_action']
    missing = tool.invoke({'action': 'api', 'topic': 'unknown'})
    assert missing['error_code'] == 'UT_API_TOPIC_UNAVAILABLE' and 'content' not in missing


def test_long_guide_returns_outline_and_only_requested_section(tool):
    """A single MCP call can select a section and batch signatures without dumping the guide."""
    guide = tool.invoke({'action': 'api', 'topic': 'coverage-guide'})
    assert 'content' not in guide and '定义 covergroup' in guide['sections'].values()
    request = {'action': 'api', 'topic': 'coverage-guide', 'section': '定义 covergroup', 'symbols': ['Bin.values']}
    selected = asyncio.run(to_mcp_tool(tool).run(request, context=None))
    assert selected['ok'] and 'Bin.values' in selected['signatures']
    assert selected['content'].startswith('## 定义 covergroup') and '## Bin 类型' not in selected['content']
    assert len(selected['content'].encode()) < 4096
    bad = tool.invoke({**request, 'section': 'missing'})
    assert not bad['ok'] and bad['sections'] == guide['sections'] and 'content' not in bad
    assert not tool.invoke({'action': 'api', 'topic': 'coverage', 'section': '1'})['ok']


def test_section_boundaries_ignore_fences_and_disambiguate_titles():
    """Do not split example code or silently select one of two identical headings."""
    first = '## Ports\n```python\n## Not a heading\n```\n### Pins\ntext\n'
    text = '# Guide\n' + first + '## Ports\nsecond\n'
    assert _guide_section('ports', text, '1')['content'] == '# Guide\n'
    assert _guide_section('ports', text, '2')['content'] == first
    assert _guide_section('ports', text, 'Pins')['content'] == '### Pins\ntext\n'
    assert _guide_section('ports', text, 'Ports')['sections'] == {'1': 'Guide', '2': 'Ports', '3': 'Pins', '4': 'Ports'}


def test_only_selected_installed_reference_is_returned(tool, monkeypatch, tmp_path):
    """Exercise page selection on every CI version without relying on a sibling repository."""
    origin = tmp_path / 'site/toffee/__init__.py'
    refs = origin.parent / 'docs/zh/guides'
    refs.mkdir(parents=True)
    origin.touch()
    skill = origin.parent / 'skills/toffee/SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('Toffee skill index')
    (refs / 'data.md').write_text('Bundle instructions for this runtime.')
    (refs / 'runner.md').symlink_to(tmp_path / 'outside.md')
    (tmp_path / 'outside.md').write_text('outside the package')
    version = metadata.version('uc-toffee')
    original = metadata.distribution
    dist = SimpleNamespace(version=version, locate_file=lambda name: tmp_path / 'site' / name)
    monkeypatch.setattr(metadata, 'distribution', lambda name: dist if name == 'uc-toffee' else original(name))
    monkeypatch.setattr(toffee, '__file__', str(origin))
    monkeypatch.setattr(toffee.__spec__, 'origin', str(origin))
    request = {'action': 'api', 'topic': 'ports', 'symbols': ['Bundle.bind']}
    result = tool.invoke(request)
    assert result == asyncio.run(to_mcp_tool(tool).run(request, context=None))
    assert result['references'] == ['index', 'ports']
    assert 'Bundle.bind' in result['signatures'] and result['content'] == (refs / 'data.md').read_text()
    assert not tool.invoke({'action': 'api', 'topic': 'runner'})['ok']
    (refs / 'data.md').write_bytes(b'x' * (32 * 1024 + 1))
    oversized = tool.invoke(request)
    assert oversized['error_code'] == 'UT_API_TOPIC_TOO_LARGE' and 'content' not in oversized
    (refs / 'data.md').write_text('# Guide\n\n## Long\n' + 'x' * 33000 + '\n\n## Short\nexample\n')
    assert tool.invoke(request)['sections']['3'] == 'Short'
    assert tool.invoke({**request, 'section': '3'})['content'] == '## Short\nexample\n'
    assert tool.invoke({**request, 'section': 'Long'})['error_code'] == 'UT_API_TOPIC_TOO_LARGE'
    assert tool.invoke({**request, 'section': '4'})['error_code'] == 'UT_API_SECTION_UNAVAILABLE'


def test_queue_guide_checks_identity_and_order_in_the_actual_receive_path(project):
    """Run the guide controls and inject equal-count corruptions at the consumer boundary."""
    from toffee_ut.simulation.pytest_runner import current_run, run_tests

    guide = Path(__file__).parents[1] / 'src/toffee_ut/guide_doc/ut_environment.md'
    test = project / 'ut_project/testbenches/block/tests/test_contract.py'
    test.write_text(guide.read_text().split('```python\n')[-1].split('```')[0] + '''
from unittest.mock import AsyncMock

@pytest.fixture(params=[(0, 1), (1, 0), (0, 0)], ids=['fifo', 'reordered', 'duplicate'])
def env(request):
    """Deliver the same number of responses in each mode."""
    entries = [SimpleNamespace(uid=0, payload=0x12), SimpleNamespace(uid=1, payload=0xA7)]
    return SimpleNamespace(reset=AsyncMock(), offer=AsyncMock(), backpressure=AsyncMock(), finish=AsyncMock(),
                           receive=AsyncMock(side_effect=[entries[i] for i in request.param]))
''')
    result = run_tests(project, 'Block')
    assert result['ok'] and result['tests'] == {'PASS': 2, 'FAIL': 2}, result
    cases = current_run(project, 'ut_project', 'Block', full=True)['cases']['cases']
    assert {node.split('::')[-1] for node, c in cases.items() if c['selftest'] and c['status'] == 'PASS'} == {
        'test_resume_comparison'}
    assert {node.split('[')[-1].rstrip(']'): c['phases']['call']['comparisons']['M-RESUME']
            for node, c in cases.items() if not c['selftest']} == {'fifo': 'PASS', 'reordered': 'FAIL', 'duplicate': 'FAIL'}

    # Drop just the observed payload. Reordering still fails on identity, but the payload-only
    # control must reject this comparator even though its normal FIFO scenario would still pass.
    test.write_text(test.read_text().replace('item.uid, item.payload', 'item.uid, accepted[i][1]')
                    .replace('for item in responses]', 'for i, item in enumerate(responses)]'))
    control = test.relative_to(project / 'ut_project').as_posix() + '::test_resume_comparison'
    result = run_tests(project, 'Block', targets=[control])
    assert result['ok'] and result['tests'] == {'FAIL': 1}, result
    failed = current_run(project, 'ut_project', nodeid=control)['cases']['cases'][control]
    assert failed['selftest'] and 'DID NOT RAISE' in failed['phases']['call']['failure']


def test_seeded_guide_exercises_both_orders_and_carry_boundaries(project):
    """Run the documented nodes with an asymmetric response stub, not a hardware verdict."""
    from toffee_ut.simulation.pytest_runner import current_run, run_tests

    guide = Path(__file__).parents[1] / 'src/toffee_ut/guide_doc/ut_port_width_example.md'
    test = project / 'ut_project/testbenches/block/tests/test_contract.py'
    test.write_text(guide.read_text().split('```python\n')[-1].split('```')[0] + '''

@pytest.fixture
def env():
    """Return incorrect carry only when the first operand is small."""
    class Response:
        """Controlled responses to the guide's transaction interface."""
        async def check_add(self, *, a, b, cin):
            """Keep the sum correct and inject a one-sided carry error."""
            carry, word = divmod(a + b + cin, 1 << 64)
            return word, carry & (a >> 63)
    return Response()
''')
    result = run_tests(project, 'Block', targets=['testbenches/block/tests/test_contract.py::test_carry_boundary'],
                       seed=138969)
    assert result['ok'] and result['tests'] == {'PASS': 3, 'FAIL': 1}, result
    cases = current_run(project, 'ut_project', 'Block', seed=138969)['cases']['cases']
    failed, = [node for node, case in cases.items() if case['status'] == 'FAIL']
    assert failed.endswith('[carry-small-first]')
    assert all('random' in case['roles'] for case in cases.values())


def test_adder_controls():
    """Bind one unchanged environment to truncated, compliant and independently faulty outputs."""
    namespace = {}
    guide = Path(__file__).parents[1] / 'src/toffee_ut/guide_doc/ut_port_width_example.md'
    exec(guide.read_text().split('```python\n')[1].split('```')[0], namespace)
    dut = SimpleNamespace(**{name: SimpleNamespace(value=0, width=width, AsImmWrite=lambda: None)
                             for name, width in [('a', 64), ('b', 64), ('cin', 1), ('sum', 64), ('cout', 1)]})
    wrong_bit = 0

    def settle():
        """Produce the response only on explicit evaluation; inject one controlled fault."""
        total = dut.a.value + dut.b.value + dut.cin.value
        dut.cout.value, dut.sum.value = divmod(total ^ wrong_bit, 1 << dut.sum.width)
        dut.cout.value &= 1

    namespace['XCommClockBackend'] = lambda dut: toffee.MemoryBackend(on_comb=settle)
    coverage = namespace['CARRY'].instantiate('control', capture=False)
    def compare(cell, **values):
        """Use the guide's native comparator without recording this unit test as a DUT run."""
        toffee.Scoreboard(cell).check(**values)

    env = namespace['AdderEnv'](dut, coverage, compare)
    with pytest.raises(ValueError):
        env.inputs.drive({'a': 5})
    env.check_widths()
    args = dict(a=(1 << 64) - 1, b=0, cin=1)
    assert asyncio.run(env.check_add(**args)) == (0, 1)
    assert coverage.report()['points'][0]['counts']['high'] == 1
    dut.sum.width = 63
    narrow = namespace['AdderEnv'](dut, coverage, compare)
    with pytest.raises(AssertionError):
        narrow.check_widths()
    assert asyncio.run(narrow.check_add(a=1, b=2, cin=0)) == (3, 0)
    with pytest.raises(toffee.ScoreboardMismatch):
        asyncio.run(narrow.check_add(**args))
    dut.sum.width = 64
    env = namespace['AdderEnv'](dut, coverage, compare)
    env.check_widths()
    high = dict(a=1 << 63, b=0, cin=0)
    assert asyncio.run(env.check_add(**high)) == (1 << 63, 0)
    for wrong_bit, vector in [(1 << 63, high), (1 << 64, args)]:
        with pytest.raises(toffee.ScoreboardMismatch):
            asyncio.run(env.check_add(**vector))
    with pytest.raises(ValueError, match='invalid cin'):
        asyncio.run(env.check_add(**{**args, 'cin': 2}))
