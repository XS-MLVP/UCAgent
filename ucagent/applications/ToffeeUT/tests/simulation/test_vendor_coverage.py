"""Exercise managed pytest and the Picker artifact boundary without vendor binaries."""

import sys

import pytest
import yaml

from toffee_ut.failure_review.review_workspace import native_binding
from toffee_ut.failure_review.report_documents import export_case
from toffee_ut.simulation.build_receipts import native_build_records, package_files
from toffee_ut.simulation.native_coverage import coverage_data, coverage_index
from toffee_ut.simulation.pytest_runner import current_run, run_tests


WRAPPER = '''"""Stand-in implementing the Picker fixture protocol, without simulation."""
from pathlib import Path

class DUTBlock:
    """Emit deterministic artifacts in the layout of the selected backend."""
    SIMULATOR = {simulator!r}

    def __init__(self, *args):
        """Use the runtime-selected VDB or the in-place UVS design database."""
        self.path = self.wave = None
        self.database = (Path(args[args.index('-cm_dir') + 1]) if self.SIMULATOR == 'vcs' else
                         Path(__file__).resolve().parent / 'Block.cdb')
        if self.SIMULATOR == 'vcs':
            assert '+ntb_random_seed=17' in args
            assert (self.database / 'snps/coverage/db/design').is_file()
            assert not (self.database / 'snps/coverage/db/testdata/previous').exists()

    def GetCovMetrics(self):
        """Use the Picker bit positions of line, toggle and branch."""
        return 25 if self.SIMULATOR != 'gsim' else 0

    def GetCoveragePath(self):
        """Return the compile database to use with the processor."""
        return str(self.database)

    def GetXClock(self):
        """Support native identity inspection."""
        raise AssertionError('The coverage adapter must not advance a clock')

    def SetCoverage(self, path):
        """Reserve an export path before test execution."""
        assert self.SIMULATOR != 'gsim'
        self.path = Path(path)

    def GetWaveFormat(self):
        """Return the native suffix in the same form as Picker."""
        return {{'vcs': 'fsdb', 'uvs': 'usdb', 'gsim': ''}}[self.SIMULATOR]

    def SetWaveform(self, path):
        """Record the ToffeeUT-supplied capture destination."""
        assert self.SIMULATOR != 'gsim'
        self.wave = Path(path)

    def Finish(self):
        """Publish coverage only when the owning fixture releases the DUT."""
        if self.SIMULATOR == 'vcs':
            (self.database / 'snps/coverage/db/testdata' / self.path.stem).mkdir()
        elif self.SIMULATOR == 'uvs':
            observed = self.path / 'data/Block'
            observed.mkdir(parents=True)
            (observed / 'design.info').write_text('fixture UVS data')
        if self.wave:
            self.wave.write_text('placeholder for testing publication only')
'''

BENCH = '''"""Exercise fixture registration for two independently owned cases."""
import pytest
from toffee import Bin, CoverGroupDef, CoverPointDef
from ut_project.dut.Block import DUTBlock

@pytest.fixture
def dut(toffee_ut_sim_args, toffee_register_dut, request):
    """Construct VCS with managed arguments and finish each case."""
    args = [f"+ntb_random_seed={request.config.getoption('toffee_ut_seed')}"] if DUTBlock.SIMULATOR == 'vcs' else []
    instance = DUTBlock(*toffee_ut_sim_args(DUTBlock, *args))
    toffee_register_dut(instance)
    try:
        yield instance
    finally:
        instance.Finish()

@pytest.mark.scenario('S1')
@pytest.mark.parametrize('value', [0, 1])
def test_native_boundary(dut, value):
    """Observe reserved paths and export an independently sampled functional bin."""
    coverage = CoverGroupDef('observations', (CoverPointDef('value', {'zero': Bin.values(0), 'one': Bin.values(1)}),))
    coverage.instantiate('observed-input').sample({'value': value})
    if dut.SIMULATOR != 'gsim':
        assert not dut.path.exists() and not dut.wave.exists()
    assert value == 0, 'Fixture failure retained by the real pytest runner'
'''


