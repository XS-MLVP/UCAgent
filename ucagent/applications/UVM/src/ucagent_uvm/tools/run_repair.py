"""Agent tool for reviewing and rerunning a UVM regression after repairs."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from ucagent import BaseReadWrite, ManagerTool

from ..utils.description import load_description
from ..utils.project_syntax import check_project_syntax
from ..utils.run_repair import _STAGE, _lock, _protected_state, _source_state
from ..utils.run_workflow import (
    _is_running, _run_directory, request_run_stop, run_session_key, start_run_worker, validate_run_report,
)
from ..utils.runner import RUN_STOP_REQUEST, prepare_rerun


class RepairUvmRunArgs(BaseModel):
    action: Literal["inspect", "keep", "rerun", "stop"] = "inspect"
    reason: str | None = Field(default=None, description="Required for keep, rerun, or stop. Describe the evidence and decision.")


class RepairUvmRun(ManagerTool, BaseReadWrite):
    name: str = "RepairUvmRun"
    description: str = "Inspect or keep the first UVM run, recompile and rerun after repairs, or stop the current rerun."
    args_schema: type[BaseModel] = RepairUvmRunArgs
    manager: object = None

    def bind(self, manager):
        self.manager = manager
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _run(self, action="inspect", reason=None) -> str:
        stage = self.manager.get_current_stage()
        if stage.name != _STAGE:
            return "请在修复用例并重跑阶段使用 RepairUvmRun。"
        workspace = Path(self.workspace).resolve()
        project = workspace / self.manager.agent.output_dir
        key = run_session_key(self.manager.cfg, stage)
        try:
            with _lock:
                return self._review(project, key, action, (reason or "").strip(), workspace)
        except (OSError, KeyError, RuntimeError, TypeError, ValueError) as error:
            return f"修复重跑阶段失败：{error}"

    def _review(self, project: Path, key: str, action: str, reason: str, workspace: Path) -> str:
        repair_key = key + ".repair"
        state = self.manager.get_data(repair_key)
        if state is None:
            if action != "inspect":
                raise ValueError("请先调用 RepairUvmRun 查看并登记首轮报告")
            baseline = _run_directory(project, self.manager.get_data(key))
            validate_run_report(baseline)
            state = {
                "baseline": baseline.name, "protected": _protected_state(project), "sources": _source_state(project),
            }
            self._save(repair_key, state)
        baseline = _run_directory(project, {"number": state["baseline"]})
        retry = state.get("retry")
        retry_dir = _run_directory(project, retry) if retry else None
        report = (retry_dir or baseline) / "report.json"
        running = retry is not None and not report.is_file() and _is_running(retry["pid"])
        if action == "stop":
            if retry_dir is None or (not running and not report.is_file()):
                raise ValueError("当前没有可以停止的重跑")
            writable, message, _ = self.check_dir(retry_dir.relative_to(workspace).as_posix(), for_write=True)
            if not writable:
                raise ValueError(message)
            return request_run_stop(retry_dir, reason, workspace)
        if action == "inspect":
            first = (baseline / "report.json").relative_to(workspace)
            if retry_dir is None:
                return f"首轮报告：{first}。检查关键激励和自检后，选择 keep 或 rerun。"
            if report.is_file():
                return f"首轮报告：{first}。重跑报告（{load_description(report)['status']}）：{report.relative_to(workspace)}。"
            status = "进行中" if running else "已中断，请再次提交 rerun"
            if running and (retry_dir / RUN_STOP_REQUEST).is_file():
                status = "正在停止并保存报告"
            worker_log = (retry_dir / "rerun.worker.log").relative_to(workspace)
            return f"首轮报告：{first}。{retry_dir.name} 的重跑{status}，日志：{worker_log}。"

        if not reason:
            raise ValueError("请填写保留首轮报告或发起重跑的理由")
        if state["protected"] != _protected_state(project):
            raise ValueError("请保留 testplan.yaml、testbench.yaml 和 run.yaml 的内容")
        if running:
            return f"重跑仍在进行：{retry_dir.relative_to(workspace)}，请使用 inspect 查询。"
        sources = _source_state(project)
        baseline_cancelled = load_description(baseline / "report.json")["status"] == "cancelled"
        if action == "keep":
            if baseline_cancelled:
                raise ValueError("首轮已取消，请提交 rerun 完成验证")
            if sources != state["sources"]:
                raise ValueError("检测到验证源码变更，保留首轮报告前请恢复原实现，或提交 rerun")
            self._save(repair_key, {**state, "decision": "keep", "reason": reason})
            return f"已登记保留首轮报告：{(baseline / 'report.json').relative_to(workspace)}"
        if sources == state["sources"] and not baseline_cancelled:
            raise ValueError("修复重跑前请先修改已确认有问题的验证源码")
        relative = (project / "runs").relative_to(workspace).as_posix()
        writable, message, _ = self.check_dir(relative, for_write=True)
        if not writable:
            raise ValueError(message)
        same_sources = retry is not None and sources == retry["sources"]
        if same_sources and report.is_file() and load_description(report)["status"] != "cancelled":
            self._save(repair_key, {**state, "decision": "rerun", "reason": reason})
            return f"当前源码的重跑报告已生成：{report.relative_to(workspace)}"
        check_project_syntax(project / "testbench.yaml", wired=True, testplan=project / "testplan.yaml")
        resume_interrupted = same_sources and not (retry_dir / RUN_STOP_REQUEST).is_file()
        directory = retry_dir if resume_interrupted else prepare_rerun(project, baseline)
        pid, log = start_run_worker(project, directory, "rerun")
        self._save(repair_key, {
            **state, "decision": "rerun", "reason": reason,
            "retry": {"number": directory.name, "pid": pid, "sources": sources},
        })
        report_path = (directory / "report.json").relative_to(workspace)
        return f"已启动重新编译和仿真。报告：{report_path}，进度：{log.relative_to(workspace)}。"

    def _save(self, key: str, state: dict) -> None:
        self.manager.set_data(key, state)
        self.manager.save_stage_info()
