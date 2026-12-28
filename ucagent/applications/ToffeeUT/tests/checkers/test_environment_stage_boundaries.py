"""Exercise the independent DUT, fixture, environment, API, model and review stage checks."""

from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from toffee_ut.checkers.rules import environment as checks
from toffee_ut.checkers.project_audit import StageCheckContext


def _make_ctx(tmp_path, *, phase, environment="env.py", tests=("tests",)):
    """Build a registered schema-2 project without initializing or executing a DUT."""
    workspace = tmp_path
    root = workspace / "ut_project"
    for relative in ("docs/spec/design", "docs/spec/verification", "results", "docs/reviews", "dut/Block", *tests):
        (root / relative).mkdir(parents=True, exist_ok=True)
    (workspace / "inputs").mkdir()
    (workspace / "inputs/interface.md").write_text("# Independent interface\n")
    (root / "pytest.ini").write_text("[pytest]\nmarkers =\n    scenario: contract IDs\n")
    (root / "conftest.py").write_text('"""Root fixture registration."""\n')
    (root / "workspace.json").write_text(json.dumps({
        "schema": 2, "fixtures": "conftest.py",
        "duts": {"Block": {"testbench": "block", "environment": environment, "tests": list(tests),
                            "design_spec": "docs/spec/design/Block.md",
                            "verification_spec": "docs/spec/verification/Block.md"}}}))
    return StageCheckContext(workspace=str(workspace), project="ut_project", dut="Block",
                             phase=phase, seed=7)


def _write(ctx, relative, text):
    """Write one maintained source or contract file below the temporary project."""
    path = ctx.root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _assert_ok(result, phase):
    """Every phase returns one complete successful dictionary for its own phase."""
    assert isinstance(result, dict) and result["ok"] is True and result["phase"] == phase


def _assert_failure(result, phase, code=None):
    """Every failed phase returns bounded, actionable diagnostics."""
    assert isinstance(result, dict) and result["ok"] is False and result["phase"] == phase
    assert result["error_code"] and result["error"] and result["next_action"]
    if code is not None:
        assert result["error_code"] == code


def _dut_fixture(body, *, decorator="pytest.fixture", extra=""):
    """Render a root conftest with one explicitly shaped DUT fixture."""
    return (f'"""Root fixture registration."""\nimport pytest\n{extra}\n'
            f"@{decorator}\ndef native_dut(request, toffee_register_dut):\n{body}\n")


def _pytest_env():
    """Run a child pytest against this source tree with plugin autoload disabled."""
    env = {key: value for key, value in os.environ.items() if key not in {"PYTEST_ADDOPTS", "PYTEST_PLUGINS"}}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    import toffee_ut
    source = str(Path(toffee_ut.__file__).resolve().parent.parent)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = source if not existing else source + os.pathsep + existing
    return env


def test_wrapper_requires_a_real_export(tmp_path):
    """The package gate reads actual exports, not a documentation-only mention."""
    ctx = _make_ctx(tmp_path, phase="wrapper")
    _write(ctx, "dut/Block/__init__.py", '"""Native wrapper."""\nfrom .impl import DUTBlock\n')
    result = checks.wrapper(ctx)
    _assert_ok(result, "wrapper")
    assert result["build_evidence"]["credit"] == "receipt-free-adoption"
    assert result["export"] == "DUTBlock"

    _write(ctx, "dut/Block/__init__.py", '"""DUTBlock is mentioned only in documentation."""\n')
    result = checks.wrapper(ctx)
    _assert_failure(result, "wrapper", "UT_WRAPPER_EXPORT_MISSING")
    assert result["expected"] == "DUTBlock"


def test_wrapper_requires_declared_build_evidence_for_a_registered_recipe(tmp_path):
    """A registered recipe cannot borrow receipt-free adoption credit."""
    ctx = _make_ctx(tmp_path, phase="wrapper")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    result = checks.wrapper(replace(ctx, build_options={"source_file": "inputs/Block.sv"}))
    _assert_failure(result, "wrapper", "UT_WRAPPER_BUILD_EVIDENCE")


def test_fixture_recognizes_aliases_and_explicit_pytest_plugins(tmp_path):
    """A legal yield fixture and an explicit plugin module both register the DUT."""
    ctx = _make_ctx(tmp_path, phase="fixture")
    body = ("    dut = make_dut()\n"
            "    try:\n"
            "        toffee_register_dut(dut)\n"
            "        yield dut\n"
            "    finally:\n"
            "        dut.Finish()\n")
    _write(ctx, "conftest.py", _dut_fixture(body, decorator="pt.fixture", extra="import pytest as pt"))
    result = checks.fixture(ctx)
    _assert_ok(result, "fixture")
    assert result["fixture"] == "native_dut"

    _write(ctx, "conftest.py", '"""Root fixture registration."""\npytest_plugins = ["helpers.fixtures"]\n')
    _write(ctx, "helpers/fixtures.py", 'import pytest\n\n' + _dut_fixture(body).split("import pytest\n", 1)[1])
    result = checks.fixture(ctx)
    _assert_ok(result, "fixture")
    assert result["artifact"].endswith("helpers/fixtures.py")

    _write(ctx, "conftest.py", _dut_fixture("    pass\n"))
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_EMPTY")


def test_fixture_accepts_a_plain_existing_fixture(tmp_path):
    """Do not invent seed, scope or cleanup-placement constraints for an existing fixture."""
    ctx = _make_ctx(tmp_path, phase="fixture")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture\ndef native_dut():\n    return make_dut()\n')
    result = checks.fixture(ctx)
    _assert_ok(result, "fixture")
    assert result["fixture"] == "native_dut"


def test_fixture_uses_the_public_name_and_only_the_fixture_scope(tmp_path):
    """pytest's name= is the public name; nested definitions and look-alike decorators are not fixtures."""
    ctx = _make_ctx(tmp_path, phase="fixture")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture(name="native_dut")\ndef open_chip():\n'
                                '    return object()\n')
    result = checks.fixture(ctx)
    _assert_ok(result, "fixture")
    assert result["fixture"] == "native_dut"
    assert result["evidence"] == "declaration" and result["cleanup"] == "unverified"

    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture(name="native_dut")\ndef open_chip():\n'
                                '    def nested():\n        return object()\n'
                                '    return None\n')
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_NO_INSTANCE")

    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture(name="native_dut")\ndef open_chip():\n'
                                '    class Nested:\n        def value(self):\n            return object()\n'
                                '    return None\n')
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_NO_INSTANCE")

    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture(name="native_dut")\ndef open_chip():\n'
                                '    factory = lambda: object()\n'
                                '    return None\n')
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_NO_INSTANCE")

    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                'def register():\n'
                                '    @pytest.fixture\n'
                                '    def native_dut():\n'
                                '        return object()\n')
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_DUT_MISSING")

    _write(ctx, "conftest.py", '"""Root fixture registration."""\nfrom pytest_like import fixture\n\n'
                                '@fixture\ndef native_dut():\n    return object()\n')
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_DUT_MISSING")

    _write(ctx, "conftest.py", '"""Root fixture registration."""\n\n'
                                'def fixture(value):\n    return value\n\n'
                                '@fixture\ndef native_dut():\n    return object()\n')
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_DUT_MISSING")


