"""Verify that the Markdown report matches the finished workflow."""

from pathlib import Path

from ucagent.util.waveform_viewer import load_waveform_metadata
from ucagent import Checker

from ..utils.run_workflow import _SESSION
from ..utils.targeted_closure import CLOSURE_KEY
from ..utils.verification_report import REPORT_CONCLUSION_KEY, render_verification_report


class UvmVerificationReportChecker(Checker):
    def __init__(self, report_file, *, cfg):
        super().__init__()
        self.report_file = report_file

    def do_check(self, **kwargs):
        """Verify the report's content against the current workflow artifacts."""
        path = Path(self.workspace) / self.report_file
        try:
            if not path.is_file():
                return False, "请调用 GenerateUvmVerificationReport 生成验证报告"
            snapshots = {}
            expected = render_verification_report(
                path.parent, self.smanager_get_value(CLOSURE_KEY), self.smanager_get_value(_SESSION),
                conclusion=self.smanager_get_value(REPORT_CONCLUSION_KEY),
                workspace=Path(self.workspace), snapshots=snapshots,
            )
            for meta, payload in snapshots.items():
                if load_waveform_metadata(self.workspace, meta)[1] != payload:
                    return False, f"波形查看配置与验证记录不一致：{meta}"
            if path.read_text(encoding="utf-8") != expected:
                return False, "验证报告与验收产物不一致，请重新调用 GenerateUvmVerificationReport"
        except (OSError, KeyError, TypeError, ValueError) as error:
            return False, f"验证报告验收失败：{error}"
        return True, f"验证报告与验收产物一致：{path}"
