"""Publish pytest execution evidence and Toffee 2 coverage for UnitTest workflows."""

from collections import defaultdict
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path
import hashlib
import html
import json
import re
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest
from toffee.coverage_report import build_unified_coverage_model, parse_lcov, render_unified_coverage_html
from toffee.outcomes import case_status, phase_record

from .coverage import test_source_key


_DIRECT_SESSION = datetime.now().strftime("%Y%m%d%H%M%S_%f")


_STATUS = {
    "PASS": "PASSED", "FAIL": "FAILED", "ERROR": "FAILED", "XPASS": "FAILED",
    "SKIP": "SKIPPED", "XFAIL": "XFAILED", "UNCERTAIN": "UNCERTAIN",
}
_STATUS_PRECEDENCE = ("PASSED", "XFAILED", "SKIPPED", "UNCERTAIN", "FAILED")
_REPORT_FILES = (
    "toffee_report.json", "index.html", "coverage.html",
    "line_dat/code_coverage.json", "line_dat/merged.info",
)


def get_file_in_tmp_dir(request, workspace, filename, *, new_path):
    """Reserve an artifact path unique to this pytest node and run."""
    config = request.config if request is not None else None
    session = getattr(config, "_ucagent_artifact_session", _DIRECT_SESSION if config is None else None)
    if session is None:
        session = datetime.now().strftime("%Y%m%d%H%M%S_%f")
        config._ucagent_artifact_session = session
    worker = getattr(config, "workerinput", {}).get("workerid", "master")
    nodeid = request.node.nodeid if request is not None else Path(filename).stem
    fingerprint = hashlib.sha256(nodeid.encode()).hexdigest()[:16]
    directory = Path(workspace) / f"toffee_tmp_{session}" / worker / fingerprint
    if new_path:
        directory.mkdir(parents=True, exist_ok=True)
    name = Path(filename).name
    if Path(name).suffix == ".vdb":
        # Picker uses only the stem for the shared VDB test name.
        name = f"case_{session}_{fingerprint}.vdb"
    return str(directory / name)


def set_func_coverage(request, groups):
    """Snapshot fixture-owned coverage before releasing its simulator."""
    request.node._ucagent_functional = [group.as_dict() for group in groups]


def set_line_coverage(request, path, *, ignore, dut=None):
    """Register the finalized coverage artifact and its exclusion file."""
    row = {"path": str(path), "ignore": str(ignore) if ignore is not None else None}
    if Path(path).suffix == ".vdb":
        get_database = getattr(dut, "GetCoveragePath", None)
        if get_database is not None:
            module = Path(sys.modules[type(dut).__module__].__file__).resolve()
            row.update(database=get_database(), helper=str(module.parent / "coverage" / "coverage"),
                       test=re.sub(r"[^A-Za-z0-9_-]", "_", Path(path).stem))
    request.node._ucagent_line = row


def pytest_addoption(parser):
    """Declare the UnitTest report destination."""
    parser.addoption("--ucagent-report-dir", type=Path)


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    """Share the artifact session identifier with every pytest worker."""
    config = node.config
    session = getattr(config, "_ucagent_artifact_session", None)
    if session is None:
        session = datetime.now().strftime("%Y%m%d%H%M%S_%f")
        config._ucagent_artifact_session = session
    node.workerinput["ucagent_artifact_session"] = session


def pytest_configure(config):
    """Install the report collector when a destination was requested."""
    if "ucagent_artifact_session" in getattr(config, "workerinput", {}):
        config._ucagent_artifact_session = config.workerinput["ucagent_artifact_session"]
    if directory := config.getoption("--ucagent-report-dir"):
        worker = hasattr(config, "workerinput")
        if not worker:
            for artifact in _REPORT_FILES:
                (directory / artifact).unlink(missing_ok=True)
        config.pluginmanager.register(UnitTestReport(directory, worker))