def executable(path, source):
    """Create one native command substitute with an explicit test interpreter."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{source}")
    path.chmod(0o755)


@pytest.mark.parametrize(('simulator', 'workers', 'declaration'), [
    ('vcs', 1, 'class'), ('vcs', 2, 'class'), ('uvs', 1, 'class'), ('gsim', 1, 'class'),
    ('vcs', 1, 'module'), ('vcs', 2, 'explicit'), ('uvs', 1, 'explicit'), ('gsim', 1, 'explicit')])
def test_managed_vendor_runs(project, monkeypatch, simulator, workers, declaration):
    """Verify native collection, wave publication, native reports and real pytest results."""
    root = project / "ut_project"
    package = root / "dut/Block"
    package.mkdir(parents=True)
    wrapper, bench = WRAPPER.format(simulator=simulator), BENCH
    if declaration != 'class':
        wrapper = wrapper.replace(f'    SIMULATOR = {simulator!r}', '').replace('self.SIMULATOR', repr(simulator))
        if declaration == 'module':
            wrapper += f'\nSIMULATOR = {simulator!r}\n'
        bench = bench.replace('DUTBlock.SIMULATOR', repr(simulator)).replace('dut.SIMULATOR', repr(simulator))
    (package / "__init__.py").write_text(wrapper)
    (package / "libUTBlock.so").write_bytes(b"a stand-in for native identity only")
    (package / 'Block.xscfg').write_text('port metadata')
    (root / "testbenches/block/tests/test_contract.py").write_text(bench)
    tool_bin = project / "bin"
    monkeypatch.setenv("PATH", str(tool_bin), prepend=":")
    if simulator == "vcs":
        database = package / "Block.vdb/snps/coverage/db"
        (database / "testdata/previous").mkdir(parents=True)
        (database / "design").write_text("fixture VDB metadata")
        executable(tool_bin / "urg", '''"""Merge the private test snapshots, checking the native invocation."""
import shutil
from pathlib import Path
import sys
args = sys.argv[1:]
assert args[0] == '-dir' and args[-1] == '-noreport'
split = args.index('-dbname')
assert split == 3
target = Path(args[split + 1]) / 'snps/coverage/db/testdata'
for db in map(Path, args[1:split]):
    assert db.is_dir()
    snapshot, = (db / 'snps/coverage/db/testdata').iterdir()
    shutil.copytree(snapshot, target / snapshot.name)
''')
        executable(package / "coverage/coverage", '''"""Project a cumulative UCAPI report with one located miss."""
import json
from pathlib import Path
import sys
args = sys.argv[1:]
assert args[:1] == ['--database'] and args[2:8] == ['--kind', 'line', '--kind', 'branch', '--kind', 'toggle']
tests = sorted(child.name for child in (Path(args[1]) / 'snps/coverage/db/testdata').iterdir())
assert args[8::2] == ['--test', '--test'] and args[9::2] == tests
print(json.dumps({'schema_version': 1, 'simulator': 'vcs', 'success': True,
    'query': {'tests': tests}, 'errors': [], 'metrics': {'line': {'covered': 1, 'total': 2, 'uncovered': 1}},
    'items': [{'kind': 'line', 'file': 'inputs/Block.sv', 'line': 1}]}))
''')
    elif simulator == "uvs":
        (package / "Block.cdb").mkdir()
        executable(tool_bin / "uvcov", '''"""Check two finalized instance CDBs under the same compile database."""
import json
from pathlib import Path
import sys
args = sys.argv[1:]
assert args[0] == '-db' and Path(args[1]).name == 'Block.cdb' and Path(args[1]).is_dir()
assert args[4:-1] == ['-detail', '-reportdir']
assert all((Path(name) / 'data/Block/design.info').is_file() for name in args[2:4])
report = Path(args[-1]); (report / 'data').mkdir(parents=True)
(report / 'index.html').write_text('fixture UVS dashboard')
(report / 'data/code_coverage.json').write_text(json.dumps({'summary': {'summaryData': {'stmt': {'cd': 1, 'un+cd': 2}}}}))
''')
    result = run_tests(project, "Block", seed=17, workers=workers,
                       simulator=simulator if declaration == 'explicit' else None)
    assert result["ok"] and result["tests"] == {"PASS": 1, "FAIL": 1}, result
    checked = current_run(project, "ut_project", "Block")
    assert checked["record"]["line_coverage_required"] is (simulator == "vcs")
    assert checked["manifest"]["coverage_complete"] is True
    assert len(checked["manifest"]["native_builds"]) == 1
    assert (root / result["coverage_reports"]["functional"]).is_file()
    cases = list(checked["cases"]["cases"].values())
    build, = native_build_records(checked['manifest'])
    assets = package_files(project, package)
    binding = dict(class_name='DUTBlock', source=str(package / '__init__.py'), assets=assets)
    assert native_binding(cases[0]['native_duts'], [build], **binding)
    assets['Block.xscfg'] = '0' * 64
    assert not native_binding(cases[0]['native_duts'], [build], **binding)
    if simulator != 'vcs':
        review = coverage_data(project, 'ut_project', 'Block', checked)['review']
        assert review['state'] == 'not_required' and not review.get('error')
    assert all(row["native_duts"][0]["simulator"] == simulator for row in cases)
    if simulator == "gsim":
        assert all(not row["waveforms"] and row["waveform_errors"] for row in cases)
        assert "native_metrics" not in result
    else:
        metrics, = result["native_metrics"].values()
        assert metrics["metrics"]["statement"]["covered"] == 1
        assert all((root / row["waveforms"][0]["path"]).is_file() for row in cases)
        reports = result["coverage_reports"]
        assert "native-viewers.html" in (root / reports["vendor_html"]).read_text()
        viewers = (root / reports["native_viewers"]).read_text()
        assert ("-covdir" if simulator == "vcs" else "-ucdb") in viewers
        node, = [node for node, case in checked['cases']['cases'].items() if case['status'] == 'FAIL']
        issue = {'kind': 'issue', 'run': result['run'], 'nodeids': [node], 'classification': 'verification',
                 'evidence': 'Test-only assertion witness', 'next_action': 'Inspect fixture input'}
        draft = (root / 'docs/bugs/issue_template.md').read_text().split('```yaml\n', 1)[0]
        report = 'docs/bugs/open/BUG-001-CASE-001-witness/report.md'
        bundle = export_case(project, 'ut_project', 'Block', report, draft + '```yaml\n' + yaml.safe_dump(issue) + '```\n')
        wave = 'waveform.fsdb' if simulator == 'vcs' else 'waveform.usdb'
        assert bundle['waveforms'] == [wave]
        assert (root / report).with_name(wave).read_bytes() == b'placeholder for testing publication only'
        assert export_case(project, 'ut_project', 'Block', report)['waveforms'] == [wave]
    if simulator == "vcs":
        counts, locations, _ = coverage_index(project, "ut_project", "Block", checked)
        assert counts["line"]["found"] == 2 and counts["line"]["hit"] == 1
        assert {identity[2:] for identity in locations} == {("inputs/Block.sv", 1)}
        assert [row.name for row in (database / "testdata").iterdir()] == ["previous"]


@pytest.mark.parametrize('stopped,required,code', [('', False, 'UT_VENDOR_COVERAGE_FAILED'),
                         ('', True, 'UT_VENDOR_COVERAGE_FAILED'),
                         ('timeout', False, 'TIMEOUT'), ('cancelled', False, 'CANCELLED'), ('timeout', True, 'TIMEOUT')])
def test_vendor_processor_failure_preserves_run_boundary(project, monkeypatch, stopped, required, code):
    """Optional report failure keeps the recorded FAIL; cancellation and required timeout stop publication."""
    from toffee_ut.simulation import pytest_runner as runner
    from toffee_ut.simulation.run_state import read_run_state

    root = project / 'ut_project'
    package = root / 'dut/Block'
    (package / 'Block.cdb').mkdir(parents=True)
    (package / '__init__.py').write_text(WRAPPER.format(simulator='uvs', wave_format='usdb'))
    (package / 'libUTBlock.so').write_bytes(b'fixture library')
    (root / 'testbenches/block/tests/test_contract.py').write_text(BENCH)
    executable(project / 'bin/uvcov', 'raise SystemExit(1)')
    monkeypatch.setenv('PATH', str(project / 'bin'), prepend=':')
    execute = runner.execute
    def fail_processor(argv, *args, **kwargs):
        """Use real pytest and interrupt only the native processor."""
        if argv[0].endswith('/uvcov'):
            return 1, stopped
        return execute(argv, *args, **kwargs)
    monkeypatch.setattr(runner, 'execute', fail_processor)
    result = run_tests(project, 'Block', seed=17, line_coverage_required=required)
    if required or stopped == 'cancelled':
        assert not result['ok'] and result['error_code'] == code, result
        assert read_run_state(project, 'ut_project', 'Block')['full'] is None
    else:
        checked = current_run(project, 'ut_project', 'Block')
        assert result['ok'] and result['tests'] == {'PASS': 1, 'FAIL': 1}
        assert result['vendor_coverage_error']['error_code'] == code
        assert checked['manifest']['native_builds'] and 'native_metrics' not in result
        assert checked['manifest']['vendor_coverage_error'] == result['vendor_coverage_error']
