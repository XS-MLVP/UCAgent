"""Cancellable preparation jobs with bounded command execution and isolated logs."""
from pathlib import Path
import os
import re
import signal
import subprocess
import threading
import time
import traceback

from pydantic import StrictBool

from ucagent.core.task.profiles import DEFAULT_PREPARATION_TIMEOUT
from ucagent.core.plugins import PluginWorkflow, load_plugin, resolve_application_selection
from ucagent.core.task.contracts import YAML_WORKFLOW
from ucagent.core.workspace.preparation import WorkspacePreparation, PreparationOptions, preparation_manifest
from ucagent.core.task.result import sha256_file, _artifact_path
from ucagent.util.persistence import atomic_json


class YamlPreparation(PreparationOptions):
    """Project layouts keep input/, tools and other declared paths at the task root."""
    project_layout: StrictBool = False


def _stage_dut(context):
    """Keep file-defined workflows' DUT paths relative to their numbered workspace."""
    context.copy(context.source, context.workspace if context.options.project_layout else context.workspace / context.dut_name)


def resolve_task_workflow(request):
    """Resolve a managed task's declared workflow for preparation and final evidence checks."""
    if request.get("workflow") == YAML_WORKFLOW:
        if request["applications"] or request.get("application_sources") or not (
                request.get("client_launch") or request.get("workspace_id")):
            raise ValueError("YAML tasks require a local configuration and no application providers")
        config = request.get("config")
        if not config or not Path(config).is_file():
            raise ValueError("Supply a workflow YAML file with --config")
        return PluginWorkflow(name="yaml", config_file=Path(config), prepare_workspace=_stage_dut,
                              preparation_schema=YamlPreparation)
    sources = [load_plugin(selector) for selector in request.get("application_sources", [])]
    _, selected = resolve_application_selection(request.get("applications", []), sources)
    if selected is None:
        raise ValueError("Select the task with applications: [application-ID:workflow-name].")
    return selected[1]


def preparation_options(workflow, options):
    """Validate the same preparation contract at admission and when executing a job."""
    schema = getattr(workflow, "preparation_schema", None) or PreparationOptions
    return schema.model_validate(options)


class PreparationCancelled(RuntimeError):
    """Signal cancellation without treating it as a workflow failure."""


