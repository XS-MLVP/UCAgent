"""Agent tools for running UVM tests and recording suspected DUT defects."""

import json
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4

import yaml
from pydantic import BaseModel, Field
from ucagent import BaseReadWrite, ManagerTool

from ..utils.bug_summary import BugFinding, failure_artifacts, update_bugs
from ..utils.description import load_description
from ..utils.run_workflow import (
    _BUG_REVIEW,
    _is_running,
    _run_directory,
    _targeted_plan,
    record_run_command,
    request_run_stop,
    run_session_key,
    start_run_worker,
    validate_run_report,
)
from ..utils.runner import (
    DEFAULT_RUN_SETTINGS, RUN_STOP_REQUEST, _write_json, diagnosis_directory,
    load_run_config, prepare_run, targeted_selection,
)
from ..utils.targeted_closure import CLOSURE_KEY
from ..utils.waveform_evidence import inspect_waveform, waveform_stamp


_run_lock = Lock()


class RunUvmPhaseArgs(BaseModel):
    action: Literal["run", "stop", "diagnose"] = "run"
    reason: str = Field(default="", description="For stop, explain why the active run should be cancelled.")
    run: str | None = Field(default=None, description="For diagnose, the number of a completed run.")
    case_id: str | None = Field(default=None, description="For diagnose, the case ID from that run's report.")
    seed: int | None = Field(default=None, strict=True, description="For diagnose, the seed for that case.")


