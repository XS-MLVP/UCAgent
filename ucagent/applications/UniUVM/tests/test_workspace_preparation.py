from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ucagent.runtime.workspace_preparation import PreparationJob
from uniuvm.plugin import get_plugin


class WorkspacePreparationTest(unittest.TestCase):
    def test_prepare_layout(self):
        workflow, = get_plugin().workflows
        for marker in (None, "MCDF/README.md", "MCDF_RTL/mcdf.v", ".ucagent/runtime_config.json",
                       "uvm_project/testplan.yaml", "uvm_project/testbench.yaml"):
            with self.subTest(marker=marker), TemporaryDirectory() as tmp:
                source = Path(tmp) / "source"
                workspace = Path(tmp) / "workspace"
                (source / "rtl").mkdir(parents=True)
                (source / "rtl/mcdf.f").write_text("mcdf.v\n")
                if marker:
                    (source / marker).parent.mkdir(parents=True)
                    (source / marker).write_text("{}")
                job = PreparationJob(workflow, source, workspace, "MCDF", {})
                job.execute()
                self.assertIsNone(job.error)
                root = workspace if marker else workspace / "MCDF"
                self.assertEqual((root / "rtl/mcdf.f").read_text(), "mcdf.v\n")
                self.assertFalse((workspace / ".ucagent/runtime_config.json").exists())
                if marker and not marker.startswith(".ucagent/"):
                    self.assertEqual((workspace / marker).read_text(), "{}")