class PreparationJob:
    """Own one workflow preparation attempt and all of its subprocesses."""

    def __init__(self, workflow, source, workspace, dut_name, options, *, timeout=DEFAULT_PREPARATION_TIMEOUT,
                 progress=None, inputs=(), input_bundles=(), cache=None, managed=False, excluded_paths=(), source_manifest=None, selected_paths=None,
                 source_categories=None, log_path=None, on_created=None, on_ready=None):
        """Build an unstarted job; callbacks must honor the supplied cancellation check."""
        if not isinstance(dut_name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$-]*", dut_name):
            raise ValueError("dut_name must be a module name, not a path")
        self.managed = managed
        self.on_created = on_created
        self.on_ready = on_ready
        self.workflow = workflow
        self.cancelled = threading.Event()
        self.done = threading.Event()
        self.error = None
        self.timeout = timeout
        self.deadline = None
        self.inputs = inputs
        self.input_bundles = input_bundles
        self.log_path = Path(log_path) if log_path else Path(workspace).parent / "preparation.log"
        self.exit_code = None
        self.phase = "Preparing workflow workspace"
        self._progress = progress or (lambda message: None)
        self.context = WorkspacePreparation(Path(source).resolve(), Path(workspace).absolute(), dut_name,
            preparation_options(workflow, options), self.progress, self.check, self.run_command, Path(cache).resolve() if cache else None)
        self.context.source_manifest = source_manifest
        self.context.source_categories = source_categories or {}
        self.context.selected_paths = tuple(selected_paths) if selected_paths is not None else None
        self.context.excluded_paths = tuple(Path(path).resolve() for path in excluded_paths)
        self.thread = threading.Thread(target=self.execute, name="ucagent-prepare", daemon=True)

    def check(self):
        """Stop cooperative copying and commands on cancellation or the overall deadline."""
        if self.cancelled.is_set():
            raise PreparationCancelled("Preparation cancelled by the operator")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise TimeoutError(f"Workspace preparation exceeded {self.timeout}s; inspect preparation.log and retry after correcting the environment.")

    def progress(self, message):
        """Keep operator diagnostics and task progress aligned, even for hooks without commands."""
        self.phase = str(message)[:500]
        self._write_log(f"\n[{self.phase}]\n")
        self._progress(self.phase)

    def _write_log(self, message):
        """Append framework diagnostics to the same per-attempt preparation log."""
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as log:
            log.write(message)

    def run_command(self, argv, *, cwd=None):
        """Run argv without a shell; terminate and reap its process group on cancellation."""
        self.check()
        self.exit_code = None
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("ab") as log:
            process = subprocess.Popen([str(arg) for arg in argv], cwd=cwd or self.context.workspace,
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
            try:
                while process.poll() is None:
                    self.cancelled.wait(.1)
                    self.check()
                self.check()
                self.exit_code = process.returncode
                if process.returncode:
                    raise RuntimeError(f"Workspace preparation command failed (exit {process.returncode}); inspect {self.log_path} and repair the task environment before retrying.")
            finally:
                # A command can exit while descendants still run; always reap its group.
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()

    def verify_source(self, phase):
        """Reject changes to the admitted manifest, identifying bounded paths for resubmission."""
        ctx = self.context
        if ctx.source_manifest is None:
            return
        actual = preparation_manifest(ctx.source, ctx.excluded_paths, self.check, ctx.selected_paths)
        changed = sorted(name for name in actual.keys() | ctx.source_manifest.keys()
                         if actual.get(name) != ctx.source_manifest.get(name))
        if changed:
            paths = ", ".join(changed[:5]) + (", ..." if len(changed) > 5 else "")
            raise ValueError(f"Source inputs changed {phase}: {paths}; submit the updated inputs again")

    def execute(self):
        """Prepare task assets and accepted inputs; publish completion only after all checks."""
        self.deadline = time.monotonic() + self.timeout
        ctx = self.context
        ownership = None
        try:
            self.check()
            ctx.workspace.mkdir(parents=True, exist_ok=False)
            if self.on_created:
                ownership = self.on_created(ctx.workspace)
            if ctx.workspace.is_relative_to(ctx.source):
                relative = ctx.workspace.relative_to(ctx.source)
                if ".ucagent" not in relative.parts and not self.managed:
                    raise ValueError("Preparation workspace must be outside its source tree")
            if self.managed:
                ctx.excluded_paths = (*ctx.excluded_paths, ctx.workspace)
            self.verify_source("while queued")
            hook = getattr(self.workflow, "prepare_workspace", None)
            ctx.progress("Preparing workflow workspace")
            if hook:
                hook(ctx)
            else:
                ctx.copy(ctx.source, ctx.workspace)
            self.verify_source("during preparation")
            for target, path, receipt in self.inputs:
                destination = _artifact_path(ctx.workspace, target)
                source_ctx = WorkspacePreparation(path.parent, ctx.workspace, ctx.dut_name, ctx.options,
                    ctx.progress, ctx.check_cancelled, ctx.run_command)
                source_ctx.copy(path, destination)
                if sha256_file(destination) != receipt["sha256"]:
                    raise ValueError("Accepted input changed during preparation")
                destination.chmod(0o444)
            for target_dir, entries, metadata in self.input_bundles:
                mount = _artifact_path(ctx.workspace, target_dir)
                mount.mkdir(parents=True, exist_ok=True)
                for rel, path, receipt in entries:
                    destination = _artifact_path(mount, rel)
                    source_ctx = WorkspacePreparation(path.parent, ctx.workspace, ctx.dut_name, ctx.options,
                        ctx.progress, ctx.check_cancelled, ctx.run_command)
                    source_ctx.copy(path, destination)
                    if sha256_file(destination) != receipt["sha256"]:
                        raise ValueError(f"Accepted bundle input changed during preparation: {rel}")
                    destination.chmod(0o444)
                manifest_path = mount / ".bundle_manifest.json"
                atomic_json(manifest_path, metadata)
                manifest_path.chmod(0o444)
            # An unchanged source does not prove that the hook staged the selected inputs.
            for name, category in ctx.source_categories.items():
                if category == "misc":
                    continue
                destination = ctx.copied.get(name)
                if (not destination or not destination.is_file() or destination.is_symlink()
                        or not destination.resolve().is_relative_to(ctx.workspace.resolve())
                        or sha256_file(destination) != ctx.source_manifest[name]["sha256"]):
                    raise ValueError(f"Selected {category} input was not staged intact: {name}. Check the DUT layout.")
            self.check()
            ctx.progress("Workspace ready")
            if self.on_ready:
                self.on_ready(ctx.workspace)
        except Exception as error:
            self.error = error
            self._write_log("\n" + traceback.format_exc())
        finally:
            if ownership is not None:
                ownership.close()
            self.done.set()
