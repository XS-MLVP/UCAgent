"""Record exact pytest identities and reject invalid functional evidence before publication."""

from collections import Counter
from pathlib import Path
import inspect
import sys
from uuid import uuid4
import weakref

import pytest
from toffee import Scoreboard, ScoreboardMismatch
from toffee.outcomes import case_status, phase_record, report_status

from .workspace.paths import write_json
from .workspace.testbench_analysis import executed_helper_checks, weak_assertion_cases
from .simulation.vendor_coverage import vcs_arguments


_COMPARISONS = pytest.StashKey[dict[str, str]]()
_CONTRACT_CHECKS = pytest.StashKey[dict[str, str]]()
_CHECK_LINES = pytest.StashKey[dict[str, bool]]()
_CHECK_SITES = pytest.StashKey[set[tuple[str, int]]]()


def _record_check_site(item, caller):
    """Retain one location per call site, never the caller's frame or observed data."""
    item.stash[_CHECK_SITES].add((caller.f_code.co_filename, caller.f_lineno))


@pytest.fixture
def ut_check(request):
    """Reuse one direct Toffee Scoreboard per matrix cell within this test node."""
    scoreboards: dict[str, Scoreboard] = {}
    request.addfinalizer(scoreboards.clear)

    def compare(cell, *, expected, actual):
        """Only a comparison reached during the test call can supply cell evidence."""
        results = request.node.stash.get(_COMPARISONS, None)
        if results is None or not isinstance(cell, str) or not cell.strip():
            raise ValueError('Call ut_check with a behavior_matrix id during the test call')
        _record_check_site(request.node, sys._getframe(1))
        if expected is actual and (
            (isinstance(expected, (list, dict, set, bytearray)) and len(expected) > 0)
            or inspect.isgenerator(expected)
            or hasattr(expected, '__next__')
        ):
            if results.get(cell) != 'FAIL':
                results[cell] = 'INVALID'
            raise ValueError(
                f'ut_check({cell!r}) compared the same mutable object or iterator to itself; '
                'pass independent expected and actual snapshots'
            )
        if cell not in scoreboards:
            scoreboards[cell] = Scoreboard(cell)
        try:
            scoreboards[cell].check(expected=expected, actual=actual)
        except ScoreboardMismatch:
            results[cell] = 'FAIL'
            raise
        results.setdefault(cell, 'PASS')

    return compare


def _is_contract_bool(value):
    """Check scalar type identity without requiring NumPy for ordinary Python tests."""
    return type(value) is bool or type(value) is getattr(sys.modules.get('numpy'), 'bool_', None)


@pytest.fixture
def ut_contract_check(request):
    """Record one standing invariant or channel Assume/Guarantee check during the test call."""
    def check(identifier, *, condition, message=""):
        """Require a non-empty ST-* / CH-*:assume / CH-*:guarantee ID and retain failures."""
        results = request.node.stash.get(_CONTRACT_CHECKS, None)
        if results is None or not isinstance(identifier, str) or not identifier.strip():
            raise ValueError('Call ut_contract_check with an invariant/channel contract id during the test call')
        _record_check_site(request.node, sys._getframe(1))
        if not _is_contract_bool(condition):
            if results.get(identifier) != 'FAIL':
                results[identifier] = 'INVALID'
            raise TypeError(
                f'ut_contract_check({identifier!r}) condition must be bool, got {type(condition).__name__}; '
                'avoid passing strings, containers, tuples, generators, callables or counts'
            )
        if not condition:
            results[identifier] = 'FAIL'
            raise AssertionError(message or f'Contract/invariant violated: {identifier}')
        results.setdefault(identifier, 'PASS')

    return check


def _fixture_definition(fixturedef):
    """Identify the actual fixture function, not just its public pytest name."""
    function = inspect.unwrap(fixturedef.func)
    code = getattr(function, "__code__", None)
    if code is None:
        return None
    return {"source": str(Path(code.co_filename).resolve()),
            "name": getattr(function, "__name__", fixturedef.argname)}


