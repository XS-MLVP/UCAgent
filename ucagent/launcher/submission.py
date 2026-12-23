"""Turn a local workflow invocation into one durable submission and follow that execution."""
from __future__ import annotations

from dataclasses import asdict, replace
from pathlib import Path
import os
import re
import shlex
import sys
import time
from uuid import uuid4

from ucagent.core.plugins import (configured_application_selectors, configured_plugin_search_paths,
                                  resolve_application_selection)
from ucagent.launcher.master import ensure_master, management_settings
from ucagent.launcher.plan import LaunchRequest
from ucagent.runtime.task_contracts import TaskUnavailable, WorkflowSelection, workflow_mode
from ucagent.util.config import discovery_overrides, get_config, resolve_user_config_file
from ucagent.util.workspace_identity import read_workspace_identity, workspace_path


def _task_environment(discovery, workflow):
    """Pin only task configuration substitutions and executable search paths, never the full environment."""
    files = {Path(layer["source"]) for layer in discovery.__dict__.get("_config_layers", ())
             if layer["kind"] == "file"}
    files.add(Path(workflow.config_file))
    names = {"PATH", "PYTHONPATH", "VIRTUAL_ENV"}
    for path in files:
        if path.is_file():
            names.update(re.findall(r"\$\(\s*(?!ref\s*:|expand\s*:)(\w+)\s*:", path.read_text(encoding="utf-8")))
    return {name: os.environ.get(name) for name in sorted(names)
            if name not in {"GLOBAL_MODEL_NAME", "GLOBAL_API_BASE", "GLOBAL_API_KEY"}}


def _local_request(request, args):
    """Resolve selectors and paths in the caller, before the detached host changes directory."""
    opts = dict(request.task_options)
    overrides = opts.get("cfg_override") or []
    if isinstance(overrides, dict):
        overrides = [overrides]
    opts["cfg_override"] = overrides
    if not request.global_session and any(
            key == "agent_run" or key.startswith("agent_run.") for item in overrides for key in item):
        raise ValueError("agent_run is assigned by Master. Select the workflow with --agent-mode.")
    if request.emulate_config or request.global_session or request.temporary_prefix:
        return None
    if str(opts["workspace"]).startswith(("http://", "https://")) or str(opts["workspace"]).endswith(".tar.gz"):
        return None
    root = workspace_path(opts["workspace"])
    identity = read_workspace_identity(root)
    existing = identity if identity and identity["kind"] == "workflow" else None
    discovery = get_config(opts.get("config_file"), discovery_overrides(opts.get("cfg_override")),
                           str(root), discovery=True)
    discovery.update_template({"WORKSPACE": str(root), "DUT": opts["dut_name"], "OUT": opts.get("output") or ""})
    selectors = request.applications
    if selectors is None:
        selectors = configured_application_selectors(
            discovery, skip_default=discovery.get_value("workflow_config_file") is not None)
        origin = discovery.__dict__.get("_config_sources", {}).get("applications")
        supplied = opts.get("config_file")
        if selectors == [] and supplied:
            explicit = resolve_user_config_file(supplied, str(Path.home()), discovery.get_value("lang", "zh"))
            if explicit and origin == str(Path(explicit).resolve()):
                return None
        if existing and origin != "startup override":
            selectors = existing.get("launch", {}).get("applications") or [existing["workflow"]]
    paths = configured_plugin_search_paths(discovery)
    applications, selected = resolve_application_selection(selectors, search_paths=paths)
    if selected is None:
        if request.source is not None or request.preparation is not None:
            raise ValueError("--source or --prepare-options requires an application workflow")
        return None
    owner, workflow = selected
    ref = f"{owner.plugin.name}:{workflow.name}"
    mode = discovery.get_value("runtime_options.agent_mode", "single")
    if existing and args.agent_mode is None:
        mode = existing["agent_mode"]
    selection = WorkflowSelection(mode)
    if existing:
        if existing["workflow"] != ref and existing["agent_mode"] != "single":
            raise ValueError("In-place auxiliary workflows require an existing Single task")
        if request.source or request.preparation is not None:
            raise ValueError("Resume uses the existing task directory; omit source and preparation options")
        if existing["agent_mode"] != selection.agent_mode or existing["dut"] != opts["dut_name"]:
            raise ValueError("The task mode and DUT must match the existing workspace")
        if request.task_name and request.task_name != existing.get("task_name"):
            raise ValueError("Task name must match the existing task directory")
        if existing["workflow"] != ref and existing["workflow"] not in {
                f"{owner.plugin.name}:{name}" for name in workflow.in_place_for}:
            raise ValueError("Selected application workflow does not match the task directory")
    else:
        source = Path(request.source) if request.source else root / opts["dut_name"]
        if not source.is_dir():
            raise ValueError("Creating a workflow requires --source DUT_DIRECTORY; resume by passing its task directory")
    config = resolve_user_config_file(opts.get("config_file"), str(Path.home()), discovery.get_value("lang", "zh"))
    opts["config_file"] = str(Path(config).resolve()) if config else None
    if paths:
        opts["cfg_override"] = [*opts.get("cfg_override", []), {"plugin.search_paths": [str(p) for p in paths]}]
    if opts.get("template_dir"):
        opts["template_dir"] = str(Path(opts["template_dir"]).expanduser().resolve())
    if opts.get("guide_doc_path"):
        opts["guide_doc_path"] = [str(Path(path).expanduser().resolve()) for path in opts["guide_doc_path"]]
    sources = [str(Path(item.source).resolve()) if item.python_import_root is not None else item.selector
               for item in applications]
    selectors = [ref if item.plugin.name == owner.plugin.name else item.plugin.name for item in applications]
    opts.update(applications=selectors)
    launch = replace(request, task_options=opts, applications=selectors, source=None, preparation=None,
                     task_name=None, create_dut=False, create_workspace=False)
    payload = {"task_environment": _task_environment(discovery, workflow), "submission_key": uuid4().hex, "submission_source": "cli", "client_launch": asdict(launch),
               "launch_mode": "process", "web_console": False, "human": False, "tui": False,
               "export_cmd_api": args.export_cmd_api, "web_terminal": args.web_terminal,
               "config": opts["config_file"], "use_zip_workspace": False}
    if existing:
        if not args.config:
            payload.pop("config")
            opts_config = existing.get("launch", {}).get("config")
            if opts_config:
                payload["client_launch"]["task_options"]["config_file"] = opts_config
        if existing.get("prepared") is not True:
            raise ValueError("Task preparation is incomplete. Retry preparation or create a new task.")
        if existing["workflow"] != ref:
            payload["auxiliary_workflow"] = ref
        payload["task_id"] = existing["task_id"]
        return root.parent, payload, existing, management_settings(request, discovery)
    payload.update(selection.task_fields(), workflow=ref, applications=selectors, application_sources=sources,
                   dut_name=opts["dut_name"], task_name=request.task_name, source_workspace=str(source.resolve()),
                   preparation=request.preparation or {},
                   plugin=list(request.plugin_selectors or ()), instruction=args.loop_msg or workflow.purpose or ref)
    if mode == "multi":
        payload["profile"] = {}
    return root, payload, None, management_settings(request, discovery)


