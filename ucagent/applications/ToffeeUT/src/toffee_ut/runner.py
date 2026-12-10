"""Run Toffee with the selected interpreter and bind validated artifacts to source bytes."""

from collections import Counter
from datetime import datetime, timezone
import hashlib
import hmac
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from urllib.parse import urlsplit

from packaging.specifiers import SpecifierSet

from .build import LINE_COVERAGE_SIMULATORS, package_simulator
from .implementation import case_input_changes, collect_test_files
from .paths import cached_digest, direct_path, file_revision, local_path, source_identity, write_once
from .layout import project_layout
from .project import check_layout, package_root
from .process import execute, pytest_command, pytest_environment


MAX_RUN_SEED = 2**31 - 1
SUPPORTED_TOFFEE = SpecifierSet(">=2.4,<3")


def runtime_info():
    """Reject a mixed or incorrect Toffee installation in the selected interpreter."""
    try:
        import toffee
        version = metadata.version("uc-toffee")
        xcomm_version = metadata.version("uc-xcomm")
    except (ImportError, metadata.PackageNotFoundError) as error:
        raise ValueError("The test runtime is unavailable; ask the operator to repair the ToffeeUT environment") from error
    for legacy in ("pytoffee", "toffee-test"):
        try:
            metadata.version(legacy)
        except metadata.PackageNotFoundError:
            continue
        raise ValueError("The test runtime contains conflicting packages; ask the operator to repair the ToffeeUT environment")
    if (version not in SUPPORTED_TOFFEE
            or not all(hasattr(toffee, key) for key in ("Execution", "CoverGroupDef", "Scoreboard"))):
        raise ValueError("The active test runtime is incompatible; ask the operator to repair the ToffeeUT environment")
    return {"python": sys.executable, "toffee_version": version, "toffee_module": toffee.__file__,
            "xcomm_version": xcomm_version}


def _signature(workspace, payload, *, create=False):
    """Sign automation evidence; the private key never enters prompts or snapshots."""
    path = local_path(workspace, ".ucagent/toffee_ut.key")
    if create and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            write_once(path, os.urandom(32))
        except FileExistsError:
            pass
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hmac.new(path.read_bytes(), encoded, hashlib.sha256).hexdigest()


def configured_seed(cfg):
    """Read an optional fixed task seed without requiring workflow-only configuration."""
    runtime = cfg.get_value("runtime_options", None) if cfg is not None else None
    return runtime.get_value("ut_run_seed", None) if runtime is not None else None


class RunNotApplicable(ValueError):
    """An authentic run needs replacement for the current execution conditions."""


class RunSourceStale(RunNotApplicable):
    """The signed receipt describes a previous set of test inputs."""

    def __init__(self, message, changed=()):
        super().__init__(message)
        self.changed = tuple(changed)


class RunCoveragePreflight(ValueError):
    """An explicitly supplied coverage comparison or full execution request is invalid."""