class UnitTestReport:
    """Collect serialized phases, including worker outcomes, and write a UCAgent report."""

    def __init__(self, directory, worker):
        """Initialize one report collector per pytest process."""
        self.directory = directory
        self.worker = worker
        self.cases = defaultdict(dict)
        self.collection_failed = False

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item, call):
        """Attach source identity, exceptions and coverage to the pytest phase."""
        report = (yield).get_result()
        source = test_source_key(item.obj) if isinstance(item, pytest.Function) else item.nodeid
        node_tail = item.nodeid.partition("::")[2]
        row = phase_record(report)
        word = {"passed": "PASSED", "failed": "FAILED", "skipped": "SKIPPED"}[report.outcome]
        row.update(source=source, nodeid=f"{item.path}::{node_tail}", phase=report.when, status={"word": word})
        if report.failed and call.excinfo:
            row["exception"] = {"phase": report.when, "type": call.excinfo.typename, "message": str(call.excinfo.value)[:1000]}
        if report.when == "teardown":
            row["functional"] = getattr(item, "_ucagent_functional", [])
            row["line"] = getattr(item, "_ucagent_line", None)
        report.user_properties.append(("ucagent_phase", row))

    def pytest_runtest_logreport(self, report):
        """Collect the phase on the controlling process."""
        if not self.worker:
            row = dict(report.user_properties).get("ucagent_phase")
            if row is None or report.when in self.cases[report.nodeid]:
                self.collection_failed = True
                return
            self.cases[report.nodeid][report.when] = row

    def pytest_collectreport(self, report):
        """Keep partial runs with collection errors from publishing evidence."""
        self.collection_failed |= report.failed

    def pytest_sessionfinish(self, session, exitstatus):
        """Publish only completed executions with observed case results."""
        if self.worker or self.collection_failed or exitstatus not in (0, 1) or not self.cases:
            return
        if any(case_status(phases) == "INCOMPLETE" for phases in self.cases.values()):
            return
        tests, abstract, coverage, line_inputs = [], {}, {}, []
        for _, phases in sorted(self.cases.items()):
            outcome = case_status(phases)
            status = _STATUS[outcome]
            identity = next(iter(phases.values()))
            source = identity["source"]
            if source not in abstract or _STATUS_PRECEDENCE.index(status) > _STATUS_PRECEDENCE.index(abstract[source]):
                abstract[source] = status
            teardown = phases.get("teardown", {})
            if status == "PASSED" and teardown.get("line"):
                line_inputs.append(teardown["line"])
            groups = teardown.get("functional", []) if outcome in {"PASS", "FAIL"} else []
            for group in groups:
                for point in group["points"]:
                    for checkpoint in point["bins"]:
                        key = group["name"], point["name"], checkpoint["name"]
                        result = coverage.setdefault(key, {"hints": 0, "functions": set()})
                        result["hints"] += checkpoint["hints"]
                        result["functions"].update(point["functions"].get(checkpoint["name"], []))
            tests.append({
                "nodeid": identity["nodeid"], "source": source,
                "status": {"word": status},
                "phases": [{key: value for key, value in row.items() if key not in {"source", "nodeid", "functional", "line"}}
                           for row in phases.values()],
            })
        grouped = defaultdict(dict)
        for (group, point, checkpoint), result in sorted(coverage.items()):
            data = grouped[group].setdefault(point, {"name": point, "bins": [], "functions": {}})
            data["bins"].append({"name": checkpoint, "hints": result["hints"]})
            data["functions"][checkpoint] = sorted(result["functions"])
        points = [point for group in grouped.values() for point in group.values()]
        functional = {
            "groups": [{"name": name, "points": list(group.values())} for name, group in grouped.items()],
            "point_num_total": len(points),
            "point_num_hints": sum(all(item["hints"] > 0 for item in point["bins"]) for point in points),
            "bin_num_total": len(coverage),
            "bin_num_hints": sum(item["hints"] > 0 for item in coverage.values()),
        }
        self.directory.mkdir(parents=True, exist_ok=True)
        line_directory = self.directory / "line_dat"
        lcov = line_directory / "merged.info"
        coverage_page = self.directory / "coverage.html"
        line = None
        if line_inputs:
            try:
                line = write_line_coverage(line_directory, line_inputs)
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                line = {"total": 0, "hints": 0, "error": str(error)}
                lcov.unlink(missing_ok=True)
        report = {"tests": tests, "test_abstract_info": abstract,
                  "coverages": {"functional": functional, "line": line}}
        target = self.directory / "toffee_report.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(report, indent=2), encoding="utf-8")
        temporary.replace(target)
        coverage_link = ""
        if line and line["total"] and lcov.is_file():
            model = build_unified_coverage_model(
                functional=None, line_coverage=[parse_lcov(lcov)], title="UnitTest line coverage",
            )
            render_unified_coverage_html(model, coverage_page)
            coverage_link = '<p><a href="coverage.html">Line coverage</a></p>'
        if line and line["error"]:
            coverage_link += f'<p>Line coverage unavailable. {html.escape(line["error"])}</p>'
        rows = "".join(
            f"<tr><td>{html.escape(item['nodeid'])}</td><td>{item['status']['word']}</td></tr>"
            for item in tests
        )
        (self.directory / "index.html").write_text(
            '<!doctype html><meta charset="utf-8"><title>UnitTest report</title>'
            '<h1>UnitTest report</h1><p><a href="toffee_report.json">JSON report</a></p>'
            f"{coverage_link}{render_native_coverage_viewers(line_inputs)}"
            f'<table><thead><tr><th>Test</th><th>Result</th></tr></thead><tbody>{rows}</tbody></table>',
            encoding="utf-8",
        )