def test_fixture_registers_only_imported_or_plugin_declared_fixtures(tmp_path):
    """Importing a helper module does not register fixtures that were not imported."""
    ctx = _make_ctx(tmp_path, phase="fixture")
    _write(ctx, "helpers/support.py", 'import pytest\n\n'
                                      '@pytest.fixture\ndef native_dut():\n    return object()\n\n'
                                      'def make_value():\n    return object()\n')
    _write(ctx, "conftest.py", '"""Root fixture registration."""\n'
                                'from helpers.support import make_value\n')
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_DUT_MISSING")

    _write(ctx, "helpers/fixtures.py", 'import pytest\n\n'
                                        '@pytest.fixture\ndef native_dut():\n    return object()\n')
    _write(ctx, "conftest.py", '"""Root fixture registration."""\n'
                                'from helpers.fixtures import native_dut\n')
    result = checks.fixture(ctx)
    _assert_ok(result, "fixture")
    assert result["fixture"] == "native_dut" and result["artifact"].endswith("helpers/fixtures.py")


_CLEANUP_FORMS = (
    ('    chip = make_chip()\n'
     '    try:\n'
     '        yield chip\n'
     '    finally:\n'
     '        chip.Finish()\n'),
    ('    chip = make_chip()\n'
     '    request.addfinalizer(chip.Finish)\n'
     '    return chip\n'),
    ('    chip = make_chip()\n'
     '    with ExitStack() as scope:\n'
     '        scope.callback(chip.Finish)\n'
     '        yield chip\n'),
    ('    chip = make_chip()\n'
     '    yield chip\n'),
)


def test_fixture_declaration_covers_legal_teardown_forms_without_claiming_cleanup(tmp_path):
    """Yield, addfinalizer, context manager and omitted cleanup declare a value only."""
    ctx = _make_ctx(tmp_path, phase="fixture")
    for body in _CLEANUP_FORMS:
        _write(ctx, "conftest.py", _dut_fixture(body, extra="from contextlib import ExitStack"))
        result = checks.fixture(ctx)
        _assert_ok(result, "fixture")
        assert result["evidence"] == "declaration"
        assert result["cleanup"] == "unverified"
        assert result["not_checked"]
        assert "released" not in json.dumps(result)


# One DUT instance records Finish calls independently of pytest's own outcome.
_CLEANUP_PROBE_CONFTEST = '''"""Controlled cleanup probe for four legal declaration forms."""
import json
from contextlib import ExitStack
from pathlib import Path

import pytest


class ProbeDUT:
    """Record Finish calls on one observable instance."""

    def __init__(self):
        self.finish_calls = 0

    def SetCoverage(self, path):
        pass

    def GetCovMetrics(self):
        return False

    def GetXClock(self):
        return None

    def Finish(self):
        self.finish_calls += 1


INSTANCES = {}


@pytest.fixture
def native_dut_finally(request):
    dut = ProbeDUT()
    INSTANCES[request.node.nodeid] = dut
    try:
        yield dut
    finally:
        dut.Finish()


@pytest.fixture
def native_dut_finalizer(request):
    dut = ProbeDUT()
    INSTANCES[request.node.nodeid] = dut
    request.addfinalizer(dut.Finish)
    return dut


@pytest.fixture
def native_dut_context(request):
    dut = ProbeDUT()
    INSTANCES[request.node.nodeid] = dut
    with ExitStack() as scope:
        scope.callback(dut.Finish)
        yield dut


@pytest.fixture
def native_dut_omitted(request):
    dut = ProbeDUT()
    INSTANCES[request.node.nodeid] = dut
    yield dut


def pytest_sessionfinish(session, exitstatus):
    Path("results").mkdir(exist_ok=True)
    Path("results/finish.json").write_text(json.dumps(
        {nodeid: dut.finish_calls for nodeid, dut in INSTANCES.items()}))
'''


def test_passed_teardown_does_not_prove_the_dut_was_released(tmp_path):
    """Four declaration forms on normal and failing bodies: teardown passes, Finish counts 1/1/1/0."""
    ctx = _make_ctx(tmp_path, phase="fixture")
    conftest = ctx.root / "conftest.py"
    conftest.write_text(_CLEANUP_PROBE_CONFTEST)
    declaration = checks.fixture(ctx)
    _assert_ok(declaration, "fixture")
    assert declaration["evidence"] == "declaration" and declaration["cleanup"] == "unverified"

    test = ctx.root / "tests/test_cleanup.py"
    test.write_text('''"""Exercise the declared teardown form without changing the case verdict."""
import pytest


@pytest.mark.parametrize("form", ["finally", "finalizer", "context", "omitted"])
@pytest.mark.parametrize("interrupted", [False, True], ids=["normal", "body-failure"])
def test_cleanup(request, form, interrupted):
    dut = request.getfixturevalue("native_dut_" + form)
    assert dut is not None
    if interrupted:
        raise AssertionError("body failure after the fixture handed over the DUT")
''')
    destination = ctx.root / "cases.json"
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "toffee_ut.pytest_plugin", "-p", "no:cacheprovider",
         f"--toffee-ut-cases={destination}", str(test)],
        cwd=ctx.root, env=_pytest_env(), capture_output=True, text=True, timeout=120)
    assert completed.returncode == 1, completed.stdout + completed.stderr
    cases = json.loads(destination.read_text())["cases"]
    observed = json.loads((ctx.root / "results/finish.json").read_text())
    counts = {"finally": 1, "finalizer": 1, "context": 1, "omitted": 0}
    assert len(cases) == len(observed) == 8
    for nodeid, case in cases.items():
        form = next(name for name in counts if name in nodeid)
        assert case["phases"]["teardown"]["outcome"] == "passed", nodeid
        assert case["status"] == ("FAIL" if "body-failure" in nodeid else "PASS"), nodeid
        assert observed[nodeid] == counts[form], nodeid


