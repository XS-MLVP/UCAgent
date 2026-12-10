"""Project Toffee's completed pytest outcomes into DesignWithPPA's FG/FC/CK gates."""

from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
from toffee.coverage_report import parse_lcov
from toffee.outcomes import case_status, phase_record

from .checkpoint_coverage import test_source_key
from .contracts import atomic_json


def case_artifact_dir(data_dir, session, nodeid):
    """Identify the managed run and exact pytest node independently of display names."""
    identity = sha256(nodeid.encode()).hexdigest()[:16]
    return Path(data_dir) / f"toffee_tmp_{session}" / identity


def get_file_in_tmp_dir(request, workspace, filename, *, new_path):
    """Use a per-run and per-node path for fixture-owned native evidence."""
    if not hasattr(request.config, "_design_artifact_session"):
        output = request.config.getoption("toffee_output", default=None)
        session = Path(output).name if output else ""
        request.config._design_artifact_session = session if re.fullmatch(r"[0-9a-f]{32}", session) else uuid4().hex
    directory = case_artifact_dir(workspace, request.config._design_artifact_session, request.node.nodeid)
    if new_path:
        directory.mkdir(parents=True, exist_ok=True)
    return str(directory / Path(filename).name)


def set_func_coverage(request, groups):
    """Snapshot the test-to-checkpoint associations before releasing the fixture."""
    request.node._design_functional = [group.as_dict() for group in groups]


def set_line_coverage(request, path, *, ignore):
    """Register authored-scope input counters after the DUT has finished."""
    if ignore is not None:
        raise ValueError("DesignWithPPA applies source exclusions in the authored RTL coverage checker")
    request.node._design_dat = str(path)


def pytest_addoption(parser):
    """Declare the DesignWithPPA projection destination."""
    parser.addoption("--design-report-dir", type=Path)


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    """Retain project-specific annotations while Toffee owns outcomes and functional coverage."""
    directory = config.getoption("design_report_dir")
    if directory is None:
        return
    # PPA normalizes source paths in the fixture's DAT after Finish, and only
    # passing cases contribute to authored line coverage. Leave that file with
    # its owner; Toffee continues to collect functional coverage and outcomes.
    managed = getattr(config, "_toffee_managed_coverage", None)
    if managed is not None and managed.coverage is not None:
        managed.coverage.native.discover = lambda *args, **kwargs: None
    config.pluginmanager.register(DesignEvidence(directory.resolve()))


