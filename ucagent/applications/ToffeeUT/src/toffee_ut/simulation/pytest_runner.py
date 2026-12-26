"""Run Toffee with the selected interpreter and bind validated artifacts to source bytes."""

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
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

from .build_receipts import native_build_records, selected_wrapper, validate_package_receipts
from .dut_build import LINE_COVERAGE_SIMULATORS, package_entry, resolve_simulator
from ..workspace.testbench_analysis import case_input_changes, collect_test_files
from ..workspace.paths import cached_digest, direct_path, file_revision, local_path, source_identity, write_json
from ..workspace.layout import project_layout
from ..workspace.project_setup import check_layout, package_root
from .process import execute, pytest_command, pytest_environment


MAX_RUN_SEED = 2**31 - 1
SUPPORTED_TOFFEE = SpecifierSet(">=2.5.0,<3")


def runtime_info():
    """Reject a mixed or incorrect Toffee installation in the selected interpreter."""
    try:
        import toffee
        version = metadata.version("uc-toffee")
        xcomm_version = metadata.version("uc-xcomm")
    except (ImportError, metadata.PackageNotFoundError) as error:
        raise ValueError("无法导入 toffee 或读取 Toffee 版本，测试运行环境不可用；"
                         "请让运维人员修复 ToffeeUT 环境后重试。") from error
    expected = metadata.distribution("uc-toffee").locate_file("toffee/__init__.py")
    if not toffee.__file__ or Path(toffee.__file__).resolve() != Path(expected).resolve():
        raise ValueError("Toffee 的加载路径与当前安装的发行包冲突，请让运维人员检查测试环境后重试。")
    if (version not in SUPPORTED_TOFFEE
            or not all(hasattr(toffee, key) for key in ("Execution", "CoverGroupDef", "Scoreboard"))):
        raise ValueError("当前测试运行环境不兼容（Toffee 版本不在受支持范围，或缺少 Execution/CoverGroupDef/Scoreboard）；"
                         "请让运维人员修复 ToffeeUT 环境后重试。")
    return {"python": sys.executable, "toffee_version": version, "toffee_module": toffee.__file__,
            "xcomm_version": xcomm_version}


def configured_seed(cfg):
    """Read an optional fixed task seed without requiring workflow-only configuration."""
    runtime = cfg.get_value("runtime_options", None) if cfg is not None else None
    return runtime.get_value("ut_run_seed", None) if runtime is not None else None


class RunNotApplicable(ValueError):
    """A recorded run needs replacement for the current execution conditions."""


class RunBuildStale(RunNotApplicable):
    """A native build file referenced by a recorded run changed or disappeared."""


class RunSourceStale(RunNotApplicable):
    """The recorded run describes a previous set of test inputs."""

    def __init__(self, message, changed=()):
        super().__init__(message)
        self.changed = tuple(changed)


class RunCoveragePreflight(ValueError):
    """An explicitly supplied coverage comparison or full execution request is invalid."""