def test_wrapper_integration_requires_the_fixture_to_reference_the_package(tmp_path):
    """The parent gate checks a meaningful package/fixture association."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", _dut_fixture(
        "    dut = DUTBlock()\n"
        "    try:\n"
        "        toffee_register_dut(dut)\n"
        "        yield dut\n"
        "    finally:\n"
        "        dut.Finish()\n", extra="from ut_project.dut.Block import DUTBlock"))
    result = checks.wrapper_integration(ctx)
    _assert_ok(result, "wrapper_integration")
    assert result["export"] == "DUTBlock" and result["association"] == "fixture"
    assert "build_evidence" not in result

    _write(ctx, "conftest.py", _dut_fixture(
        "    dut = object()\n"
        "    try:\n"
        "        toffee_register_dut(dut)\n"
        "        yield dut\n"
        "    finally:\n"
        "        dut.Finish()\n"))
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")


_OPAQUE_FIXTURE = ('    dut = object()\n'
                   '    try:\n'
                   '        toffee_register_dut(dut)\n'
                   '        yield dut\n'
                   '    finally:\n'
                   '        dut.Finish()\n')


def test_fixture_rejects_unreachable_returns_and_shadowed_imports(tmp_path):
    """Constant-false branches and rebinding a pytest import do not create a fixture declaration."""
    ctx = _make_ctx(tmp_path, phase="fixture")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture\ndef native_dut():\n'
                                '    if False:\n'
                                '        return object()\n')
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_NO_INSTANCE")

    _write(ctx, "conftest.py", '"""Root fixture registration."""\nfrom pytest import fixture\n'
                                'fixture = lambda function: function\n\n'
                                '@fixture\ndef native_dut():\n    return object()\n')
    _assert_failure(checks.fixture(ctx), "fixture", "UT_FIXTURE_DUT_MISSING")


def test_wrapper_integration_scoped_definition_is_not_interchangeable(tmp_path, monkeypatch):
    """A same-named fixture defined in another module cannot lend its recorded native identity."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", _dut_fixture(_OPAQUE_FIXTURE))
    source = str((ctx.root / "dut/Block/__init__.py").resolve())
    checked = {"record": {}, "manifest": {"artifacts": [
        {"kind": "native", "build": {"name": "DUTBlock", "files": {source: "sha"}}}]}}
    definition = [{"source": str((ctx.root / "conftest.py").resolve()), "name": "other_fixture"}]
    monkeypatch.setattr("toffee_ut.simulation.pytest_runner.current_case_runs", lambda *args, **kwargs: [
        (checked, {"test_x.py::test_value": {
            "fixture_native": {"native_dut": [{"class": "DUTBlock", "source": source}]},
            "fixture_definitions": {"native_dut": definition}}})])
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration",
                    "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_ignores_constant_false_return_paths(tmp_path):
    """A return inside `if False` or `while False` is not a reachable DUT association."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    for branch in ("if False:", "while False:"):
        _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n'
                                    'from ut_project.dut.Block import DUTBlock\n\n'
                                    '@pytest.fixture\ndef native_dut():\n'
                                    f'    {branch}\n'
                                    '        return DUTBlock()\n'
                                    '    return object()\n')
        _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration",
                        "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_ignores_unrelated_export_text(tmp_path):
    """A docstring in another source cannot associate an opaque selected fixture."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", _dut_fixture(_OPAQUE_FIXTURE))
    _write(ctx, "env.py", '"""DUTBlock appears only in this unrelated docstring."""\nvalue = 1\n')
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_ignores_unused_imports(tmp_path):
    """An unused import in another source cannot associate an opaque selected fixture."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", _dut_fixture(_OPAQUE_FIXTURE))
    _write(ctx, "env.py", 'from ut_project.dut.Block import DUTBlock\nvalue = 1\n')
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_follows_traceable_local_factories(tmp_path):
    """Only an exact local factory or fixture dependency earns association."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n'
                                'from ut_project.dut.Block import DUTBlock\n\n'
                                'def make_dut():\n'
                                '    return DUTBlock()\n\n'
                                '@pytest.fixture\n'
                                'def native_dut():\n'
                                '    return make_dut()\n')
    _assert_ok(checks.wrapper_integration(ctx), "wrapper_integration")

    _write(ctx, "conftest.py", '"""Root fixture registration."""\n'
                                'from importlib import import_module\nimport pytest\n\n'
                                '@pytest.fixture\n'
                                'def native_dut():\n'
                                '    name = "Block"\n'
                                '    dut_class = getattr(import_module("ut_project.dut.Block"), f"DUT{name}")\n'
                                '    return dut_class()\n')
    _assert_ok(checks.wrapper_integration(ctx), "wrapper_integration")


@pytest.mark.parametrize('registration', [
    'from ut_project.helpers import chip as native_dut',
    'pytest_plugins = ["ut_project.helpers.provider"]',
])
def test_wrapper_integration_resolves_project_qualified_providers(tmp_path, registration):
    """Follow re-exported fixtures and a module-qualified factory without importing project code."""
    ctx = _make_ctx(tmp_path, phase='wrapper_integration')
    _write(ctx, '__init__.py', '')
    _write(ctx, 'dut/Block/__init__.py', 'from .impl import DUTBlock\n')
    _write(ctx, 'conftest.py', registration + '\n')
    _write(ctx, 'helpers/__init__.py', 'from .provider import chip\n')
    decorator = 'pytest.fixture(name="native_dut")' if 'pytest_plugins' in registration else 'pytest.fixture'
    _write(ctx, 'helpers/provider.py', f'import pytest\nimport ut_project.factory as factory\n@{decorator}\n'
           'def chip():\n    return factory.make()\n')
    _write(ctx, 'factory.py', 'def make():\n    from .dut.Block import DUTBlock as Selected\n    return Selected()\n')
    _assert_ok(checks.fixture(replace(ctx, phase='fixture')), 'fixture')
    _assert_ok(checks.wrapper_integration(ctx), 'wrapper_integration')
    _write(ctx, 'factory.py', 'def make():\n    return object()\n')
    _assert_failure(checks.wrapper_integration(ctx), 'wrapper_integration', 'UT_WRAPPER_FIXTURE_UNASSOCIATED')


