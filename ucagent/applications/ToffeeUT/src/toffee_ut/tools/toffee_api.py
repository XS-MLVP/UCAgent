"""Read public signatures and optional reference pages from the actual Toffee installation."""

from difflib import get_close_matches
from importlib import metadata, util
from importlib.machinery import PathFinder
import inspect
from pathlib import Path

from markdown_it import MarkdownIt

from ..simulation.pytest_runner import runtime_info
from ..workspace.project_setup import package_root


# Limit inspection to named public objects; never interpret a user-supplied import path.
TOPICS = {
    'ports': ('Bundle', 'Field', 'Bundle.bind', 'Bundle.bind_tree', 'Bundle.drive', 'Bundle.sample',
              'BundleValue.as_dict', 'LogicValue', 'LogicValue.as_int'),
    'combinational': ('Execution', 'XCommClockBackend', 'CombStable'),
    'clock': ('ClockCycles', 'RisingEdge', 'FallingEdge', 'DriveStable', 'SimTimeout', 'WallTimeout'),
    'handshake': ('Driver', 'Driver.send', 'SignalDriver', 'AsyncSingleCycleDriver', 'AsyncDriver.submit',
                  'AsyncDriver.recv_accepted', 'SamplingMonitor', 'SamplingMonitor.recv', 'ReadyValid',
                  'ReadyValidMonitor', 'drive_ready_valid'),
    'scoreboard': ('Scoreboard', 'Scoreboard.check', 'Scoreboard.bind', 'Scoreboard.submit',
                   'Scoreboard.drain', 'Scoreboard.finish'),
    'model': ('Agent', 'Agent.connect', 'Agent.submit', 'Agent.finish'),
    'coverage': ('CoverGroupDef', 'CoverPointDef', 'Bin', 'Bin.values', 'Bin.range', 'CoverGroupDef.instantiate',
                 'CoverGroup', 'CoverGroup.sample', 'CoverGroup.report', 'CoverGroup.bind', 'CoverGroup.reset',
                 'CoverGroup.merge'),
}

# The official index links to files outside its own directory. Resolve only these
# package-relative resources, never a caller-supplied path or an external URL.
REFERENCES = {
    'index': 'skills/toffee/SKILL.md',
    'layout': 'docs/zh/guides/project-layout.md',
    'runner': 'docs/zh/guides/runner.md',
    'ports': 'docs/zh/guides/data.md',
    'combinational': 'examples/triggers/combinational.py',
    'execution': 'docs/zh/guides/execution-and-backend.md',
    'clock': 'docs/zh/guides/triggers.md',
    'drivers': 'docs/zh/guides/drivers.md',
    'handshake': 'docs/zh/guides/protocols.md',
    'monitors': 'docs/zh/guides/monitors.md',
    'scoreboard': 'docs/zh/guides/scoreboard.md',
    'pipeline': 'examples/transactions/scoreboard.py',
    'model': 'docs/zh/guides/agents-and-reference-models.md',
    'model-example': 'examples/transactions/reference_model.py',
    'coverage-guide': 'docs/zh/guides/coverage.md',
    'coverage': 'examples/coverage/functional_coverage.py',
    'feature-map': 'docs/zh/reference/feature-map.md',
}
MAX_REFERENCE_BYTES = 32 * 1024
MAX_GUIDE_BYTES = 256 * 1024
OUTLINE_THRESHOLD = 8192


def _guide_section(topic, text, section):
    """Select complete Markdown sections by source lines, ignoring headings in code fences."""
    tokens = MarkdownIt('commonmark').parse(text)
    headings = [(int(token.tag[1]), token.map[0], tokens[i + 1].content)
                for i, token in enumerate(tokens)
                if token.type == 'heading_open' and token.level == 0]
    # Keep the introduction addressable without making the document title a full-page selection.
    if headings and headings[0][0] == 1:
        headings[0] = (7, 0, headings[0][2])
    sections = {str(i): title for i, (_, _, title) in enumerate(headings, 1)}
    if section is None:
        if not headings or len(text.encode('utf-8')) <= OUTLINE_THRESHOLD:
            return {'content': text}
        return {'sections': sections, 'next_action': f'Choose a heading or ID: UTProject(action="api", topic="{topic}", section="1").'}
    matches = [int(key) - 1 for key, title in sections.items() if title == section]
    if section in sections:
        matches = [int(section) - 1]
    if len(matches) != 1:
        return {'ok': False, 'error_code': 'UT_API_SECTION_UNAVAILABLE', 'sections': sections,
                'error': 'Unknown or ambiguous section.', 'next_action': 'Select a listed section ID or omit section for an unsectioned reference.'}
    index = matches[0]
    level, start, title = headings[index]
    end = next((line for depth, line, _ in headings[index + 1:] if depth <= level), None)
    return {'section': title, 'content': ''.join(text.splitlines(keepends=True)[start:end])}


