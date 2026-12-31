"""Check generated testbench contracts and implementation fills."""

from pathlib import Path

from ucagent import Checker

from ucuvmgen.testbench import check_testbench

from ..utils.description import load_description
from ..utils.plan_schema import load_sync_testplan


class TestbenchStructureChecker(Checker):
    component_key = "uniuvm.testbench_components"
    component_fields = ("scoreboards", "coverage")

    def __init__(self, plan_file, testbench_file, *, cfg):
        super().__init__()
        self.plan_file = plan_file
        self.testbench_file = testbench_file
        self.plan_key = f"uniuvm.sync_testplan:{plan_file}"

    @staticmethod
    def _clock_reset_config(document):
        tb = document.get("tb") if isinstance(document, dict) else None
        dut = tb.get("dut") if isinstance(tb, dict) else None
        if not isinstance(dut, dict):
            return {}
        return {field: dut[field] for field in ("clock", "reset") if field in dut}

    def on_init(self):
        plan = load_sync_testplan(Path(self.workspace) / self.plan_file)
        self.smanager_set_value(self.plan_key, plan)
        if self.component_key not in self.stage.meta_data:
            path = Path(self.workspace) / self.testbench_file
            new_testbench = False
            try:
                document = load_description(path)
            except FileNotFoundError:
                new_testbench = True
                document = {}
            except ValueError:
                document = {}
            env = document.get("env") if isinstance(document, dict) else None
            env = env if isinstance(env, dict) else {}
            tests = document.get("tests", {}) if isinstance(document, dict) else {}
            self.stage.meta_data[self.component_key] = {
                "new_testbench": new_testbench,
                "clock_reset": self._clock_reset_config(document),
                **{field: env[field] if isinstance(env.get(field), dict) else {} for field in self.component_fields},
                "tests": tests if isinstance(tests, dict) else {},
            }
        return super().on_init()

    def do_check(self, **kwargs):
        """Validate the testbench structure and verify its draft generation."""
        try:
            root = Path(self.workspace)
            plan = load_sync_testplan(root / self.plan_file)
            if plan != self.smanager_get_value(self.plan_key):
                raise ValueError("testplan.yaml 在骨架规划期间发生改动，请恢复阶段输入。")
            description = root / self.testbench_file
            expected = self.stage.meta_data[self.component_key]
            new_testbench = expected.get("new_testbench", False)
            report = check_testbench(description, testplan=root / self.plan_file)
            report.skeleton.raise_for_errors()
            document = load_description(description)
            if "clock_reset" in expected and self._clock_reset_config(document) != expected["clock_reset"]:
                raise ValueError("tb.dut.clock 和 tb.dut.reset 请保留阶段开始时的配置，由 sync_dut_ports 填写或更新。")
            preview_issues = report.preview.issues
            if skeleton_errors := [issue.message for issue in preview_issues if issue.check == "preview"]:
                raise ValueError("\n".join(skeleton_errors))
            if new_testbench:
                if document.get("work_dir") != ".uniuvm":
                    raise ValueError("请保留 InitUvmTestbench 设置的 work_dir: .uniuvm。")
                report.default_scoreboard.raise_for_errors()
            env = document["env"]
            if "tests" not in document or document["tests"] != expected.get("tests", {}):
                raise ValueError("tests 请保留阶段开始时的配置，首次创建时填写空对象 {}。")
            for field in self.component_fields:
                if new_testbench and field == "scoreboards":
                    continue
                if field not in env or env[field] != expected[field]:
                    raise ValueError(f"env.{field} 请保留阶段开始时或初始化工具登记的配置。")
        except (OSError, ValueError) as error:
            return False, f"{self.testbench_file}：{error}"

        message = "Testbench 骨架验收通过，项目和本地 Agent 的 preview 与当前配置一致。"
        if report.skeleton.pending:
            message += f"待后续阶段补齐：{', '.join(report.skeleton.pending)}。"
        if pending_previews := [issue.message for issue in preview_issues if issue.check != "preview"]:
            message += "\n后续同步的预览差异：\n" + "\n".join(pending_previews)
        return True, message