def _definition_for(item, name):
    """Resolve one active fixture's own definition when pytest retained it."""
    fixtureinfo = getattr(item, "_fixtureinfo", None)
    if fixtureinfo is None:
        return None
    fixturedefs = fixtureinfo.name2fixturedefs.get(name) or ()
    return _fixture_definition(fixturedefs[-1]) if fixturedefs else None


def _simulator(config, dut_class):
    """Apply the selected backend only to the registered package, not auxiliary DUTs."""
    module = sys.modules.get(dut_class.__module__)
    backend = getattr(dut_class, 'SIMULATOR', getattr(module, 'SIMULATOR', None))
    selected = getattr(config.option, 'toffee_ut_simulator', None)
    if selected and dut_class.__name__ == selected[1] and getattr(module, '__file__', None):
        if str(Path(module.__file__).resolve()) == selected[2]:
            if backend is not None and backend != selected[0]:
                raise pytest.UsageError('The configured simulator differs from the loaded DUT package')
            return selected[0]
    return backend


@pytest.fixture
def toffee_ut_sim_args(request):
    """Keep VCS runtime coverage outside the compiled package."""
    def arguments(dut_class, *args):
        """Return the Picker argument vector, preserving seed and user options."""
        cases = request.config.getoption("toffee_ut_cases")
        if not cases:
            raise pytest.UsageError("toffee_ut_sim_args requires a managed RunToffee execution")
        folder = Path(cases).parent.resolve()
        if _simulator(request.config, dut_class) == 'vcs':
            return vcs_arguments(dut_class, folder / "native-inputs", list(args))
        return list(args)

    return arguments


def pytest_addoption(parser):
    """Register the automation-owned destination for per-case evidence."""
    parser.addoption("--toffee-ut-cases", default=None, help="ToffeeUT per-case evidence path")
    parser.addoption("--toffee-ut-seed", type=int, default=1, help="Seed supplied to the project's native DUT fixture")
    parser.addoption('--toffee-ut-simulator', nargs=3, help='Selected simulator, DUT class and package entry')
    parser.addoption("--toffee-ut-waveforms", action="store_true", help="Capture fixture-owned native DUT waveforms without advancing simulation")


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    """Register markers and one controller/worker evidence adapter."""
    config.addinivalue_line("markers", "scenario(*ids): verification specification scenario identifiers")
    config.addinivalue_line("markers", "selftest: verification infrastructure, not DUT functional evidence")
    for role in ("api", "envcheck", "modelcheck", "mockcheck", "random"):
        config.addinivalue_line("markers", f"{role}: ToffeeUT stage-specific test role")
    if config.getoption("toffee_ut_cases"):
        adapter = CaseEvidence(config)
        config.pluginmanager.register(adapter, "toffee-ut-case-evidence")
        managed = getattr(config, "_toffee_managed_coverage", None)
        if managed is not None and managed.coverage is not None:
            # Toffee owns Verilator DAT collection, outcomes and functional
            # sampling. Intercept only Picker DUTs whose counters are not DAT.
            collector = managed.coverage.native
            discover = collector.discover

            def discover_native(value, depth=0):
                """Route a vendor DUT before Toffee reserves a Verilator filename."""
                if depth <= 3 and callable(getattr(type(value), 'GetCovMetrics', None)):
                    simulator = _simulator(config, type(value))
                    if simulator in {'vcs', 'uvs', 'gsim'}:
                        adapter.register_vendor(value, simulator)
                        return
                discover(value, depth)

            collector.discover = discover_native