class RunUvmPhase(ManagerTool, BaseReadWrite):
    name: str = "RunUvmPhase"
    description: str = (
        "Prepare run.yaml, start or monitor a UVM run, or stop the active run. "
        "Use action=diagnose with run, case_id and seed to replay one case with UVM_HIGH "
        "using the original build. Repeat the call to retrieve its log and waveform."
    )
    args_schema: type[BaseModel] = RunUvmPhaseArgs
    manager: object = None

    def bind(self, manager):
        self.manager = manager
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _run(
        self, action: str = "run", reason: str = "",
        run: str | None = None, case_id: str | None = None, seed: int | None = None,
    ) -> str:
        workspace = Path(self.workspace).resolve()
        project = workspace / self.manager.agent.output_dir
        try:
            if action == "diagnose":
                if run is None or case_id is None or seed is None:
                    raise ValueError("诊断需要指定原运行编号 run、case_id 和 seed")
                with _run_lock:
                    return self._diagnose(workspace, project, run, case_id, seed)
            if any(value is not None for value in (run, case_id, seed)):
                raise ValueError("run、case_id 和 seed 仅用于 action=diagnose")
            stage = self.manager.get_current_stage()
            if stage.name == "prepare_uvm_run" and action == "run":
                return self._prepare(workspace, project)
            if stage.name != "execute_uvm_run":
                raise ValueError("当前阶段不执行构建或仿真")
            relative = (project / "runs").relative_to(workspace).as_posix()
            writable, message, _ = self.check_dir(relative, for_write=True, allow_missing=True)
            if not writable:
                raise ValueError(message)
            with _run_lock:
                if action == "stop":
                    session = self.manager.get_data(run_session_key(self.manager.cfg, stage))
                    directory = _run_directory(project, session)
                    writable, message, _ = self.check_dir(directory.relative_to(workspace).as_posix(), for_write=True)
                    if not writable:
                        raise ValueError(message)
                    if not (directory / "report.json").is_file() and not _is_running(session["pid"]):
                        raise ValueError("本轮运行进程已退出，请先查询运行状态以恢复报告")
                    return request_run_stop(directory, reason.strip(), workspace)
                return self._start_or_check(workspace, project)
        except (KeyError, OSError, TypeError, ValueError) as error:
            return f"运行阶段失败：{error}"

    def _diagnose(self, workspace: Path, project: Path, run: str, case_id: str, seed: int) -> str:
        source = _run_directory(project, {"number": run})
        directory = diagnosis_directory(source, case_id, seed)
        writable, message, _ = self.check_dir(
            directory.relative_to(workspace).as_posix(), for_write=True, allow_missing=True,
        )
        if not writable:
            raise ValueError(message)
        report = validate_run_report(source)
        if report["build"]["status"] != "passed" or not (source / "build" / "simv").is_file():
            raise ValueError("原运行需要有可用的编译产物")
        if not any(row["case_id"] == case_id and row["seed"] == seed for row in report["results"]):
            raise ValueError("原运行的报告中没有指定的用例和 Seed")

        receipt = directory / "result.json"
        if receipt.is_file():
            result = load_description(receipt)
            artifacts = [
                f"{label} {(source / result[field]).relative_to(workspace)}"
                for field, label in (("log", "日志"), ("waveform", "波形"))
                if result[field]
            ]
            summary = f"诊断已结束（{result['status']}）"
            return "。".join((summary, *artifacts)) + "。"
        session = directory / "worker.json"
        worker_log = directory / "diagnose.worker.log"
        if session.is_file() and _is_running(load_description(session)["pid"]):
            return f"正在执行单用例诊断。进度见 {worker_log.relative_to(workspace)}。"
        directory.mkdir(parents=True, exist_ok=True)
        pid, log = start_run_worker(project, source, "diagnose", diagnosis=(case_id, seed))
        _write_json(session, {"pid": pid})
        return f"已启动 UVM_HIGH 单用例诊断，完成后再次调用可查看结果。进度见 {log.relative_to(workspace)}。"

    def _prepare(self, workspace: Path, project: Path) -> str:
        target = project / "run.yaml"
        relative = target.relative_to(workspace).as_posix()
        if not target.exists():
            writable, reason, _ = self.check_file(relative, for_write=True, allow_missing=True)
            if not writable:
                raise ValueError(reason)
            project.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8") as stream:
                yaml.safe_dump(DEFAULT_RUN_SETTINGS, stream, sort_keys=False)
        targeted = _targeted_plan(self.manager.cfg, self.manager.get_current_stage(), self.manager.get_data)
        load_run_config(project, selection=targeted_selection(targeted), phase="config")
        return f"运行配置可用：{relative}"

    def _record_command(self, project: Path, key: str, command: list[str]) -> None:
        path = project / "run.yaml"
        if key in load_description(path):
            return
        relative = path.relative_to(Path(self.workspace).resolve()).as_posix()
        writable, reason, _ = self.check_file(relative, for_write=True)
        if not writable:
            raise ValueError(reason)
        record_run_command(path, key, command)

    def _start_or_check(self, workspace: Path, project: Path) -> str:
        stage = self.manager.get_current_stage()
        session_key = run_session_key(self.manager.cfg, stage)
        session = self.manager.get_data(session_key)
        if session:
            directory = _run_directory(project, session)
            report = directory / "report.json"
            if report.is_file():
                return f"本轮已结束（{load_description(report)['status']}）：{report.relative_to(workspace)}"
            if _is_running(session["pid"]):
                progress = "编译已结束，正在处理用例" if (directory / "build.json").is_file() else "正在编译"
                if (directory / RUN_STOP_REQUEST).is_file():
                    progress = "正在停止本轮运行并保存报告"
                worker_log = (directory / "run.worker.log").relative_to(workspace)
                return f"{progress}。稍后再次调用 RunUvmPhase，进度见 {worker_log}。"
        else:
            targeted = _targeted_plan(self.manager.cfg, stage, self.manager.get_data)
            directory = prepare_run(project, targeted=targeted)
            config = load_description(directory / "config.json")
            self._record_command(project, "compile_command", config["compile_command"])
            self._record_command(project, "run_command", config["run_command"])

        pid, log = start_run_worker(project, directory, "run")
        self.manager.set_data(session_key, {"number": directory.name, "pid": pid})
        self.manager.save_stage_info()
        report_path = (directory / "report.json").relative_to(workspace)
        return f"已启动本轮编译和仿真。完成后会生成 {report_path}，进度见 {log.relative_to(workspace)}。"


def _review_run(manager, stage) -> tuple[str, dict]:
    if stage.name == "summarize_uvm_bugs":
        key = run_session_key(manager.cfg, stage)
        return key, manager.get_data(key) or {}
    if stage.name == "targeted_rounds":
        active = (manager.get_data(CLOSURE_KEY) or {}).get("active")
        if active is None:
            raise ValueError("请先启动需要复核的补测运行")
        return f"{CLOSURE_KEY}.{active['run']}", {"number": active["run"]}
    raise ValueError("请在 Run 缺陷总结或补测运行复核时使用波形与缺陷工具")


class InspectUvmWaveformArgs(BaseModel):
    case_id: str = Field(description="Failed case ID in the selected run report.")
    seed: int = Field(strict=True)
    query: str = Field(default="**", description="Signal catalog filter, used when signals is empty.")
    offset: int = Field(default=0, ge=0, description="Signal catalog offset.")
    limit: int = Field(default=40, ge=1, le=100, description="Maximum catalog entries or samples per signal.")
    signals: list[str] = Field(default_factory=list, max_length=8, description="Exact signal paths from the catalog.")
    start_tick: int | None = Field(default=None, ge=0, description="Inclusive VCD tick when reading signals.")
    end_tick: int | None = Field(default=None, ge=0, description="Inclusive VCD tick when reading signals.")