def validate_run(workspace, project, record, *, current=True, historical=False):
    """Verify case results and the manifest. Consumers validate the coverage or waves they use."""
    record = dict(record)
    signature = record.pop("signature", "")
    if not isinstance(signature, str) or not hmac.compare_digest(signature, _signature(workspace, record)):
        raise ValueError("Run receipt is missing or changed; call RunToffee again")
    documents = {"cases.json", "manifest.json"}
    if not documents <= record["files"].keys():
        raise ValueError("Run receipt does not sign both cases.json and manifest.json")
    if type(record.get("line_coverage_required")) is not bool or not isinstance(record.get("waveforms"), dict):
        raise ValueError("Run receipt needs explicit coverage requirements and waveform identities; call RunToffee again")
    root = local_path(workspace, project, allow_root=True).resolve()
    run = local_path(root, record["run"])
    if not run.is_relative_to(root / "results"):
        raise ValueError("Run must be below results")
    metadata_files = {}
    for relative in documents:
        path = local_path(run, relative)
        if not path.is_file():
            raise FileNotFoundError(f"Run artifact is missing: {relative}")
        revision = file_revision(path)
        if cached_digest(path, revision) != record["files"][relative]:
            raise ValueError(f"Run artifact changed or is missing: {relative}")
        metadata_files[relative] = json.loads(path.read_bytes())
        if file_revision(path) != revision:
            raise ValueError(f"Run artifact changed while reading: {relative}")
    if record.get("source_before", record["source_after"]) != record["source_after"]:
        raise ValueError("Sources changed during the run; rerun after edits finish")
    if current:
        if record.get("runtime") != runtime_info():
            raise RunNotApplicable("Run execution environment changed; call RunToffee() for current full evidence")
        actual = source_identity(root, workspace, record["extra_inputs"])
        signed = record["source_after"]
        if actual != signed:
            changed = sorted(name for name in actual.keys() | signed.keys() if actual.get(name) != signed.get(name))
            raise RunSourceStale("Run is stale for current sources", changed)
    cases, manifest = metadata_files["cases.json"], metadata_files["manifest.json"]
    if not isinstance(cases, dict) or not isinstance(manifest, dict):
        raise ValueError("Run evidence needs case and manifest objects")
    if cases["errors"] or cases["collect_only"] or not cases["cases"]:
        raise ValueError("Run has collection errors, incomplete evidence or no executed tests")
    if manifest.get("state") != "committed" or not manifest.get("coverage_complete"):
        raise ValueError("Toffee did not commit complete run artifacts")
    from toffee.outcomes import case_status
    counts = dict(Counter(case_status(row["phases"]) for row in cases["cases"].values()))
    if (set(cases["collection"]) != set(cases["cases"]) or len(cases["collection"]) != len(cases["cases"])
            or any(row["status"] != case_status(row["phases"]) for row in cases["cases"].values())
            or counts != cases["counts"] or counts != manifest.get("tests")):
        raise ValueError("RUN_EVIDENCE_MISMATCH: case outcomes differ from manifest")
    if record["returncode"] != cases["exitstatus"] or record["returncode"] != manifest.get("pytest_exitstatus"):
        raise ValueError("RUN_EVIDENCE_MISMATCH: process exit status differs")
    if "INCOMPLETE" in cases["counts"]:
        raise ValueError("At least one test has incomplete execution phases")
    # In a historical read, interpret paths from the signed case collection as
    # identities, not as authority to access a former checkout. This does not
    # validate the current native package or grant permission to rerun it.
    origin = Path(cases.get('rootdir', str(root)))
    if not origin.is_absolute() or '..' in origin.parts:
        raise ValueError('Run has no valid recorded project root')
    if not historical:
        if origin != root:
            raise ValueError(f"Run belongs to another project location: {origin}")
        builds = [row["build"] for row in manifest.get("artifacts", []) if "build" in row]
        builds.extend(manifest.get("native_builds", ()))
        for build in builds:
            for filename, expected in build.get("files", {}).items():
                path = Path(filename)
                if not path.resolve().is_relative_to(Path(workspace).resolve()):
                    raise ValueError(f"Native build input is outside the workspace: {filename}")
                if not path.is_file() or cached_digest(path) != expected:
                    raise RunNotApplicable(f"Native build input changed: {filename}; call RunToffee() for a new full")
    if not isinstance(record["full_selection"], bool) or record["full_selection"] and cases.get("deselected"):
        raise ValueError("Run selection omits collected cases")
    return {"record": {**record, "signature": signature}, "cases": cases, "manifest": manifest}


