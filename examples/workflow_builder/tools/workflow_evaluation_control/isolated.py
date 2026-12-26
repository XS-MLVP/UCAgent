"""Evaluate a snapshot, publishing only a validated new report and its evidence."""

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4

from ..runtime_contract import TASK_DIRECTORY
from .json_store import (load_document, mutate_document, update_run_request,
                         validate_workspace)


def _copy(source, target, *, workflow=False):
    """Copy real files into the private evaluation tree without following links."""
    if source.is_symlink() or not source.is_dir():
        raise ValueError(f"Expected an evaluation directory: {source}")
    def excluded(directory, names):
        """Exclude private state before descending into directories or inspecting files."""
        ignored = set(names) & {".ucagent", ".git", "__pycache__"}
        if workflow and Path(directory) == source:
            ignored.update(name for name in names if TASK_DIRECTORY.match(name))
        if workflow and Path(directory) == source / ".workflow":
            ignored.add("logs")
        for name in set(names) - ignored:
            entry = Path(directory) / name
            if entry.is_symlink() or not (entry.is_file() or entry.is_dir()):
                raise ValueError(f"Unsupported evaluation input: {entry}")
        return ignored

    shutil.copytree(source, target, ignore=excluded)
    for path in [target, *target.rglob("*")]:
        path.chmod(path.stat().st_mode | 0o200)


def _output(root, name):
    """Keep log and scratch output inside the workspace's temporary tree."""
    path = root / name
    if (Path(name).is_absolute() or path.resolve() != path or not path.is_relative_to(root / "tmp")
            or path == root / "tmp"):
        raise ValueError(f"Expected a relative child of tmp/: {name}")
    return path


@contextmanager
def _workspace_lock(workspace):
    """Serialize report publication across independent Make invocations."""
    descriptor = os.open(workspace, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def evaluate(args, command, extra):
    """Run one isolated evaluation, preserving main task state even on interruption."""
    workspace = Path(args.workspace).resolve(strict=True)
    name = "run" if args.mode.startswith("run_") else args.mode
    relative = f"eval/{name}_report.json"
    config = Path(args.config).resolve(strict=True)
    log_dir = _output(workspace, args.logs)
    log_dir.mkdir(parents=True, exist_ok=True)
    with _workspace_lock(workspace):
        validate_workspace(workspace)
        previous = load_document(workspace, relative)
        with tempfile.TemporaryDirectory(prefix="workflow-evaluation-") as folder:
            root = Path(folder)
            if root.is_relative_to(workspace):
                raise ValueError("Evaluation temporary directory must be outside the main workspace")
            for directory in ("workflow", "wfgen", "input", "eval", "res"):
                _copy(workspace / directory, root / directory, workflow=directory == "workflow")
            _copy(Path(args.guides).resolve(strict=True), root / "guide_doc")
            validate_workspace(root)
            if name == "run":
                update_run_request(root, args.mode.removeprefix("run_"), "workflow", "example")
            output = _output(root, args.output) / args.mode
            output.mkdir(parents=True, exist_ok=True)
            log = log_dir / f"{args.mode}-{uuid4().hex}.log"
            if log.exists():
                raise FileExistsError(log)
            launch = [sys.executable, "-m", "ucagent.interfaces.cli.automatic"]
            if args.cli:
                launch += ["--log", str(log)]
            destination = root / ".ucagent/result-directory"
            destination.parent.mkdir(exist_ok=True)
            launch += ["--result-dir-file", str(destination), *command, "--", "run", str(root), "--root", str(root),
                       "--prepare", '{"project_layout":true}', "--dut", f"{args.target}_eval_{args.mode}",
                       "--config", str(config), "--output", str(output.relative_to(root)),
                       "--guide-doc-path", str(root / "guide_doc"), "--mcp-port", "-1",
                       "--loop", "--loop-msg", args.message, "--stream", "--embed-tools", "off",
                       "--exit-on-completion"]
            if not args.cli:
                launch.extend(["--mcp", "full", "--ui", "tui"])
            subprocess.run(launch + extra, cwd=root, check=True)
            task = Path(destination.read_text())
            if task.parent != root or task.is_symlink():
                raise ValueError("Expected the accepted task inside the isolated management root")
            current = load_document(task, relative)
            if (len(current["runs"]) != len(previous["runs"]) + 1
                    or current["runs"][:-1] != previous["runs"]
                    or current["runs"][-1]["run_id"] != current["latest_run_id"]):
                raise ValueError("Evaluation must append exactly one fresh run and preserve report history")
            run = current["runs"][-1]
            from .uc_checkers import EvaluationJsonReportChecker
            checker = EvaluationJsonReportChecker(report_path=relative, expected_report_type=name)
            checker.workspace = str(task)
            ok, details = checker.do_check()
            if not ok:
                raise ValueError(f"Evaluation report is incomplete: {details}")
            archive = _output(workspace, f"tmp/eval_evidence/{args.mode}/{run['run_id']}")
            archive.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=archive.parent) as staging:
                evidence = Path(staging) / "evidence"
                _copy(task / "tmp", evidence)
                if archive.exists():
                    raise FileExistsError(archive)
                evidence.rename(archive)
                try:
                    mutate_document(workspace, "create", relative, record=run, expected_revision=previous["revision"])
                except Exception:
                    if load_document(workspace, relative)["latest_run_id"] != run["run_id"]:
                        archive.rename(evidence)
                    raise
            print(f"Evaluation {args.mode} recorded {run['run_id']} ({run['status']}). Evidence: {archive}")
            return 0 if run["status"] in ("passed", "passed_with_findings") else 1


def main():
    """Separate Make options, the configured agent command, and additional runtime flags."""
    parser = argparse.ArgumentParser()
    parser.add_argument("workspace")
    parser.add_argument("mode", choices=("tools", "checkers", "env", "flow", "run_default", "run_inc"))
    for key in ("target", "config", "guides", "output", "logs", "message"):
        parser.add_argument(key)
    parser.add_argument("--cli", action="store_true")
    first = sys.argv.index("--")
    second = sys.argv.index("--", first + 1)
    return evaluate(parser.parse_args(sys.argv[1:first]), sys.argv[first + 1:second], sys.argv[second + 1:])


if __name__ == "__main__":
    sys.exit(main())
