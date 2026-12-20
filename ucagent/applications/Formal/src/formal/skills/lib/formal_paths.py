# -*- coding: utf-8 -*-
"""Centralized formal verification path resolution."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from ucagent import load_runtime_config


@dataclass
class FormalPaths:
    """Resolve task paths from the checker's explicit context or the running Skill's snapshot."""
    dut: str = field(default=None)
    out: str = field(default=None)
    workspace: str = field(default_factory=lambda: os.environ.get("UCAGENT_WORKSPACE", os.getcwd()))

    def __post_init__(self):
        """Honor explicit task options or the shared snapshot when invoked by a Skill."""
        if not self.dut or (not self.out and (Path(self.workspace) / ".ucagent/runtime_config.json").is_file()):
            config = load_runtime_config(self.workspace)
            self.dut = self.dut or config["DUT"]
            self.out = self.out or config["OUT"]
        self.out = self.out or "formal_test"

    @property
    def base(self) -> str:
        return os.path.join(self.workspace, self.out)

    @property
    def tests(self) -> str:
        return os.path.join(self.base, "tests")

    @property
    def checker(self) -> str:
        return os.path.join(self.tests, f"{self.dut}_checker.sv")

    @property
    def wrapper(self) -> str:
        return os.path.join(self.tests, f"{self.dut}_wrapper.sv")

    @property
    def tcl(self) -> str:
        return os.path.join(self.tests, f"{self.dut}_formal.tcl")

    @property
    def log(self) -> str:
        return os.path.join(self.tests, "avis.log")

    @property
    def fanin(self) -> str:
        return os.path.join(self.tests, "avis", "fanin.rep")

    @property
    def spec(self) -> str:
        return os.path.join(self.base, f"03_{self.dut}_functions_and_checks.md")

    @property
    def planning(self) -> str:
        return os.path.join(self.base, f"01_{self.dut}_verification_needs_and_plan.md")

    @property
    def basic_info(self) -> str:
        return os.path.join(self.base, f"02_{self.dut}_basic_info.md")

    @property
    def summary(self) -> str:
        return os.path.join(self.base, f"05_{self.dut}_formal_summary.md")

    @property
    def analysis(self) -> str:
        return os.path.join(self.base, f"07_{self.dut}_env_analysis.md")

    @property
    def bug_report(self) -> str:
        return os.path.join(self.base, f"04_{self.dut}_bug_report.md")

    @property
    def static_doc(self) -> str:
        return os.path.join(self.base, f"04_{self.dut}_static_bug_analysis.md")

    @property
    def test_file(self) -> str:
        return os.path.join(self.tests, f"test_{self.dut}_counterexample.py")

    @property
    def rtl_dir(self) -> str:
        return os.path.join(self.workspace, self.dut)

    @property
    def records_yaml(self) -> str:
        """Single structured YAML file accumulating data across all formal stages."""
        return os.path.join(self.base, f".formal_records.yaml")
