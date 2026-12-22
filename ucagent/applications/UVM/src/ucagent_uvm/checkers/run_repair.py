"""Check the run review decision and any corresponding rerun report."""

from pathlib import Path

from ucagent import Checker

from ..utils.description import load_description
from ..utils.run_repair import _lock, _protected_state, _source_state
from ..utils.run_workflow import _run_directory, run_session_key, validate_run_report
from ..utils.runner import _write_json


class RunRepairChecker(Checker):
    def __init__(self, config_file, *, cfg):
        super().__init__()
        self.config_file = config_file
        self.cfg = cfg

    def do_check(self, is_complete=False, **kwargs):
        """Verify the repair decision and the run report handed to defect review."""
        project = (Path(self.workspace) / self.config_file).parent
        key = run_session_key(self.cfg, self.stage)
        try:
            with _lock:
                return self._check(project, key, is_complete)
        except (OSError, KeyError, TypeError, ValueError) as error:
            return False, str(error)

    def _check(self, project: Path, key: str, is_complete: bool) -> tuple[bool, str]:
        state = self.smanager_get_value(key + ".repair")
        if not state or not state.get("decision"):
            raise ValueError("请调用 RepairUvmRun 查看首轮报告并提交 keep 或 rerun")
        baseline = _run_directory(project, {"number": state["baseline"]})
        retry = state["retry"] if state["decision"] == "rerun" else None
        directory = _run_directory(project, retry) if retry else baseline
        if state["protected"] != _protected_state(project):
            raise ValueError("请恢复首轮的 testplan.yaml、testbench.yaml 和 run.yaml")
        if _source_state(project) != (retry or state)["sources"]:
            raise ValueError("源码与本轮审查或重跑输入不一致，请重新提交决定")
        if not (directory / "report.json").is_file():
            raise ValueError("重跑报告尚未生成，请调用 RepairUvmRun 查询")
        report = validate_run_report(directory)
        if report["status"] == "cancelled":
            raise ValueError("本轮已取消，请完成一次重跑后再验收")
        first_config = load_description(baseline / "config.json")
        retry_config = load_description(directory / "config.json")
        if any(retry_config.get(field) != value for field, value in first_config.items()):
            raise ValueError("重跑必须沿用首轮配置和 case × seed")
        if is_complete:
            _write_json(baseline / "repair.json", {
                "first_run": baseline.name, "effective_run": directory.name,
                "decision": state["decision"], "reason": state["reason"], "status": report["status"],
            })
            if retry is not None:
                self.smanager_set_value(key, {"number": directory.name, "baseline": baseline.name}, persist=True)
        return True, f"用例复核已完成。首轮：{baseline.name}。后续使用报告：{directory / 'report.json'}（{report['status']}）。"
