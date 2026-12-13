"""Discover upstream ACT assets and run bounded, isolated gap-generation workflows."""

from __future__ import annotations

from contextvars import Context
import json
import os
from pathlib import Path
import re
import sys
import time
import uuid

import yaml
import ucagent
from ucagent import PluginError
from ucagent.util.config import get_config

from . import xiangshan_bundle as bundle
from .run_config import resolve_run_config, ucagent_config
from .suite_catalog import validate_suite_target
from .xiangshan_trace import citation, records_by_id, require_text


ASSET_DIRS = ("tests", "testplans", "coverpoints", "generators")
GENERATION_WORKFLOWS = {
    "scenario": "privileged-suite-generation",
    "table": "unprivileged-suite-generation",
}


def _required_generation_stages(workflow_name: str) -> list[str]:
    """Resolve the packaged child baseline, not the handoff's managed-launch overrides."""
    workflow_file = Path(__file__).parent / "workflows" / f"{workflow_name.replace('-', '_')}.yaml"
    return [stage.name for stage in Context().run(get_config, config_file=workflow_file).stage]


def _completed_generation_stages(records, expected: list[str]) -> bool:
    """Match each child status to its numbered stage in the selected workflow."""
    if not expected or not isinstance(records, dict) or len(records) != len(expected):
        return False
    for index, name in enumerate(expected):
        stage = records.get(str(index))
        if not isinstance(stage, dict) or not isinstance(stage.get("task"), dict):
            return False
        title = stage["task"].get("title")
        if (not isinstance(title, str) or not title.startswith(f"{index + 1}-{name}-") or
                stage.get("is_completed") is not True or stage.get("check_pass") is not True or stage.get("is_skipped") is not False):
            return False
    return True


def upstream_files(root: Path, searchable: bool = True) -> dict:
    """Inventory regular ACT assets, optionally restricting discovery to searchable text files."""
    files = {}
    for directory in ASSET_DIRS:
        for current, children, names in os.walk(root / directory, followlinks=False):
            children[:] = [name for name in children if name not in bundle.SOURCE_IGNORE_DIRS]
            for name in children:
                bundle.safe_path(root, str((Path(current) / name).relative_to(root)))
            for name in names:
                if name == ".git" or name.endswith(".pyc"):
                    continue
                if searchable and Path(name).suffix not in {".S", ".h", ".sv", ".svh", ".yaml", ".yml", ".csv", ".py", ".md", ".adoc"}:
                    continue
                relative = str((Path(current) / name).relative_to(root))
                files[relative] = bundle.identity(bundle.safe_path(root, relative))
                if len(files) > 50000:
                    raise ValueError("ACT discovery exceeds 50000 files; exclude generated build/cache trees from the input")
    return files