def render_native_coverage_viewers(inputs):
    """Offer the current native databases through the existing Xpra sessions API."""
    commands = {}
    for row in inputs:
        path = Path(row["path"])
        if path.suffix == ".vdb" and row.get("database"):
            path = Path(row["database"])
            viewer, arguments = "Verdi", ["verdi", "-cov", "-covdir"]
        elif path.suffix == ".cdb":
            viewer, arguments = "UVS", ["uvd", "-ucdb"]
        else:
            continue
        if path.exists():
            commands[path.resolve()] = (viewer, arguments)
    if not commands:
        return ""
    buttons = []
    for path, (viewer, arguments) in sorted(commands.items()):
        command = html.escape(shlex.join([*arguments, str(path)]), quote=True)
        label = html.escape(f"Open {path.name} in {viewer}")
        buttons.append(f'<button type="button" data-viewer="{viewer}" data-command="{command}">{label}</button>')
    return '<div id="native-coverage">' + " ".join(buttons) + '<p role="status"></p></div>' + """
<script>
const coverage = document.getElementById('native-coverage');
coverage.addEventListener('click', async event => {
  const button = event.target.closest('button[data-command]');
  if (!button) return;
  const status = coverage.querySelector('[role=status]');
  const current = new URL(location.href);
  const workspace = current.pathname.indexOf('/workspace/');
  if (workspace < 0 || !['http:', 'https:'].includes(current.protocol)) {
    status.textContent = 'Open this report in the UCAgent workspace browser to start the viewer.';
    return;
  }
  const api = new URL(current.pathname.slice(0, workspace) + '/api/xpra/', current);
  const endpoint = new URL('sessions', api);
  for (const key of ['sub_workspace', 'sub_worspace']) {
    if (current.searchParams.has(key)) endpoint.searchParams.set(key, current.searchParams.get(key));
  }
  button.disabled = true;
  status.textContent = 'Starting the coverage viewer…';
  try {
    const response = await fetch(endpoint, {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({name: button.dataset.viewer, command: button.dataset.command, mode: 'gui', cwd: '.'})});
    const session = await response.json();
    if (!response.ok) throw new Error(session.detail?.message || 'The coverage viewer could not be started.');
    location.replace(new URL(session.viewer_path, api));
  } catch (error) {
    status.textContent = error.message;
    button.disabled = false;
  }
});
</script>"""


