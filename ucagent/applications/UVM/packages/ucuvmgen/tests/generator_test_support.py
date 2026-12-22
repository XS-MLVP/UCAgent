"""Exercise the installed generator CLI in an isolated project directory."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import yaml


class GeneratorCLITestCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project = Path(directory.name)

    def cli(self, *args: str | Path, error: str | None = None) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "ucuvmgen", *map(str, args)],
            cwd=self.project,
            capture_output=True,
            text=True,
        )
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)

    def sync_section(self, section: str, bench: Path, *, error: str | None = None) -> None:
        self.cli("testbench", section, "-s", bench, "--testplan", self.project / "testplan.yaml", error=error)

    @staticmethod
    def description(path: Path) -> dict:
        return yaml.safe_load(path.read_text(encoding="utf-8"))

    @staticmethod
    def write_description(path: Path, document: dict) -> None:
        path.write_text(yaml.safe_dump(document, allow_unicode=True, sort_keys=False), encoding="utf-8")

    @staticmethod
    def sources(directory: Path) -> dict[Path, bytes]:
        return {
            path.relative_to(directory): path.read_bytes()
            for path in directory.rglob("*")
            if path.is_file()
        }

    def assert_restored(self, expected: dict[Path, bytes], directory: Path) -> None:
        actual = self.sources(directory)
        self.assertEqual(expected.keys(), actual.keys())
        for name, source in expected.items():
            with self.subTest(source=name.as_posix()):
                self.assertEqual(actual[name], source)

    def assert_generated_contains(self, path: Path, text: str) -> None:
        self.assertIn(text, path.read_text(encoding="utf-8"))

    def init_testbench(self) -> Path:
        self.cli("testbench", "init", "design", "-o", self.project)
        return self.project / "testbench.yaml"

    def write_testplan(self) -> Path:
        plan = self.project / "testplan.yaml"
        self.write_description(plan, {
            "covergroups": [{
                "id": "transfer",
                "name": "传输",
                "desc": "Exercise a completed transfer.",
                "coverpoints": [{
                    "id": "kind",
                    "name": "类型",
                    "sample": "Sample completed transfers.",
                    "bins": [{"id": "data", "name": "数据", "condition": "The transfer carries data."}],
                }],
            }],
            "testpoints": [{
                "id": "transfer",
                "name": "传输",
                "desc": "Check the result of a transfer.",
                "cases": [{
                    "id": "smoke",
                    "name": "冒烟用例",
                    "stimulus": "Send one transfer.",
                    "check": "The result is correct.",
                }],
            }],
        })
        return plan

    def configure_rtl(self, bench: Path) -> None:
        (self.project / "design.sv").write_text("module Design(output logic data_o); endmodule\n", encoding="utf-8")
        (self.project / "rtl.f").write_text("design.sv\n", encoding="utf-8")
        document = self.description(bench)
        document["tb"]["dut"] = {"module": "Design", "filelist": "rtl.f", "ports": {}}
        self.write_description(bench, document)
