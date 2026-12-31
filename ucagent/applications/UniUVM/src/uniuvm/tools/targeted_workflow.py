"""Tools for preparing and running bounded coverage closure."""

from hashlib import file_digest
import json
from pathlib import Path
from threading import Lock
from typing import Literal

from pydantic import BaseModel, Field
from ucagent import BaseReadWrite, ManagerTool

from ..checkers.supplement_tests import SupplementTestcasesChecker
from ..utils.compile_inputs import _compile_input_files
from ..utils.description import load_description
from ..utils.plan_schema import load_sync_testplan
from ..utils.project_syntax import check_project_syntax
from ..utils.run_workflow import _SESSION, _is_running, request_run_stop, start_run_worker, validate_run_report
from ..utils.runner import (
    RUN_STOP_REQUEST, compile_fingerprint, load_run_config, prepare_rerun, prepare_run, same_run_commands, targeted_selection,
)
from ..utils.targeted_closure import (
    CLOSURE_KEY, check_round_history, missing_regression_cases, round_limit, round_selection, stop_reason,
    validate_full_regression_report,
)
from ..utils.targeted_coverage import (
    COVERAGE_GAPS_FILE, collect_coverage, coverage_gap_index, coverage_gaps, hit_ids, load_coverage_gaps,
    planned_bins, query_coverage_gaps, run_directory, sampling_version, uncovered_ids, write_yaml,
)


_round_lock = Lock()


def _rtl_state(project: Path) -> dict[str, str]:
    config = load_description(project / "testbench.yaml")
    filelist = (project / config["tb"]["dut"]["filelist"]).resolve()
    files = _compile_input_files(["vcs", "-F", str(filelist)], project)
    state = {}
    for path in sorted(files):
        with path.open("rb") as stream:
            state[str(path)] = file_digest(stream, "sha256").hexdigest()
    return state


def _cases(plan: dict) -> dict:
    return {case["id"]: (point["id"], case) for point in plan["testpoints"] for case in point["cases"]}


class _TargetedTool(ManagerTool, BaseReadWrite):
    manager: object = None

    def bind(self, manager):
        self.manager = manager
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    @property
    def project(self) -> Path:
        return Path(self.workspace).resolve() / self.manager.agent.output_dir

    def _relative_path(self, path: Path) -> str:
        return path.relative_to(Path(self.workspace).resolve()).as_posix()

    def _check_dir(self, path: Path, *, for_write=True, allow_missing=False):
        relative = self._relative_path(path)
        allowed, reason, _ = self.check_dir(relative, for_write=for_write, allow_missing=allow_missing)
        if not allowed:
            raise ValueError(reason)

    def _save(self, state: dict):
        self.manager.set_data(CLOSURE_KEY, state)
        self.manager.save_stage_info()

    def _stop_active_run(self, record: dict, reason: str) -> str:
        directory = run_directory(self.project, record["run"])
        self._check_dir(directory)
        if not (directory / "report.json").is_file() and (
            record["pid"] is None or not _is_running(record["pid"])
        ):
            raise ValueError("当前运行已中断，请使用重跑操作")
        return request_run_stop(directory, reason, Path(self.workspace).resolve())

    def _implementation_checker(self) -> SupplementTestcasesChecker:
        project = self.project
        checker = SupplementTestcasesChecker(project / "testplan.yaml", project / "testbench.yaml", cfg=self.manager.cfg)
        checker.workspace = str(self.workspace)
        return checker


class CheckTargetedBinsArgs(BaseModel):
    baseline_run: str | None = Field(default=None, description="Optional prior run ID for a standalone coverage workflow.")


