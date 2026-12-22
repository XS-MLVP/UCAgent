"""Check the accepted verification plan at each planning stage."""

from pathlib import Path

from ucagent import Checker

from ..utils.description import load_description
from ..utils.plan_schema import load_testpoint_inputs, validate_covergroups, validate_dut_behaviors, validate_testpoints


class DutBehaviorsChecker(Checker):
    def __init__(self, plan_file, *, cfg):
        super().__init__()
        self.plan_file = plan_file

    def do_check(self, **kwargs):
        """Validate the flat outline of expected DUT behaviors."""
        path = Path(self.workspace) / self.plan_file
        try:
            plan = load_description(path)
            validate_dut_behaviors(plan)
        except (OSError, ValueError) as error:
            return False, f"{self.plan_file}: {error}"
        return True, "dut_behaviors YAML 结构检查通过。"


class TestpointsChecker(Checker):
    def __init__(self, plan_file, *, cfg, outline_only=False):
        super().__init__()
        self.plan_file = plan_file
        self.outline_only = outline_only

    def on_init(self):
        if self.outline_only:
            plan = load_testpoint_inputs(Path(self.workspace) / self.plan_file)
            self.smanager_set_value(f"ucagent_uvm.testpoints_inputs:{self.plan_file}", {
                key: plan[key] for key in ("dut_behaviors", "covergroups")
            })
            existing_points = plan.get("testpoints")
            self.smanager_set_value(
                f"ucagent_uvm.existing_cases:{self.plan_file}",
                {point["id"]: point.get("cases") for point in existing_points
                 if isinstance(point, dict) and isinstance(point.get("id"), str)}
                if isinstance(existing_points, list) else {},
            )
        return super().on_init()

    def do_check(self, is_complete=False, **kwargs):
        """Check the testpoint outline or verify that cases cover the plan inputs."""
        try:
            plan = load_testpoint_inputs(Path(self.workspace) / self.plan_file)
            baseline = self.smanager_get_value(f"ucagent_uvm.testpoints_inputs:{self.plan_file}")
            if baseline is None:
                raise ValueError("缺少用例规划的前置清单记录，请先运行第一阶段。")
            for section, accepted in baseline.items():
                if plan[section] != accepted:
                    raise ValueError(f"{section} 在用例规划期间发生改动，请恢复原有清单。")

            validate_testpoints(plan, outline_only=self.outline_only)
            outline = {
                point["id"]: {"name": point["name"], "desc": point["desc"]}
                for point in plan["testpoints"]
            }
            outline_key = f"ucagent_uvm.testpoints_outline:{self.plan_file}"
            if self.outline_only:
                existing_cases = self.smanager_get_value(f"ucagent_uvm.existing_cases:{self.plan_file}", {})
                for point in plan["testpoints"]:
                    if point.get("cases") != existing_cases.get(point["id"]):
                        raise ValueError(f"testpoints[{point['id']}].cases 应在第二阶段规划或更新。")
                if is_complete:
                    self.smanager_set_value(outline_key, outline)
                return True, "testpoints 提纲检查通过。"
            if self.smanager_get_value(outline_key) != outline:
                raise ValueError("testpoints 的 id、name 或 desc 与第一阶段验收的提纲不一致。")
        except ValueError as error:
            return False, f"{self.plan_file}: {error}"
        return True, "testpoints 和 cases 结构检查通过，预期行为和 bin 均已分配用例。"


class CovergroupsChecker(Checker):
    def __init__(self, plan_file, *, cfg, outline_only=False):
        super().__init__()
        self.plan_file = plan_file
        self.outline_only = outline_only

    def do_check(self, is_complete=False, **kwargs):
        """Validate the coverage outline or its detailed refinement."""
        path = Path(self.workspace) / self.plan_file
        try:
            plan = load_description(path)
            validate_covergroups(plan, outline_only=self.outline_only)
            groups = {
                group["id"]: {"name": group["name"], "desc": group["desc"]}
                for group in plan["covergroups"]
            }
            outline_key = f"ucagent_uvm.covergroups_outline:{self.plan_file}"
            if self.outline_only:
                if is_complete:
                    self.smanager_set_value(outline_key, groups)
            else:
                outline = self.smanager_get_value(outline_key)
                if outline is None:
                    raise ValueError("缺少已验收的覆盖组提纲，请先完成覆盖组规划阶段。")
                if outline != groups:
                    missing = sorted(outline.keys() - groups.keys())
                    added = sorted(groups.keys() - outline.keys())
                    changed = sorted(name for name in outline.keys() & groups.keys()
                                     if outline[name] != groups[name])
                    raise ValueError(f"与覆盖组提纲不一致：遗漏 {missing}，新增 {added}，标题或描述改动 {changed}。")
        except (OSError, ValueError) as error:
            return False, f"{self.plan_file}: {error}"
        return True, "covergroups YAML 结构检查通过。"