def current_run(workspace, project, dut=None, *, full=False, nodeid=None, seed=None):
    """Read the selected DUT's full run, one node's delta, or its latest attempt."""
    from .run_state import read_run_state

    root = local_path(workspace, project, allow_root=True)
    if dut is None:
        names = sorted(path.name.removesuffix("-runs.json") for path in (root / "results").glob("*-runs.json"))
        if len(names) > 1:
            raise ValueError("Select the DUT for the requested run")
        if not names:
            dut = json.loads((root / "results/latest.json").read_bytes())["dut"]
        else:
            dut, = names
    state = read_run_state(workspace, project, dut)
    if nodeid is not None:
        attempt = state.get("case_attempts", {}).get(nodeid)
        for checked, _ in current_case_runs(workspace, project, dut, nodeid=nodeid, state=state, seed=seed):
            return {**checked, "case_attempt": attempt}
        detail = f" Latest attempt: {attempt['run']} ({attempt['status']})." if attempt else ""
        raise ValueError(f"No current execution evidence for {nodeid}.{detail}")
    entry = state["full" if full else "latest"]
    if entry is None:
        scope = "full " if full else ""
        raise FileNotFoundError(f"No {scope}run for {dut}; call RunToffee for this selection")
    if entry["status"] != "complete":
        raise ValueError(f"{entry['run']} is {entry['status']}; inspect that attempt's logs")
    if state["sequence"] == 0 and entry == state["latest"]:
        checked = validate_run(workspace, project, json.loads((root / "results/latest.json").read_bytes()))
    else:
        checked = archived_run(workspace, project, entry["run"])
    if checked["record"]["dut"] != dut or (full and not checked["record"]["full_selection"]):
        raise ValueError(f"{entry['run']} does not match the requested DUT and selection")
    if seed is not None and checked["record"]["seed"] != seed:
        raise RunNotApplicable(f"Run seed differs from requested seed {seed}; call RunToffee() for a new full")
    return checked


def archived_run(workspace, project, run, *, current=True, historical=False):
    """Read an explicit signed run, requiring current sources unless used as a baseline."""
    if not isinstance(run, str) or not re.fullmatch(r"results/[a-zA-Z0-9][a-zA-Z0-9_.-]*", run):
        raise ValueError("Select one project-relative run: results/<run-id>")
    root = local_path(workspace, project, allow_root=True).resolve()
    folder = local_path(root, run)
    receipt = local_path(folder, "receipt.json")
    if folder.resolve() != folder or receipt.is_symlink():
        raise ValueError("Select a run and receipt by their original paths, not through links")
    record = json.loads(receipt.read_text())
    if not isinstance(record, dict) or record.get("run") != run:
        raise ValueError("Archive path does not match the signed run identity")
    if historical and current:
        raise ValueError('A historical read does not validate current inputs or build paths')
    return validate_run(workspace, project, record, current=current, historical=historical)


def current_case_runs(workspace, project, dut, *, nodeid=None, seed=None, state=None, sources=None, runtime=None):
    """Yield current runs with their applicable nodes for targeted stage checks."""
    from .run_state import read_run_state

    if state is None:
        state = read_run_state(workspace, project, dut)
    root = local_path(workspace, project, allow_root=True)
    runtime = runtime_info() if runtime is None else runtime
    snapshots = {}
    selections = {}
    for node, entry in state["delta"].items():
        if (entry["status"] == "complete" and (nodeid is None or node == nodeid)
                and (seed is None or entry["seed"] == seed)):
            selections.setdefault(entry["run"], set()).add(node)
    baseline = state["full"]
    if baseline is not None:
        selections[baseline["run"]] = None
    credited = set()
    test_files = None
    for run, nodes in selections.items():
        try:
            legacy = state["sequence"] == 0 and state["latest"]["run"] == run
            checked = (validate_run(workspace, project, json.loads((root / "results/latest.json").read_bytes()),
                                    current=False) if legacy
                       else archived_run(workspace, project, run, current=False))
            record = checked["record"]
            if (record["dut"] != dut or (seed is not None and record["seed"] != seed)
                    or (runtime is not None and record.get("runtime") != runtime)):
                continue
            current = sources
            if current is None:
                extra = tuple(record["extra_inputs"])
                if extra not in snapshots:
                    snapshots[extra] = source_identity(root, workspace, extra)
                current = snapshots[extra]
            affected = set()
            if current != record["source_after"]:
                if test_files is None:
                    defaults = default_targets(root, project_layout(workspace, dut, project))
                    test_files = {path.relative_to(root).as_posix() for path in collect_test_files(root, defaults)
                                  if path.name not in {"conftest.py", "__init__.py"}}
                collected_files = {node.partition("::")[0] for node in checked["cases"]["collection"]}
                removed = collected_files - current.keys()
                affected = case_input_changes(root, workspace, record["source_after"], current, test_files | removed)
                if affected is None:
                    continue
        except (OSError, ValueError, KeyError, TypeError):
            # An unreadable completed delta cannot be replaced with an older verdict silently.
            if nodes is not None:
                credited.update(nodes)
            continue
        cases = checked["cases"]["cases"]
        if nodes is None and nodeid is not None:
            nodes = {nodeid}
        selected = cases.keys() - credited if nodes is None else (cases.keys() & nodes) - credited
        selected = {node for node in selected if node.partition("::")[0] not in affected}
        if selected:
            credited.update(selected)
            yield checked, {node: cases[node] for node in sorted(selected)}