def query_api(workspace: Path, project: Path, symbols: list[str] | None, topic: str | None,
              section: str | None = None) -> dict:
    """Check package identity before reading a bounded page or inspecting any public object."""
    # These search roots also affect the managed pytest child when the host already imported Toffee.
    roots = [str(project), str(package_root(project)), str(workspace)]
    shadow = PathFinder.find_spec('toffee', roots)
    if shadow is not None and shadow.origin:
        return {'ok': False, 'error_code': 'UT_API_SHADOWED', 'error': 'Project files shadow the Toffee package.',
                'next_action': 'Resolve the toffee.py or toffee/ name collision in the project or workspace, then retry UTProject(action="api").'}
    try:
        spec = util.find_spec('toffee')
        distribution = metadata.distribution('uc-toffee')
        installed = Path(distribution.locate_file('toffee/__init__.py'))
        if not spec or not spec.origin or not Path(spec.origin).samefile(installed):
            raise ValueError('Package origin mismatch')
        runtime = runtime_info()
        import toffee
        if runtime['toffee_version'] != distribution.version or not Path(runtime['toffee_module']).samefile(installed):
            raise ValueError('Loaded package mismatch')
    except (ImportError, OSError, ValueError, TypeError):
        return {'ok': False, 'error_code': 'UT_API_RUNTIME', 'error': 'Cannot verify the active Toffee test environment.',
                'next_action': 'Ask the operator to restore the supported test environment, restart the task and retry UTProject(action="api").'}

    root = installed.resolve().parent
    pages = {}
    for name, relative in REFERENCES.items():
        path = root / relative
        if path.is_file() and path.resolve().is_relative_to(root):
            pages[name] = path

    result = {'ok': True, 'toffee_version': runtime['toffee_version'], 'references': list(pages)}
    if topic == 'index' or (topic is None and symbols is None):
        result['sources'] = {name: REFERENCES[name] for name in pages}
    if topic is not None:
        if topic not in pages:
            return {**result, 'ok': False, 'error_code': 'UT_API_TOPIC_UNAVAILABLE',
                    'error': f'No bundled Toffee reference for {topic}.',
                    'next_action': 'Choose a listed reference or use UTProject(action="api", symbols=["Bundle.sample"]) and guide_doc/ut_environment.md.'}
        guide = REFERENCES[topic].startswith('docs/')
        limit = MAX_GUIDE_BYTES if guide else MAX_REFERENCE_BYTES
        with pages[topic].open('rb') as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            return {**result, 'ok': False, 'error_code': 'UT_API_TOPIC_TOO_LARGE',
                    'error': f'Toffee reference {topic} exceeds {limit // 1024} KiB.',
                    'next_action': 'Use a narrower topic or query the needed symbols with UTProject(action="api").'}
        result.update(topic=topic, source=REFERENCES[topic])
        text = data.decode('utf-8')
        if guide:
            result.update(_guide_section(topic, text, section))
            if not result['ok']:
                return result
            if len(result.get('content', '').encode('utf-8')) > MAX_REFERENCE_BYTES:
                del result['content']
                return {**result, 'ok': False, 'error_code': 'UT_API_TOPIC_TOO_LARGE',
                        'error': 'The selected text exceeds 32 KiB.',
                        'next_action': 'Choose a smaller subsection or query the needed symbols.'}
        elif section is not None:
            return {**result, 'ok': False, 'error_code': 'UT_API_SECTION_UNAVAILABLE',
                    'error': 'Only documentation topics have sections.', 'next_action': 'Retry without section.'}
        else:
            result['content'] = text
    if symbols is None:
        if topic is None:
            result.update(topics={key: list(names) for key, names in TOPICS.items()},
                          next_action='UTProject(action="api", topic="index")' if 'index' in pages else
                                      'UTProject(action="api", symbols=["Bundle.bind", "Bundle.sample"])')
        return result

    catalog = {name for names in TOPICS.values() for name in names}
    signatures, missing = {}, {}
    for name in dict.fromkeys(symbols):
        if name not in catalog:
            missing[name] = get_close_matches(name, catalog, n=3)
            continue
        owner, _, member = name.partition('.')
        obj = getattr(toffee, owner, None)
        if member:
            obj = getattr(obj, member, None)
        try:
            signatures[name] = {'signature': str(inspect.signature(obj)), 'coroutine_function': inspect.iscoroutinefunction(obj)}
        except (TypeError, ValueError):
            missing[name] = []
    if missing:
        result.update(ok=False, error_code='UT_API_UNKNOWN', error='No supported signature for the listed symbols.',
                      candidates=missing, next_action='UTProject(action="api")')
    return {**result, 'signatures': signatures}