def claim_worker(worker, args):
    """Verify both the prepared directory and Master's one-time grant before running hooks."""
    import requests
    path = Path(worker["workspace"])
    identity = read_workspace_identity(path)
    if (not identity or not identity.get("prepared") or path.is_symlink()
            or identity["task_id"] != worker["task_id"] or identity.get("agent_mode") != workflow_mode(worker["agent_role"])):
        raise ValueError("Worker identity does not match the prepared task")
    if (identity["dut"] != worker["dut_name"] or args.dut != identity["dut"]
            or workspace_path(args.workspace) != path or args.client_id != worker["client_id"]
            or bool(args.internal_super) != (worker["agent_role"] == "super")
            or getattr(args, "subcommand", None)):
        raise ValueError("Worker launch arguments do not match the scheduled execution")
    address, key = worker["master"].split()
    response = requests.post(f"http://{address}/api/execution/claim", headers={"X-Access-Key": key},
        json={field: worker[field] for field in ("task_id", "client_id", "agent_role", "workspace")},
        timeout=10, allow_redirects=False)
    if response.status_code != 200 or not response.json().get("accepted"):
        raise ValueError("Master did not authorize this execution. Refresh its task record.")


def worker_launch(worker):
    """Restore one CLI request without reinterpreting it through Web launch defaults."""
    data = worker["launch"]
    options = data["task_options"]
    options["workspace"] = worker["workspace"]
    if options.get("reference_files"):
        options["reference_files"] = {int(key): value for key, value in options["reference_files"].items()}
    data["switch_config"] = worker["switch_config"]
    address, key = worker["master"].split()
    host, port = address.rsplit(":", 1)
    cmd_address, _, password = worker["cmd_api"].partition(" ")
    bind, cmd_port = cmd_address.rsplit(":", 1)
    auth = ["--passwd", password] if password else []
    commands = [shlex.join(["cmd_api_start", bind, cmd_port, "--no-browser", *auth]),
                shlex.join(["connect_master_to", host, port, "--key", key, "--id", worker["client_id"]])]
    commands += [line for line in data["service_commands"] if not line.startswith("cmd_api_start")]
    data.update(service_commands=tuple(commands), managed_interface=data["interface"], interface="none",
                workflow_owner_url="http://" + address)
    return LaunchRequest(**data)