@pytest.mark.parametrize('body', [
    'DUTBlock = object\n    return DUTBlock()',
    'return make(object())',
    'return make(chip=object())',
    'return getattr("ut_project.dut.Block", "DUTBlock")()',
    'return getattr(fake.import_module("ut_project.dut.Block"), "DUTBlock")()',
])
def test_wrapper_integration_rejects_false_factory_associations(tmp_path, body):
    """A shadowed class or a factory argument bearing a fixture name is not the selected DUT."""
    ctx = _make_ctx(tmp_path, phase='wrapper_integration')
    _write(ctx, 'dut/Block/__init__.py', 'from .impl import DUTBlock\n')
    _write(ctx, 'conftest.py', 'import pytest\nfrom dut.Block import DUTBlock\n'
           '@pytest.fixture\ndef chip(): return DUTBlock()\ndef make(chip): return chip\n'
           f'@pytest.fixture\ndef native_dut():\n    {body}\n')
    _assert_failure(checks.wrapper_integration(ctx), 'wrapper_integration', 'UT_WRAPPER_FIXTURE_UNASSOCIATED')


def test_wrapper_integration_rejects_same_name_stand_ins(tmp_path):
    """A local class, foreign import or foreign module attribute is not the selected package."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    bodies = [
        'class DUTBlock:\n    pass\n\n@pytest.fixture\ndef native_dut():\n    return DUTBlock()\n',
        'from other import DUTBlock\n\n@pytest.fixture\ndef native_dut():\n    return DUTBlock()\n',
        'import other as fake\n\n@pytest.fixture\ndef native_dut():\n    return fake.DUTBlock()\n',
    ]
    for body in bodies:
        _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n' + body)
        _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_rejects_bare_factory_without_selected_import(tmp_path):
    """A same-module factory is legal only when it imports from the selected package."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                'def make_dut():\n    return DUTBlock()\n\n'
                                '@pytest.fixture\ndef native_dut():\n    return make_dut()\n')
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_terminates_on_recursive_factory(tmp_path):
    """A recursive local factory must fail association without recursing forever."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                'def make_dut():\n    return make_dut()\n\n'
                                '@pytest.fixture\ndef native_dut():\n    return make_dut()\n')
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_rejects_rebinding_the_dut_to_another_object(tmp_path):
    """The final simple binding must construct the selected class; an old binding is not cumulative."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n'
                                'from dut.Block import DUTBlock\n\n'
                                '@pytest.fixture\ndef native_dut():\n'
                                '    dut = DUTBlock()\n'
                                '    dut = object()\n'
                                '    return dut\n')
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_follows_reachable_bindings_only(tmp_path):
    """Unreachable rebinding and exclusive branches cannot lend class credit to an object."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")

    def render(body):
        return ('"""Root fixture registration."""\nimport pytest\n'
                'from ut_project.dut.Block import DUTBlock\n\n'
                '@pytest.fixture\ndef native_dut(flag=None):\n' + body)

    # An unreachable later class assignment cannot reverse the returned object.
    _write(ctx, "conftest.py", render(
        '    dut = object()\n'
        '    return dut\n'
        '    dut = DUTBlock()\n'))
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration",
                    "UT_WRAPPER_FIXTURE_UNASSOCIATED")

    # Mutually exclusive bindings never agree that the returned name is the class.
    _write(ctx, "conftest.py", render(
        '    if flag:\n'
        '        dut = DUTBlock()\n'
        '    else:\n'
        '        dut = object()\n'
        '    return dut\n'))
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration",
                    "UT_WRAPPER_FIXTURE_UNASSOCIATED")

    _write(ctx, "conftest.py", render(
        '    if flag:\n'
        '        dut = object()\n'
        '    else:\n'
        '        dut = DUTBlock()\n'
        '    return dut\n'))
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration",
                    "UT_WRAPPER_FIXTURE_UNASSOCIATED")

    # Unreachable code after a real class return cannot revoke it.
    _write(ctx, "conftest.py", render(
        '    dut = DUTBlock()\n'
        '    return dut\n'
        '    dut = object()\n'))
    _assert_ok(checks.wrapper_integration(ctx), "wrapper_integration")

    # A direct class construction on one real return path is still association.
    _write(ctx, "conftest.py", render(
        '    if flag:\n'
        '        return DUTBlock()\n'
        '    return object()\n'))
    _assert_ok(checks.wrapper_integration(ctx), "wrapper_integration")


def test_wrapper_integration_merges_loop_and_exception_paths(tmp_path):
    """Only a binding supported on each merged path may identify the returned name as this DUT."""
    ctx = _make_ctx(tmp_path, phase='wrapper_integration')
    _write(ctx, 'dut/Block/__init__.py', 'from .impl import DUTBlock\n')
    for body, expected in (
        ('    for item in getattr(request, "param", ()):\n        chip = DUTBlock()\n    return chip\n', False),
        ('    chip = DUTBlock()\n    for item in getattr(request, "param", ()):\n        chip = DUTBlock()\n    return chip\n', True),
        ('    try:\n        chip = DUTBlock()\n    except ValueError:\n        chip = object()\n    return chip\n', False),
        ('    try:\n        chip = DUTBlock()\n    except ValueError:\n        chip = DUTBlock()\n    return chip\n', True),
    ):
        _write(ctx, 'conftest.py', _dut_fixture(body, extra='from dut.Block import DUTBlock'))
        result = ctx.check()
        if expected:
            assert result['ok'] and result['association'] == 'fixture', body
        else:
            _assert_failure(result, 'wrapper_integration', 'UT_WRAPPER_FIXTURE_UNASSOCIATED')


def test_wrapper_integration_rejects_mention_without_returning_the_export(tmp_path):
    """Calling the selected class without returning it is not a fixture/package association."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n'
                                'from ut_project.dut.Block import DUTBlock\n\n'
                                '@pytest.fixture\ndef native_dut():\n    DUTBlock()\n    return object()\n')
    declared = checks.fixture(replace(ctx, phase="fixture"))
    assert declared["ok"] and declared["evidence"] == "declaration"
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_getattr_requires_selected_module(tmp_path):
    """A getattr class lookup from another module is not the selected package."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\n'
                                'from importlib import import_module\nimport pytest\n\n'
                                '@pytest.fixture\ndef native_dut():\n'
                                '    return getattr(import_module("other"), "DUTBlock")()\n')
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")


def test_wrapper_integration_recorded_native_requires_fixture_owned_package_identity(tmp_path, monkeypatch):
    """A recorded case needs the selected fixture, package source and manifest build together."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", _dut_fixture(_OPAQUE_FIXTURE))
    source = str((ctx.root / "dut/Block/__init__.py").resolve())
    outside = ctx.root / "other/dut/Block/__init__.py"
    outside.parent.mkdir(parents=True)
    outside.write_text("from .impl import DUTBlock\n")
    outside = str(outside.resolve())
    build = {"name": "DUTBlock", "build_id": "unit", "files": {source: "sha"}}
    checked = {"record": {}, "manifest": {"artifacts": [{"kind": "native", "build": build}]}}
    definition = [{"source": str((ctx.root / "conftest.py").resolve()), "name": "native_dut"}]

    def case(**fields):
        return {"test_x.py::test_value": {
            "fixture_definitions": {"native_dut": definition}, **fields}}

    # Bare native_duts without fixture provenance is not enough for the recorded fallback.
    monkeypatch.setattr("toffee_ut.simulation.pytest_runner.current_case_runs", lambda *args, **kwargs: [
        (checked, case(native_duts=[{"class": "DUTBlock", "source": source}]))])
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration",
                    "UT_WRAPPER_FIXTURE_UNASSOCIATED")

    # A different fixture owning the same class does not associate the selected fixture.
    monkeypatch.setattr("toffee_ut.simulation.pytest_runner.current_case_runs", lambda *args, **kwargs: [
        (checked, case(fixture_native={"env": [{"class": "DUTBlock", "source": source}]}))])
    failure = checks.wrapper_integration(ctx)
    _assert_failure(failure, "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")
    assert "native_dut" in failure["error"]

    # A same-class package outside the selected dut/Block source path is rejected even
    # when its source is in the manifest build files.
    outside_build = {"name": "DUTBlock", "build_id": "outside", "files": {outside: "sha"}}
    monkeypatch.setattr("toffee_ut.simulation.pytest_runner.current_case_runs", lambda *args, **kwargs: [
        ({"manifest": {"artifacts": [{"kind": "native", "build": outside_build}]}},
         case(fixture_native={"native_dut": [{"class": "DUTBlock", "source": outside}]}))])
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration",
                    "UT_WRAPPER_FIXTURE_UNASSOCIATED")

    # A manifest build with another class name is rejected even for the right source.
    other_build = {"name": "DUTOther", "build_id": "other", "files": {source: "sha"}}
    monkeypatch.setattr("toffee_ut.simulation.pytest_runner.current_case_runs", lambda *args, **kwargs: [
        ({"manifest": {"artifacts": [{"kind": "native", "build": other_build}]}},
         case(fixture_native={"native_dut": [{"class": "DUTBlock", "source": source}]}))])
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")

    monkeypatch.setattr("toffee_ut.simulation.pytest_runner.current_case_runs", lambda *args, **kwargs: [
        (checked, case(fixture_native={"native_dut": [{"class": "DUTBlock", "source": source}]}))])
    result = checks.wrapper_integration(ctx)
    _assert_ok(result, "wrapper_integration")
    assert result["association"] == "recorded-native"


