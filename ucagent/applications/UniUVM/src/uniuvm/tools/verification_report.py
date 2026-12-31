"""Assemble the final Markdown report from verification artifacts."""

from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from pydantic import BaseModel, Field

from ucagent.util.waveform_viewer import write_waveform_metadata
from ucagent import BaseReadWrite, ManagerTool

from ..utils.run_workflow import _SESSION
from ..utils.targeted_closure import CLOSURE_KEY, load_gap_review
from ..utils.targeted_coverage import load_coverage_gaps, run_directory
from ..utils.verification_report import REPORT_CONCLUSION_KEY, REPORT_FILE, render_verification_report


class GenerateUvmVerificationReportArgs(BaseModel):
    action: Literal["evidence", "generate"] = Field(
        default="generate",
        description="List the adopted evidence for the conclusion or generate the final report.",
    )
    conclusion: str | None = Field(
        default=None,
        description="One plain-text verification paragraph. Required for generate.",
    )


class GenerateUvmVerificationReport(ManagerTool, BaseReadWrite):
    name: str = "GenerateUvmVerificationReport"
    description: str = (
        'Use action="evidence" to locate accepted verification results. '
        'Pass the conclusion paragraph as conclusion when calling action="generate".'
    )
    args_schema: type[BaseModel] = GenerateUvmVerificationReportArgs
    manager: object = None

    def bind(self, manager):
        self.manager = manager
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _run(self, action: str = "generate", conclusion: str | None = None) -> str:
        try:
            workspace = Path(self.workspace).resolve()
            if self.manager.get_current_stage().name != "generate_verification_report":
                raise ValueError("请在生成验证报告阶段调用本工具")
            project = workspace / self.manager.agent.output_dir
            relative = (project / REPORT_FILE).relative_to(workspace)
            state = self.manager.get_data(CLOSURE_KEY)
            if not state:
                raise ValueError("缺少已验收的定向补测记录")
            if action == "evidence":
                baseline, latest = state["baseline_run"], state["coverage_run"]
                runs = dict.fromkeys((baseline, *(row["run"] for row in state["rounds"]), latest))
                review = load_gap_review(project, load_coverage_gaps(run_directory(project, latest)))
                return "\n".join((
                    f"以下文件位于 {relative.parent.as_posix()}/：",
                    "运行报告：" + "、".join(f"runs/{run}/report.json" for run in runs),
                    f"基线和最终覆盖缺口：runs/{baseline}/coverage_gaps.yaml、runs/{latest}/coverage_gaps.yaml",
                    f"缺口复核已归因 {review.reviewed} 项，待核查 {review.pending} 项。",
                    "缺口复核与缺陷记录：coverage_gap_review.yaml、bugs.yaml",
                ))
            allowed, reason, target_path = self.check_file(relative.as_posix(), for_write=True, allow_missing=True)
            if not allowed:
                raise ValueError(reason)
            target = Path(target_path)
            snapshots = {}
            report = render_verification_report(
                project, state, self.manager.get_data(_SESSION), conclusion=conclusion,
                workspace=workspace, snapshots=snapshots,
            )
            for meta, payload in snapshots.items():
                write_waveform_metadata(workspace, meta, payload, write_dirs=self.write_able_dirs,
                                        un_write_dirs=self.un_write_able_dirs)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    stream.write(report)
                    stream.flush()
                    temporary.replace(target)
                finally:
                    temporary.unlink(missing_ok=True)
            self.manager.set_data(REPORT_CONCLUSION_KEY, conclusion)
            self.manager.save_stage_info()
            return f"验证报告已生成：{relative.as_posix()}"
        except (OSError, KeyError, TypeError, ValueError) as error:
            return f"无法生成验证报告：{error}"