class XiangShanAcquisition:
    """Bind semantic module selection to real upstream searches and child-workflow receipts."""

    def __init__(self, output: Path, roots: dict, state: dict, environment: dict, process_started):
        """Store the current check's paths and receipts without doing discovery or launching tools."""
        self.output, self.roots, self.state = output, roots, state
        self.environment, self.process_started = environment, process_started

    def discover(self, queries: list[str]) -> dict:
        """Persist complete candidate lists and source fingerprints for explicit search terms."""
        if not isinstance(queries, list) or not 1 <= len(queries) <= 30 or any(not isinstance(term, str) or not term.strip() for term in queries):
            raise ValueError("discover requires 1..30 nonempty queries based on the requested XiangShan function and ISA")
        root = self.roots["upstream"]
        if not root.is_dir():
            raise ValueError("Fetch or provide riscv-arch-test before searching for reusable assets")
        files, matches = upstream_files(root), {query: [] for query in queries}
        for relative in files:
            text = bundle.safe_path(root, relative).read_text(encoding="utf-8").casefold()
            for query in queries:
                if query.casefold() in relative.casefold() or query.casefold() in text:
                    matches[query].append(relative)
        if not files:
            raise ValueError("No ACT assets found; provide a matching complete riscv-arch-test checkout")
        result = {"schema_version": 1, "queries": matches, "files": files}
        path = self.output / "discovery.json"
        bundle.write_json(path, result)
        self.state["discovery"] = bundle.sha256(path)
        return {"catalog": "discovery.json", "counts": {query: len(paths) for query, paths in matches.items()},
                "next_action": "Read the candidate files, then write scope.yaml mapping XiangShan functions to reusable ACT suites/parts and precise gaps."}

    def validate(self, module: str) -> dict:
        """Validate scope evidence and upstream-first acquisition decisions without inventing ISA matches."""
        path = self.output / "discovery.json"
        if not path.is_file() or self.state.get("discovery") != bundle.sha256(path):
            raise ValueError("Call Check(action=discover, queries=[ISA/function terms]) before selecting or generating assets")
        discovery = json.loads(path.read_text(encoding="utf-8"))
        if upstream_files(self.roots["upstream"]) != discovery["files"]:
            raise ValueError("Upstream discovery inputs changed; repeat discover before freezing scope, or start a fresh handoff after scope was frozen")
        scope = yaml.safe_load((self.output / "scope.yaml").read_text(encoding="utf-8"))
        if not isinstance(scope, dict) or scope.get("schema_version") != 1 or scope.get("module") != module:
            raise ValueError("scope.yaml requires schema_version: 1 and the requested XiangShan module")
        require_text(scope, "request")
        features = records_by_id(scope.get("features"), "requested functions")
        jobs = scope.get("generation_jobs")
        if not isinstance(jobs, list):
            raise ValueError("scope.yaml requires generation_jobs, using [] when upstream/local assets suffice")
        indexed_jobs = records_by_id(jobs, "generation jobs") if jobs else {}
        evidence_files = {}
        for feature in features.values():
            require_text(feature, "description", "assessment")
            evidence = citation(self.roots["xiangshan"], feature.get("xiangshan"))
            evidence_files[f"xiangshan:{evidence['path']}"] = evidence["sha256"]
            queries = feature.get("queries")
            if not isinstance(queries, list) or not queries or any(query not in discovery["queries"] for query in queries):
                raise ValueError(f"Feature {feature['id']} must reference actual discovery queries")
            suites = feature.get("act4_suites")
            if not isinstance(suites, list) or any(not isinstance(suite, str) or not re.fullmatch(r"[A-Za-z][\w]*", suite) for suite in suites):
                raise ValueError("act4_suites must list exact discovered ACT identifiers, or [] for unsupported functions")
            inspected = feature.get("inspected")
            if not isinstance(inspected, list):
                raise ValueError("Every function needs inspected upstream evidence, even when only partial assets exist")
            candidates = {name for query in queries for name in discovery["queries"][query]}
            if candidates and not inspected:
                raise ValueError(f"Inspect upstream candidates before declaring a gap: {feature['id']}")
            for reference in inspected:
                evidence = citation(self.roots["upstream"], reference)
                if evidence["path"] not in candidates:
                    raise ValueError(f"Inspected asset was not in the recorded search: {evidence['path']}")
            if feature.get("upstream_status") not in {"complete", "partial", "absent"}:
                raise ValueError("upstream_status must be complete, partial or absent")
            if feature.get("resolution") not in {"reuse", "local", "generate", "unavailable"}:
                raise ValueError("resolution must be reuse, local, generate or unavailable")
            if feature["upstream_status"] == "complete" and feature["resolution"] != "reuse":
                raise ValueError(f"Reuse sufficient upstream assets instead of regenerating {feature['id']}")
            if feature["upstream_status"] != "complete":
                require_text(feature, "gap")
            if feature["resolution"] in {"generate", "unavailable"}:
                require_text(feature, "next_action")
            if feature["resolution"] == "generate" and feature.get("generation_job") not in indexed_jobs:
                raise ValueError(f"Declare a generation job for {feature['id']}")
        for identity, job in indexed_jobs.items():
            if not re.fullmatch(r"[A-Za-z][\w-]*", identity) or not re.fullmatch(r"[A-Za-z][\w]*", job.get("suite", "")):
                raise ValueError("Generation IDs and suites must be safe identifiers")
            require_text(job, "rationale", "eligibility")
            if not isinstance(job.get("generation_style"), str) or job["generation_style"] not in GENERATION_WORKFLOWS:
                raise ValueError(f"Generation job {identity} requires generation_style: table or scenario; "
                                 "choose by test structure/trap handling, not the ISA extension category")
            linked = [feature for feature in features.values() if feature.get("generation_job") == identity and feature["resolution"] == "generate"]
            if not linked:
                raise ValueError(f"Generation job {identity} is not linked to a confirmed upstream gap")
            root, suite = self.roots["upstream"], job["suite"]
            try:
                validate_suite_target(suite)
            except PluginError as error:
                raise ValueError(f"Generation job {identity} must select a catalog Test Suite target: {error}") from error
            existing = list((root / "generators/testgen/src/testgen/priv/extensions").rglob(f"{suite}.py"))
            existing += [root / f"coverpoints/unpriv/{suite}_coverage.svh"]
            if any(path.exists() for path in existing):
                raise ValueError(f"Do not overwrite existing {suite}; reuse its native generation entry or "
                                 "review/repair the existing assets before a new handoff")
        fingerprint = {"scope": bundle.sha256(self.output / "scope.yaml"), "discovery": self.state["discovery"], "evidence": evidence_files}
        if self.state.get("scope") and self.state["scope"] != fingerprint:
            raise ValueError("Frozen scope changed; start a new handoff to preserve acquisition and generation evidence")
        self.state["scope"] = fingerprint
        return scope

    def synthesize(self, scope: dict, identifier: str, backend: str, timeout: int) -> None:
        """Run the existing generation workflow in a private clone and bind actual completion evidence."""
        jobs = records_by_id(scope["generation_jobs"], "generation jobs")
        if identifier not in jobs:
            raise ValueError("synthesize requires generation_id from scope.yaml")
        if not backend or backend == "blank" or not re.fullmatch(r"[A-Za-z][\w-]*", backend):
            raise ValueError("Select a configured model backend to run gap generation; blank cannot generate assets")
        job = jobs[identifier]
        workflow_name = GENERATION_WORKFLOWS[job["generation_style"]]
        workflow_id = f"act4:{workflow_name}"
        deadline = time.monotonic() + timeout
        receipts = self.state.setdefault("synthesis", {})
        if identifier in receipts:
            raise ValueError("Generation already completed; reuse its recorded outputs instead of rerunning")
        manual = self.roots["manual"]
        if not manual.is_dir():
            raise ValueError("Provide ACT4_MANUAL_ROOT with the selected ISA source files before gap generation")
        attempt = self.output / "generation" / identifier / uuid.uuid4().hex
        attempt.mkdir(parents=True)
        checkout = attempt / "riscv-arch-test"
        for relative, expected in json.loads((self.output / "discovery.json").read_text(encoding="utf-8"))["files"].items():
            path = bundle.safe_path(self.roots["upstream"], relative)
            if not path.is_file() or bundle.identity(path) != expected:
                raise ValueError(f"Generation input differs from the inspected upstream source at {relative}; repeat discovery against a clean pinned source")
        request = {"module": scope["module"], "request": scope["request"], "job": job,
                   "features": [feature for feature in scope["features"] if feature.get("generation_job") == identifier]}
        bundle.write_json(attempt / "handoff-request.json", request)
        settings = resolve_run_config({"schema_version": 1, "suite": job["suite"], "workflow": workflow_name,
            "workspace": str(attempt), "output": "act4_assets", "target_context": json.dumps(request, ensure_ascii=False),
            "upstream": {"act4_root": str(self.roots["upstream"]), "act4_ref": "HEAD", "manual_root": str(manual)}}, attempt.parent)
        configuration = attempt / ".ucagent/act4-run.yaml"
        configuration.parent.mkdir(parents=True, exist_ok=True)
        configuration.write_text(yaml.safe_dump(ucagent_config(settings), sort_keys=False), encoding="utf-8")
        argv = [sys.executable, "-m", "ucagent", f"act4:{workflow_name}", str(attempt), job["suite"],
                "--config", str(configuration),
                "--output", "act4_assets", "--backend", backend, "--loop", "--exit-on-completion",
                "--loop-msg", "Read handoff-request.json and guide_doc/act4_asset_authoring_guide.md. "
                "Generate only the declared missing suite using the selected native style and all its checks. "
                "Do not modify unrelated suites or replace trap scenarios with table-driven tests."]
        if backend == "codex":
            argv.extend(["--mcp-server", "--mcp-server-port", "-1"])
        import_roots = [str(Path(ucagent.__file__).resolve().parent.parent), str(Path(__file__).resolve().parent.parent)]
        import_roots += [path for path in self.environment.get("PYTHONPATH", "").split(os.pathsep) if path and path not in import_roots]
        environment = {**self.environment, "PYTHONPATH": os.pathsep.join(import_roots)}
        expected_stages = _required_generation_stages(workflow_name)
        remaining = int(deadline - time.monotonic())
        if remaining < 1:
            raise ValueError("Gap generation budget exhausted while preparing its isolated clone")
        result = bundle.execute(argv, attempt, attempt / "workflow.log", remaining, self.process_started, environment)
        bundle.write_json(attempt / "execution.json", result)
        info_path = attempt / ".ucagent/ucagent_info.json"
        if result["status"] != "passed" or not info_path.is_file():
            raise ValueError(f"Gap generation did not finish; preserve {attempt / 'workflow.log'} and report this gap, not a successful source")
        info = json.loads(info_path.read_text(encoding="utf-8"))
        if (info.get("all_completed") is not True or info.get("DUT") != job["suite"]
                or info.get("workflow") != workflow_id
                or not _completed_generation_stages(info.get("stages_info"), expected_stages)):
            raise ValueError("Generation process exited without completing all required stages; do not import its unfinished assets")
        files = upstream_files(checkout, searchable=False)
        suite = job["suite"]
        scenario = job["generation_style"] == "scenario"
        category = "priv" if scenario else "unpriv"
        required = [f"coverpoints/{category}/{suite}_coverage.svh", f"coverpoints/{category}/{suite}_coverage_init.svh",
                    f"coverpoints/norm/{suite}.yaml", f"testplans/priv/{suite}.yaml" if scenario else f"testplans/{suite}.csv"]
        if scenario:
            required.append(f"generators/testgen/src/testgen/priv/extensions/{suite}.py")
        if any(name not in files for name in required) or not any(
                name.startswith("tests/") and name.endswith(".S") and Path(name).parent.name == suite for name in files):
            raise ValueError("Generation completion lacks the selected style's native plan, coverage, norm mapping, "
                             "generator or assembly; do not import incomplete outputs")
        report_root = attempt / "act4_assets" / "intermediate" / job["suite"] / "reports"
        reports = {}
        report_paths = [attempt / "act4_assets/final.md", attempt / "act4_assets/changes.patch",
                        report_root / f"{suite}_file_manifest.yaml", report_root.parent / "native-validation/receipt.json"]
        if scenario:
            report_paths.append(report_root / f"{suite}_validation_state.yaml")
        for path in report_paths:
            if not path.is_file() or not path.stat().st_size:
                raise ValueError(f"Generation is missing its authoritative report: {path.name}")
            reports[str(path.relative_to(self.output))] = bundle.identity(path)
        receipts[identifier] = {"workflow": workflow_id, "root": str(checkout.relative_to(self.output)), "files": files,
                                "reports": reports,
                                "completion": str(info_path.relative_to(self.output)), "completion_sha256": bundle.sha256(info_path),
                                "execution": str((attempt / "execution.json").relative_to(self.output)),
                                "execution_sha256": bundle.sha256(attempt / "execution.json"),
                                "log": str((attempt / "workflow.log").relative_to(self.output)), "log_sha256": bundle.sha256(attempt / "workflow.log")}

    def import_roots(self, scope: dict) -> dict:
        """Expose only finished generated sources alongside existing immutable upstream/local inputs."""
        roots = {key: self.roots[key] for key in ("upstream", "local", "manual")}
        for job in scope["generation_jobs"]:
            receipt = self.state.get("synthesis", {}).get(job["id"])
            if not receipt:
                raise ValueError(f"Run Check(action=synthesize, generation_id={job['id']}) before importing the missing suite")
            for field in ("completion", "execution", "log"):
                if bundle.sha256(bundle.safe_path(self.output, receipt[field])) != receipt[field + "_sha256"]:
                    raise ValueError(f"Generation evidence changed for {job['id']}")
            root = bundle.safe_path(self.output, receipt["root"])
            if upstream_files(root, searchable=False) != receipt["files"]:
                raise ValueError(f"Generated asset inventory changed for {job['id']}")
            bundle.verify_files(self.output, receipt["reports"])
            roots[f"generated:{job['id']}"] = root
        return roots