def default_targets(root, layout):
    """Resolve the full-selection paths shared by preflight and the runner."""
    defaults = list(layout["tests"])
    if (root / "testbenches/shared/tests").is_dir():
        defaults.append("testbenches/shared/tests")
    return defaults


def run_tests(workspace, dut, project="ut_project", targets=None, *, keyword="", markers="",
              workers=1, timeout=1200, seed=1, cancelled=lambda: False, progress=lambda message: None,
              python_paths=(), waveforms=True, line_coverage_required=None, expected_sources=None,
              coverage_batch=None, thresholds=None):
    """Execute selected real tests and retain partial logs on cancellation or timeout."""
    root = local_path(workspace, project, allow_root=True)
    results = local_path(workspace, (Path(project) / "results").as_posix())
    from .coverage import coverage_artifact_revision
    from .run_state import edit_run_state, finish_run, prune_runs

    layout = project_layout(workspace, dut, project)
    check_layout(root)
    if line_coverage_required is None:
        line_coverage_required = (package_simulator(workspace, layout) or "verilator") in LINE_COVERAGE_SIMULATORS
    from .audit import contracts
    _, requirements = contracts(workspace, dut, project)
    extra_inputs = sorted({row["source"].split("#", 1)[0] for row in requirements.values()
                           if row["basis"] != "open" and not urlsplit(row["source"]).scheme})
    runtime = runtime_info()
    if type(waveforms) is not bool or type(line_coverage_required) is not bool:
        raise ValueError("waveforms and line_coverage_required must be booleans")
    if (type(workers) is not int or workers < 1 or type(timeout) is not int or timeout < 1
            or type(seed) is not int or not 1 <= seed <= MAX_RUN_SEED):
        raise ValueError(f"workers/timeout must be positive integers and seed must be in [1, {MAX_RUN_SEED}]")
    if not (root / "pytest.ini").is_file():
        raise ValueError("Scaffold or adopt a project with pytest.ini before running tests")
    defaults = default_targets(root, layout)
    if targets is not None and not isinstance(targets, (list, tuple)):
        raise ValueError("targets must be a list of project-relative test paths")
    targets = list(dict.fromkeys(targets or defaults))
    for selector in targets:
        if not isinstance(selector, str) or selector.startswith("-"):
            raise ValueError("Use project-relative pytest paths, not command-line options")
        path = local_path(workspace, (Path(project) / selector.split("::", 1)[0]).as_posix())
        if not any(path.is_relative_to(root / test) for test in defaults) or not path.exists():
            raise ValueError(f"Test target must exist in the registered test selection: {selector}")
    full_requested = set(targets) == set(defaults) and not keyword and not markers
    results.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
    run = f"results/{run_id}"
    destination = direct_path(local_path(root, run))
    # Use Toffee's managed pytest backend directly, preserving the resolved
    # plugin import roots instead of the CLI prepending its installation root.
    base_command = [*pytest_command(plugins=("toffee_ut.pytest_plugin",)), f"--toffee-ut-seed={seed}"]
    if waveforms:
        base_command.append("--toffee-ut-waveforms")
    command = [*base_command, f"--toffee-expected-workers={workers}"]
    if workers > 1:
        command.extend(["-p", "xdist", "-n", str(workers), "--dist=load", "--max-worker-restart=0"])
    command.extend([
        f"--toffee-output={destination}", "--toffee-export-coverage-json",
        f"--toffee-ut-cases={destination / 'cases.json'}", f"--junitxml={destination / 'junit.xml'}",
        "-o", f"cache_dir={destination / '.pytest_cache'}", f"--basetemp={destination / '.pytest-tmp'}",
        f"-k={keyword}", f"-m={markers}", *targets,
    ])
    for path in python_paths:
        if not Path(path).is_absolute() or not Path(path).is_dir():
            raise ValueError("The runtime import paths are stale; ask the operator to restart UCAgent")
    env = pytest_environment([*python_paths, Path(__file__).resolve().parents[1], package_root(root), Path(workspace).resolve()])
    before = source_identity(root, workspace, extra_inputs)
    if expected_sources is not None and before != expected_sources:
        return {"ok": False, "error_code": "UT_COVERAGE_PREFLIGHT", "error": "Inputs changed after targeted preflight",
                "next_action": "Verify the current exact-node batch before requesting full execution."}
    expected_nodes, batch_report = None, None
    if coverage_batch is not None:
        from .coverage_preflight import check_coverage_batch

        if not full_requested or not line_coverage_required:
            raise RunCoveragePreflight("Coverage preflight requires the complete native test selection")
        try:
            coverage_state, batch_report = check_coverage_batch(workspace, project, dut, seed, coverage_batch, before, thresholds)
        except RunCoveragePreflight:
            raise
        except (ValueError, KeyError, TypeError, OSError) as error:
            raise RunCoveragePreflight(str(error)) from error
    requested_nodes = {}
    if not keyword and not markers:
        for target in targets:
            filename, separator, test = target.partition("::")
            if separator:
                requested_nodes[f"{Path(filename).as_posix()}::{test}"] = None
    with edit_run_state(workspace, project, dut) as state:
        if coverage_batch is not None:
            if not state["full"] or state["full"]["run"] != coverage_batch.baseline:
                raise RunCoveragePreflight("The full baseline changed. Use the latest published full")
            if state["delta"] != coverage_state["delta"]:
                raise RunCoveragePreflight("Targeted results changed during preflight. Check the batch again")
        order = state["sequence"] = state["sequence"] + 1
        state["latest"] = {"run": run, "order": order, "status": "running"}
    error_code = "RUN_INCOMPLETE"
    try:
        if full_requested:
            with TemporaryDirectory(prefix=".full-collect-", dir=results) as temporary:
                folder = Path(temporary)
                cases_file = folder / "cases.json"
                collect = [*base_command, "--collect-only", f"--toffee-ut-cases={cases_file}",
                           "-o", f"cache_dir={folder / 'cache'}", f"--basetemp={folder / 'tmp'}", *targets]
                try:
                    code, interrupted = execute(collect, root, folder / "stdout.log", folder / "stderr.log",
                                                timeout, cancelled, progress, env)
                    if code or interrupted or not cases_file.is_file():
                        with (folder / "stderr.log").open("rb") as stderr, (folder / "stdout.log").open("rb") as stdout:
                            log = stderr if stderr.seek(0, os.SEEK_END) else stdout
                            size = log.seek(0, os.SEEK_END)
                            log.seek(max(0, size - 1000))
                            detail = log.read().decode(errors="replace").strip()
                        error_code = interrupted.upper() if interrupted else "RUN_INCOMPLETE"
                        raise ValueError(f"Cannot collect the current full selection. {interrupted or detail}")
                    collection = json.loads(cases_file.read_bytes())
                    nodes = collection["collection"]
                    if (not collection["collect_only"] or collection["errors"] or collection["deselected"]
                            or not nodes or len(nodes) != len(set(nodes))):
                        raise ValueError("The full pytest collection is empty, deselected, or has collection errors")
                    expected_nodes = set(nodes)
                    if source_identity(root, workspace, extra_inputs) != before:
                        raise RunSourceStale("Inputs changed during full collection; finish edits and retry RunToffee()")
                except (ValueError, KeyError, TypeError, OSError):
                    direct_path(destination).mkdir(exist_ok=True)
                    for filename in ("stdout.log", "stderr.log", "cases.json"):
                        if (folder / filename).is_file():
                            shutil.copyfile(folder / filename, destination / filename)
                    raise
        stdout_path, stderr_path = results / f".{run_id}.stdout", results / f".{run_id}.stderr"
        returncode, interrupted = execute(command, root, stdout_path, stderr_path, timeout, cancelled, progress, env)
        direct_path(destination).mkdir(exist_ok=True)
        stdout_path.replace(destination / "stdout.log")
        stderr_path.replace(destination / "stderr.log")
        if interrupted:
            error_code = interrupted.upper()
            raise ValueError("Test execution did not finish")
        files = {"cases.json": cached_digest(destination / "cases.json")}
        case_data = json.loads((destination / "cases.json").read_bytes())
        if not isinstance(case_data, dict):
            raise ValueError("Run evidence needs a case object")
        requested_nodes.update(dict.fromkeys(case_data.get("collection", ())))
        manifest = json.loads((destination / "manifest.json").read_bytes())
        if not isinstance(manifest, dict):
            raise ValueError("Run evidence needs a manifest object")
        if manifest.get("state") == "committed" and any(row.get("vendor_coverage") for row in case_data["cases"].values()):
            from .vendor_coverage import publish_vendor_coverage

            def process(argv, log):
                """Run the coverage processor under the same cancellation policy as pytest."""
                code, stopped = execute(argv, destination, log, log.with_suffix(".stderr"), timeout, cancelled, progress, env)
                if stopped or code:
                    raise ValueError(f"Native coverage processing failed ({stopped or code}); see {log.relative_to(root)}")

            publish_vendor_coverage(Path(workspace).resolve(), destination, manifest, case_data["cases"], process)
        files["manifest.json"] = cached_digest(destination / "manifest.json")
        after = source_identity(root, workspace, extra_inputs)
        if after != before:
            raise RunSourceStale("Sources changed during the run; rerun after edits finish")
        waves = {}
        for case in case_data["cases"].values():
            for wave in case.get("waveforms", ()):
                relative = wave["path"]
                path = local_path(root, relative)
                if not path.resolve().is_relative_to(destination.resolve()) or wave["native_dut"] not in case["native_duts"]:
                    raise ValueError(f"Waveform is outside its run or DUT: {relative}")
                if relative not in waves:
                    waves[relative] = list(file_revision(path))
        coverage_revisions = {}
        for artifact in manifest.get("artifacts", ()):
            kind = artifact["kind"]
            if kind in {"native", "native_summary", "functional", "html", "vendor_html", "native_viewers"}:
                _, relative, revision = coverage_artifact_revision(destination, artifact)
                if kind not in {"html", "vendor_html", "native_viewers"}:
                    coverage_revisions[relative] = list(revision)
        record = {"schema_version": 2, "run": run, "dut": dut, "order": order,
                  "selection": {"targets": targets, "keyword": keyword, "markers": markers},
                  "full_selection": full_requested and not case_data.get("deselected"),
                  "runtime": runtime, "seed": seed, "returncode": returncode, "files": files,
                  "attachments": [name for name in ("stdout.log", "stderr.log", "junit.xml")
                                  if (destination / name).is_file()],
                  "line_coverage_required": line_coverage_required, "waveforms": waves,
                  "coverage_revisions": coverage_revisions, "extra_inputs": extra_inputs, "source_after": after}
        record["signature"] = _signature(workspace, record)
        checked = validate_run(workspace, project, record, current=False)
        if expected_nodes is not None:
            if not record["full_selection"] or set(checked["cases"]["collection"]) != expected_nodes:
                raise ValueError("Full execution differs from the collected selection")
        cases = checked["cases"]["cases"]
        outcomes = {node: row["status"] for node, row in cases.items()}
        if full_requested and not record["full_selection"]:
            outcomes.clear()
        state = finish_run(workspace, project, dut, run, order, seed, outcomes, full=record["full_selection"],
                           receipt=record, coverage_baseline=coverage_batch.baseline if coverage_batch is not None else None)
    except (ValueError, KeyError, TypeError, OSError) as error:
        cleanup_error = None
        if error_code in {"CANCELLED", "TIMEOUT"}:
            try:
                scratch = direct_path(destination / "_workers")
                if scratch.is_dir():
                    shutil.rmtree(scratch)
            except (OSError, ValueError) as failure:
                cleanup_error = str(failure)
        state = finish_run(workspace, project, dut, run, order, seed, requested_nodes,
                           full=full_requested, error=error_code)
        if cleanup_error:
            state["cleanup_error"] = cleanup_error
        return {"ok": False, "error_code": error_code, "run": run, **state,
                "error": str(error), "next_action": "Inspect this run's logs and rerun the affected selection."}
    if state["full_run"] == run:
        try:
            state["pruned_runs"] = prune_runs(workspace, project, dut)
        except (OSError, ValueError) as cleanup_error:
            state["cleanup_error"] = str(cleanup_error)
    return run_result(root, checked, state, **({"coverage_batch": batch_report} if batch_report is not None else {}))


