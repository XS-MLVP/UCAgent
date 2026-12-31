"""Validate testcase implementation changes against the existing environment."""

from pathlib import Path

from ucagent import Checker

from ucuvmgen.testbench import check_testbench
from ..utils.plan_schema import load_sync_testplan
from .coverage import CoverageImplementationChecker
from .testbench import (
    DutPortMappingChecker,
    ReferencedAgentChecker,
    ScoreboardChecksChecker,
)


class TestcaseEnvironmentChecker(Checker):
    snapshot_key = "uniuvm.testcase_environment_inputs"
    success_message = "用例实现阶段的环境结构与填充检查通过。"
    allow_empty_sequences_on_entry = True
    protect_agent_contracts = False

    def protected_plan(self, plan: dict) -> dict:
        return plan

    def check_testbench_changes(self, before: dict, current: dict) -> set[str]:
        previous_env, current_env = before["env"], current["env"]
        previous_agents, current_agents = previous_env["agents"], current_env["agents"]
        removed = previous_agents.keys() - current_agents.keys()
        added = current_agents.keys() - previous_agents.keys()
        if removed or added:
            details = []
            if removed:
                details.append(f"缺少 {', '.join(sorted(removed))}")
            if added:
                details.append(f"新增 {', '.join(sorted(added))}")
            raise ValueError(f"用例阶段需保留 env.agents 实例列表。{'，'.join(details)}。")

        checks = set()
        if before["tb"] != current["tb"] or previous_agents != current_agents:
            checks.add("top")
        if previous_agents != current_agents:
            checks.add("agent")
        if previous_env["scoreboards"] != current_env["scoreboards"]:
            checks.add("scoreboard")
        if previous_env.get("coverage") != current_env.get("coverage"):
            checks.add("coverage")
        return checks

    def __init__(self, plan_file, testbench_file, *, cfg):
        super().__init__()
        self.plan_file = plan_file
        self.testbench_file = testbench_file
        self.environment_checks = {
            "coverage": CoverageImplementationChecker(plan_file, testbench_file, cfg=cfg),
            "scoreboard": ScoreboardChecksChecker(testbench_file, cfg=cfg),
            "top": DutPortMappingChecker(testbench_file, cfg=cfg),
            "agent": ReferencedAgentChecker(testbench_file, cfg=cfg, require_transactors=True),
        }

    def _current_inputs(self, *, entering: bool = False):
        root = Path(self.workspace).resolve()
        plan = load_sync_testplan(root / self.plan_file)
        report = check_testbench(root / self.testbench_file, testplan=root / self.plan_file)
        result = report.draft_environment if entering and self.allow_empty_sequences_on_entry else report.environment
        result.raise_for_errors()
        return plan, result.snapshot

    def snapshot(self) -> dict:
        plan, environment = self._current_inputs(entering=True)
        return {**self.protected_plan(plan), **environment}

    def on_init(self):
        if self.snapshot_key not in self.stage.meta_data:
            self.stage.meta_data[self.snapshot_key] = self.snapshot()
        return super().on_init()

    def do_check(self, **kwargs):
        """Preserve the test plan and Agent instances, and recheck modified environment files."""
        return self.check_changes(self.stage.meta_data.get(self.snapshot_key))

    def check_changes(self, before: dict | None):
        """Protect the plan and environment structure, then recheck changed fills."""
        try:
            if before is None:
                raise ValueError("缺少用例阶段开始时的环境记录，请重新进入该阶段。")
            plan, current = self._current_inputs()
            if any(before.get(key) != value for key, value in self.protected_plan(plan).items()):
                raise ValueError("用例阶段修改了受保护的 testplan.yaml 内容，请恢复阶段输入。")
            testbench = str(Path(self.workspace).resolve() / self.testbench_file)
            previous_contracts, current_contracts = before["contracts"], current["contracts"]
            current_bench = current_contracts[testbench]
            changed_checks = self.check_testbench_changes(previous_contracts[testbench], current_bench)

            changed_contracts = {
                path for path in (previous_contracts.keys() | current_contracts.keys()) - {testbench}
                if previous_contracts.get(path) != current_contracts.get(path)
            }
            if changed_contracts and self.protect_agent_contracts:
                paths = ", ".join(sorted(changed_contracts))
                raise ValueError(f"Agent 接口契约发生改动，请走相应 Sync 阶段：{paths}")

            changed_fills = {
                kind for kind in self.environment_checks
                if current["fills"].get(kind, {}) != before["fills"].get(kind, {})
            }
            changed_fills.update(changed_checks)
            if changed_contracts:
                changed_fills.update(("agent", "top"))
            if not current_bench["env"].get("coverage"):
                changed_fills.discard("coverage")
            messages = []
            for kind, checker in self.environment_checks.items():
                if kind not in changed_fills:
                    continue
                checker.workspace = self.workspace
                passed, message = checker.do_check()
                if not passed:
                    return False, message
                messages.append(message)
        except (OSError, ValueError) as error:
            return False, str(error)
        return True, "\n".join([self.success_message, *messages])


class SupplementTestcasesChecker(TestcaseEnvironmentChecker):
    snapshot_key = "uniuvm.supplement_inputs"
    success_message = "补充用例计划和环境改动检查通过。"
    allow_empty_sequences_on_entry = False
    protect_agent_contracts = True

    def protected_plan(self, plan: dict) -> dict:
        return {key: plan[key] for key in ("dut_behaviors", "covergroups")}

    def check_testbench_changes(self, before: dict, current: dict) -> set[str]:
        root = Path(self.workspace).resolve()
        inputs = {key: value for key, value in before.items() if key != "tests"}
        if inputs != {key: value for key, value in current.items() if key != "tests"}:
            raise ValueError("补测阶段只允许生成器同步 tests 路径，请恢复其他结构和已有填充路径。")
        report = check_testbench(root / self.testbench_file, testplan=root / self.plan_file)
        result = report.test_paths
        result.raise_for_errors()
        defaults = result.test_paths
        previous = before.get("tests", {})
        previous_cases = previous.get("cases", {})
        expected = {
            "cases": {case: previous_cases.get(case, path) for case, path in defaults["cases"].items()},
            "hierarchical_sequences": previous.get("hierarchical_sequences", defaults["hierarchical_sequences"]),
        }
        if current.get("tests") != expected:
            raise ValueError("补测阶段的 tests 路径需要与测试计划和已有填充路径一致。")
        return set()