class CheckTargetedBins(_TargetedTool):
    name: str = "CheckTargetedBins"
    description: str = "Collect baseline coverage and write the coverage_gaps.yaml index."
    args_schema: type[BaseModel] = CheckTargetedBinsArgs

    def _run(self, baseline_run: str | None = None) -> str:
        try:
            if self.manager.get_current_stage().name != "prepare_targeted_coverage":
                raise ValueError("请在准备补测基线阶段调用 CheckTargetedBins")
            project = self.project
            if self.manager.cfg.get_value("uvm_targeted", False) == "conditional":
                current = (self.manager.get_data(_SESSION) or {}).get("number")
                if baseline_run is not None and baseline_run != current:
                    raise ValueError("verify 的补测基线固定为 Run 复核后采用的运行")
                baseline_run = run_directory(project, current).name
            if baseline_run is None:
                reports = [
                    p.parent.name for p in (project / "runs").glob("[0-9]*/report.json") if p.parent.name.isdigit()
                ]
                if not reports:
                    raise ValueError("没有基线运行报告，请先完成 Run 阶段")
                baseline_run = max(reports, key=int)
            directory = run_directory(project, baseline_run)
            self._check_dir(directory)
            plan = load_sync_testplan(project / "testplan.yaml")
            config = load_description(project / "run.yaml")
            current = load_run_config(project)
            baseline = load_description(directory / "report.json")
            if baseline.get("simulator", "vcs") != current["simulator"]:
                raise ValueError("仿真器与基线不一致，请切回原后端或重新执行 Run 阶段 建立基线")
            limit = round_limit(self.manager.cfg)
            snapshot = self._implementation_checker().snapshot()
            rtl = _rtl_state(project)

            saved = directory / "functional_coverage.json"
            coverage = load_description(saved) if saved.is_file() else {}
            refs = planned_bins(plan)
            version = sampling_version(project, snapshot)
            if (coverage.get("run") != directory.name or coverage.get("sampling") != version
                    or "subtree" not in coverage.get("code_coverage", {})
                    or [row["id"] for row in coverage["bins"]] != refs):
                functional_runs = [] if coverage.get("sampling") not in (None, version) else None
                coverage = load_description(collect_coverage(
                    project, directory, refs, functional_runs=functional_runs, sampling=version,
                ))
            gaps = coverage_gaps(coverage)
            path = directory / COVERAGE_GAPS_FILE
            index = coverage_gap_index(gaps)
            write_yaml(path, index)
            self._save({
                "baseline_run": directory.name, "coverage_run": directory.name, "max_rounds": limit,
                "rounds": [], "active": None, "stop_reason": stop_reason(gaps, 0, limit),
                "run_config": config, "snapshot": snapshot, "rtl": rtl, "plan": plan,
            })
            unavailable = ", ".join(index["code_coverage"]["unavailable_metrics"]) or "无"
            return (
                f"基线 {directory.name} 已生成缺口索引 {self._relative_path(path)}。最多 {limit} 轮。"
                f"可选缺口 {index['selectable']} 项，功能 {index['functional']['unhit']} 项，"
                f"代码 {index['code_coverage']['gaps']} 项。未报告覆盖点的指标（N/A，不计入缺口）：{unavailable}。"
            )
        except (OSError, RuntimeError, KeyError, TypeError, ValueError) as error:
            return f"无法准备补测基线：{error}"


class QueryUvmCoverageGapsArgs(BaseModel):
    section: Literal[
        "functional", "code", "missing", "failed_assertions", "summary_only", "unavailable"
    ] = Field(
        description=(
            "Select unhit functional bins, code gaps, missing functional bins, failed assertions, "
            "summary-only code coverage, or unavailable metrics."
        )
    )
    run: str | None = Field(default=None, description="Run ID. Defaults to the current cumulative coverage run.")
    group: str | None = Field(default=None, description="Exact functional covergroup ID.")
    metric: str | None = Field(default=None, description="Coverage metric, e.g. line, cond, branch, tgl, fsm, assert.")
    instance: str | None = Field(default=None, description="Exact DUT instance path from the index.")
    file: str | None = Field(default=None, description="Source path or basename.")
    line: int | None = Field(default=None, ge=1, description="Exact source line number.")
    target_id: str | None = Field(default=None, description="Exact target ID.")
    offset: int = Field(default=0, ge=0, description="Offset returned by the preceding page.")
    limit: int = Field(default=20, ge=1, le=50, description="Page size. The default is 20 and the maximum is 50.")