def test_wrapper_integration_unresolved_fstring_uses_recorded_evidence(tmp_path, monkeypatch):
    """A dynamic import path is not static evidence until it resolves to an exact module."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\n'
                                'from importlib import import_module\nimport pytest\n\n'
                                '@pytest.fixture\ndef native_dut():\n'
                                '    dut_name = object()\n'
                                '    dut_class = getattr(import_module(f"ut_project.dut.{dut_name}"), f"DUT{dut_name}")\n'
                                '    return dut_class()\n')
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration", "UT_WRAPPER_FIXTURE_UNASSOCIATED")

    source = str((ctx.root / "dut/Block/__init__.py").resolve())
    checked = {"record": {}, "manifest": {"artifacts": [
        {"kind": "native", "build": {"name": "DUTBlock", "build_id": "unit", "files": {source: "sha"}}}]}}
    definition = [{"source": str((ctx.root / "conftest.py").resolve()), "name": "native_dut"}]
    monkeypatch.setattr("toffee_ut.simulation.pytest_runner.current_case_runs", lambda *args, **kwargs: [
        (checked, {"test_x.py::test_value": {
            "fixture_native": {"native_dut": [{"class": "DUTBlock", "source": source}]},
            "fixture_definitions": {"native_dut": definition}}})])
    _assert_ok(checks.wrapper_integration(ctx), "wrapper_integration")


def test_real_pytest_entry_records_fixture_owned_native_identity(tmp_path):
    """An aliased fixture's definition and its returned DUT have different names and sources."""
    conftest = tmp_path / "conftest.py"
    module = tmp_path / "native_stub.py"
    module.write_text('''"""Synthetic native fixture without simulation."""
class FakeDUT:
    def SetCoverage(self, path): pass
    def GetCovMetrics(self): return False
    def GetXClock(self): return None
    def Finish(self): pass
''')
    conftest.write_text('''import pytest
from native_stub import FakeDUT

@pytest.fixture(name="native_dut")
def open_chip():
    return FakeDUT()
''')
    test = tmp_path / "test_value.py"
    test.write_text('"""Use the synthetic fixture only."""\n\n\ndef test_value(native_dut):\n    assert native_dut is not None\n')
    destination = tmp_path / "cases.json"
    env = _pytest_env()
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "toffee_ut.pytest_plugin", "-p", "no:cacheprovider",
         f"--toffee-ut-cases={destination}", str(test)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(destination.read_text())
    case = next(iter(data["cases"].values()))
    identity = case["fixture_native"]["native_dut"][0]
    assert identity["class"] == "FakeDUT"
    assert Path(identity["source"]) == module
    assert any(identity.items() <= registered.items() for registered in case["native_duts"])
    definition = case["fixture_definitions"]["native_dut"][0]
    assert definition["name"] == "open_chip" and Path(definition["source"]) == conftest


def test_explicit_register_observation_does_not_assign_fixture_ownership():
    """A bare native observation proves the node without attributing it to another fixture."""
    from types import SimpleNamespace

    from toffee_ut.pytest_plugin import CaseEvidence

    class FakeDUT:
        """Minimal native-shaped object for the observation boundary."""

        def SetCoverage(self, path):
            """Accept a synthetic coverage path."""

        def GetCovMetrics(self):
            """Report no native metrics."""
            return False

        def GetXClock(self):
            """Provide no synthetic clock."""
            return None

        def Finish(self):
            """Accept the synthetic shutdown."""

    config = SimpleNamespace(option=SimpleNamespace(numprocesses=0, collectonly=False),
                             getoption=lambda name: False if name == "toffee_ut_waveforms" else None)
    collector = CaseEvidence(config)
    item = SimpleNamespace(user_properties=[])
    dut = FakeDUT()
    collector.observe_native(item, dut)
    assert any(key == "toffee_ut_native_dut" for key, _ in item.user_properties)
    assert not any(key == "toffee_ut_fixture_native" for key, _ in item.user_properties)
    collector.observe_native(item, dut, fixture="native_dut")
    owned = [value for key, value in item.user_properties if key == "toffee_ut_fixture_native"]
    assert owned and owned[0]["fixture"] == "native_dut"