class ReferencedAgentChecker(Checker):
    def __init__(self, testbench_file, *, cfg, require_definitions=False, require_transactors=False):
        super().__init__()
        self.testbench_file = testbench_file
        self.require_definitions = require_definitions
        self.require_transactors = require_transactors

    def do_check(self, **kwargs):
        """Check referenced Agent descriptions and the fills required by this stage."""
        description = Path(self.workspace) / self.testbench_file
        report = check_testbench(description)
        try:
            if self.require_definitions:
                report.agent_definitions.raise_for_errors()
            if self.require_transactors:
                report.agent_transactors.raise_for_errors()
            if not self.require_definitions and not self.require_transactors:
                report.agent.raise_for_errors()
        except ValueError as error:
            return False, str(error)
        if self.require_definitions and self.require_transactors:
            return True, "testbench.yaml 引用的 Agent 接口、事务、Driver 和 Monitor 均通过 SV 语法检查。"
        if self.require_transactors:
            return True, "testbench.yaml 引用的 Agent Driver 和 Monitor 均通过 SV 语法检查。"
        if self.require_definitions:
            return True, "testbench.yaml 引用的 Agent 接口和事务定义均通过 SV 语法检查。"
        return True, "testbench.yaml 引用的 Agent 均有有效描述和填充文件。"


class DutPortMappingChecker(Checker):
    def __init__(self, testbench_file, *, cfg, require_draft=False, plan_file=None):
        super().__init__()
        self.testbench_file = testbench_file
        self.require_draft = require_draft
        self.plan_file = plan_file

    def do_check(self, **kwargs):
        """Validate DUT port mappings, the top fill and referenced Agent definitions."""
        root = Path(self.workspace)
        testplan = root / self.plan_file if self.plan_file is not None else None
        report = check_testbench(root / self.testbench_file, testplan=testplan)
        try:
            connections = report.wired_preview if self.require_draft else report.ports
            connections.raise_for_errors()
            report.agent_definitions.raise_for_errors()
        except ValueError as error:
            return False, str(error)
        if self.require_draft:
            return True, "VIF 连线完整性、DUT 端口映射和 Agent 定义检查通过，Env 和 TB Top 草稿已生成。"
        return True, "映射的 DUT 端口均已在 RTL 中找到，所引用的 Agent 定义已填写。"


class ScoreboardChecksChecker(Checker):
    def __init__(self, testbench_file, *, cfg, require_draft=False, plan_file=None):
        super().__init__()
        self.testbench_file = testbench_file
        self.require_draft = require_draft
        self.plan_file = plan_file

    def do_check(self, **kwargs):
        """Check that Scoreboard checks and any registered model fills have content."""
        root = Path(self.workspace)
        testplan = root / self.plan_file if self.plan_file is not None else None
        report = check_testbench(root / self.testbench_file, testplan=testplan)
        try:
            if self.require_draft:
                report.wired_preview.raise_for_errors()
            result = report.scoreboards
            result.raise_for_errors()
        except ValueError as error:
            return False, str(error)
        if result.scoreboards == 0:
            if self.require_draft:
                return False, "请在 testbench.yaml 中登记 Scoreboard 及其 checks 填充。"
            return True, "testbench.yaml 未配置 Scoreboard。"
        return True, f"{result.scoreboards} 个 Scoreboard 的检查及已登记的参考模型填充均有内容。"


class TestcaseImplementationChecker(Checker):
    def __init__(self, plan_file, *, cfg):
        super().__init__()
        self.plan_file = plan_file

    def do_check(self, **kwargs):
        """Check the case fills and compare generated tests with the current generator output."""
        testplan = Path(self.workspace) / self.plan_file
        try:
            check_testbench(testplan.with_name("testbench.yaml"), testplan=testplan).tests.raise_for_errors()
        except ValueError as error:
            return False, str(error)
        return True, "所有计划用例都有对应的填充、UVM Test 和 Virtual Sequence。"
