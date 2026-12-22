"""Build and run a UVM testbench with configurable VCS commands."""

from collections.abc import Sequence
import fcntl
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import os
from pathlib import Path
import re
import signal
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic
from typing import Literal

from ucuvmgen.resources import base_source_root, uvm_home
from ucuvmgen.testbench import generate_tb

from .compile_inputs import fingerprint_compile_inputs
from .description import load_description
from .plan_schema import load_case_ids


VCS_COVERAGE_METRICS = "line+cond+branch+tgl+fsm+assert"
RUN_STOP_REQUEST = "stop_request.json"
_UVM_VERBOSITY_OPTION = "+UVM_VERBOSITY="


DEFAULT_RUN_SETTINGS = {
    "cases": "all",
    "seeds": [1],
    "jobs": "auto",
    "compile_timeout_seconds": 600,
    "timeout_seconds": 60,
}
DEFAULT_CONFIG = {
    **DEFAULT_RUN_SETTINGS,
    "compile_command": [
        "vcs", "-full64", "-sverilog", "-timescale=1ns/1ps",
        "-cm", VCS_COVERAGE_METRICS, "{compile_args}", "-o", "{simv}",
    ],
    "run_command": [
        "{simv}", "-no_save", "+UVM_TESTNAME={test_name}", "+ntb_random_seed={seed}",
        "+UVM_VERBOSITY=UVM_MEDIUM",
        "-cm", VCS_COVERAGE_METRICS, "-cm_name", "{coverage_test_name}", "-cm_dir", "{coverage_dir}",
    ],
}
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_UVM_COUNT = re.compile(r"^\s*(UVM_ERROR|UVM_FATAL)\s*:\s*(\d+)\s*$")


def _command(config: dict, key: str, allowed: set[str], required: set[str]) -> None:
    argv = config[key]
    if not isinstance(argv, list) or not argv or not all(
        isinstance(word, str) and word.strip() and "\x00" not in word for word in argv
    ):
        raise ValueError(f"{key} 必须是非空的命令参数列表")
    found = {match for word in argv for match in _PLACEHOLDER.findall(word)}
    if found - allowed or required - found:
        raise ValueError(f"{key} 缺少占位符 {sorted(required - found)}，未知占位符 {sorted(found - allowed)}")
    if key == "compile_command" and (
        argv.count("{compile_args}") != 1 or any("{compile_args}" in word and word != "{compile_args}" for word in argv)
    ):
        raise ValueError("{compile_args} 必须作为单独的参数出现一次")


def validate_run_seeds(seeds: object, *, source: Path) -> None:
    if (
        not isinstance(seeds, list) or not seeds
        or not all(type(seed) is int and 1 <= seed <= 2**31 - 1 for seed in seeds)
        or len(seeds) != len(set(seeds))
    ):
        raise ValueError(f"{source}：seeds 应为不重复的正 32 位有符号整数列表")


def targeted_selection(plan: dict | None) -> dict | None:
    return {key: plan[key] for key in ("cases", "seeds") if key in plan} if plan else None


def _validate_timeout(config: dict, key: str, source: Path) -> None:
    if type(config[key]) is not int or config[key] < 1:
        raise ValueError(f"{source}：{key} 应为正整数秒数")


def _resolve_jobs(jobs: object, source: Path) -> int:
    if type(jobs) is int and jobs > 0:
        return jobs
    if jobs != "auto":
        raise ValueError(f"{source}：jobs 应为 auto 或正整数")

    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, NotImplementedError, OSError):
        cpus = getattr(os, "process_cpu_count", os.cpu_count)()
    available = cpus or 1
    limit = os.environ.get("UCAGENT_UVM_MAX_JOBS")
    if limit is None:
        return available
    try:
        cap = int(limit)
    except ValueError:
        cap = 0
    if cap < 1:
        raise ValueError("UCAGENT_UVM_MAX_JOBS 应为正整数")
    return min(available, cap)


def _validate_compile_command(config: dict) -> None:
    _command(config, "compile_command", {"compile_args", "simv"}, {"compile_args"})


def _validate_run_command(config: dict) -> None:
    _command(
        config, "run_command", {"simv", "test_name", "case_id", "seed", "coverage_dir", "coverage_test_name"},
        {"test_name", "seed"},
    )


def _run_with_verbosity(command: list[str], *, detailed: bool = False) -> list[str]:
    if detailed:
        return [word for word in command if not word.startswith(_UVM_VERBOSITY_OPTION)] + [
            f"{_UVM_VERBOSITY_OPTION}UVM_HIGH"
        ]
    if any(word.startswith(_UVM_VERBOSITY_OPTION) for word in command):
        return command
    return [*command, f"{_UVM_VERBOSITY_OPTION}UVM_MEDIUM"]