class QueryUvmCoverageGaps(_TargetedTool):
    name: str = "QueryUvmCoverageGaps"
    description: str = (
        "Query detailed coverage gaps for a run. Omit run to use the current cumulative coverage run.\n"
        "For a source location listed in coverage_gaps.yaml, filter by metric, instance, file and line. "
        "For entries counted under without_line, filter by metric and instance.\n"
        'Source line example {"section":"code","metric":"branch","instance":"tb_top.dut.example",'
        '"file":"example.sv","line":51}\n'
        'Toggle example {"section":"code","metric":"tgl","instance":"tb_top.dut.example","limit":10}\n'
        "The JSON response includes items with exact target IDs, total matching items, and next_offset. "
        "To fetch another page, keep the same filters and pass next_offset as offset. "
        "A null next_offset marks the last page."
    )
    args_schema: type[BaseModel] = QueryUvmCoverageGapsArgs

    def _run(self, section, run=None, **filters) -> str:
        try:
            state = self.manager.get_data(CLOSURE_KEY) or {}
            if run is None:
                run = state.get("coverage_run")
            if run is None:
                raise ValueError("请先准备补测基线或指定运行编号")
            directory = run_directory(self.project, run)
            self._check_dir(directory, for_write=False)
            result = query_coverage_gaps(load_coverage_gaps(directory), section, **filters)
            return json.dumps(result, ensure_ascii=False)
        except (OSError, KeyError, TypeError, ValueError) as error:
            return json.dumps({"error": str(error)}, ensure_ascii=False)


class RunUvmTargetedRoundArgs(BaseModel):
    action: Literal["inspect", "start", "stop", "retry", "finish"] = "inspect"
    cases: list[str] | None = Field(default=None, min_length=1, description="Testplan case IDs to run. Required for start.")
    seeds: list[int] | None = Field(default=None, min_length=1, description="Optional seed override for start. Defaults to run.yaml.")
    reason: str = Field(
        default="", description="Evidence for stopping a run or for accepting an unsuccessful result with finish.",
    )


