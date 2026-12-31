"""Validate a bounded coverage closure workflow and its final review."""

from pathlib import Path

from ucagent import Checker

from ..utils.targeted_closure import (
    CLOSURE_KEY, check_round_history, load_gap_review, round_limit,
)
from ..utils.targeted_coverage import load_coverage_gaps, run_directory, uncovered_ids


class TargetedCoverageChecker(Checker):
    description = "Check the baseline, coverage rounds, full regression, or final gap review."

    def __init__(self, project_file, *, phase, cfg):
        super().__init__()
        self.project_file = project_file
        self.phase = phase
        self.cfg = cfg
        self._skip_registered = False

    def on_init(self):
        if self.phase == "baseline" and not self._skip_registered:
            self.stage.append_on_complete_callback(self._skip_empty_loop)
            self._skip_registered = True
        return super().on_init()

    def _skip_empty_loop(self, stage):
        state = self.smanager_get_value(CLOSURE_KEY)
        for step in stage.parent.get_substages():
            if step.name == "targeted_rounds":
                step.set_skip(state["stop_reason"] is not None)

    def do_check(self, **kwargs):
        """Validate the baseline, completed rounds, full regression, or final gap review."""
        project = (Path(self.workspace).resolve() / self.project_file).parent
        try:
            state = self.smanager_get_value(CLOSURE_KEY)
            if state is None or state["max_rounds"] != round_limit(self.cfg):
                raise ValueError("请用 CheckTargetedBins 准备本轮补测基线")
            if self.phase == "baseline":
                gaps = load_coverage_gaps(run_directory(project, state["baseline_run"]))
                return True, f"补测基线 {state['baseline_run']} 已验收，{len(uncovered_ids(gaps))} 项可选缺口。"
            gaps = check_round_history(project, state)
            if self.phase in ("regression", "review") and state.get("final_regression") is None:
                raise ValueError("请先调用 RunUvmFinalRegression 完成全量回归核对")
            if self.phase == "regression":
                regression = state["final_regression"]
                label = "已复用同版本累计覆盖率" if regression["mode"] == "reused" else "全量回归已验收"
                return True, f"{label}，最终覆盖运行 {regression['run']}。"
            if self.phase == "review":
                review = load_gap_review(project, gaps)
                return True, (
                    f"缺口复核记录已验收，已归因 {review.reviewed} 项，待核查 {review.pending} 项。"
                )
            return True, f"已完成 {len(state['rounds'])} 轮补测，停止原因：{state['stop_reason']}。"
        except (OSError, KeyError, TypeError, ValueError) as error:
            return False, f"补测验收失败：{error}"
