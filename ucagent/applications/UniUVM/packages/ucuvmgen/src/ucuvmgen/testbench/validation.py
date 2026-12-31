"""Report validation results without exposing intermediate generation models."""

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Literal

from ..component import load_description, load_fill, load_nonempty_fill
from ..output import generated_source
from ._layout import TB_DIR, default_scoreboards, work_dir
from ._environment_snapshot import environment_snapshot
from ._preview import PreviewCategory, preview_diagnostics, validate_wired_preview
from ._validate_coverage import check_coverage_paths
from ._validate_structure import validate_referenced_agents, validate_testbench_structure
from ._validate_syntax import check_project_syntax
from .dut import plan_dut, resolve_dut_ports
from .env import validate_env_description
from .test import plan_tests, sync_test_paths, validate_test_paths


TestbenchCheck = Literal[
    "structure", "wired_preview", "syntax", "agent", "agent_definitions", "agent_transactors", "default_scoreboard",
    "ports", "scoreboards", "coverage", "tests", "environment", "test_paths",
]


@dataclass(frozen=True)
class ValidationIssue:
    check: TestbenchCheck | PreviewCategory
    message: str


@dataclass(frozen=True)
class TestbenchValidation:
    issues: tuple[ValidationIssue, ...] = ()
    pending: tuple[str, ...] = ()

    def raise_for_errors(self) -> None:
        if self.issues:
            raise ValueError("\n".join(issue.message for issue in self.issues))


@dataclass(frozen=True)
class _CheckResult(TestbenchValidation):
    snapshot: dict | None = None
    scoreboards: int | None = None
    test_paths: dict | None = None


@dataclass(frozen=True)
class TestbenchReport:
    """Read-only testbench diagnostics, evaluated on first access per check."""

    _description: Path
    _testplan: Path | None

    @cached_property
    def structure(self) -> TestbenchValidation:
        result = _check(self._description, self._testplan, "structure", check_connections=True)
        return TestbenchValidation(result.issues, result.pending)

    @property
    def issues(self) -> tuple[ValidationIssue, ...]:
        if self.structure.issues:
            return self.structure.issues
        syntax = self.syntax if "tb.dut.ports" in self.pending else self.wired_syntax
        return (*self.preview.issues, *syntax.issues)

    @property
    def pending(self) -> tuple[str, ...]:
        return self.structure.pending

    def raise_for_errors(self) -> None:
        TestbenchValidation(self.issues).raise_for_errors()

    @cached_property
    def skeleton(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "structure")

    @cached_property
    def default_scoreboard(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "default_scoreboard")

    @cached_property
    def preview(self) -> TestbenchValidation:
        try:
            issues = tuple(
                ValidationIssue(category, message)
                for category, message in preview_diagnostics(self._description, testplan=self._testplan)
            )
        except (OSError, RuntimeError, ValueError) as error:
            issues = (ValidationIssue("preview", str(error)),)
        return TestbenchValidation(issues)

    @cached_property
    def wired_preview(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "wired_preview")

    @cached_property
    def syntax(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "syntax")

    @cached_property
    def wired_syntax(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "syntax", wired=True)

    @cached_property
    def agent(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "agent")

    @cached_property
    def agent_definitions(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "agent_definitions")

    @cached_property
    def agent_transactors(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "agent_transactors")

    @cached_property
    def ports(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "ports")

    @cached_property
    def scoreboards(self) -> _CheckResult:
        return _check(self._description, self._testplan, "scoreboards")

    @cached_property
    def coverage(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "coverage")

    @cached_property
    def tests(self) -> TestbenchValidation:
        return _check(self._description, self._testplan, "tests")

    @cached_property
    def environment(self) -> _CheckResult:
        return _check(self._description, self._testplan, "environment")

    @cached_property
    def draft_environment(self) -> _CheckResult:
        return _check(self._description, self._testplan, "environment", allow_empty_sequences=True)

    @cached_property
    def test_paths(self) -> _CheckResult:
        return _check(self._description, self._testplan, "test_paths")


def check_testbench(description: Path, *, testplan: Path | None = None) -> TestbenchReport:
    """Return diagnostics for a testbench and an explicitly supplied test plan."""
    description = description.absolute()
    return TestbenchReport(description, testplan.resolve() if testplan is not None else None)


def _check(
    description: Path,
    testplan: Path | None,
    check: TestbenchCheck,
    *,
    check_connections: bool = False,
    wired: bool = False,
    allow_empty_sequences: bool = False,
) -> _CheckResult:
    pending = []
    snapshot = None
    scoreboards = None
    test_paths = None
    try:
        if check in {"wired_preview", "coverage", "tests", "test_paths"} and testplan is None:
            raise ValueError(f"{description}: The {check} check requires an explicit testplan path.")
        if testplan is not None and not testplan.is_file():
            raise ValueError(f"Test plan does not exist: {testplan}")
        if check == "structure":
            pending.extend(validate_testbench_structure(
                description, check_connections=check_connections, testplan=testplan,
            ))
        elif check == "wired_preview" and testplan is not None:
            validate_wired_preview(description, testplan=testplan)
        elif check == "syntax":
            check_project_syntax(description, wired=wired, testplan=testplan)
        elif check == "environment":
            snapshot = environment_snapshot(description, allow_empty_sequences=allow_empty_sequences, testplan=testplan)
        elif check == "tests" and testplan is not None:
            _validate_test_sources(testplan, description)
        else:
            document = load_description(description)
            agents = validate_env_description(description, document)
            if check in {"agent", "agent_definitions", "agent_transactors"}:
                validate_referenced_agents(
                    description,
                    agents,
                    library=work_dir(description, document) / "agents",
                    require_definitions=check == "agent_definitions",
                    require_transactors=check == "agent_transactors",
                )
            elif check == "ports":
                dut = plan_dut(description, document["tb"], agents)
                resolve_dut_ports(description, dut, agents)
                if dut.top_fill is not None:
                    load_fill(description, "tb.top_fill", dut.top_fill.as_posix())
            elif check == "default_scoreboard":
                if document["env"]["scoreboards"] != default_scoreboards(work_dir(description, document)):
                    raise ValueError(f"{description}: Preserve the Scoreboard registration from testbench initialization.")
            elif check == "scoreboards":
                entries = document["env"]["scoreboards"]
                for instance, config in entries.items():
                    for field, filename in config.items():
                        load_nonempty_fill(description, f"env.scoreboards.{instance}.{field}", filename)
                scoreboards = len(entries)
            elif check == "coverage" and testplan is not None:
                coverage = document["env"].get("coverage")
                if not coverage:
                    raise ValueError(f"{description}: Register coverage groups before validating coverage.")
                check_coverage_paths(testplan, description, coverage["groups"])
            elif check == "test_paths" and testplan is not None:
                validate_test_paths(description, document.get("tests", {}))
                test_paths = sync_test_paths(description, testplan, {}, work_dir(description, document))
            else:
                raise ValueError(f"Unknown testbench check: {check}")
    except (OSError, RuntimeError, ValueError) as error:
        return _CheckResult(issues=(ValidationIssue(check, str(error)),))
    return _CheckResult(pending=tuple(pending), snapshot=snapshot, scoreboards=scoreboards, test_paths=test_paths)


def _validate_test_sources(testplan: Path, description: Path) -> None:
    plan = plan_tests(testplan, env=description)
    directory = description.parent / TB_DIR
    for filename, source in plan.sources.items():
        path = directory / filename
        if not path.is_file() or path.read_text(encoding="utf-8") != generated_source(source):
            raise ValueError(f"{path}: Generated test source is missing or stale. Regenerate the testbench.")