class RunUvmTargetedRound(_TargetedTool):
    name: str = "RunUvmTargetedRound"
    description: str = (
        "Run coverage closure against all selectable gaps in the current cumulative report. "
        "Use inspect for the current baseline or running status. "
        'Start with case IDs from testplan.yaml, for example {"action":"start","cases":["wrap_to_zero"]}. '
        "Omit seeds to use run.yaml. Stop with a reason when logs or waves show a hang. "
        "Retry after repairs with the original cases and seeds. "
        "Finish accepts the run, updates cumulative coverage and reports new hits."
    )
    args_schema: type[BaseModel] = RunUvmTargetedRoundArgs

    def _run(self, action="inspect", cases=None, seeds=None, reason="") -> str:
        try:
            if self.manager.get_current_stage().name != "targeted_rounds":
                raise ValueError("请在循环补测阶段调用 RunUvmTargetedRound")
            if action != "start" and (cases is not None or seeds is not None):
                raise ValueError("cases 和 seeds 仅用于启动新一轮")
            with _round_lock:
                state = self.manager.get_data(CLOSURE_KEY)
                if state is None:
                    raise ValueError("请先准备补测基线")
                return self._dispatch(state, action, reason.strip(), cases, seeds)
        except (OSError, RuntimeError, KeyError, TypeError, ValueError) as error:
            return f"补测运行失败：{error}"

    def _dispatch(self, state: dict, action: str, reason: str, cases: list[str] | None, seeds: list[int] | None) -> str:
        project = self.project
        latest = run_directory(project, state["coverage_run"])
        gap_index = self._relative_path(latest / COVERAGE_GAPS_FILE)
        if state["stop_reason"] is not None:
            return f"循环已结束（{state['stop_reason']}）。最终缺口：{gap_index}。请调用 Check。"
        active = state["active"]
        number = len(state["rounds"]) + 1
        if active is None:
            if action == "inspect":
                gaps = len(uncovered_ids(load_coverage_gaps(latest)))
                return (
                    f"待开始第 {number}/{state['max_rounds']} 轮。当前累计运行 {latest.name}，"
                    f"有 {gaps} 项可补测缺口。索引：{gap_index}。"
                )
            if action == "stop":
                raise ValueError("当前没有可停止的补测运行")
            if action != "start":
                raise ValueError("请先调用 start")
            if not cases:
                raise ValueError("启动补测时请传入 testplan.yaml 中的用例 ID 列表 cases")
            selected = {"cases": cases}
            if seeds is not None:
                selected["seeds"] = seeds
            return self._start(state, latest, selected)
        directory = run_directory(project, active["run"])
        if action == "start":
            raise ValueError(f"本轮已启动，运行编号 {directory.name}。请调用 inspect、stop、retry 或 finish")
        if action == "stop":
            return self._stop_active_run(active, reason)
        report = directory / "report.json"
        if not report.is_file():
            if active["pid"] is not None and _is_running(active["pid"]):
                progress = "正在停止并保存报告" if (directory / RUN_STOP_REQUEST).is_file() else "后台运行中"
                return f"第 {number} 轮{progress}。运行目录：{self._relative_path(directory)}。"
            if action != "retry":
                return f"第 {number} 轮中断，请调用 retry 恢复。日志：{self._relative_path(directory / 'targeted.worker.log')}。"
            return self._start(state, latest, active["selection"], previous=directory)
        if action == "retry":
            return self._start(state, latest, active["selection"], previous=directory)
        if action == "finish":
            return self._finish(state, latest, directory, reason)
        if load_description(report)["status"] == "cancelled":
            return f"第 {number} 轮已取消。报告：{self._relative_path(report)}。修复后调用 retry。"
        return f"第 {number} 轮报告：{self._relative_path(report)}。复核后调用 retry 或 finish。"

    def _check_inputs(self, state: dict, selection: dict) -> dict:
        project = self.project
        if _rtl_state(project) != state["rtl"] or load_description(project / "run.yaml") != state["run_config"]:
            raise ValueError("本次补测需要固定 RTL 和 run.yaml")
        current = load_sync_testplan(project / "testplan.yaml")
        old_cases, new_cases = _cases(state["plan"]), _cases(current)
        if old_cases.keys() - new_cases.keys():
            raise ValueError("请保留原有用例")
        affected = set(selection["cases"])
        if any(new_cases[key] != old_cases.get(key) for key in new_cases.keys() - affected):
            raise ValueError("补测只允许修订或新增本轮选择的用例")
        checker = self._implementation_checker()
        passed, message = checker.check_changes(state["snapshot"])
        if not passed:
            raise ValueError(message)
        check_project_syntax(project / "testbench.yaml", wired=True, testplan=project / "testplan.yaml")
        return current

    def _start(self, state: dict, latest: Path, selected: dict, *, previous: Path | None = None) -> str:
        project = self.project
        self._check_dir(project / "runs", allow_missing=True)
        config = load_run_config(project, selection=targeted_selection(selected))
        selection = round_selection(latest, config)
        self._check_inputs(state, selection)
        fingerprint = compile_fingerprint(project, config)
        active = state["active"]
        if previous is None:
            directory = prepare_run(project, targeted=selection)
            attempts = []
        else:
            if selection != active["selection"]:
                raise ValueError("重跑需沿用本轮目标、用例和 seed")
            report = previous / "report.json"
            has_report = report.is_file()
            if has_report and load_description(report)["status"] != "cancelled" and fingerprint == active["fingerprint"]:
                raise ValueError("当前输入已有报告，请修复后重跑，或调用 finish")
            if not has_report and not (previous / RUN_STOP_REQUEST).is_file() and fingerprint == active["fingerprint"]:
                directory = previous
                attempts = active["attempts"]
            else:
                directory = prepare_rerun(project, previous)
                attempts = [*active["attempts"], previous.name]
        new_state = {**state, "active": {
            "run": directory.name, "selection": selection, "pid": None, "attempts": attempts,
            "fingerprint": fingerprint,
        }}
        self._save(new_state)
        pid, log = start_run_worker(project, directory, "targeted")
        self._save({**new_state, "active": {**new_state["active"], "pid": pid}})
        return f"已启动第 {len(state['rounds']) + 1} 轮，运行编号 {directory.name}。日志：{self._relative_path(log)}。"

    def _finish(self, state: dict, latest: Path, directory: Path, reason: str) -> str:
        project = self.project
        active = state["active"]
        report = validate_run_report(directory)
        if report["status"] == "cancelled":
            raise ValueError("取消的补测结果不能合并，请修复后调用 retry")
        config = load_description(directory / "config.json")
        if compile_fingerprint(project, config) != active["fingerprint"]:
            raise ValueError("当前编译输入已修改，请调用 retry")
        selection = active["selection"]
        if selection != round_selection(latest, config) or selection != load_description(directory / "targeted_plan.json"):
            raise ValueError("本轮补测基线、用例或 seed 与已运行的配置不一致")
        if report["status"] != "passed" and not reason:
            raise ValueError("本轮包含未通过用例，请先复核日志与波形。修复后 retry，或在 finish 提交具体原因")
        plan = self._check_inputs(state, selection)
        self._check_dir(directory)
        before = load_description(latest / "functional_coverage.json")
        snapshot = self._implementation_checker().snapshot()
        current_version = sampling_version(project, snapshot)
        functional_runs = before["functional_runs"] if current_version == before["sampling"] else []

        def comparable(run: str) -> bool:
            recorded = load_description(run_directory(project, run) / "config.json")
            return same_run_commands(recorded, config)

        historic = [run for run in before["code_runs"] if comparable(run)] + [directory.name]
        functional_runs = [run for run in functional_runs if comparable(run)] + [directory.name]
        coverage = load_description(collect_coverage(
            project, directory, planned_bins(plan), code_runs=historic, functional_runs=functional_runs,
            previous=before, sampling=current_version,
        ))
        gaps = coverage_gaps(coverage)
        write_yaml(directory / COVERAGE_GAPS_FILE, coverage_gap_index(gaps))
        newly_hit = sorted(hit_ids(coverage) - hit_ids(before))
        reopened = sorted(hit_ids(before) - hit_ids(coverage))
        entry = {
            "number": len(state["rounds"]) + 1, "run": directory.name, "attempts": active["attempts"],
            "selection": selection, "run_status": report["status"], "review_reason": reason,
            "newly_hit": newly_hit, "reopened": reopened,
        }
        rounds = [*state["rounds"], entry]
        stop = stop_reason(gaps, len(rounds), state["max_rounds"])
        self._save({
            **state, "coverage_run": directory.name, "rounds": rounds, "stop_reason": stop, "active": None,
            "plan": plan, "snapshot": snapshot,
        })
        return (
            f"第 {entry['number']} 轮已记录。新增命中 {len(newly_hit)} 项，重新打开 {len(reopened)} 项。"
            f"当前缺口：{self._relative_path(directory / COVERAGE_GAPS_FILE)}。"
            + (f"循环已结束（{stop}），请调用 Check。" if stop else "可开始下一轮。")
        )


