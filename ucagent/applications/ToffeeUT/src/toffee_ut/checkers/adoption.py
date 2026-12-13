"""Stage checkers for the adoption workflow."""

from ucagent import Checker

from .rules.adoption import STAGES


class ToffeeUTAdoptionChecker(Checker):
    """Check a bounded task handoff, not full-suite readiness or hardware correctness."""

    accepted_phases = frozenset(STAGES)
    default_phase = None

    def __init__(self, phase=None, project="ut_project", dut=None, cfg=None):
        """Store inputs without reading workspace state during construction."""
        super().__init__()
        phase = phase or self.default_phase
        if phase not in self.accepted_phases:
            raise ValueError("未知的任务接入检查阶段；请使用 task、inventory 或 handoff。")
        self.phase, self.project, self.dut, self.cfg = phase, project, dut, cfg

    def do_check(self, is_complete=False, **kwargs):
        """Validate this stage's task scope, referenced assets or explicit stage proposal only."""
        result = STAGES[self.phase](self.workspace, self.project, self.dut, self.cfg)
        return result["ok"], result


class ToffeeUTAdoptionTaskChecker(ToffeeUTAdoptionChecker):
    """Check only the current task, its acceptance conditions and out-of-scope boundary."""

    accepted_phases = frozenset({"task"})
    default_phase = "task"


class ToffeeUTAdoptionAssetChecker(ToffeeUTAdoptionChecker):
    """Check only the task scope plus the real assets and dependencies it references."""

    accepted_phases = frozenset({"inventory"})
    default_phase = "inventory"


class ToffeeUTAdoptionHandoffChecker(ToffeeUTAdoptionChecker):
    """Check the complete handoff and its explicit selected-stage proposal."""

    accepted_phases = frozenset({"handoff"})
    default_phase = "handoff"