def validate_run(workspace, project, record, *, current=True, historical=False):
    """Check run identity, recorded inputs, and case results against the manifest."""
    if not isinstance(record, dict) or record.get("schema_version") != 3:
        raise ValueError("Expected a schema 3 run record; preserve this archive and use RunToffee() for a fresh run.")
    documents = {"cases.json", "manifest.json"}
    if not isinstance(record.get("files"), dict) or not documents <= record["files"].keys():
        raise ValueError("Run receipt must include cases.json and manifest.json; call RunToffee() again.")
    if type(record.get("line_coverage_required")) is not bool or not isinstance(record.get("waveforms"), dict):
        raise ValueError("运行回执缺少明确的 line_coverage_required 布尔值或 waveforms 字典，"
                         "无法按当前规则核对覆盖与波形；请重新调用 RunToffee() 生成完整回执。")
    root = local_path(workspace, project, allow_root=True).resolve()
    run = local_path(root, record["run"])
    if not run.is_relative_to(root / "results"):
        raise ValueError(f"运行目录 {record['run']} 不在 results/ 之下；请只使用 RunToffee() 产生的 results/<run-id> 回执。")
    metadata_files = {}
    for relative in documents:
        path = local_path(run, relative)
        if not path.is_file():
            raise FileNotFoundError(f"Run artifact is missing: {relative}")
        revision = file_revision(path)
        if cached_digest(path, revision) != record["files"][relative]:
            raise ValueError(f"运行工件 {relative} 已改动或缺失，当前内容摘要与回执 files[{relative!r}] 不一致；"
                             "请重新调用 RunToffee() 生成新回执。")
        metadata_files[relative] = json.loads(path.read_bytes())
        if file_revision(path) != revision:
            raise ValueError(f"运行工件 {relative} 在读取过程中又被改动，回执无法绑定稳定内容；请重新调用 RunToffee()。")
    if current:
        if record.get("runtime") != runtime_info():
            raise RunNotApplicable("运行时的执行环境（Python/Toffee）与当前环境不一致，旧回执不能作为当前全量证据；"
                                   "请调用 RunToffee() 获取新的全量证据。")
        actual = source_identity(root, workspace, record["extra_inputs"])
        expected = record["source_after"]
        if actual != expected:
            changed = sorted(name for name in actual.keys() | expected.keys() if actual.get(name) != expected.get(name))
            raise RunSourceStale(f"运行回执已不适用于当前输入来源（source_after 与当前 source_identity 不一致，"
                                 f"共 {len(changed)} 个来源变化）；请完成编辑后重新调用 RunToffee()。", changed)
    cases, manifest = metadata_files["cases.json"], metadata_files["manifest.json"]
    if not isinstance(cases, dict) or not isinstance(manifest, dict):
        raise ValueError("运行证据的 cases.json 和 manifest.json 都必须是对象；请重新调用 RunToffee()。")
    if cases["errors"] or cases["collect_only"] or not cases["cases"]:
        raise ValueError("运行存在收集错误、仍处于 collect-only 或没有实际执行用例，不能作为执行证据；"
                         "请先修复收集问题，再重新运行。")
    if manifest.get("state") != "committed" or not manifest.get("coverage_complete"):
        raise ValueError("Toffee 没有提交完整的运行工件（manifest.state 不是 committed 或 coverage_complete 不为真）；"
                         "请检查本次运行日志后重新运行。")
    from toffee.outcomes import case_status
    statuses = {node: case_status(row["phases"]) for node, row in cases["cases"].items()}
    counts = dict(Counter(statuses.values()))
    if (set(cases["collection"]) != set(cases["cases"]) or len(cases["collection"]) != len(cases["cases"])
            or any(row["status"] != statuses[node] for node, row in cases["cases"].items())
            or counts != cases["counts"] or counts != manifest.get("tests")):
        raise ValueError("RUN_EVIDENCE_MISMATCH：用例结果与 manifest 记录不一致，"
                         "cases.json 的 collection、逐例 status、counts 与 manifest.tests 必须完全对应；"
                         "请重新运行，不要手工修改工件。")
    if record["returncode"] != cases["exitstatus"] or record["returncode"] != manifest.get("pytest_exitstatus"):
        raise ValueError("RUN_EVIDENCE_MISMATCH：进程退出码与 cases.json 的 exitstatus 或 "
                         "manifest 的 pytest_exitstatus 不一致；请重新运行。")
    if "INCOMPLETE" in cases["counts"]:
        raise ValueError("至少一个用例的执行阶段不完整（counts 含 INCOMPLETE），不能作为通过证据；"
                         "请检查该用例的日志并重新运行。")
    # In a historical read, interpret paths from the recorded case collection as
    # identities, not as authority to access a former checkout. This does not
    # validate the current native package or grant permission to rerun it.
    origin = cases.get("rootdir")
    if not isinstance(origin, str) or not Path(origin).is_absolute() or ".." in Path(origin).parts:
        raise ValueError('运行没有记录有效的项目根目录（cases.json 的 rootdir 必须是绝对路径且不含 ..）；请重新运行。')
    origin = Path(origin)
    builds = native_build_records(manifest)
    if not historical:
        if origin != root:
            raise ValueError(f"该运行属于另一个项目位置：{origin}；当前项目根为 {root}，"
                             "请为当前项目重新运行，不能跨项目复用回执。")
        for build in builds:
            for filename, expected in build.get("files", {}).items():
                path = Path(filename)
                if not path.resolve().is_relative_to(Path(workspace).resolve()):
                    raise ValueError(f"原生构建输入 {filename} 不在工作区内，无法核对；请使用工作区内的构建文件重新运行。")
                if not path.is_file() or cached_digest(path) != expected:
                    raise RunBuildStale(f"原生构建输入 {filename} 已改动，旧运行不能作为当前全量证据；"
                                        "请调用 RunToffee() 获取新的全量。")
    if not isinstance(record["full_selection"], bool) or record["full_selection"] and cases.get("deselected"):
        raise ValueError("运行选择漏掉了已收集的用例（full_selection 为真但 cases.json 记录了 deselected）；"
                         "请重新获取完整选择。")
    if type(record.get("seed")) is not int or cases.get("requested_seed") != record["seed"]:
        raise ValueError("Run seed differs from cases.json requested_seed")
    return {"record": record, "cases": cases, "manifest": manifest}