class DesignEvidence:
    """Write the all-pass checker's source ranges and checkpoint associations."""

    def __init__(self, directory):
        """Keep execution state local to the current pytest invocation."""
        self.directory = directory
        self.cases = defaultdict(dict)

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item, call):
        """Record exact source identities alongside Toffee's actual phase outcomes."""
        report = (yield).get_result()
        row = phase_record(report)
        row.update(source=test_source_key(item.obj), nodeid=f"{item.path}::{item.nodeid.partition('::')[2]}",
                   phase=report.when, status={"word": report.outcome.upper()})
        if report.failed and call.excinfo:
            row["exception"] = {"type": call.excinfo.typename, "message": str(call.excinfo.value)[:1000]}
        if report.when == "teardown":
            row["functional"] = getattr(item, "_design_functional", ())
            row["dat"] = getattr(item, "_design_dat", None)
        self.cases[item.nodeid][report.when] = row

    @pytest.hookimpl(optionalhook=True)
    def pytest_toffee_coverage(self, config, functional, native, pytest_exitstatus):
        """Project only after Toffee validates that the selected execution completed."""
        words = {"PASS": "PASSED", "FAIL": "FAILED", "ERROR": "FAILED", "XPASS": "FAILED",
                 "SKIP": "SKIPPED", "XFAIL": "XFAILED", "UNCERTAIN": "UNCERTAIN"}
        precedence = ("PASSED", "XFAILED", "SKIPPED", "UNCERTAIN", "FAILED")
        tests, abstract, coverage, counters = [], {}, {}, set()
        for _, phases in sorted(self.cases.items()):
            outcome = case_status(phases)
            identity = next(iter(phases.values()))
            source = identity["source"]
            status = words[outcome]
            if source not in abstract or precedence.index(status) > precedence.index(abstract[source]):
                abstract[source] = status
            teardown = phases.get("teardown", {})
            if outcome == "PASS" and teardown.get("dat"):
                counters.add(Path(teardown["dat"]))
            for group in teardown.get("functional", ()) if outcome in {"PASS", "FAIL"} else ():
                for point in group["points"]:
                    for checkpoint in point["bins"]:
                        key = group["name"], point["name"], checkpoint["name"]
                        row = coverage.setdefault(key, {"hints": 0, "functions": set()})
                        row["hints"] += checkpoint["hints"]
                        row["functions"].update(point["functions"].get(checkpoint["name"], ()))
            tests.append({"nodeid": identity["nodeid"], "source": source, "status": {"word": status},
                          "phases": [{key: value for key, value in row.items()
                                      if key not in {"source", "nodeid", "functional", "dat"}} for row in phases.values()]})
        grouped = defaultdict(dict)
        for (group, point, ck), row in sorted(coverage.items()):
            data = grouped[group].setdefault(point, {"name": point, "bins": [], "functions": {}})
            data["bins"].append({"name": ck, "hints": row["hints"]})
            data["functions"][ck] = sorted(row["functions"])
        points = [point for group in grouped.values() for point in group.values()]
        checkpoints = {"groups": [{"name": name, "points": list(group.values())} for name, group in grouped.items()],
                       "point_num_total": len(points), "bin_num_total": len(coverage),
                       "point_num_hints": sum(all(row["hints"] for row in point["bins"]) for point in points),
                       "bin_num_hints": sum(row["hints"] > 0 for row in coverage.values())}
        line = None
        if counters:
            try:
                line = write_line_coverage(self.directory / "line_dat", sorted(counters))
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                line = {"total": 0, "hints": 0, "error": str(error)}
        atomic_json(self.directory / "toffee_report.json", {"tests": tests, "test_abstract_info": abstract,
                                                          "coverages": {"functional": checkpoints, "line": line}})


def write_line_coverage(directory, inputs):
    """Use native merging and Toffee LCOV parsing for the authored line gate."""
    directory.mkdir(parents=True, exist_ok=True)
    lcov = directory / "merged.info"
    with TemporaryDirectory(dir=directory) as scratch:
        merged, line_points = Path(scratch) / "merged.dat", Path(scratch) / "line.dat"
        subprocess.run(["verilator_coverage", "--write", str(merged), *map(str, inputs)],
                       check=True, capture_output=True, timeout=120)
        with merged.open("rb") as source, line_points.open("wb") as destination:
            header = source.readline()
            if header.rstrip() != b"# SystemC::Coverage-3":
                raise ValueError("Invalid Verilator coverage header")
            destination.write(header)
            for row in source:
                if b"\x01page\x02v_line/" in row or b"\x01page\x02v_branch/" in row:
                    destination.write(row)
        subprocess.run(["verilator_coverage", "--write-info", str(lcov), str(line_points)],
                       check=True, capture_output=True, timeout=120)
    report = parse_lcov(lcov)
    uncovered = {}
    for row in report["files"]:
        source = row["path"]
        counts = {"total": {"line": row["lines_found"]}, "miss": {"line": row["lines_found"] - row["lines_hit"]}}
        uncovered[source] = {**counts, "modules": {Path(source).stem: {
            **counts, "line": [span if "-" in span else f"{span}-{span}" for span in row["uncovered_lines"]]}}}
    found, hit = report["lines_found"], report["lines_hit"]
    if not found:
        raise ValueError("No executable Verilator source lines were collected")
    atomic_json(directory / "code_coverage.json", {"overview": {"total": {"line": found}, "miss": {"line": found - hit}},
                                                 "uncovered": {"data": uncovered}})
    return {"total": found, "hints": hit, "error": ""}