def _forward_output(client, task, cursor, *, live):
    """Forward the same public event stream through process exit, retaining the execution cursor."""
    from ucagent.interfaces.server.api_client import RequestError
    from ucagent.runtime.transcript import public_text
    task_id, run = task["task_id"], task["client_id"]
    for _ in range(32 if not live else 2):
        try:
            page = client.events_page(task_id, client_id=run, live=live, view="combined",
                after=cursor[0], generation=cursor[1], sub_id="", sub_attempt=None)
        except (TaskUnavailable, RequestError) as exc:
            if isinstance(exc, RequestError) and exc.status_code not in {404, 409}:
                raise
            if not live:
                print(f"Saved output unavailable for {task_id} ({run})", file=sys.stderr)
            break
        if page.get("client_id", run) != run or page.get("reset"):
            raise TaskUnavailable(f"Output identity changed for {task_id}. Inspect execution {run} in history.")
        if not page.get("available", True):
            break
        if page.get("gap"):
            print(f"{task_id} has a gap in retained output", file=sys.stderr)
        for event in page["data"]:
            sys.stdout.write(public_text(event["text"]))
        sys.stdout.flush()
        cursor = (page["cursor"], page["generation"])
        if not page["has_more"]:
            break
    return cursor


def follow(client, task, request):
    """Follow precisely the admitted execution. Losing a connection never submits again."""
    task_id, client_id = task["task_id"], task["client_id"]
    previous = None
    cursor = (0, None)
    announced = set()
    pending_since = None
    interface = request.interface
    failure = None
    while True:
        if task["client_id"] != client_id:
            raise RuntimeError(f"{task_id} was replaced. Inspect execution {client_id} in history.")
        status = task["process_status"]
        if status != previous:
            print(f"{task_id} {status}  {task['workspace_dir']}", file=sys.stderr, flush=True)
            previous = status
        finished = status in {"failed", "stopped"}
        live = task.get("cmd_api", {}).get("status") == "running"
        if not finished:
            for service in ("cmd_api", "terminal_api"):
                address = task.get(service, {})
                if address.get("status") == "running" and service not in announced and address.get("port"):
                    print(f"{task_id} {service} http://{address['host']}:{address['port']}", file=sys.stderr, flush=True)
                    announced.add(service)
        if interface == "none" and (live or finished) and task.get("receipt_required"):
            cursor = _forward_output(client, task, cursor, live=not finished)
        if finished:
            if task.get("receipt_required") and task.get("evidence_status") not in {"accepted", "missing", "rejected"}:
                if pending_since is None:
                    pending_since = time.monotonic()
                if time.monotonic() - pending_since >= 30:
                    raise TaskUnavailable(f"{task_id} exited but its receipt is still unconfirmed. Inspect execution {client_id}.")
                time.sleep(.25)
                task = client.task(task_id)
                continue
            if error := task.get("error") or task.get("launch_error"):
                print(error, file=sys.stderr)
            if task.get("exit_code") is not None:
                code = task["exit_code"]
                if not code and task.get("receipt_required") and (
                        task.get("task_outcome") != "succeeded" or task.get("evidence_status") != "accepted"):
                    print(f"{task_id} was not accepted ({task.get('evidence_status')})", file=sys.stderr)
                    return 1
                return 128 - code if code < 0 else code
            return 1
        if failure:
            raise TaskUnavailable(f"Execution status is {status}. Reattach to {task['workspace_dir']}. {failure}")
        if interface != "none" and task.get("cmd_api", {}).get("status") == "running":
            from ucagent.interfaces.terminal.remote import attach_terminal
            failure = attach_terminal(client, task_id, client_id, interface)
            if not failure:
                return 0
            interface = "none"
            time.sleep(.5)
        else:
            time.sleep(.25)
        task = client.task(task_id)


def preview_cli(request, args):
    """Consult an existing owner when available. A cold preview never allocates a root."""
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    from ucagent.runtime.management.service import WorkflowAdmission
    resolved = _local_request(request, args)
    if resolved is None or resolved[2]:
        raise ValueError("--preview requires a new direct workflow with a DUT source")
    root, payload, _, settings = resolved
    current = MasterTaskClient.discover(root)
    if current:
        if settings:
            current.local("check-settings", settings)
        return current.local("preview", payload)
    cfg = get_config(workspace=str(root), config_cwd=str(root), discovery=True, cfg_override=settings)
    return WorkflowAdmission(root, cfg).preview(payload, local_source=True)


def submit_cli(request, args):
    """Return None only for non-workflow invocations which do not require an admission."""
    resolved = _local_request(request, args)
    if resolved is None:
        return None
    root, payload, existing, settings = resolved
    client = ensure_master(root, settings=settings)
    if existing:
        from ucagent.runtime.task_contracts import TaskNotFound
        try:
            task = client.task(existing["task_id"])
        except TaskNotFound:
            payload.pop("task_id")
            payload.update(sub_workspace=Path(request.task_options["workspace"]).name)
        else:
            payload["expected_client_id"] = task["client_id"]
        task = client.local("relaunch", payload)
    else:
        task = client.local("submit", payload)
    try:
        return follow(client, task, request)
    except KeyboardInterrupt:
        print(f"Detached. Reattach with ucagent attach {shlex.quote(task['workspace_dir'])}", file=sys.stderr)
        return 130