def current_run(workspace, project, dut=None, *, full=False, nodeid=None, seed=None):
    """Read the selected DUT's full run, one node's delta, or its latest attempt."""
    from .run_state import read_run_state

    root = local_path(workspace, project, allow_root=True)
    if dut is None:
        names = sorted(path.name.removesuffix("-runs.json") for path in (root / "results").glob("*-runs.json"))
        if len(names) > 1:
            raise ValueError("存在多个 DUT 的运行记录，无法确定要读取哪一个；请在调用中显式指定 DUT。")
        if not names:
            raise FileNotFoundError("No published DUT run index; call RunToffee() for a full run.")
        dut, = names
    state = read_run_state(workspace, project, dut)
    if nodeid is not None:
        attempts = state['case_attempts']
        for checked, _ in current_case_runs(workspace, project, dut, nodeid=nodeid, state=state, seed=seed):
            attempt = attempts.get(f"{checked['record']['seed']}:{nodeid}")
            return {**checked, "case_attempt": attempt}
        attempt = max((row for row in attempts.values() if row['nodeid'] == nodeid
                       and (seed is None or row['seed'] == seed)), key=lambda row: row['order'], default=None)
        detail = f"最近一次尝试：{attempt['run']}（{attempt['status']}）。" if attempt else ""
        raise ValueError(f"没有 {nodeid} 的当前执行证据。{detail}"
                         "请用当前 build 和同一 seed 对该节点运行 RunToffee(targets=[...]) 后再读取。")
    entry = state["full" if full else "latest"]
    if entry is None:
        scope = "完整 " if full else ""
        raise FileNotFoundError(f"没有 {dut} 的{scope}运行记录；请为这个选择调用 RunToffee() 生成运行证据。")
    if entry["status"] != "complete":
        raise ValueError(f"{entry['run']} 的状态是 {entry['status']}，不是 complete；"
                         "请先查看该次尝试的日志，处理失败后再重试。")
    record = _run_record(workspace, project, entry["run"], entry["receipt_digest"])
    checked = validate_run(workspace, project, record)
    if full:
        from .run_state import case_publication
        population = {node: case_publication(case) for node, case in checked["cases"]["cases"].items()}
        if record["seed"] != entry["seed"] or population != entry["population"]:
            raise ValueError(f"{entry['run']}: case population differs from published selection")
    if checked['record'].get('order') != entry['order']:
        raise ValueError(f"{entry['run']}: receipt order differs from the published DUT index; preserve it and rerun.")
    if checked["record"]["dut"] != dut or (full and not checked["record"]["full_selection"]):
        raise ValueError(f"{entry['run']} 与请求的 DUT 和选择不一致"
                         f"（请求 dut={dut!r}、full={full}；"
                         f"回执 dut={checked['record']['dut']!r}、full_selection={checked['record']['full_selection']}）；"
                         "请选择匹配的运行或重新获取全量。")
    if seed is not None and checked["record"]["seed"] != seed:
        raise RunNotApplicable(f"运行回执的 seed={checked['record']['seed']} 与请求的 seed={seed} 不一致；"
                               "请调用 RunToffee() 获取新的全量证据。")
    return checked


