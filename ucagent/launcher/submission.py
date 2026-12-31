"""Turn a local workflow invocation into one durable submission and follow that execution."""
from __future__ import annotations

from ucagent.core.locales import RESUME_FAILURE
from dataclasses import asdict, replace
from pathlib import Path
import os
import shlex
import sys
import time
from uuid import uuid4

from ucagent.core.plugins import (check_task_workflow, configured_plugin_search_paths,
                                  resolve_application_selection, task_application_selectors)
from ucagent.core.task.contracts import YAML_WORKFLOW
from ucagent.launcher.master import ensure_master, management_settings
from ucagent.launcher.plan import LaunchRequest
from ucagent.runtime.task_contracts import TaskUnavailable, WorkflowSelection, workflow_mode
from ucagent.util.config import discovery_overrides, flatten_config_values, get_config
from ucagent.util.workspace_archive import is_workspace_archive_source
from ucagent.util.workspace_identity import read_workspace_identity, workspace_path


def _local_request(request, args):
    """Resolve selectors and paths in the caller, before the detached host changes directory."""
    opts = dict(request.task_options)
    overrides = opts.get("cfg_override") or []
    if isinstance(overrides, dict):
        overrides = [overrides]
    opts["cfg_override"] = overrides
    if not request.global_session and any(
            key == "agent_run" or key.startswith("agent_run.") for item in overrides for key in item):
        raise ValueError("agent_run is assigned by Master. Select the workflow with --single or --multi.")
    root = workspace_path(opts["workspace"])
    identity = read_workspace_identity(root)
    existing = identity if identity and identity["kind"] == "workflow" else None
    if existing and request.source:
        raise ValueError("Select a management root outside the numbered task directory")
    discovery = get_config(opts.get("config_file"), discovery_overrides(opts.get("cfg_override")),
                           str(root), discovery=True)
    discovery.update_template({"WORKSPACE": str(root), "DUT": opts["dut_name"], "OUT": opts.get("output") or ""})
    selectors = task_application_selectors(discovery, request.applications, identity=existing,
                                           config_file=opts.get("config_file"))
    paths = configured_plugin_search_paths(discovery)
    applications, selected = resolve_application_selection(selectors, search_paths=paths)
    pointer = discovery.get_value("workflow_config_file")
    if pointer is not None and not selected:
        applications = list(applications)
        from ucagent.core.plugins import load_pointer_workflow_plugin
        from ucagent.util.config import resolve_workflow_pointer_path
        selected = load_pointer_workflow_plugin(resolve_workflow_pointer_path(pointer), applications)
        if selected and selected[0] not in applications:
            applications.append(selected[0])
    if selected:
        owner, workflow = selected
        ref = f"{owner.plugin.name}:{workflow.name}"
    else:
        ref = YAML_WORKFLOW
        if existing and existing["workflow"] != ref:
            raise ValueError("Selected workflow does not match the task directory")
        if not discovery._user_config_file:
            raise ValueError("Supply a workflow YAML file with --config or select an application")
    mode = discovery.get_value("runtime_options.agent_mode", "single")
    selection = WorkflowSelection(mode)
    if existing:
        auxiliary = check_task_workflow(existing, selected)
        if request.source or request.preparation is not None:
            raise ValueError("Resume uses the existing task directory; omit source and preparation options")
        if existing["agent_mode"] != selection.agent_mode or existing["dut"] != opts["dut_name"]:
            raise ValueError("The task mode and DUT must match the existing workspace")
        if request.task_name and request.task_name != existing.get("task_name"):
            raise ValueError("Task name must match the existing task directory")
    else:
        if not request.source:
            raise ValueError("Creating a workflow requires a DUT source directory")
        if is_workspace_archive_source(request.source):
            from ucagent.launcher.workspace import _prepare_workspace_archive_source
            extracted = _prepare_workspace_archive_source(request.source, opts["dut_name"], request.workspace_base)
            source = Path(extracted) / opts["dut_name"]
        else:
            source = Path(request.source)
        if not source.is_dir():
            raise ValueError("Use run DUT_DIRECTORY or resume --path TASK_DIR for an existing task")
    from ucagent.core.configuration.sources import task_file
    config = discovery._user_config_file if existing or not selected else task_file(discovery, ref, explicit=opts.get("config_file"))
    opts["config_file"] = str(Path(config).resolve()) if config else None
    if paths:
        opts["cfg_override"] = [*opts.get("cfg_override", []), {"plugin.search_paths": [str(p) for p in paths]}]
    if opts.get("template_dir"):
        opts["template_dir"] = str(Path(opts["template_dir"]).expanduser().resolve())
    if opts.get("guide_doc_path"):
        opts["guide_doc_path"] = [str(Path(path).expanduser().resolve()) for path in opts["guide_doc_path"]]
    sources = [str(Path(item.source).resolve()) if item.python_import_root is not None else item.selector
               for item in applications]
    selectors = [ref if selected and item.plugin.name == owner.plugin.name else item.plugin.name
                 for item in applications]
    opts.update(applications=selectors)
    launch = replace(request, task_options=opts, applications=selectors, source=None, preparation=None,
                     task_name=None, create_dut=False, create_workspace=False)
    from ucagent.core.agent.configuration import resolve_task_configuration
    from ucagent.runtime.management.settings import MANAGED_OPTIONS
    # Follow the real include/ref/expand graph, including inherited configuration.
    # Missing variables must remove an unrelated value in a long-running Master.
    used = {"PATH", "PYTHONPATH", "VIRTUAL_ENV", "UCAGENT_OBSERVER_ID"}
    resolve_task_configuration(str(root), opts["dut_name"], opts.get("output"), opts["config_file"],
                               opts["cfg_override"], plugin_selectors=request.plugin_selectors,
                               applications=selectors, used_keys=used, validate_executor=False, dependencies_only=True)
    environment = {key: os.environ.get(key) for key in sorted(used)
                   if key not in {"GLOBAL_MODEL_NAME", "GLOBAL_API_BASE", "GLOBAL_API_KEY"}}
    if args.append_py_path:
        roots = [Path(p).expanduser().resolve() for p in args.append_py_path]
        environment["PYTHONPATH"] = os.pathsep.join(dict.fromkeys([
            *(str(p.parent if p.is_file() else p) for p in roots),
            *filter(None, (environment.get("PYTHONPATH") or "").split(os.pathsep))]))
    client = asdict(launch)
    managed = {key: client["task_options"].pop(option, None) for key, option in MANAGED_OPTIONS.items()}
    payload = {**managed, "task_environment": environment, "submission_key": uuid4().hex,
               "submission_source": "cli", "client_launch": client, "launch_mode": "process",
               "web_console": False, "human": False, "tui": False, "export_cmd_api": args.export_cmd_api,
               "web_terminal": args.web_terminal, "use_zip_workspace": False}
    if existing:
        if not args.config:
            payload.pop("config")
        if mode == "multi":
            if payload["force_stage_index"] is None:
                del payload["force_stage_index"]
            explicit = {key for layer in overrides for key, value in flatten_config_values(layer).items()
                        if value is not None}
            if explicit.intersection({"logging.file", "logging.message_file"}):
                raise ValueError(f"{RESUME_FAILURE}Super log paths are managed per execution. Use --log.")
            # request.log already contains discovery defaults. Only an explicit
            # CLI declaration may override the last execution's logging intent.
            if "logging.enabled" in explicit:
                payload["log"] = request.log
        if args.loop_msg is not None:
            payload["instruction"] = args.loop_msg
        if existing.get("prepared") is not True:
            raise ValueError("Task preparation is incomplete. Retry preparation or create a new task.")
        if auxiliary:
            payload["auxiliary_workflow"] = ref
        payload["task_id"] = existing["task_id"]
        return root.parent, payload, existing, management_settings(request, discovery)
    payload.update(selection.task_fields(), workflow=ref, applications=selectors, application_sources=sources,
                   dut_name=opts["dut_name"], task_name=request.task_name, source_workspace=str(source.resolve()),
                   preparation=request.preparation or {},
                   plugin=list(request.plugin_selectors or ()), instruction=args.loop_msg or (workflow.purpose if selected else None) or ref)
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
            or args.subcommand != "run"):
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
    options.update(worker["task_options"])
    options["workspace"] = worker["workspace"]
    if options.get("reference_files"):
        options["reference_files"] = {int(key): value for key, value in options["reference_files"].items()}
    data["switch_config"] = worker["switch_config"]
    address, key = worker["master"].split()
    host, port = address.rsplit(":", 1)
    cmd_address, _, password = worker["cmd_api"].partition(" ")
    bind, cmd_port = cmd_address.rsplit(":", 1)
    auth = [f"--passwd={password}"] if password else []
    commands = [shlex.join(["cmd_api_start", bind, cmd_port, "--no-browser", *auth]),
                shlex.join(["connect_master_to", host, port, f"--key={key}", f"--id={worker['client_id']}"])]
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


