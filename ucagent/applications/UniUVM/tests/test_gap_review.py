"""Verify grouped coverage reasons and partial-review accounting."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from uniuvm.utils.runner import same_run_commands
from uniuvm.utils.targeted_closure import COVERAGE_GAP_REVIEW_FILE, load_gap_review, stop_reason
from uniuvm.utils.targeted_coverage import coverage_diagnostics, write_yaml
from uniuvm.utils.verification_report import _gap_review


class GapReviewTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        self.instance = "tb_top.dut"
        self.file = "/workspace/rtl/example.sv"
        self.gaps = {
            "functional": {"status": "available", "gaps": [{"id": "cg.cp.b0"}], "missing": []},
            "code_coverage": {
                "gaps": [
                    {"id": item, "metric": "branch", "instance": self.instance, "file": self.file, "line": line}
                    for item, line in (("branch-a", 120), ("branch-b", 122), ("branch-c", 122), ("branch-d", 152))
                ],
                "failed_assertions": [], "summary_only": [], "unavailable_metrics": ["assert"],
            },
        }

    def review(self, content):
        write_yaml(self.project / COVERAGE_GAP_REVIEW_FILE, content)
        return load_gap_review(self.project, self.gaps)

    def code_review(self, groups):
        return {"code_coverage": {"branch": {self.instance: {"example.sv": groups}}}}

    def test_grouped_ranges_count_items_and_report_pending(self):
        content = self.code_review([
            {"lines": ["120-146", 152], "category": "激励不足", "reason": "测试未触发清空条件。"},
        ])
        result = self.review(content)
        self.assertEqual((result.total, result.reviewed, result.pending, result.unreviewed), (5, 4, 1, 1))
        self.assertEqual(result.entries["code_coverage", "branch", self.instance, self.file, "120-146, 152"].count, 4)
        report = _gap_review(result, "010")
        self.assertIn("已归因 **4** 项 · 待核查 **1** 项", report)
        self.assertIn("runs/010/coverage_gaps.yaml", report)

    def test_empty_review_and_single_line_mapping(self):
        result = self.review({})
        self.assertEqual((result.total, result.reviewed, result.pending), (5, 0, 5))
        report = _gap_review(result, "010")
        self.assertIn("待核查 **5** 项", report)
        self.assertNotIn("原因与位置", report)
        result = self.review(self.code_review({122: {"category": "激励不足", "reason": "等待清空激励。"}}))
        self.assertEqual((result.reviewed, result.pending), (2, 3))

    def test_unreported_metrics_have_no_review_targets(self):
        self.gaps["functional"]["gaps"] = []
        code = self.gaps["code_coverage"]
        code["gaps"] = []
        self.assertEqual(stop_reason(self.gaps, 0, 3), "coverage_closed")
        self.assertEqual(self.review({}).total, 0)
        self.assertEqual(coverage_diagnostics(self.gaps), [])
        code.update(status="unavailable", reason="database read failed")
        self.assertEqual(stop_reason(self.gaps, 0, 3), "no_selectable_gaps")
        self.assertEqual(self.review({}).total, 0)
        self.assertIn("database read failed", coverage_diagnostics(self.gaps)[0])

    def test_rejects_overlapping_and_unmatched_selectors(self):
        def group(lines):
            return {"lines": lines, "category": "激励不足", "reason": "测试未触发清空条件。"}

        with self.assertRaisesRegex(ValueError, "复核位置重复"):
            self.review(self.code_review([group(["120-125"]), group([122])]))
        with self.assertRaisesRegex(ValueError, "行号范围没有匹配最终缺口"):
            self.review(self.code_review([group([120, "123-130"])]))
        for selector in ("*", "150-120", True):
            with self.subTest(selector=selector):
                with self.assertRaises(ValueError):
                    self.review(self.code_review([group([selector])]))

    def test_explicit_default_verbosity_matches_the_legacy_run_command(self):
        command = {"compile_command": ["vcs"], "run_command": ["{simv}", "-no_save"]}
        default = {**command, "run_command": [*command["run_command"], "+UVM_VERBOSITY=UVM_MEDIUM"]}
        detailed = {**command, "run_command": [*command["run_command"], "+UVM_VERBOSITY=UVM_HIGH"]}
        self.assertTrue(same_run_commands(command, default))
        self.assertFalse(same_run_commands(command, detailed))
