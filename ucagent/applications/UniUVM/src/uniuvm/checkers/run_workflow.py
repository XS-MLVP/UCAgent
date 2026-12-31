"""Check configuration, run reports and bug-review stage results."""

from pathlib import Path

from ucagent import Checker

from ..utils.bug_summary import validate_bug_evidence
from ..utils.description import load_description
from ..utils.run_workflow import _BUG_REVIEW, _run_directory, _targeted_plan, run_session_key, validate_run_report
from ..utils.runner import load_run_config, targeted_selection


class UvmRunChecker(Checker):
    def __init__(self, config_file, phase, *, cfg):
        super().__init__()
        self.config_file = config_file
        self.phase = phase
        self.cfg = cfg
        self._reset_registered = False

    def on_init(self):
        if self.phase == "config" and not self._reset_registered:
            self.stage.append_on_complete_callback(self._start_new_run)
            self._reset_registered = True
        return super().on_init()

    def _start_new_run(self, stage):
        """A newly accepted run configuration starts a fresh run directory."""
        key = run_session_key(self.cfg, stage)
        self.smanager_set_value(key, None)
        self.smanager_set_value(key + ".repair", None)

    def do_check(self, **kwargs):
        """Check the run configuration or verify the selected phase produced its complete receipt."""
        project = (Path(self.workspace) / self.config_file).parent
        try:
            if self.phase == "config":
                targeted = _targeted_plan(self.cfg, self.stage, self.smanager_get_value)
                load_run_config(project, selection=targeted_selection(targeted), phase="config")
                return True, "run.yaml 配置检查通过。"
            session_key = run_session_key(self.cfg, self.stage)
            directory = _run_directory(project, self.smanager_get_value(session_key))
            if self.phase == "bugs":
                if self.smanager_get_value(_BUG_REVIEW) != directory.name:
                    raise ValueError("请用 UpdateUvmBugs 提交本轮缺陷总结")
                target = project / "bugs.yaml"
                validate_bug_evidence(
                    project, directory,
                    get_inspection=lambda inspection_id: self.smanager_get_value(f"{session_key}.waveform.{inspection_id}"),
                )
                return True, f"本轮缺陷总结已保存：{target}"
            path = directory / "report.json"
            if not path.is_file():
                raise ValueError(f"{path} 尚未生成，请调用 RunUvmPhase 并等待完成")
            data = validate_run_report(directory)
            build = load_description(directory / "build.json")
            if (data["build"] != build or build["status"] not in {"passed", "failed", "timeout", "cancelled"}
                    or not (directory / build["log"]).is_file()):
                raise ValueError(f"{path} 缺少与本轮编译日志一致的构建结果")
            return True, f"运行报告已生成（{data['status']}）：{path}"
        except (OSError, KeyError, TypeError, ValueError) as error:
            return False, str(error)