def write_line_coverage(directory, inputs):
    """Export line evidence from the selected passing simulator cases."""
    paths = sorted({row["path"] for row in inputs})
    if not paths:
        raise ValueError("No passing tests registered native line coverage")
    exclusions = set()
    for path in sorted({row["ignore"] for row in inputs if row["ignore"] is not None}):
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if rule := line.partition("#")[0].strip():
                exclusions.add(rule)
    rules = []
    for rule in exclusions:
        pattern, separator, ranges = rule.rpartition(":")
        if not separator:
            rules.append((rule, []))
            continue
        if not re.fullmatch(r"[1-9]\d*-[1-9]\d*(?:,[1-9]\d*-[1-9]\d*)*", ranges):
            raise ValueError(f"Invalid coverage exclusion {rule!r}")
        bounds = [tuple(map(int, span.split("-"))) for span in ranges.split(",")]
        if any(start > end for start, end in bounds):
            raise ValueError(f"Reversed line range in coverage exclusion {rule!r}")
        rules.append((pattern, bounds))
    directory.mkdir(parents=True, exist_ok=True)
    if all(Path(path).suffix == ".vdb" for path in paths):
        if any(not row.get("database") for row in inputs):
            raise ValueError("Rebuild the VCS DUT with coverage enabled and a Picker version that exposes GetCoveragePath()")
        identities = {(row["database"], row["helper"]) for row in inputs}
        if len(identities) != 1:
            raise ValueError("VCS line coverage requires one Picker DUT build")
        database, helper = identities.pop()
        dut_name = Path(helper).parents[1].name
        generated_wrappers = {f"*/{dut_name}/{dut_name}_top{suffix}" for suffix in (".sv", ".v")}
        if unsupported := exclusions - generated_wrappers:
            raise ValueError(
                "VCS line evidence cannot apply custom exclusions. Remove "
                f"{sorted(unsupported)!r} from the coverage ignore file and rerun the tests."
            )
        tests = sorted({row["test"] for row in inputs})
        command = [helper, "--database", database, "--kind", "line"]
        for test in tests:
            command.extend(["--test", test])
        output = subprocess.run(command, capture_output=True, text=True, check=True, timeout=120)
        evidence = json.loads(output.stdout)
        if (evidence["schema_version"] != 1 or evidence["success"] is not True
                or evidence["simulator"] != "vcs" or sorted(evidence["query"]["tests"]) != tests
                or evidence["errors"]):
            raise ValueError("Picker did not report line coverage for the selected VCS cases")
        return write_vcs_line_coverage(directory, evidence)
    if all(Path(path).suffix == ".cdb" for path in paths):
        raise ValueError("UVS CDB line coverage requires the native coverage viewer")
    if any(not Path(path).is_file() or Path(path).suffix != ".dat" for path in paths):
        raise ValueError("Expected finalized Verilator .dat files or Picker VCS .vdb coverage records")
    lcov = directory / "merged.info"
    with TemporaryDirectory(dir=directory) as temporary:
        merged = Path(temporary) / "merged.dat"
        subprocess.run(["verilator_coverage", "--write", str(merged), *paths],
                       capture_output=True, text=True, check=True, timeout=120)
        line_points = Path(temporary) / "line.dat"
        # Toggle and expression counters cannot stand in for executed source lines.
        with merged.open("rb") as source, line_points.open("wb") as target:
            header = source.readline()
            if header.rstrip() != b"# SystemC::Coverage-3":
                raise ValueError("Invalid Verilator coverage data header")
            target.write(header)
            for row in source:
                if b"\x01page\x02v_line/" in row or b"\x01page\x02v_branch/" in row:
                    target.write(row)
        if line_points.stat().st_size == len(header):
            raise ValueError("Verilator emitted no line or branch coverage points")
        subprocess.run(["verilator_coverage", "--write-info", str(lcov), str(line_points)],
                       capture_output=True, text=True, check=True, timeout=120)
    sources = defaultdict(dict)
    source = None
    for row in lcov.read_text(encoding="utf-8").splitlines():
        if row.startswith("SF:"):
            source = row[3:]
            # Workspace preparation compiles in a temporary sibling before
            # publishing the generated DUT and its source files.
            parts = Path(source).parts
            for index in range(len(parts) - 2):
                if parts[index].startswith(".ucagent-prepare-") and parts[index + 1] == "workspace":
                    workspace = directory.parent.parent.resolve()
                    installed = workspace.joinpath(*parts[index + 2:]).resolve()
                    if installed.is_relative_to(workspace) and installed.is_file():
                        source = str(installed.resolve())
                    break
        elif row.startswith("DA:") and source:
            number, hits, *_ = row[3:].split(",")
            number = int(number)
            sources[source][number] = sources[source].get(number, 0) + int(hits)
    if not sources:
        raise ValueError("Verilator did not emit any executable source lines")
    filtered_lcov = []
    for source, lines in sources.items():
        for pattern, ranges in rules:
            match = fnmatch(source, pattern) or fnmatch(Path(source).name, pattern)
            if not match:
                continue
            for number in tuple(lines):
                if not ranges or any(start <= number <= end for start, end in ranges):
                    del lines[number]
        if lines:
            filtered_lcov.extend([f"SF:{source}", *(f"DA:{number},{hits}" for number, hits in sorted(lines.items())),
                                  f"LF:{len(lines)}", f"LH:{sum(hits > 0 for hits in lines.values())}", "end_of_record"])
    # Keep LCOV and JSON in agreement when exclusions are applied.
    lcov.write_text("\n".join(filtered_lcov) + "\n", encoding="utf-8")
    total = sum(len(lines) for lines in sources.values())
    if not total:
        raise ValueError("No executable Verilator source lines remain after exclusions")
    uncovered = {}
    missed = 0
    for source, lines in sorted(sources.items()):
        missing = sorted(number for number, hits in lines.items() if hits == 0)
        missed += len(missing)
        counts = {"miss": {"line": len(missing)}, "total": {"line": len(lines)}}
        uncovered[source] = {**counts, "modules": {
            Path(source).stem: {**counts, "line": [f"{line}-{line}" for line in missing]}
        }}
    summary = {"overview": {"total": {"line": total}, "miss": {"line": missed}},
               "uncovered": {"data": uncovered}}
    (directory / "code_coverage.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return {"total": total, "hints": total - missed, "ignore": sorted(exclusions), "error": ""}


def write_vcs_line_coverage(directory, evidence):
    """Use Picker's cumulative counts and enumerate observed uncovered VCS lines."""
    counts = evidence["metrics"]["line"]
    total, covered, missed = counts["total"], counts["covered"], counts["uncovered"]
    items = evidence["items"]
    if (any(type(value) is not int or value < 0 for value in (total, covered, missed))
            or total != covered + missed or len(items) != missed):
        raise ValueError("Picker VCS line totals disagree with the reported misses")
    files = defaultdict(lambda: defaultdict(list))
    for item in items:
        source, line = item["file"], item["line"]
        if item["kind"] != "line" or not source or type(line) is not int or line < 1:
            raise ValueError("Picker VCS coverage includes an unlocated line miss")
        files[source][item["module"]].append(line)
    if not total:
        raise ValueError("Picker reported no executable VCS source lines")
    uncovered = {
        source: {"total": {"line": sum(map(len, modules.values()))}, "modules": {
            module: {"miss": {"line": len(lines)}, "line": [f"{line}-{line}" for line in sorted(set(lines))]}
            for module, lines in modules.items()
        }}
        for source, modules in files.items()
    }
    summary = {"overview": {"total": {"line": total}, "miss": {"line": missed}},
               "uncovered": {"data": uncovered}}
    (directory / "code_coverage.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return {"total": total, "hints": covered, "error": ""}