def same_run_commands(recorded: dict, current: dict) -> bool:
    return (
        recorded["compile_command"] == current["compile_command"]
        and _run_with_verbosity(recorded["run_command"]) == _run_with_verbosity(current["run_command"])
    )


def _read_run_overrides(source: Path) -> dict:
    overrides = load_description(source)
    if not isinstance(overrides, dict):
        raise ValueError(f"{source} 必须是运行配置对象")
    return overrides


def load_compile_config(project: Path) -> dict:
    source = project / "run.yaml"
    overrides = _read_run_overrides(source) if source.exists() else {}
    config = {key: overrides.get(key, DEFAULT_CONFIG[key]) for key in ("compile_command", "compile_timeout_seconds")}
    _validate_timeout(config, "compile_timeout_seconds", source)
    _validate_compile_command(config)
    return config


def load_run_config(
    project: Path, *, selection: dict | None = None, phase: Literal["config", "all"] = "all",
) -> dict:
    source = project / "run.yaml"
    overrides = _read_run_overrides(source)
    if unknown := overrides.keys() - DEFAULT_CONFIG.keys():
        raise ValueError(f"{source} 包含未知字段 {sorted(unknown)}")
    if "jobs" not in overrides:
        raise ValueError(f"{source}：缺少 jobs，请设置为 auto 或正整数")
    values = {**DEFAULT_CONFIG, **overrides, **(selection or {})}
    config = {key: values[key] for key in DEFAULT_RUN_SETTINGS}
    known_cases = load_case_ids(project / "testplan.yaml")
    chosen = config["cases"]
    if chosen == "all":
        config["cases"] = known_cases
    elif (
        not isinstance(chosen, list) or not chosen
        or not all(isinstance(case, str) and case in known_cases for case in chosen)
        or len(chosen) != len(set(chosen))
    ):
        raise ValueError(f"{source}：cases 应为 all 或不重复的已规划 case.id 列表")

    validate_run_seeds(config["seeds"], source=source)
    _validate_timeout(config, "compile_timeout_seconds", source)
    _validate_timeout(config, "timeout_seconds", source)
    jobs = _resolve_jobs(config["jobs"], source)
    if phase == "all":
        config["effective_jobs"] = min(jobs, len(config["cases"]) * len(config["seeds"]))
        config["compile_command"] = values["compile_command"]
        config["run_command"] = values["run_command"]
        _validate_compile_command(config)
        _validate_run_command(config)
        config["run_command"] = _run_with_verbosity(config["run_command"])
    return config


def _write_json(path: Path, data: dict) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)


def prepare_run(project: Path, *, targeted: dict | None = None) -> Path:
    config = load_run_config(project, selection=targeted_selection(targeted))
    return _allocate_run(project, config, targeted)


def prepare_rerun(project: Path, baseline: Path) -> Path:
    """Allocate a distinct run using the exact case, seed and command snapshot."""
    config = load_description(baseline / "config.json")
    _validate_run_command(config)
    selection = baseline / "targeted_plan.json"
    targeted = load_description(selection) if selection.is_file() else None
    return _allocate_run(project, config, targeted)


def _allocate_run(project: Path, config: dict, targeted: dict | None) -> Path:
    runs = project / "runs"
    runs.mkdir(exist_ok=True)
    number = max((int(entry.name) for entry in runs.iterdir() if re.fullmatch(r"[0-9]+", entry.name)), default=0)
    while True:
        number += 1
        target = runs / f"{number:03d}"
        try:
            target.mkdir()
        except FileExistsError:
            continue
        _write_json(target / "config.json", config)
        if targeted is not None:
            _write_json(target / "targeted_plan.json", targeted)
        return target


def _expand(argv: list[str], values: dict[str, str], compile_args: Sequence[str] = ()) -> list[str]:
    expanded = []
    for word in argv:
        if word == "{compile_args}":
            expanded.extend(compile_args)
        else:
            expanded.append(_PLACEHOLDER.sub(lambda key: values[key[1]], word))
    return expanded


def _kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def _wait_for_command(process: subprocess.Popen, timeout: int, stop_request: Path | None) -> str:
    deadline = monotonic() + timeout
    while True:
        remaining = deadline - monotonic()
        interval = min(remaining, 0.2) if stop_request is not None else remaining
        try:
            return "passed" if process.wait(timeout=max(0, interval)) == 0 else "failed"
        except subprocess.TimeoutExpired:
            if stop_request is not None and stop_request.is_file():
                _kill_group(process)
                return "cancelled"
            if monotonic() >= deadline:
                _kill_group(process)
                return "timeout"


