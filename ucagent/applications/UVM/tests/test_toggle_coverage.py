"""Regression tests for URG toggle range parsing and cumulative point retention."""

import unittest

from ucagent_uvm.utils.targeted_coverage import _retain_code_points
from ucagent_uvm.utils.urg_code_points import _toggle_points


class ToggleCoverageTest(unittest.TestCase):
    def test_ranges_use_a_stable_signal_prefix(self):
        points = list(_toggle_points([
            "data[7:5] No No Yes INPUT",
            "buffer[2][0:1] Yes Yes Yes",
            "enable Yes Yes Yes",
        ]))
        self.assertEqual(
            [point.label for point in points],
            [
                f"{name} {direction}"
                for name in ("data[5]", "data[6]", "data[7]", "buffer[2][0]", "buffer[2][1]", "enable")
                for direction in ("1->0", "0->1")
            ],
        )
        self.assertEqual([point.covered for point in points], [0, 1] * 3 + [1] * 6)

    def test_cumulative_table_replaces_previous_toggle_details_for_each_instance(self):
        def point(instance, metric, key, covered):
            return {
                "id": f"{metric}:{instance}:{key}", "instance": instance, "metric": metric,
                "file": "design.sv", "line": 8 if metric == "cond" else None, "detail": key,
                "covered": covered, "total": 1, "status": "hit" if covered else "unhit",
            }

        updated = point("tb_top.dut", "tgl", "data[6]:1->0", 1)
        earlier = point("tb_top.dut", "tgl", "data[6]:1->0", 0)
        obsolete = point("tb_top.dut", "tgl", "data[5][6]:0->1", 0)
        omitted_scope = point("tb_top.dut.child", "tgl", "data[4]:1->0", 1)
        condition = point("tb_top.dut", "cond", "8", 1)
        previous = {"status": "available", "points": [earlier, obsolete, omitted_scope, condition],
                    "items": [], "unavailable_metrics": []}
        current = {"status": "available", "points": [updated], "items": [], "unavailable_metrics": []}
        merge = _retain_code_points(current, previous)
        self.assertEqual(merge["points"], [updated, omitted_scope, condition])
        self.assertEqual(merge["point_counts"], {"hit": 3})

        current["points"] = [earlier]
        previous["points"] = [updated]
        self.assertEqual(_retain_code_points(current, previous)["points"], [updated])


if __name__ == "__main__":
    unittest.main()