def follow(client, task, request, *, args=None):
    """Follow precisely the admitted execution. Losing a connection never submits again."""
    task_id, client_id = task["task_id"], task["client_id"]
    previous = None
    cursor = (0, None)
    announced = set()
    pending_since = None
    open_terminal = request.interface != "none"
    while True:
        if task["client_id"] != client_id:
            raise RuntimeError(f"{task_id} was replaced. Inspect execution {client_id} in history.")
        status = task["process_status"]
        waiting_for_result = request.interface != "none" and not open_terminal
        if status != previous and not waiting_for_result:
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
        if request.interface == "none" and (live or finished) and task.get("receipt_required"):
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
            if request.interface != "none":
                from ucagent.interfaces.terminal.presentation import task_exit_text
                print(task_exit_text(task_id, client_id, task, Path(task["workspace_dir"]).parent),
                      file=sys.stderr, flush=True)
            if (request.interface != "none" and not request.completion_nonce and task.get("exit_code") == 0
                    and task.get("task_outcome") == "cancelled"):
                # A confirmed manual stop is successful control, never acceptance.
                return 0
            if error := task.get("error") or task.get("launch_error"):
                failure = task.get("failure") or {}
                print(f"{task_id}/{client_id} {failure.get('phase', status)}: {error}", file=sys.stderr)
                if failure.get("next_action"):
                    print(failure["next_action"], file=sys.stderr)
                if task.get("evidence_error") and task["evidence_error"] != error:
                    print(task["evidence_error"], file=sys.stderr)
            if task.get("exit_code") is not None:
                code = task["exit_code"]
                if not code and task.get("receipt_required") and (
                        task.get("task_outcome") != "succeeded" or task.get("evidence_status") != "accepted"):
                    print(f"{task_id} was not accepted ({task.get('evidence_status')})", file=sys.stderr)
                    return 1
                if not code and request.completion_nonce:
                    from ucagent.runtime.automatic import record_acceptance
                    record_acceptance(task, args)
                return 128 - code if code < 0 else code
            return 1
        if open_terminal and live:
            from ucagent.interfaces.terminal.remote import TerminalExit, attach_terminal
            if attach_terminal(client, task, request.interface, follow_result=True) is TerminalExit.DETACHED:
                return 0
            open_terminal = False
            time.sleep(.5)
        else:
            time.sleep(.25)
        task = client.task(task_id)


