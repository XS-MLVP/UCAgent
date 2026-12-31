"""Compile the complete synchronized testbench and check the resulting build."""

from concurrent.futures import Future
import os
from pathlib import Path
from threading import Lock

from .runner import build_run, compile_fingerprint, load_compile_config


_SESSIONS = {
    "sync_case_implementations": "uniuvm.sync_compile",
    "supplement_testcases": "uniuvm.supplement_compile",
}
_BUILD_DIR = Path(".uniuvm/sync-builds")
_LOG = Path("build/compile.log")
_pending: dict[Path, Future] = {}
_lock = Lock()


def _compile(project: Path, directory: Path, config: dict, fingerprint: str, future: Future) -> None:
    try:
        result = build_run(project, directory, config=config, expected_fingerprint=fingerprint)
        if result["status"] == "passed" and compile_fingerprint(project, load_compile_config(project)) != fingerprint:
            result["status"] = "stale"
        future.set_result({key: result[key] for key in ("phase", "status", "exit_code")})
    except Exception as error:
        future.set_result({"status": "failed", "error": str(error) or type(error).__name__})


def _compile_status(project: Path, session: dict, save_session, *, workspace: Path) -> tuple[str, str]:
    directory = project / _BUILD_DIR / session["directory"]
    log = directory / _LOG
    log_path = log.relative_to(workspace)
    result = session.get("result")
    if result is None:
        future = _pending.get(directory)
        if future is None:
            return "interrupted", f"上次编译任务已中断。请重新调用 CompileUvmSync（retry=true）。日志目录：{directory.relative_to(workspace)}"
        if not future.done():
            return "running", f"编译仍在进行，请稍后再查。日志：{log_path}"
        result = future.result()
        save_session({**session, "result": result})
        _pending.pop(directory)

    status = result["status"]
    if status == "passed":
        if result["phase"] != "compile" or result["exit_code"] != 0:
            return "failed", f"缺少有效的编译退出结果。请调用 CompileUvmSync（retry=true）。日志：{log_path}"
        simv = directory / "build/simv"
        if not log.is_file() or not simv.is_file() or not os.access(simv, os.X_OK):
            return "failed", f"编译产物或日志缺失。请调用 CompileUvmSync（retry=true）。日志：{log_path}"
        if compile_fingerprint(project, load_compile_config(project)) == session["fingerprint"]:
            return "passed", f"完整 UVM 环境编译通过。日志：{log_path}"
        status = "stale"
    if status == "stale":
        return status, f"编译输入已变更。请调用 CompileUvmSync（retry=true）重新编译。上次日志：{log_path}"
    detail = result.get("error") or f"{result['phase']}，状态 {status}，退出码 {result['exit_code']}"
    return status, f"完整 UVM 环境编译失败（{detail}）。日志：{log_path}。处理后调用 CompileUvmSync（retry=true）。"