class RunUvmFinalRegressionArgs(BaseModel):
    retry: bool = Field(default=False, description="Retry a stopped, interrupted, or otherwise incomplete run.")
    action: Literal["run", "stop"] = "run"
    reason: str = Field(default="", description="For stop, describe the evidence that the current run is stuck.")


class RunUvmFinalRegression(_TargetedTool):
    name: str = "RunUvmFinalRegression"
    description: str = (
        "Check the final sampling version's case and seed results after targeted coverage rounds. "
        "Reuse a complete set or start a full regression using all planned cases and configured seeds. "
        "Call again to poll and publish final coverage. Use action=stop with a reason to cancel the active run. "
        "Use retry=true to rerun the original cases and seeds after a stop, build failure, or interruption."
    )
    args_schema: type[BaseModel] = RunUvmFinalRegressionArgs

    def _run(self, retry: bool = False, action: str = "run", reason: str = "") -> str:
        try:
            if self.manager.get_current_stage().name != "targeted_final_regression":
                raise ValueError("请在补测后的全量回归阶段调用 RunUvmFinalRegression")
            with _round_lock:
                state = self.manager.get_data(CLOSURE_KEY)
                if state is None:
                    raise ValueError("请先完成循环补测")
                if action == "stop":
                    if retry:
                        raise ValueError("请先停止当前回归，修复后再重跑")
                    record = state.get("final_regression")
                    if not record or record["mode"] != "running":
                        raise ValueError("当前没有可停止的全量回归")
                    return self._stop_active_run(record, reason.strip())
                return self._run_or_poll(state, retry)
        except (OSError, RuntimeError, KeyError, TypeError, ValueError) as error:
            return f"全量回归失败：{error}"

    def _run_or_poll(self, state: dict, retry: bool) -> str:
        project = self.project
        record = state.get("final_regression")
        if record and record["mode"] != "running":
            check_round_history(project, state)
            return f"全量回归核对已完成，最终覆盖率采用 {state['coverage_run']}。请调用 Check。"

        if (load_sync_testplan(project / "testplan.yaml") != state["plan"]
                or load_description(project / "run.yaml") != state["run_config"]
                or _rtl_state(project) != state["rtl"]):
            raise ValueError("全量回归需要沿用补测结束时的测试计划、run.yaml 和 RTL")
        config = load_run_config(project, selection={"cases": "all"})
        if record:
            return self._poll(state, record, config, retry)

        check_round_history(project, state)
        latest = run_directory(project, state["coverage_run"])
        coverage = load_description(latest / "functional_coverage.json")
        snapshot = self._implementation_checker().snapshot()
        version = sampling_version(project, snapshot)
        if version == coverage["sampling"] and not missing_regression_cases(project, coverage, config):
            self._save({**state, "final_regression": {"mode": "reused", "run": latest.name}})
            return f"当前采样版本已执行全部用例和配置 Seed，复用累计覆盖率 {latest.name}。请调用 Check。"
        return self._start(state, config)

    def _start(
        self, state: dict, config: dict, *, directory: Path | None = None, previous: Path | None = None,
    ) -> str:
        project = self.project
        self._check_dir(project / "runs", allow_missing=True)
        fingerprint = compile_fingerprint(project, config)
        if previous is not None:
            directory = prepare_rerun(project, previous)
        elif directory is None:
            selection = {key: config[key] for key in ("cases", "seeds")}
            directory = prepare_run(project, targeted=selection)
        self._check_dir(directory)
        record = {"mode": "running", "run": directory.name, "fingerprint": fingerprint, "pid": None}
        self._save({**state, "final_regression": record})
        pid, log = start_run_worker(project, directory, "final-regression")
        self._save({**state, "final_regression": {**record, "pid": pid}})
        return (
            f"已启动全量回归 {directory.name}，共 {len(config['cases'])} 条用例、{len(config['seeds'])} 个 Seed。"
            f"请再次调用本工具查询结果。日志：{self._relative_path(log)}。"
        )

    def _poll(self, state: dict, record: dict, config: dict, retry: bool) -> str:
        project = self.project
        directory = run_directory(project, record["run"])
        log = self._relative_path(directory / "final-regression.worker.log")
        report = directory / "report.json"
        stop_requested = (directory / RUN_STOP_REQUEST).is_file()
        if not report.is_file() and record["pid"] is not None and _is_running(record["pid"]):
            progress = "正在停止并保存报告" if stop_requested else "正在执行"
            return f"全量回归 {directory.name} {progress}，请稍后再次调用。日志：{log}。"
        if stop_requested and (not report.is_file() or load_description(report)["status"] == "cancelled"):
            if not retry:
                evidence = self._relative_path(report) if report.is_file() else log
                return f"全量回归 {directory.name} 已停止。修复后使用 retry=true。记录：{evidence}。"
            valid, message = self._implementation_checker().check_changes(state["snapshot"])
            if not valid:
                raise ValueError(message)
            check_project_syntax(project / "testbench.yaml", wired=True, testplan=project / "testplan.yaml")
            return self._start(state, config, previous=directory)

        same_inputs = compile_fingerprint(project, config) == record["fingerprint"]
        if not report.is_file():
            if retry:
                return self._start(state, config, directory=directory if same_inputs else None)
            return f"全量回归 {directory.name} 未生成报告，请用 retry=true 续跑。日志：{log}。"
        if not same_inputs:
            if retry:
                return self._start(state, config)
            raise ValueError("全量回归输入已变更，请用 retry=true 重新执行")
        try:
            validate_full_regression_report(directory, config)
        except ValueError as error:
            if retry:
                return self._start(state, config)
            raise ValueError(f"{error}。请核对日志 {log}，必要时使用 retry=true") from error
        self._check_dir(directory)
        snapshot = self._implementation_checker().snapshot()
        coverage = load_description(collect_coverage(
            project, directory, planned_bins(state["plan"]), sampling=sampling_version(project, snapshot),
        ))
        index = directory / COVERAGE_GAPS_FILE
        write_yaml(index, coverage_gap_index(coverage_gaps(coverage)))
        self._save({
            **state,
            "coverage_run": directory.name,
            "final_regression": {"mode": "rerun", "run": directory.name},
        })
        return f"全量回归 {directory.name} 已完成，最终缺口索引：{self._relative_path(index)}。请调用 Check。"