def _select_execution(client, existing, workspace, payload):
    """Fence preview and admission to the same task or explicitly select an unregistered Single."""
    from ucagent.runtime.task_contracts import TaskNotFound
    try:
        task = client.task(existing["task_id"])
    except TaskNotFound:
        payload.pop("task_id")
        payload.update(sub_workspace=Path(workspace).name)
    else:
        payload["expected_client_id"] = task["client_id"]


def preview_cli(request, args):
    """Consult an existing owner when available. A cold preview never allocates a root."""
    from ucagent.interfaces.server.api_master.task_client import MasterTaskClient
    from ucagent.runtime.management.service import WorkflowAdmission
    resolved = _local_request(request, args)
    root, payload, existing, settings = resolved
    current = MasterTaskClient.discover(root)
    if current:
        if settings:
            current.local("check-settings", {k: v for k, v in settings.items() if k != "_startup_project_file"})
        if existing:
            _select_execution(current, existing, request.task_options["workspace"], payload)
        return current.local("preview", payload)
    from ucagent.core.configuration.sources import owner_config
    cfg = owner_config(root, settings)
    admission = WorkflowAdmission(root, cfg)
    if existing:
        from ucagent.runtime.executions import execution_owner
        from ucagent.runtime.management.continuation import continuation_request, continuation_preview
        from ucagent.runtime.task_store import TaskStore
        path = workspace_path(request.task_options["workspace"])
        row, original = TaskStore.continuation_snapshot(root, existing["task_id"])
        if row and (row["process_status"] not in {"failed", "stopped"} or "deleting" in row
                    or Path(row["workspace_dir"]) != path):
            raise ValueError("Select the stopped execution in its original task directory")
        if not row and existing["agent_mode"] != "single":
            raise ValueError("Restore the Super launch record before resuming the task")
        if row and existing.get("resume_blocker"):
            raise ValueError(existing["resume_blocker"])
        if (execution_owner(path) or {}).get("pid"):
            raise ValueError("The task already has an active controller")
        status = {"task_id": existing["task_id"], "workspace_id": existing["task_id"],
                  "workspace": {"workspace_dir": str(path)}}
        from ucagent.runtime.task_contracts import validate_relaunch_fields
        validate_relaunch_fields(payload, (row or {}).get("agent_role"), local_source=True)
        req, _ = continuation_request(admission, payload, status, row, original)
        return continuation_preview(req, path)
    return admission.preview(payload, local_source=True)


def admit_cli(request, args):
    """Return the actual owner and execution admitted for this CLI invocation."""
    resolved = _local_request(request, args)
    root, payload, existing, settings = resolved
    client = ensure_master(root, settings=settings)
    if existing:
        _select_execution(client, existing, request.task_options["workspace"], payload)
        task = client.local("relaunch", payload)
    else:
        task = client.local("submit", payload)
    return client, task


def submit_cli(request, args):
    """Follow the one execution admitted by Master."""
    from ucagent.runtime.automatic import automatic_nonce, record_admission
    request = replace(request, completion_nonce=automatic_nonce())
    client, task = admit_cli(request, args)
    record_admission(task, args)
    try:
        return follow(client, task, request, args=args)
    except KeyboardInterrupt:
        print(f"Detached. Reattach with ucagent attach --path {shlex.quote(task['workspace_dir'])}", file=sys.stderr)
        return 130
