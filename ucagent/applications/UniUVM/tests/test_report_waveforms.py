"""Exercise report links against UCAgent's native waveform protocol."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from uniuvm.utils.report_waveforms import report_waveforms
from uniuvm.utils.waveform_evidence import inspect_waveform
from uniuvm.utils.verification_report import _case_execution, _defects


class ReportWaves(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.project = self.root / "uvm_project"
        self.path = Path("runs/001/cases/add/1/001/wave.vcd")
        self.wave = self.project / self.path
        self.wave.parent.mkdir(parents=True)
        self.wave.write_text("""$timescale 1ps $end
$scope module tb_top $end
$scope module dut $end
$var wire 4 ! a [3:0] $end
$var wire 1 " result $end
$upscope $end
$upscope $end
$enddefinitions $end
#0
b0000 !
0"
#100
b1000 !
1"
""")
        self.dut = {"module": "Adder", "ports": {"bus.a": "a", "bus.r": "result"}}
        self.row = {"status": "passed", "waveform": "cases/add/1/001/wave.vcd"}
        self.latest = {("add", 1): ("001", self.row)}
        self.snapshots = {}

    def render(self, bugs=()):
        return report_waveforms(self.root, self.project, self.dut, self.latest, bugs, self.snapshots)

    def bug(self, tick, signal):
        return {"id": "bug_001", "title": "Mismatch", "occurrences": [
            {"case_id": "add", "seed": 1, "run": "001", "detail": "Mismatch",
             "waveform": str(self.path), "waveform_evidence": {
                 "start_tick": tick, "end_tick": tick, "samples": [{"tick": tick, "signal": signal}]}}]}

    def test_catalog_and_four_state_evidence(self):
        self.wave.write_text(self.wave.read_text().replace("b0000 !", "b0xz1 !"))
        pages = [inspect_waveform(self.wave, query="tb_top.dut.*", offset=i, limit=1,
                                  signals=[], start_tick=None, end_tick=None) for i in (0, 1)]
        self.assertEqual([page["total"] for page in pages], [2, 2])
        names = {page["signals"][0]["signal"] for page in pages}
        self.assertEqual(names, {"tb_top.dut.a[3:0]", "tb_top.dut.result"})
        result = inspect_waveform(self.wave, query="**", offset=0, limit=5,
                                  signals=["tb_top.dut.a[3:0]"], start_tick=30, end_tick=100)
        self.assertEqual([(s["tick"], s["value"]) for s in result["samples"]],
                         [(30, "0xz1"), (100, "1000")])

    def test_default(self):
        links = self.render()
        payload = self.snapshots["uvm_project/" + str(self.path) + ".json"]
        self.assertEqual(payload["signals"], ["tb_top.dut.a[3:0]", "tb_top.dut.result"])
        self.assertNotIn("cursor", payload)
        self.assertIn("查看波形", links[self.path])
        self.assertFalse(self.wave.with_suffix(".vcd.json").exists())

    def test_shared_evidence(self):
        bugs = [self.bug(30, "tb_top.dut.result"), self.bug(90, "tb_top.dut.a[3:0]")]
        links = self.render(bugs)
        self.assertEqual(len(self.snapshots), 1)
        payload = next(iter(self.snapshots.values()))
        self.assertEqual([payload[k] for k in ("start", "end", "cursor")], ["30", "90", "30"])
        self.assertEqual(len(payload["signals"]), 2)
        for md in (_case_execution([(1, "001", self.row)], links), _defects(bugs, links)):
            self.assertIn(links[self.path], md)
            self.assertIn("原始 VCD", md)

    def test_edge_window(self):
        self.render([self.bug(0, "tb_top.dut.result")])
        payload = next(iter(self.snapshots.values()))
        self.assertEqual(payload["start"], "0")
        self.assertGreater(int(payload["end"]), 0)

    def test_missing(self):
        self.wave.unlink()
        self.assertFalse(self.render())

    def test_escape(self):
        self.row["waveform"] = "../../../outside.vcd"
        with self.assertRaises(ValueError):
            self.render()