def _run_command(
    argv: list[str], cwd: Path, log: Path, timeout: int, *, stop_request: Path | None = None,
) -> dict:
    begin = monotonic()
    status, returncode = "failed", None
    with log.open("w", encoding="utf-8") as stream:
        if stop_request is not None and stop_request.is_file():
            stream.write("Skipped command after a run stop request.\n")
            status = "cancelled"
        else:
            try:
                process = subprocess.Popen(argv, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
            except OSError as error:
                stream.write(f"{error}\n")
            else:
                try:
                    status = _wait_for_command(process, timeout, stop_request)
                    returncode = process.returncode
                except BaseException:
                    _kill_group(process)
                    raise
    return {"command": argv, "status": status, "exit_code": returncode, "elapsed_seconds": round(monotonic() - begin, 3)}


def _compile_args(project: Path, generated: Path, sources: list[Path]) -> list[str]:
    library = uvm_home() / "src"
    bases = base_source_root()
    agent_base, env_base = bases / "agent", bases / "env"
    top = generated / "tb_top.sv"
    sv_sources = [path for path in sources if path.suffix == ".sv" and path != top]
    test_sources = [path for path in sv_sources if path.relative_to(generated).parts[0] == "tests"]
    tb_sources = [path for path in sv_sources if path not in test_sources]
    agent_dirs = sorted({path.parent for path in tb_sources if path.name.endswith("_agent_pkg.sv")})
    include_dirs = [library, agent_base, env_base, generated, *agent_dirs, project.resolve()]
    return [
        "-top", "tb_top", "+define+UC_DUMP_VCD", *(f"+incdir+{item}" for item in include_dirs),
        str(library / "uvm_pkg.sv"), str(agent_base / "uc_agent_base_pkg.sv"), str(env_base / "uc_env_base_pkg.sv"),
        *map(str, tb_sources), "-f", str(generated / "rtl.f"),
        *map(str, test_sources), str(top),
        "-CFLAGS", "-DVCS", str(library / "dpi" / "uvm_dpi.cc"),
    ]


def _prepare_compile(project: Path, output: Path, config: dict) -> list[str]:
    generated = output / "generated"
    sources = generate_tb(project / "testbench.yaml", generated)
    return _expand(
        config["compile_command"],
        {"simv": str(output / "simv")},
        _compile_args(project, generated, sources),
    )


def compile_fingerprint(project: Path, config: dict) -> str:
    """Regenerate current inputs in isolation and use the same command as the compiler."""
    with TemporaryDirectory(prefix="ucagent-compile-inputs-") as directory:
        build = Path(directory)
        return fingerprint_compile_inputs(_prepare_compile(project, build, config), build, config)


def build_run(
    project: Path, run_dir: Path, *, config: dict | None = None, expected_fingerprint: str | None = None,
    stop_request: Path | None = None,
) -> dict:
    if config is None:
        config = load_description(run_dir / "config.json")
    else:
        _write_json(run_dir / "config.json", config)
    output = run_dir / "build"
    output.mkdir(exist_ok=True)
    log = output / "compile.log"
    simv = output / "simv"
    begin = monotonic()
    try:
        argv = _prepare_compile(project, output, config)
        before = None if expected_fingerprint is None else fingerprint_compile_inputs(argv, output, config)
    except (OSError, RuntimeError, ValueError) as error:
        log.write_text(f"{error}\n", encoding="utf-8")
        result = {"phase": "generation", "command": None, "status": "failed", "exit_code": None}
    else:
        if before != expected_fingerprint:
            log.write_text("Compile inputs changed before the compiler started.\n", encoding="utf-8")
            result = {"phase": "compile", "command": argv, "status": "stale", "exit_code": None}
        else:
            result = _run_command(argv, output, log, config["compile_timeout_seconds"], stop_request=stop_request)
            result["phase"] = "compile"
            if result["status"] == "passed" and before is not None:
                try:
                    current = fingerprint_compile_inputs(argv, output, config)
                except (OSError, ValueError):
                    current = None
                if current != before:
                    result["status"] = "stale"
            if result["status"] == "passed" and (not simv.is_file() or not os.access(simv, os.X_OK)):
                with log.open("a", encoding="utf-8") as stream:
                    stream.write("\nCompiler returned 0 without an executable build/simv.\n")
                result["status"] = "failed"
    result.update(log=str(log.relative_to(run_dir)), elapsed_seconds=round(monotonic() - begin, 3))
    _write_json(run_dir / "build.json", result)
    return result


def _uvm_counts(log: Path) -> dict | None:
    counts = {}
    with log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            match = _UVM_COUNT.fullmatch(line)
            if match:
                counts[match[1]] = int(match[2])
    return {"errors": counts["UVM_ERROR"], "fatals": counts["UVM_FATAL"]} if len(counts) == 2 else None


def _unstarted_case(case_id: str, seed: int) -> dict:
    return {
        "case_id": case_id, "test_name": f"{case_id}_test", "seed": seed, "status": "not_run",
        "exit_code": None, "elapsed_seconds": None, "uvm": None, "log": None,
        "waveform": None, "coverage_paths": [],
    }


def _run_case(run_dir: Path, config: dict, case_id: str, seed: int, *, diagnosis: Path | None = None) -> dict:
    stop_request = (diagnosis or run_dir) / RUN_STOP_REQUEST
    if stop_request.is_file():
        return _unstarted_case(case_id, seed)
    test_name = f"{case_id}_test"
    case_dir = diagnosis if diagnosis is not None else run_dir / "cases" / case_id / str(seed)
    case_dir.mkdir(parents=True, exist_ok=True)
    attempt = 1
    while True:
        cwd = case_dir / f"{attempt:03d}"
        try:
            cwd.mkdir()
            break
        except FileExistsError:
            attempt += 1
    paths = {
        "case_id": case_id, "seed": str(seed), "test_name": test_name,
        "coverage_test_name": f"{'diagnosis' if diagnosis else 'run'}_{run_dir.name}_{case_id}_{seed}_{attempt}",
        "simv": str(run_dir / "build" / "simv"), "coverage_dir": str(cwd / "coverage.vdb"),
    }
    log = cwd / "sim.log"
    result = _run_command(
        _expand(config["run_command"], paths), cwd, log, config["timeout_seconds"], stop_request=stop_request,
    )
    if result["status"] == "cancelled" and result["exit_code"] is None:
        result["status"] = "not_run"
    counts = _uvm_counts(log)
    wave = cwd / "wave.vcd"
    waveform = str(wave.relative_to(run_dir)) if wave.is_file() and wave.stat().st_size else None
    if result["status"] == "passed":
        if counts is None:
            result["status"] = "incomplete"
        elif counts["errors"] or counts["fatals"]:
            result["status"] = "failed"
        elif waveform is None:
            result["status"] = "incomplete"
            with log.open("a", encoding="utf-8") as stream:
                stream.write("\nSimulation did not produce a nonempty wave.vcd.\n")
    return {
        **result, "case_id": case_id, "test_name": test_name, "seed": seed, "uvm": counts,
        "log": str(log.relative_to(run_dir)), "waveform": waveform,
        "coverage_paths": [str(path.relative_to(run_dir)) for path in sorted(cwd.glob("*.vdb"))],
    }


def diagnosis_directory(run_dir: Path, case_id: str, seed: int) -> Path:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", case_id) or not 1 <= seed <= 2**31 - 1:
        raise ValueError("请提供有效的用例 ID 和 Seed")
    return run_dir / "diagnostics" / case_id / str(seed)


def diagnose_case(run_dir: Path, case_id: str, seed: int) -> Path:
    directory = diagnosis_directory(run_dir, case_id, seed)
    receipt = directory / "result.json"
    with (directory / ".runner.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not receipt.is_file():
            config = load_description(run_dir / "config.json")
            config["run_command"] = _run_with_verbosity(config["run_command"], detailed=True)
            result = _run_case(run_dir, config, case_id, seed, diagnosis=directory)
            _write_json(receipt, result)
    return receipt


def execute_run(run_dir: Path) -> Path:
    report = run_dir / "report.json"
    if report.is_file():
        return report
    config_path = run_dir / "config.json"
    config = load_description(config_path)
    if "effective_jobs" not in config:
        raise ValueError(f"{config_path}：缺少 effective_jobs，请重新准备本轮运行")
    build = load_description(run_dir / "build.json")
    pairs = list(product(config["cases"], config["seeds"]))
    jobs = 0
    if build["status"] == "passed":
        jobs = config["effective_jobs"]
        if jobs <= 1:
            results = [_run_case(run_dir, config, case_id, seed) for case_id, seed in pairs]
        else:
            with ThreadPoolExecutor(max_workers=jobs) as workers:
                results = list(workers.map(lambda pair: _run_case(run_dir, config, *pair), pairs))
    else:
        results = [_unstarted_case(case_id, seed) for case_id, seed in pairs]
    status = "passed" if all(item["status"] == "passed" for item in results) else "failed"
    receipt = {"status": status, "jobs": jobs, "build": build, "results": results, "config": "config.json"}
    stop_request = run_dir / RUN_STOP_REQUEST
    if stop_request.is_file() and (
        build["status"] == "cancelled"
        or build["status"] == "passed" and any(row["status"] in {"cancelled", "not_run"} for row in results)
    ):
        receipt.update(status="cancelled", stop_request=load_description(stop_request))
    _write_json(report, receipt)
    return report
