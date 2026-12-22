"""UCAgent stages that prepare, build and execute a runner invocation."""

from itertools import product
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
from textwrap import indent
from threading import Thread

import yaml

from .description import load_description
from .runner import RUN_STOP_REQUEST, _write_json, diagnosis_directory


_SESSION = "ucagent_uvm.run_session"
_TARGETED_SESSION = "ucagent_uvm.targeted_run_session"
_BUG_REVIEW = "ucagent_uvm.bugs_reviewed_run"
_TARGETED_PLAN = "ucagent_uvm.targeted_plan"


def _run_directory(project: Path, session: dict | None) -> Path:
    number = session.get("number") if session else None
    if not isinstance(number, str) or not re.fullmatch(r"[0-9]+", number):
        raise ValueError("当前工作流尚未创建运行目录")
    return project / "runs" / number


def run_session_key(cfg, stage) -> str:
    mode = cfg.get_value("uvm_targeted", False) if cfg is not None else False
    if mode is True:
        return _TARGETED_SESSION
    if mode == "conditional":
        while stage is not None:
            if stage.name == "targeted":
                return _TARGETED_SESSION
            stage = stage.parent
    return _SESSION


def _targeted_plan(cfg, stage, get_data) -> dict | None:
    if run_session_key(cfg, stage) == _SESSION:
        return None
    plan = get_data(_TARGETED_PLAN)
    if not plan:
        raise ValueError("请先验收本轮定向补测计划")
    return plan


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def start_run_worker(
    project: Path, directory: Path, name: str, *, diagnosis: tuple[str, int] | None = None,
) -> tuple[int, Path]:
    env = os.environ.copy()
    import_root = str(Path(__file__).resolve().parents[2])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (import_root, env.get("PYTHONPATH"))))
    command = [
        sys.executable, "-m", "ucagent_uvm.tools.runner", str(project), "--run-dir", str(directory),
    ]
    log_dir = directory
    if diagnosis is not None:
        case_id, seed = diagnosis
        command.extend(("--diagnose-case", case_id, str(seed)))
        log_dir = diagnosis_directory(directory, case_id, seed)
    log = log_dir / f"{name}.worker.log"
    with log.open("a", encoding="utf-8") as stream:
        worker = subprocess.Popen(command, cwd=project, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                  start_new_session=True)
    Thread(target=worker.wait, daemon=True).start()
    return worker.pid, log


def request_run_stop(directory: Path, reason: str, workspace: Path) -> str:
    report = directory / "report.json"
    if report.is_file():
        return f"本轮已结束（{load_description(report)['status']}）：{report.relative_to(workspace)}"
    if not reason:
        raise ValueError("请填写停止本轮运行的理由")
    request = directory / RUN_STOP_REQUEST
    if not request.is_file():
        _write_json(request, {"reason": reason})
    return f"已请求停止运行 {directory.name}。请查询进度，等待取消报告：{report.relative_to(workspace)}"


def validate_run_report(directory: Path) -> dict:
    path = directory / "report.json"
    data = load_description(path)
    config = load_description(directory / "config.json")
    pairs = [(item["case_id"], item["seed"]) for item in data["results"]]
    if pairs != list(product(config["cases"], config["seeds"])):
        raise ValueError(f"{path} 未完整记录用例与 seed")
    return data


def record_run_command(path: Path, key: str, command: list[str]) -> None:
    """Add a missing command without changing existing YAML values or comments."""
    existing = load_description(path)
    if not isinstance(existing, dict):
        raise ValueError(f"{path} 必须是运行配置对象")
    if key in existing:
        return

    text = path.read_text(encoding="utf-8")
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    if node.flow_style:
        tokens = list(yaml.scan(text, Loader=yaml.SafeLoader))
        end = next(i for i, token in enumerate(tokens) if token.end_mark.index == node.end_mark.index
                   and isinstance(token, yaml.FlowMappingEndToken))
        position = tokens[end].start_mark.index
        prior = tokens[end - 1]
        separator = "" if isinstance(prior, (yaml.FlowEntryToken, yaml.FlowMappingStartToken)) else ", "
        entry = yaml.safe_dump({key: command}, default_flow_style=True, width=4096).strip()[1:-1]
        added = separator + entry
    else:
        position = node.end_mark.index
        spacing = "" if text[:position].endswith("\n") else "\n"
        added = spacing + indent(yaml.safe_dump({key: command}), " " * node.start_mark.column)

    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(text[:position] + added + text[position:])
            stream.flush()
            if path.read_text(encoding="utf-8") != text:
                raise ValueError(f"{path} 在更新期间已改变，请重新调用 RunUvmPhase")
            staged.chmod(path.stat().st_mode & 0o777)
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