def run_result(root, checked, state, **details):
    """Present the same recorded outcomes for executed and reused full evidence."""
    record, cases = checked["record"], checked["cases"]["cases"]
    run = record["run"]
    folder = local_path(root, run)
    coverage_reports = {}
    native_metrics = {}
    for artifact in checked["manifest"].get("artifacts", ()):
        if artifact["kind"] in {"functional", "html", "vendor_html", "native_viewers"}:
            path = Path(artifact["path"])
            coverage_reports[artifact["kind"]] = f"{run}/{path.relative_to(folder).as_posix()}"
        if artifact.get("metrics"):
            native_metrics[artifact["build"]["build_id"]] = {"simulator": artifact["build"]["simulator"],
                "name": artifact["build"]["name"], "metrics": artifact["metrics"]}
    failures = [{"nodeid": nodeid, "status": row["status"],
                 "phases": {key: value for key, value in row["phases"].items() if value.get("failure")}}
                 for nodeid, row in cases.items() if row["status"] in {"FAIL", "ERROR", "XPASS", "INCOMPLETE"}]
    uncertain = [{"nodeid": nodeid, **row["phases"]["call"]["uncertain"]}
                 for nodeid, row in cases.items() if row["status"] == "UNCERTAIN"]
    return {"ok": True, "run": run, **state, **details, "tests": checked["cases"]["counts"],
            "full_selection": record["full_selection"], "failures": failures[:12],
            "failures_total": len(failures), "uncertain": uncertain[:12], "uncertain_total": len(uncertain),
            "artifact_manifest": f"{run}/manifest.json", "coverage_reports": coverage_reports,
            **({"native_metrics": native_metrics} if native_metrics else {}),
            "next_action": "Classify each failure and unresolved scenario; then call Check."}