class CaseEvidence:
    """Aggregate all phases on the controller, including xdist worker reports."""

    def __init__(self, config):
        """Retain run-local state, never a session-global singleton."""
        self.config = config
        self.worker = hasattr(config, "workerinput")
        self.distributed = self.worker or (not config.option.collectonly and bool(getattr(config.option, "numprocesses", 0)))
        self.collection = None
        self.weak_checks = {}
        self.helper_checks = {}
        self.cases = {}
        self.errors = []
        self.deselected = []
        self.active_item = None
        self.waveforms = {}
        self.waveform_index = 0
        self.vendor_duts = {}
        self.case_instances = {}
        self.shared_instances = {}

    def _instance_ref(self, dut):
        """Hold wrappers without weakref support only until the owning fixture is released."""
        try:
            return weakref.ref(dut)
        except TypeError:
            key = id(dut)
            self.case_instances[key] = dut
            return lambda: self.case_instances.get(key, self.shared_instances.get(key))

    def register_vendor(self, dut, simulator):
        """Reserve native exports for a fixture-owned DUT before its first transaction."""
        item = self.active_item
        if item is None or item.get_closest_marker("selftest") is not None:
            return
        previous = self.vendor_duts.get(id(dut))
        if previous is not None and previous() is dut:
            return
        self.vendor_duts[id(dut)] = self._instance_ref(dut)
        source = Path(sys.modules[type(dut).__module__].__file__).resolve()
        row = {"identity": {"class": type(dut).__name__, "source": str(source), "simulator": simulator}}
        metrics = dut.GetCovMetrics()
        if metrics and simulator != "gsim":
            folder = Path(self.config.getoption("toffee_ut_cases")).parent.resolve() / "native-inputs"
            database = Path(dut.GetCoveragePath()).resolve()
            if simulator == "vcs" and not database.is_relative_to(folder):
                raise pytest.UsageError("Construct the VCS DUT using the fixture's toffee_ut_sim_args before calling toffee_register_dut")
            if not database.is_dir():
                raise pytest.UsageError(f"The {simulator.upper()} DUT has no accessible coverage database: {database}")
            worker = getattr(self.config, "workerinput", {}).get("workerid", "main")
            path = folder / worker / f"case_{uuid4().hex}.{'vdb' if simulator == 'vcs' else 'cdb'}"
            path.parent.mkdir(parents=True, exist_ok=True)
            dut.SetCoverage(str(path))
            row.update(path=str(path), database=str(database), metrics=metrics)
        item.user_properties.append(("toffee_ut_vendor_coverage", row))

    def observe_native(self, item, value, depth=0, seen=None, fixture=None, definition=None):
        """Associate fixture-owned native resources, without taking simulation ownership.

        ``fixture`` is present only when the value came from a named fixture return
        or funcarg. ``definition`` identifies that fixture's own source function so
        a same-named fixture in another module cannot lend its native identity.
        """
        seen = set() if seen is None else seen
        if depth > 3 or id(value) in seen:
            return
        seen.add(id(value))
        if all(callable(getattr(type(value), method, None)) for method in
               ("SetCoverage", "GetCovMetrics", "GetXClock", "Finish")):
            module = sys.modules.get(type(value).__module__)
            source = getattr(module, "__file__", None)
            if source:
                capture = self.config.getoption("toffee_ut_waveforms") and item.get_closest_marker("selftest") is None
                previous = self.waveforms.get(id(value))
                if previous is None or previous[0]() is not value:
                    # Repeated fixture discovery must retain one stable identity per live instance.
                    worker = getattr(self.config, 'workerinput', {}).get('workerid', 'main')
                    source = Path(source).resolve()
                    identity = {'class': type(value).__name__, 'source': str(source), 'package': str(source.parent),
                                'instance': f'{worker}/dut-{self.waveform_index}'}
                    self.waveform_index += 1
                    simulator = _simulator(self.config, type(value))
                    if simulator is not None:
                        identity['simulator'] = simulator
                    setter = getattr(value, 'SetWaveform', None)
                    error_message = path = suffix = None
                    if callable(setter):
                        get_format = getattr(value, 'GetWaveFormat', None)
                        try:
                            suffix = get_format() if callable(get_format) else (None if simulator == 'gsim' else 'fst')
                        except Exception:
                            error_message = 'Cannot query DUT waveform capability. Check the fixture and retry capture.'
                    if suffix not in ('fst', 'vcd', 'fsdb', 'usdb'):
                        suffix = None
                    identity['waveform_format'] = suffix
                    identity['waveform_supported'] = suffix is not None if not error_message else None
                    if capture and not error_message:
                        if suffix is None:
                            error_message = "DUT package does not expose a supported waveform format; use a trace-enabled build"
                        else:
                            root = Path(self.config.getoption("toffee_ut_cases")).parent.resolve()
                            path = root / 'waveforms' / f"{identity['instance']}.{suffix}"
                            path.parent.mkdir(parents=True, exist_ok=True)
                            try:
                                setter(str(path))
                            except Exception as error:
                                path = None
                                error_message = f"Waveform capture failed: {error}"
                    previous = (self._instance_ref(value), identity, path, error_message)
                    self.waveforms[id(value)] = previous
                _, identity, path, error_message = previous
                pair = ('toffee_ut_native_dut', identity)
                if pair not in item.user_properties:
                    item.user_properties.append(pair)
                if fixture:
                    owned = {"fixture": fixture, "identity": identity, "definition": definition}
                    pair = ("toffee_ut_fixture_native", owned)
                    if pair not in item.user_properties:
                        item.user_properties.append(pair)
                if capture:
                    if path is None and not error_message:
                        error_message = 'DUT already used by a selftest. Create a separate instance per test for waveform capture.'
                    if error_message:
                        prop = ("toffee_ut_waveform_error", f"{identity['instance']}: {error_message}")
                        if prop not in item.user_properties:
                            item.user_properties.append(prop)
                    elif path is not None:
                        row = {"path": path.relative_to(Path(self.config.rootpath).resolve()).as_posix(), "native_dut": identity}
                        prop = ("toffee_ut_waveform", row)
                        if prop not in item.user_properties:
                            item.user_properties.append(prop)
            return
        if isinstance(value, dict):
            children = value.values()
        elif isinstance(value, (list, tuple)):
            children = value
        else:
            children = [child for key, child in getattr(value, "__dict__", {}).items()
                        if key in {"dut", "_dut", "_instances"}]
        for child in children:
            self.observe_native(item, child, depth + 1, seen, fixture, definition)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item):
        """Keep explicit factory registration attached to the currently executing case."""
        self.active_item = item
        try:
            yield
        finally:
            self.active_item = None
            self.case_instances.clear()

    def pytest_deselected(self, items):
        """Preserve hidden or plugin-driven selection reductions in the receipt."""
        self.deselected.extend(item.nodeid for item in items)

    def pytest_collection_modifyitems(self, items):
        """Keep shared/self-check coverage out of hardware functional credit."""
        for item in items:
            path = Path(item.nodeid.split("::", 1)[0])
            shared = path.is_relative_to("testbenches/shared/tests")
            if shared and item.get_closest_marker("selftest") is None:
                item.add_marker(pytest.mark.selftest)
            if item.get_closest_marker("selftest") is not None:
                item.add_marker(pytest.mark.toffee_functional_coverage(False), append=False)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item):
        """Observe fixtures and resolve suspected weak lines for this execution only."""
        item.stash[_COMPARISONS] = {}
        item.stash[_CONTRACT_CHECKS] = {}
        item.stash[_CHECK_SITES] = set()
        for name, value in item.funcargs.items():
            self.observe_native(item, value, fixture=name, definition=_definition_for(item, name))
        findings = self.weak_checks.get(item.nodeid)
        # Never replace an existing debugger/coverage hook. Clean tests need no tracing.
        if not findings or sys.gettrace() is not None:
            yield
            return
        filename = str(item.path)
        lines = {int(hit['source'].rsplit(':', 1)[1]): hit['source'] for hit in findings}
        observed = set()

        def trace(frame, event, arg):
            """Observe the selected test file, excluding simulator and framework frames."""
            if frame.f_code.co_filename != filename:
                return None
            if event == 'line':
                observed.add(frame.f_lineno)
            return trace

        sys.settrace(trace)
        try:
            yield
        finally:
            if sys.gettrace() is trace:
                sys.settrace(None)
                if observed:
                    item.stash[_CHECK_LINES] = {source: line in observed for line, source in lines.items()}

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_teardown(self, item, nextitem):
        """Observe factory-created DUTs before owning fixtures release their instances."""
        for name, value in item.funcargs.items():
            self.observe_native(item, value, fixture=name, definition=_definition_for(item, name))
        yield

    def pytest_collection_finish(self, session):
        """Analyze selected Python sources once per worker, retaining exact parametrized IDs."""
        if not self.distributed:
            self.collection = [item.nodeid for item in session.items]
        if not self.config.option.collectonly and (self.worker or not self.distributed):
            nodes = [item.nodeid for item in session.items if isinstance(item, pytest.Function)
                     and item.get_closest_marker('selftest') is None]
            self.weak_checks = weak_assertion_cases(self.config.rootpath, '.', nodes)

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node, ids):
        """Require the same ordered collection on every worker."""
        if self.collection is None:
            self.collection = list(ids)
        elif self.collection != list(ids):
            self.errors.append(f"Worker collection differs: {node.gateway.id}")

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        """Transport worker-side deselection rather than inferring a full selection from executed nodes."""
        metadata = getattr(node, "workeroutput", {}).get("toffee_ut_selection")
        if error or metadata is None:
            self.errors.append(f"Worker did not provide selection evidence: {node.gateway.id}")
        else:
            self.deselected = sorted(set(self.deselected) | set(metadata["deselected"]))

    def pytest_collectreport(self, report):
        """Keep collection errors separate from unexecuted tests."""
        if report.failed:
            self.errors.append(f"Collection failed: {report.nodeid}")

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_fixture_setup(self, fixturedef, request):
        """Observe explicit real-DUT registration without replacing the collector."""
        outcome = yield
        if outcome.excinfo is None and self.active_item is not None:
            seen = set()
            self.observe_native(self.active_item, outcome.get_result(), seen=seen, fixture=fixturedef.argname,
                                definition=_fixture_definition(fixturedef))
            if request.scope != 'function':
                for key in seen & self.case_instances.keys():
                    self.shared_instances[key] = self.case_instances.pop(key)
                    request.addfinalizer(lambda key=key: self.shared_instances.pop(key, None))
        if fixturedef.argname == "toffee_register_dut" and outcome.excinfo is None:
            original = outcome.get_result()

            def register(dut):
                """Delegate native collection and retain the actual owning test."""
                result = original(dut)
                if self.active_item is not None:
                    self.observe_native(self.active_item, dut)
                return result

            outcome.force_result(register)

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item, call):
        """Check the actual pytest outcome before the controller, Toffee and xdist consume it."""
        outcome = yield
        report = outcome.get_result()
        if call.when == 'call' and _COMPARISONS in item.stash:
            comparisons, contracts = item.stash[_COMPARISONS], item.stash[_CONTRACT_CHECKS]
            status = report_status(report)
            lines = item.stash.get(_CHECK_LINES, {})
            functional = item.get_closest_marker('selftest') is None
            findings = []
            if functional:
                root = self.config.rootpath
                for name, line in sorted(item.stash[_CHECK_SITES]):
                    path = Path(name)
                    if path.suffix == '.py' and path.is_relative_to(root):
                        source = f'{path.relative_to(root).as_posix()}:{line}'
                        if path != item.path or source in lines:
                            lines[source] = True
                findings = executed_helper_checks(root, item.nodeid.partition('::')[0], lines, self.helper_checks)
                findings.extend(hit for hit in self.weak_checks.get(item.nodeid, ()) if lines.get(hit['source'], True))
            report.toffee_ut_check_lines = lines
            # Bad arguments fail the test, but never count as an executed mismatch.
            invalid = []
            for name, results in (('ut_check', comparisons), ('ut_contract_check', contracts)):
                for key in [key for key, value in results.items() if value == 'INVALID']:
                    invalid.append(f'{name}({key!r})')
                    del results[key]
            report.toffee_ut_invalid_checks = invalid
            # The fixture receives an already evaluated value. Use the source verdict only
            # on successful calls, after pytest has resolved conditional XFAIL/XPASS markers.
            if status in {'PASS', 'UNCERTAIN'} and functional:
                failed = [key for checks in (comparisons, contracts) for key, value in checks.items() if value == 'FAIL']
                if failed or invalid:
                    report.outcome = 'failed'
                    report.longrepr = f'UT_TEST_SWALLOWED_FAILURE: preserve the original failing checks: {(failed + invalid)[:12]}'
                elif findings:
                    comparisons.clear()
                    contracts.clear()
                    if status == 'PASS':
                        first = findings[0]
                        report.outcome = 'failed'
                        report.longrepr = f"UT_TEST_WEAK_ASSERTION: {first['source']} ({first['kind']}) {first['message']}"
            report.toffee_ut_comparisons = comparisons
            report.toffee_ut_contract_checks = contracts
            del item.stash[_COMPARISONS], item.stash[_CONTRACT_CHECKS], item.stash[_CHECK_SITES]
        scenario_ids = []
        for marker in item.iter_markers("scenario"):
            if marker.kwargs or not marker.args or any(not isinstance(value, str) or not value for value in marker.args):
                raise pytest.UsageError("scenario requires one or more nonempty string IDs")
            scenario_ids.extend(marker.args)
        report.user_properties.append(("toffee_ut_scenarios", sorted(set(scenario_ids))))
        report.user_properties.append(("toffee_ut_selftest", item.get_closest_marker("selftest") is not None))
        report.user_properties.append(("toffee_ut_roles",
            sorted(role for role in ("api", "envcheck", "modelcheck", "mockcheck", "random")
                   if item.get_closest_marker(role) is not None)))

    def pytest_runtest_logreport(self, report):
        """Retain bounded diagnostics and the framework's canonical phase records."""
        if self.worker:
            return
        row = self.cases.setdefault(report.nodeid, {"phases": {}, "scenarios": [], "selftest": False,
                                                   "roles": [], "native_duts": [], "declared_native_seed": None,
                                                   "waveforms": [], "waveform_errors": []})
        if report.when in row["phases"]:
            self.errors.append(f"Duplicate phase: {report.nodeid}:{report.when}")
        phase = phase_record(report)
        if report.when == 'call' and getattr(report, 'toffee_ut_comparisons', None):
            phase['comparisons'] = report.toffee_ut_comparisons
        if report.when == 'call' and getattr(report, 'toffee_ut_contract_checks', None):
            phase['contract_checks'] = report.toffee_ut_contract_checks
        if report.when == 'call' and getattr(report, 'toffee_ut_invalid_checks', None):
            phase['invalid_checks'] = report.toffee_ut_invalid_checks
        if report.when == 'call' and getattr(report, 'toffee_ut_check_lines', None):
            phase['check_lines'] = report.toffee_ut_check_lines
        capture = {"unit": "unicode_characters", "retention": "head",
                   "limits": {"section_chars": 6000, "phase_chars": 12000, "sections": 12},
                   "sections": [], "omitted_sections": 0, "omitted_chars": 0}
        remaining = capture["limits"]["phase_chars"]
        names = {f"Captured {stream} {report.when}" for stream in ("stdout", "stderr", "log")}
        # Pytest reports accumulate earlier phases; the aggregate capstdout/log
        # properties would duplicate their text and misattribute it to this phase.
        for name, text in report.sections:
            if not isinstance(name, str) or name not in names or not isinstance(text, str):
                continue
            if len(capture["sections"]) >= capture["limits"]["sections"] or remaining == 0:
                capture["omitted_sections"] += 1
                capture["omitted_chars"] += len(text)
                continue
            retained = text[:min(capture["limits"]["section_chars"], remaining)]
            capture["sections"].append({"name": name, "text": retained, "original_chars": len(text),
                                        "retained_chars": len(retained), "truncated": len(retained) < len(text)})
            remaining -= len(retained)
        if capture["sections"] or capture["omitted_sections"]:
            phase["captured_diagnostics"] = capture
        if report.failed:
            phase["failure"] = str(report.longrepr)[-6000:]
        row["phases"][report.when] = phase
        for key, value in report.user_properties:
            if key == "toffee_ut_scenarios":
                row["scenarios"] = value
            elif key == "toffee_ut_selftest":
                row["selftest"] = value
            elif key == "toffee_ut_roles":
                row["roles"] = value
            elif key == "toffee_ut_native_dut" and value not in row["native_duts"]:
                row["native_duts"].append(value)
            elif key == "toffee_ut_fixture_native" and isinstance(value, dict):
                fixture, identity = value.get("fixture"), value.get("identity")
                clean = {name: identity[name] for name in ("class", "source", "simulator")
                         if isinstance(identity, dict) and isinstance(identity.get(name), str)}
                if isinstance(fixture, str) and fixture and clean.get("class") and clean.get("source"):
                    owned = row.setdefault("fixture_native", {}).setdefault(fixture, [])
                    if clean not in owned and len(owned) < 32:
                        owned.append(clean)
                    # Both tables use the public fixture name. Their entries are deduplicated separately.
                    definition = value.get("definition")
                    if isinstance(definition, dict):
                        clean_definition = {name: definition[name] for name in ("source", "name")
                                            if isinstance(definition.get(name), str) and definition[name]}
                        if set(clean_definition) == {"source", "name"}:
                            definitions = row.setdefault("fixture_definitions", {}).setdefault(fixture, [])
                            if clean_definition not in definitions and len(definitions) < 8:
                                definitions.append(clean_definition)
            elif key == "toffee_ut_vendor_coverage":
                seen = row.setdefault("vendor_coverage", [])
                if value not in seen:
                    seen.append(value)
            elif key == "toffee_ut_seed":
                row["declared_native_seed"] = value
            elif key == "toffee_ut_waveform" and value not in row["waveforms"]:
                row["waveforms"].append(value)
            elif key == "toffee_ut_waveform_error" and value not in row["waveform_errors"]:
                row["waveform_errors"].append(value)

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session, exitstatus):
        """Persist evidence even on failure; a missing phase remains INCOMPLETE."""
        if self.worker:
            self.config.workeroutput["toffee_ut_selection"] = {"deselected": self.deselected}
            return
        owners = Counter(wave["path"] for row in self.cases.values() for wave in row["waveforms"])
        instances = Counter(dut['instance'] for row in self.cases.values() for dut in row['native_duts'])
        for row in self.cases.values():
            row["status"] = case_status(row["phases"])
            retained = []
            packages = Counter(identity.get('package') for identity in row['native_duts'] if identity.get('package'))
            ambiguous = {package for package, count in packages.items() if count > 1}
            for package in sorted(ambiguous):
                row['waveform_errors'].append(
                    f"{package}: Multiple same-package DUT instances make waveform-to-failure attribution ambiguous; "
                    "preserve the CASE without waveform evidence and rerun with one instance per case.")
            for wave in row["waveforms"]:
                path = Path(self.config.rootpath) / wave["path"]
                identity = wave['native_dut']
                if identity.get('package') in ambiguous:
                    row['waveform_errors'].append(
                        f"{identity.get('instance')}: waveform withheld because this CASE used multiple instances from one package.")
                elif owners[wave['path']] > 1 or instances[identity['instance']] > 1:
                    row["waveform_errors"].append(
                        f"{identity.get('instance')}: waveform ownership is ambiguous because cases shared a DUT instance. "
                        "Create and reset a separate DUT in each test's fixture.")
                elif path.is_file() and path.stat().st_size:
                    retained.append(wave)
                else:
                    row["waveform_errors"].append(f"{wave['native_dut']['instance']}: Native DUT produced no waveform; check trace build and registration before simulation")
            row["waveforms"] = retained
        collection = self.collection or []
        if len(collection) != len(set(collection)):
            self.errors.append("Duplicate node IDs in collection")
        if not self.config.option.collectonly and set(collection) != set(self.cases):
            self.errors.append("Executed nodes differ from collection")
        write_json(Path(self.config.getoption("toffee_ut_cases")), {
            "schema_version": 1, "rootdir": str(self.config.rootpath),
            "collection": collection, "cases": self.cases,
            "counts": dict(Counter(row["status"] for row in self.cases.values())),
            "errors": self.errors, "exitstatus": int(session.exitstatus),
            "collect_only": self.config.option.collectonly, "deselected": self.deselected,
            "requested_seed": self.config.getoption("toffee_ut_seed"),
        })