def archived_run(workspace, project, run, *, current=True, historical=False):
    """Read an explicit recorded run, requiring current sources unless used as a baseline."""
    if historical and current:
        raise ValueError('历史读取（historical=True）不能同时校验当前输入和构建路径；请二选一。')
    record = _run_record(workspace, project, run)
    return validate_run(workspace, project, record, current=current, historical=historical)


def _run_record(workspace, project, run, expected_digest=None):
    """Read the published input snapshot independently of the result documents."""
    if not isinstance(run, str) or not re.fullmatch(r"results/[a-zA-Z0-9][a-zA-Z0-9_.-]*", run):
        raise ValueError(f"请选择一个项目内相对路径的运行目录 results/<run-id>；收到的 run={run!r} 不合规。")
    root = local_path(workspace, project, allow_root=True).resolve()
    folder = local_path(root, run)
    receipt = local_path(folder, "receipt.json")
    if folder.resolve() != folder or receipt.is_symlink():
        raise ValueError("请通过原始路径选择运行目录和 receipt.json，不要经由符号链接访问。")
    data = receipt.read_bytes()
    if expected_digest is not None and sha256(data).hexdigest() != expected_digest:
        raise ValueError(f"{run}/receipt.json differs from the published run")
    record = json.loads(data)
    if not isinstance(record, dict) or record.get("run") != run:
        raise ValueError(f"运行目录 {run} 与 receipt.json 中记录的 run 不一致；"
                         "请选择匹配的目录。")
    return record