def test_wrapper_integration_does_not_rerun_child_export_or_receipt_rules(tmp_path):
    """The parent gate does not repeat wrapper export or build-receipt acceptance."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _write(ctx, "dut/Block/__init__.py", '"""Package exists but does not declare the export here."""\n')
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                'from ut_project.dut.Block import DUTBlock\n\n'
                                '@pytest.fixture\ndef native_dut():\n    return DUTBlock()\n')
    result = checks.wrapper_integration(replace(ctx, build_options={"source_file": "inputs/Block.sv"}))
    _assert_ok(result, "wrapper_integration")
    assert result["association"] == "fixture" and "build_evidence" not in result
    _assert_failure(checks.wrapper(replace(ctx, phase="wrapper", build_options={"source_file": "inputs/Block.sv"})),
                    "wrapper", "UT_WRAPPER_EXPORT_MISSING")


def test_wrapper_integration_reports_prerequisites_without_child_gates(tmp_path):
    """Missing package or fixture is an integration prerequisite, not a child receipt/body verdict."""
    ctx = _make_ctx(tmp_path, phase="wrapper_integration")
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration",
                    "UT_WRAPPER_INTEGRATION_PACKAGE_MISSING")
    _write(ctx, "dut/Block/__init__.py", "from .impl import DUTBlock\n")
    _assert_failure(checks.wrapper_integration(ctx), "wrapper_integration",
                    "UT_WRAPPER_INTEGRATION_FIXTURE_MISSING")


def test_fixed_width_conflict_prompts_review_without_rejecting_other_configurations(tmp_path):
    """Static differences warrant a control, but multiple legitimate configurations can coexist."""
    ctx = _make_ctx(tmp_path, phase='bundle')
    base = 'from toffee import Bundle\nports = Bundle(payload=dut.payload)\nSPEC_WIDTHS = {"payload": 16}\n'
    _write(ctx, 'env.py', base + 'EXPORT_BITS: dict = {"payload": 15}\n')
    result = checks.bundle(ctx)
    assert result['ok'] and result['width_review'] == [
        {'artifact': 'env.py', 'field': 'payload', 'declarations': [
            {'table': 'SPEC_WIDTHS', 'line': 3, 'width': 16}, {'table': 'EXPORT_BITS', 'line': 4, 'width': 15}]}]
    assert 'guide_doc/ut_environment.md' in result['next_action']
    _write(ctx, 'env.py', base + 'EXPORT_BITS = {"payload": ports.sample()["payload"].width}\n')
    assert 'width_review' not in checks.bundle(ctx)
    _write(ctx, 'env.py', base + 'OTHER_WIDTHS = {"payload": 16}\nCOUNTS = {"payload": 15}\n')
    assert 'width_review' not in checks.bundle(ctx)


def test_bundle_accepts_import_aliases_and_rejects_empty_bindings(tmp_path):
    """Bundle recognition follows imports and requires at least one declared field."""
    ctx = _make_ctx(tmp_path, phase="bundle")
    _write(ctx, "env.py", '"""Environment."""\nfrom toffee import Bundle as Ports\n\n'
                          'class EnvBundle(Ports):\n'
                          '    def __init__(self, dut):\n'
                          '        super().__init__(a=dut.a, b=dut.b)\n')
    result = checks.bundle(ctx)
    _assert_ok(result, "bundle")
    assert result["binding"] == "subclass"

    _write(ctx, "env.py", 'from toffee import Bundle as Ports\ninputs = Ports.bind(dut, {"lhs": "a"})\n')
    _assert_ok(checks.bundle(ctx), "bundle")
    _write(ctx, "env.py", 'import toffee as t\ninputs = t.Bundle.bind(root=dut, schema={"lhs": "a"})\n')
    _assert_ok(checks.bundle(ctx), "bundle")
    _write(ctx, "env.py", 'from other import Bundle\ninputs = Bundle.bind(dut, {"lhs": "a"})\n')
    _assert_failure(checks.bundle(ctx), "bundle", "UT_BUNDLE_MISSING")

    _write(ctx, "env.py", '"""Environment."""\nfrom toffee import Bundle\nports = Bundle()\n')
    _assert_failure(checks.bundle(ctx), "bundle", "UT_BUNDLE_EMPTY")

    _write(ctx, "env.py", '"""Environment without a Bundle."""\nvalue = 1\n')
    _assert_failure(checks.bundle(ctx), "bundle", "UT_BUNDLE_MISSING")


@pytest.mark.parametrize('source', ['ports = Bundle({})', 'ports = Bundle(path="ports")',
                                    'ports = Bundle.bind(dut, {})', 'ports = Bundle.bind(dut, path="ports")',
                                    'ports = Bundle.bind(dut, [])', 'ports = Bundle.bind(None, {"a": "a"})',
                                    'ports = Bundle.bind(schema={"a": "a"})',
                                    'class Ports(Bundle):\n    width = 8',
                                    'class Ports(Bundle):\n    def __init__(self): super().__init__()'])
def test_bundle_requires_real_constructor_fields(tmp_path, source):
    """A label, a class attribute, or an empty mapping cannot create a live Bundle."""
    ctx = _make_ctx(tmp_path, phase='bundle')
    _write(ctx, 'env.py', 'from toffee import Bundle\n' + source + '\n')
    _assert_failure(checks.bundle(ctx), 'bundle', 'UT_BUNDLE_EMPTY')


def test_other_responsibilities_do_not_block_bundle_or_api(tmp_path):
    """A model or Mock placeholder is not an environment/API implementation failure."""
    ctx = _make_ctx(tmp_path, phase="bundle")
    _write(ctx, "env.py", 'from toffee import Bundle\n\n'
                          'class Ports(Bundle):\n'
                          '    def __init__(self, dut):\n'
                          '        super().__init__(a=dut.a)\n\n'
                          'class Env:\n'
                          '    async def offer(self, request):\n'
                          '        return request\n')
    _write(ctx, "model.py", 'raise NotImplementedError("model")\n')
    _write(ctx, "mock_producer.py", 'class MockProducer:\n    def send(self, value):\n        pass\n')
    _assert_ok(checks.bundle(ctx), "bundle")
    _assert_ok(checks.api(replace(ctx, phase="api")), "api")


@pytest.mark.parametrize('phase', ['bundle', 'environment_impl', 'api'])
def test_environment_gate_allows_not_implemented_references_and_abstract_methods(tmp_path, phase):
    """Only concrete raises should block the environment stages."""
    ctx = _make_ctx(tmp_path, phase=phase)
    _write(ctx, 'conftest.py', 'import pytest\n@pytest.fixture\ndef env():\n    yield Environment()\n')
    _write(ctx, 'env.py', '''"""NotImplementedError can be documented here."""
import abc
import builtins
from abc import abstractmethod
from toffee import Bundle, CombStable

# NotImplementedError can also be mentioned in comments.
MESSAGE = "NotImplementedError"

class DUTPorts(Bundle):
    def __init__(self, dut):
        super().__init__(data=dut.data)

class Environment(abc.ABC):
    @abstractmethod
    def transaction(self):
        raise NotImplementedError

    @abc.abstractmethod
    async def receive(self):
        if self:
            raise builtins.NotImplementedError()

    async def report(self, error):
        await CombStable()
        try:
            return isinstance(error, NotImplementedError)
        except NotImplementedError:
            raise
''')
    result = getattr(checks, phase)(ctx)
    _assert_ok(result, phase)
    if phase == 'api':
        assert result['methods'] == ['report']


@pytest.mark.parametrize('phase', ['bundle', 'environment_impl', 'api'])
def test_environment_gate_reports_not_implemented_raise(tmp_path, phase):
    """Report every concrete raise, including qualified names and constructors, in source order."""
    ctx = _make_ctx(tmp_path, phase=phase)
    _write(ctx, 'env.py', '''import builtins

def transaction():
    raise NotImplementedError
def send():
    raise NotImplementedError("msg")
def receive():
    raise builtins.NotImplementedError
def check():
    raise builtins.NotImplementedError()
''')
    result = getattr(checks, phase)(ctx)
    _assert_failure(result, phase)
    assert 'NotImplementedError' in result['error'] and 'env.py:4' in result['error']
    assert result['artifact'] == 'env.py' and result['line'] == 4
    assert result['observed']['locations'] == ['env.py:4', 'env.py:6', 'env.py:8', 'env.py:10']


def test_environment_gate_checks_nested_and_sibling_concrete_methods(tmp_path):
    """An abstract decorator applies only within its own function scope."""
    ctx = _make_ctx(tmp_path, phase='api')
    _write(ctx, 'env.py', '''from abc import abstractmethod

class Environment:
    @abstractmethod
    def transaction(self):
        def helper():
            raise NotImplementedError
        raise NotImplementedError
        class Nested:
            raise NotImplementedError

    async def receive(self):
        raise NotImplementedError
''')
    result = checks.api(ctx)
    _assert_failure(result, 'api', 'UT_API_INCOMPLETE')
    assert result['observed']['locations'] == ['env.py:7', 'env.py:10', 'env.py:13']


def test_environment_gate_sorts_and_limits_not_implemented_locations(tmp_path):
    """Order locations by path and numeric line before limiting the diagnostic."""
    ctx = _make_ctx(tmp_path, phase='api')
    _write(ctx, 'env.py', 'raise NotImplementedError\n' * 3)
    _write(ctx, 'drivers/helper.py', '\nraise NotImplementedError\n' + '\n' * 7 + 'raise NotImplementedError\n' * 3)
    result = checks.api(ctx)
    _assert_failure(result, 'api', 'UT_API_INCOMPLETE')
    assert result['error'].endswith('drivers/helper.py:2, drivers/helper.py:10, drivers/helper.py:11, '
                                    'drivers/helper.py:12, env.py:1, ... (+2 more)')


def test_environment_gate_reports_python_syntax_location(tmp_path):
    """Return a structured stage error identifying the invalid source line."""
    ctx = _make_ctx(tmp_path, phase='bundle')
    _write(ctx, 'env.py', 'import abc\ndef broken(:\n')
    result = checks.bundle(ctx)
    _assert_failure(result, 'bundle', 'UT_BUNDLE_INCOMPLETE')
    assert 'env.py:2' in result['error'] and result['line'] == 2 and result['artifact'] == 'env.py'


def test_mock_requires_real_behavior_not_a_mock_named_empty_file(tmp_path):
    """A Mock component must expose behavior; its filename or an empty shell is not enough."""
    ctx = _make_ctx(tmp_path, phase="mock")
    _write(ctx, "mock_producer.py", "class MockProducer:\n"
                                    "    def send(self, value):\n"
                                    "        self.value = value\n")
    result = checks.mock(ctx)
    _assert_ok(result, "mock")
    assert result["components"] == ["mock_producer.py::MockProducer"]

    _write(ctx, "mock_producer.py", '"""No component here."""\n')
    _write(ctx, "env.py", 'class MockProducer:\n    def send(self, value):\n        self.value = value\n')
    _assert_ok(checks.mock(ctx), "mock")

    _write(ctx, "env.py", '"""No Mock class here."""\n')
    _write(ctx, "mock_producer.py", "class MockProducer:\n"
                                    "    def send(self, value):\n"
                                    "        pass\n")
    _assert_failure(checks.mock(ctx), "mock", "UT_MOCK_MISSING")


def test_mock_fixture_requires_a_registered_value(tmp_path):
    """The Mock fixture stage checks registration and an exposed value."""
    ctx = _make_ctx(tmp_path, phase="mock_fixture")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture\ndef native_dut():\n    return make_dut()\n')
    _assert_failure(checks.mock_fixture(ctx), "mock_fixture", "UT_MOCK_FIXTURE_MISSING")

    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture\ndef mock_dut():\n    return MockProducer()\n')
    result = checks.mock_fixture(ctx)
    _assert_ok(result, "mock_fixture")
    assert result["fixture"] == "mock_dut"


def test_environment_impl_requires_an_env_fixture_and_live_interaction(tmp_path):
    """The environment gate requires an env fixture and a real interaction path."""
    ctx = _make_ctx(tmp_path, phase="environment_impl")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture\ndef native_dut():\n    return make_dut()\n')
    _write(ctx, "env.py", 'from toffee import CombStable, Execution\n\n'
                          'class Env:\n'
                          '    async def settle(self):\n'
                          '        async with Execution(self.dut):\n'
                          '            await CombStable()\n')
    _assert_failure(checks.environment_impl(ctx), "environment_impl", "UT_ENVIRONMENT_FIXTURE_MISSING")

    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture\ndef env():\n    yield Env()\n')
    _assert_ok(checks.environment_impl(ctx), "environment_impl")

    _write(ctx, "env.py", '"""Environment."""\nraise NotImplementedError("driver")\n')
    _assert_failure(checks.environment_impl(ctx), "environment_impl", "UT_ENVIRONMENT_INCOMPLETE")


@pytest.mark.parametrize('component', ['AsyncDriver', 'Agent', 'SyncMultiCycleDriver'])
def test_environment_impl_recognizes_toffee_driver_families(tmp_path, component):
    """The public driver and agent types can implement interaction without an explicit Execution."""
    ctx = _make_ctx(tmp_path, phase='environment_impl')
    _write(ctx, 'conftest.py', 'import pytest\n@pytest.fixture\ndef env(): return Env()\n')
    _write(ctx, 'env.py', f'from toffee import {component} as Drive\nclass Env(Drive):\n    def offer(self, v): self.put(v)\n')
    _assert_ok(checks.environment_impl(ctx), 'environment_impl')
    _write(ctx, 'env.py', f'from toffee import {component} as Drive\nclass Env:\n    field: Drive\n')
    _assert_failure(checks.environment_impl(ctx), 'environment_impl', 'UT_ENVIRONMENT_INTERACTION')


@pytest.mark.parametrize('phase', ['mock', 'model'])
def test_state_fields_alone_do_not_implement_a_component(tmp_path, phase):
    """Stored metadata or constructor state alone provides no stimulus or oracle."""
    ctx = _make_ctx(tmp_path, phase=phase)
    _write(ctx, phase + '.py', 'class Component:\n    width: int = 8\n    def __init__(self): self.value = 0\n')
    _assert_failure(getattr(checks, phase)(ctx), phase, f'UT_{phase.upper()}_MISSING')


def test_environment_impl_accepts_a_plain_yield_fixture(tmp_path):
    """Do not invent a teardown-shape constraint that a legal fixture may not use."""
    ctx = _make_ctx(tmp_path, phase="environment_impl")
    _write(ctx, "conftest.py", '"""Root fixture registration."""\nimport pytest\n\n'
                                '@pytest.fixture\ndef env():\n    yield Env()\n')
    _write(ctx, "env.py", 'from toffee import CombStable\n\n'
                          'class Env:\n'
                          '    async def settle(self):\n'
                          '        await CombStable()\n')
    _write(ctx, "model.py", 'raise NotImplementedError("model")\n')
    _write(ctx, "mock_producer.py", 'class MockProducer:\n    def send(self, value):\n        pass\n')
    _assert_ok(checks.environment_impl(ctx), "environment_impl")


def test_api_requires_a_public_transaction_method_beyond_lifecycle(tmp_path):
    """Reset/step/finish alone do not become a transaction API; an actual entry does."""
    ctx = _make_ctx(tmp_path, phase="api")
    _write(ctx, "env.py", '"""Environment."""\n\n'
                          'class Env:\n'
                          '    def reset(self):\n'
                          '        self.value = 0\n'
                          '    def step(self):\n'
                          '        self.value += 1\n'
                          '    def finish(self):\n'
                          '        self.closed = True\n')
    _write(ctx, "mock_producer.py", 'class MockProducer:\n    def send(self, value):\n        self.value = value\n')
    _assert_failure(checks.api(ctx), "api", "UT_API_MISSING")

    _write(ctx, "env.py", '"""Environment."""\n\n'
                          'class Env:\n'
                          '    async def offer(self, request):\n'
                          '        self.pending.append(request)\n'
                          '        return request\n')
    result = checks.api(ctx)
    _assert_ok(result, "api")
    assert result["methods"] == ["offer"]


def test_model_requires_a_non_placeholder_definition(tmp_path):
    """A model filename or an empty shell cannot satisfy the independent-answer gate."""
    ctx = _make_ctx(tmp_path, phase="model")
    _write(ctx, "model.py", '"""Independent model."""\ndef expected(value):\n    return value ^ 1\n')
    result = checks.model(ctx)
    _assert_ok(result, "model")
    assert result["model"] == "model.py"

    _write(ctx, "model.py", '"""Independent model placeholder."""\n')
    _assert_failure(checks.model(ctx), "model", "UT_MODEL_MISSING")

    _write(ctx, "checker.py", 'class Model:\n    def expected(self, value):\n        pass\n')
    _assert_failure(checks.model(ctx), "model", "UT_MODEL_MISSING")

    _write(ctx, "oracle.py", 'class ExpectedResponse:\n    def compute(self, value):\n        return value ^ 1\n')
    result = checks.model(ctx)
    _assert_ok(result, "model")
    assert result["model"] == "oracle.py"

    _write(ctx, "helper.py", 'class Formatter:\n    def render(self, value):\n        return str(value)\n')
    (ctx.root / "oracle.py").unlink()
    _assert_failure(checks.model(ctx), "model", "UT_MODEL_MISSING")


def _write_review(ctx, reviews):
    """Write the maintained stage-evidence contract with the supplied review entries."""
    path = ctx.root / "docs/reviews/Block-stage-evidence.md"
    path.write_text("\n# Evidence\n\n```yaml\n" + yaml.safe_dump(
        {"kind": "stage_evidence", "dut": "Block", "reviews": reviews}, sort_keys=False) + "```\n")
    return path


def test_optional_reviews_use_real_sources_and_keep_approval_independent(tmp_path):
    """The two human-review records are checked without claiming actual approval."""
    ctx = _make_ctx(tmp_path, phase="env_spec_review")
    _write_review(ctx, {
        "env_spec_review": {"source": "inputs/interface.md",
                             "observation": "Reviewed legal domain and ownership with the expert.",
                             "next_action": "Implement the agreed environment."},
        "env_review": {"source": "inputs/interface.md",
                        "observation": "Walked the sampling and comparison sites with the expert.",
                        "next_action": "Repair the noted counter path."}})
    _assert_ok(checks.env_spec_review(ctx), "env_spec_review")
    _assert_ok(checks.env_review(replace(ctx, phase="env_review")), "env_review")

    _write_review(ctx, {"env_spec_review": {"source": "inputs/interface.md", "observation": "Reviewed."}})
    _assert_failure(checks.env_spec_review(ctx), "env_spec_review", "UT_ENV_REVIEW_INVALID")

    _write_review(ctx, {"env_spec_review": {"source": "inputs/missing.md",
                                             "observation": "Reviewed.", "next_action": "Continue."}})
    _assert_failure(checks.env_spec_review(ctx), "env_spec_review", "UT_ENV_REVIEW_SOURCE")