class InspectUvmWaveform(ManagerTool):
    name: str = "InspectUvmWaveform"
    description: str = "List signals or read a time window from the failed case and seed's VCD. Signal reads issue an evidence ID."
    args_schema: type[BaseModel] = InspectUvmWaveformArgs
    manager: object = None

    def bind(self, manager):
        self.manager = manager
        return self

    def _run(self, case_id: str, seed: int, **kwargs) -> str:
        args = InspectUvmWaveformArgs(case_id=case_id, seed=seed, **kwargs)
        stage = self.manager.get_current_stage()
        project = Path(self.manager.workspace).resolve() / self.manager.agent.output_dir
        try:
            key, session = _review_run(self.manager, stage)
            directory = _run_directory(project, session)
            report = load_description(directory / "report.json")
            row = next((item for item in report["results"] if (item["case_id"], item["seed"]) == (case_id, seed)), None)
            _, waveform = failure_artifacts(directory, row, case_id, seed)
            stamp = waveform_stamp(waveform)
            result = inspect_waveform(waveform, **args.model_dump(exclude={"case_id", "seed"}))
            if waveform_stamp(waveform) != stamp:
                raise ValueError("读取期间波形已变化，请重新检查")
            identity = {
                "run": directory.name, "case_id": case_id, "seed": seed,
                "waveform": waveform.relative_to(project).as_posix(),
            }
            if result.get("samples"):
                inspection_id = uuid4().hex
                self.manager.set_data(f"{key}.waveform.{inspection_id}", {
                    **identity, "stamp": stamp, "timescale": result["timescale"],
                    "window": result["window"], "samples": result["samples"],
                })
                self.manager.save_stage_info()
                result["inspection_id"] = inspection_id
            return json.dumps({**identity, **result}, ensure_ascii=False)
        except (ImportError, OSError, RuntimeError, KeyError, TypeError, ValueError) as error:
            return f"无法读取本轮波形：{error}"


class UpdateUvmBugsArgs(BaseModel):
    findings: list[BugFinding] | None = Field(
        default=None,
        description="Omit to locate the current report. Submit an empty list if there are no DUT bug findings.",
    )


class UpdateUvmBugs(ManagerTool, BaseReadWrite):
    name: str = "UpdateUvmBugs"
    description: str = "Locate this run's report and append suspected DUT defect evidence to the project bugs.yaml."
    args_schema: type[BaseModel] = UpdateUvmBugsArgs
    manager: object = None

    def bind(self, manager):
        self.manager = manager
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _run(self, findings: list[dict] | None = None) -> str:
        workspace = Path(self.workspace).resolve()
        project = workspace / self.manager.agent.output_dir
        try:
            stage = self.manager.get_current_stage()
            session_key, session = _review_run(self.manager, stage)
            directory = _run_directory(project, session)
            report = directory / "report.json"
            target = project / "bugs.yaml"
            if not report.is_file():
                raise ValueError(f"缺少本轮报告 {report}")
            if findings is None:
                baseline = session.get("baseline")
                first = f" 首轮报告 {project.relative_to(workspace) / 'runs' / baseline / 'report.json'}。" if baseline else ""
                return f"运行报告 {report.relative_to(workspace)}，项目缺陷清单 {target.relative_to(workspace)}。{first}"
            for path in (target, project / "runs" / ".bugs.lock"):
                writable, reason, _ = self.check_file(path.relative_to(workspace).as_posix(),
                                                       for_write=True, allow_missing=True)
                if not writable:
                    raise ValueError(reason)
            additions = [BugFinding.model_validate(finding) for finding in findings]
            new_bugs, occurrences = update_bugs(
                project, directory, additions,
                get_inspection=lambda inspection_id: self.manager.get_data(f"{session_key}.waveform.{inspection_id}"),
            )
            if stage.name == "summarize_uvm_bugs":
                self.manager.set_data(_BUG_REVIEW, directory.name)
                self.manager.save_stage_info()
            return (
                f"已验收本轮缺陷总结。新增 {new_bugs} 条缺陷、{occurrences} 条复现记录，"
                f"保存于 {target.relative_to(workspace)}。"
            )
        except (OSError, KeyError, TypeError, ValueError) as error:
            return f"无法更新缺陷清单：{error}"