def current_case_runs(workspace, project, dut, *, nodeid=None, seed=None, state=None, sources=None, runtime=None,
                      exclusions=None, unresolved=None):
    """Yield verified cases and separately account for unreadable current publications.

    Exclusions are bounded examples for diagnostics. Unresolved entries retain
    every affected node, including its original role, until superseded.
    """
    from .run_state import case_publication, read_run_state

    if state is None:
        state = read_run_state(workspace, project, dut)
    if exclusions is not None:
        latest = state.get("latest")
        if latest and latest["status"] != "complete":
            exclusions["incomplete"] = {"run": latest["run"], "status": latest["status"]}
        elif not latest and not state["delta"] and not state["full"]:
            exclusions["no_run"] = {}
    root = local_path(workspace, project, allow_root=True)
    runtime = runtime_info() if runtime is None else runtime
    snapshots = {}
    selections = {}
    publications = {}
    for entry in sorted(state['delta'].values(), key=lambda row: -row['order']):
        node = entry['nodeid']
        if entry["status"] != "complete" or (nodeid is not None and node != nodeid):
            continue
        if seed is not None and entry["seed"] != seed:
            if exclusions is not None:
                exclusions.setdefault("seed_mismatch", {"run": entry["run"], "seed": entry["seed"], "nodeid": node})
            continue
        selections.setdefault(entry["run"], {})[node] = entry
        publications[entry["run"]] = entry
    baseline = state["full"]
    if baseline is not None:
        selections[baseline["run"]] = baseline["population"]
        publications[baseline["run"]] = baseline
    credited = set()
    test_files = None
    for run, population in selections.items():
        entry = publications[run]
        nodes = population.keys() - credited
        if nodeid is not None:
            nodes &= {nodeid}
        if seed is not None and entry["seed"] != seed:
            if exclusions is not None:
                exclusions.setdefault("seed_mismatch", {"run": run, "seed": entry["seed"]})
            continue
        affected = set()
        try:
            record = _run_record(workspace, project, run, entry["receipt_digest"])
            if record["order"] != entry["order"] or record["seed"] != entry["seed"]:
                raise ValueError(f"{run}: receipt differs from published selection")
            if record["dut"] != dut:
                if exclusions is not None:
                    exclusions.setdefault("dut_mismatch", {"run": run, "dut": record["dut"]})
                continue
            if seed is not None and record["seed"] != seed:
                if exclusions is not None:
                    exclusions.setdefault("seed_mismatch", {"run": run, "seed": record["seed"]})
                continue
            if runtime is not None and record.get("runtime") != runtime:
                if exclusions is not None:
                    exclusions.setdefault("runtime_changed", {"run": run})
                continue
            current = sources
            if current is None:
                extra = tuple(record["extra_inputs"])
                if extra not in snapshots:
                    snapshots[extra] = source_identity(root, workspace, extra)
                current = snapshots[extra]
            if current != record["source_after"]:
                if test_files is None:
                    defaults = default_targets(root, project_layout(workspace, dut, project))
                    test_files = {path.relative_to(root).as_posix() for path in collect_test_files(root, defaults)
                                  if path.name not in {"conftest.py", "__init__.py"}}
                collected_files = {node.partition("::")[0] for node in population}
                removed = collected_files - current.keys()
                affected = case_input_changes(root, workspace, record["source_after"], current, test_files | removed)
                if affected is None and exclusions is None:
                    continue
            checked = validate_run(workspace, project, record, current=False)
            cases = checked["cases"]["cases"]
            if ((entry is baseline and cases.keys() != population.keys()) or any(
                    node not in cases or any(population[node][k] != v
                                             for k, v in case_publication(cases[node]).items())
                    for node in nodes)):
                # A conflicting index cannot prove a role exclusion or an empty selection.
                if entry is baseline:
                    nodes |= cases.keys() - credited
                    if nodeid is not None:
                        nodes &= {nodeid}
                population = None
                raise ValueError(f"{run}: case population differs from published selection")
        except (OSError, ValueError, KeyError, TypeError) as error:
            # An unreadable completed delta cannot be replaced with an older verdict silently.
            if exclusions is not None:
                reason = "build_changed" if isinstance(error, RunBuildStale) else "invalid_receipt"
                exclusions.setdefault(reason, {"run": run, "detail": str(error)[:300]})
            if affected is None or isinstance(error, RunBuildStale):
                continue
            for node in sorted(nodes):
                if node.partition("::")[0] in affected:
                    continue
                credited.add(node)
                if unresolved is not None:
                    info = population[node] if population is not None else {"result": None, "published": entry.get("published")}
                    unresolved.append({**info, "nodeid": node, "run": run, "seed": entry["seed"]})
            continue
        selected = {node for node in nodes if affected is not None and node.partition("::")[0] not in affected}
        if exclusions is not None and "source_changed" not in exclusions and nodes != selected:
            previous = record["source_after"]
            changed = sorted(name for name in previous.keys() | current.keys() if previous.get(name) != current.get(name))
            exclusions["source_changed"] = {"run": run, "nodeid": min(nodes - selected), "changed": changed[:6]}
        if selected:
            credited.update(selected)
            if entry is not baseline:
                # The selection may have started before a concurrent full, but finished after it.
                checked['published'] = entry["published"]
            yield checked, {node: cases[node] for node in sorted(selected)}


def default_targets(root, layout):
    """Resolve the full-selection paths shared by preflight and the runner."""
    defaults = list(layout["tests"])
    if (root / "testbenches/shared/tests").is_dir():
        defaults.append("testbenches/shared/tests")
    return defaults


def is_full_selection(targets, defaults, *, keyword, markers):
    """Full execution selects all registered targets, with no pytest filters."""
    return not keyword and not markers and set(targets or defaults) == set(defaults)


def _read_run_document(path):
    """Return parsed metadata and the exact file revision seen during the read."""
    revision = file_revision(path)
    data = json.loads(path.read_bytes())
    if file_revision(path) != revision:
        raise ValueError(f"{path.name} 在读取过程中发生变化，无法发布本次运行记录；请重新运行。")
    if not isinstance(data, dict):
        raise ValueError(f"Run evidence {path.name} must contain a JSON object")
    return data, revision


class RunBuildMismatch(ValueError):
    """The selected native package does not match its inputs or the requested build."""


def check_run_build(workspace, layout, build_options):
    """Use the wrapper gate's receipt policy before executing or reusing a run."""
    try:
        return validate_package_receipts(workspace, layout, expected_options=build_options)
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise RunBuildMismatch(str(error)) from error


def run_tests(workspace, dut, project="ut_project", targets=None, *, keyword="", markers="",
              workers=1, timeout=1200, seed=1, cancelled=lambda: False, progress=lambda message: None,
              python_paths=(), waveforms=True, line_coverage_required=None, expected_sources=None,
              coverage_batch=None, thresholds=None, simulator=None, build_options=None):
    """Execute selected real tests and retain partial logs on cancellation or timeout."""
    root = local_path(workspace, project, allow_root=True)
    results = local_path(workspace, (Path(project) / "results").as_posix())
    from .native_coverage import COVERAGE_ARTIFACT_KINDS, REVISION_ARTIFACT_KINDS, coverage_artifact_revision
    from .run_state import edit_run_state, finish_run, prune_runs

    layout = project_layout(workspace, dut, project)
    build = check_run_build(workspace, layout, build_options)
    check_layout(root)
    if line_coverage_required is None or simulator is not None:
        simulator = resolve_simulator(package_entry(workspace, layout), layout['export_name'], configured=simulator)
        if line_coverage_required is None:
            line_coverage_required = simulator in LINE_COVERAGE_SIMULATORS
        elif line_coverage_required and simulator not in LINE_COVERAGE_SIMULATORS:
            raise ValueError(f'{simulator} has no physical-line gate')
    from ..workspace.specifications import contracts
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
    full_requested = is_full_selection(targets, defaults, keyword=keyword, markers=markers)
    results.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8]
    run = f"results/{run_id}"
    destination = direct_path(local_path(root, run))
    # Use Toffee's managed pytest backend directly, preserving the resolved
    # plugin import roots instead of the CLI prepending its installation root.
    base_command = [*pytest_command(plugins=("toffee_ut.pytest_plugin",)), f"--toffee-ut-seed={seed}"]
    if simulator is not None:
        wrapper = selected_wrapper(layout)
        base_command.extend(['--toffee-ut-simulator', simulator, wrapper['class'], wrapper['source']])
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
    env = pytest_environment([*python_paths, Path(__file__).resolve().parents[2], package_root(root), Path(workspace).resolve()])
    before = source_identity(root, workspace, extra_inputs)
    if expected_sources is not None and before != expected_sources:
        return {"ok": False, "error_code": "UT_COVERAGE_PREFLIGHT", "error": "Inputs changed after targeted preflight",
                "next_action": "Verify the current exact-node batch before requesting full execution."}
    expected_nodes, batch_report = None, None
    if coverage_batch is not None:
        from .coverage_comparison import check_coverage_batch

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
        cases_file = destination / "cases.json"
        manifest_file = destination / "manifest.json"
        case_data, cases_revision = _read_run_document(cases_file)
        requested_nodes.update(dict.fromkeys(case_data.get("collection", ())))
        manifest, manifest_revision = _read_run_document(manifest_file)
        if manifest.get("state") == "committed" and any(row.get("vendor_coverage") for row in case_data["cases"].values()):
            from .vendor_coverage import publish_vendor_coverage, vendor_inputs

            def process(argv, log):
                """Run the coverage processor under the same cancellation policy as pytest."""
                nonlocal error_code
                code, stopped = execute(argv, destination, log, log.with_suffix(".stderr"), timeout, cancelled, progress, env)
                if stopped == 'cancelled' or cancelled():
                    error_code = 'CANCELLED'
                    raise InterruptedError('Native coverage processing cancelled')
                if stopped == 'timeout':
                    if line_coverage_required:
                        error_code = 'TIMEOUT'
                    raise TimeoutError(f'Native coverage processing timed out; see {log.relative_to(root)}')
                if code:
                    raise ValueError(f"Native coverage processing failed ({stopped or code}); see {log.relative_to(root)}")

            # Build identity is mandatory even when vendor report generation is optional.
            groups = list(vendor_inputs(Path(workspace).resolve(), destination, case_data['cases']))
            manifest['native_builds'] = [group['build'] for group in groups]
            if any(group['inputs'] for group in groups):
                staged = {**manifest, 'artifacts': list(manifest['artifacts'])}
                try:
                    publish_vendor_coverage(destination, staged, groups, process)
                except (ValueError, KeyError, TypeError, OSError, RuntimeError, ImportError) as error:
                    if isinstance(error, InterruptedError):
                        error_code = 'CANCELLED'
                        raise
                    failure = 'TIMEOUT' if isinstance(error, TimeoutError) else 'UT_VENDOR_COVERAGE_FAILED'
                    if line_coverage_required:
                        error_code = failure
                        raise
                    manifest['vendor_coverage_error'] = {
                        'error_code': failure,
                        'error': 'Optional native coverage report unavailable. Inspect the run logs with the operator.'}
                else:
                    manifest = staged
            if cancelled():
                error_code = 'CANCELLED'
                raise InterruptedError('Native coverage processing cancelled')
            if file_revision(manifest_file) != manifest_revision:
                raise ValueError('manifest.json changed during vendor coverage processing; rerun.')
            write_json(manifest_file, manifest)
            manifest, manifest_revision = _read_run_document(manifest_file)
        # Bind the exact file versions read above to the run.
        files = {"cases.json": cached_digest(cases_file, cases_revision),
                 "manifest.json": cached_digest(manifest_file, manifest_revision)}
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
            if kind in COVERAGE_ARTIFACT_KINDS:
                _, relative, revision = coverage_artifact_revision(destination, artifact)
                if kind in REVISION_ARTIFACT_KINDS:
                    coverage_revisions[relative] = list(revision)
        record = {"schema_version": 3, "run": run, "dut": dut, "order": order,
                  "selection": {"targets": targets, "keyword": keyword, "markers": markers},
                  "full_selection": full_requested and not case_data.get("deselected"),
                  "runtime": runtime, "seed": seed, "returncode": returncode, "files": files,
                  "attachments": [name for name in ("stdout.log", "stderr.log", "junit.xml")
                                  if (destination / name).is_file()],
                  "line_coverage_required": line_coverage_required, "waveforms": waves,
                  "coverage_revisions": coverage_revisions, "extra_inputs": extra_inputs, "source_after": after}
        checked = validate_run(workspace, project, record, current=False)
        if expected_nodes is not None:
            if not record["full_selection"] or set(checked["cases"]["collection"]) != expected_nodes:
                raise ValueError("Full execution differs from the collected selection")
        cases = checked["cases"]["cases"]
        if check_run_build(workspace, layout, build_options) != build:
            raise RunBuildMismatch("构建回执在运行期间发生变化，请核对当前 DUT 包后重新运行。")
        state = finish_run(workspace, project, dut, run, order, seed, cases, full=record["full_selection"],
                           receipt=record, coverage_baseline=coverage_batch.baseline if coverage_batch is not None else None)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, ImportError) as error:
        if isinstance(error, RunBuildMismatch):
            error_code = "UT_WRAPPER_BUILD_EVIDENCE"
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
        next_action = "Inspect this run's logs and rerun the affected selection."
        if error_code == 'UT_VENDOR_COVERAGE_FAILED':
            next_action = 'Ask the operator to check the required native coverage processor and run logs, then rerun.'
        return {"ok": False, "error_code": error_code, "run": run, **state,
                "error": str(error), "next_action": next_action}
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
                 for nodeid, row in cases.items() if row["status"] in {"FAIL", "ERROR", "XPASS"}]
    uncertain = [{"nodeid": nodeid, **row["phases"]["call"]["uncertain"]}
                 for nodeid, row in cases.items() if row["status"] == "UNCERTAIN"]
    return {"ok": True, "run": run, **state, **details, "tests": checked["cases"]["counts"],
            "full_selection": record["full_selection"], "failures": failures[:12],
            "failures_total": len(failures), "uncertain": uncertain[:12], "uncertain_total": len(uncertain),
            "artifact_manifest": f"{run}/manifest.json", "coverage_reports": coverage_reports,
            **({"vendor_coverage_error": checked["manifest"]["vendor_coverage_error"]}
               if "vendor_coverage_error" in checked["manifest"] else {}),
            **({"native_metrics": native_metrics} if native_metrics else {}),
            "next_action": "Classify each failure and unresolved scenario; then call Check."}
