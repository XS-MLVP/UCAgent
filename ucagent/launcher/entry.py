#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Public CLI entrypoint, launch orchestration, error presentation and exit codes."""

from dataclasses import replace
from ucagent.runtime.automatic import completion_channel
from ucagent.launcher.plan import LaunchRequest
from ucagent.runtime.transcript import failure_message
import io
import os
import stat
import sys
import traceback
import tempfile
from typing import Any

from ucagent.interfaces.cli.actions import run_management_commands
from ucagent.interfaces.cli.arguments import get_args
from ucagent.interfaces.cli.options import parse_launch_options
from ucagent.launcher.workspace import WorkspaceArchiveError as ApplicationWorkspaceArchiveError

os.environ['PYTHONPYCACHEPREFIX'] = os.path.join(os.path.expanduser('~'), ".ucagent/__pycache__")

def info(*k, **w):
    """Print CLI status independently of runtime logging."""
    print(*k, **w)


def run(argv=None) -> bool | int | dict[str, Any] | None:
    """Dispatch management requests and task launches."""
    args = get_args(argv)
    subcommand = getattr(args, "subcommand", None)
    if subcommand == "resume":
        from ucagent.launcher.management import resume_task
        try:
            return resume_task(**{k: v for k, v in vars(args).items() if k != "subcommand"})
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            print(str(error) if "重启失败" in str(error) else f"重启失败：{error}", file=sys.stderr)
            return 1
    if subcommand in {"tasks", "pause", "continue", "stop", "cancel", "delete"}:
        from ucagent.launcher.management import manage_task
        try:
            return manage_task(subcommand, args.root, getattr(args, "task", ""), confirmed=getattr(args, "yes", False))
        except (OSError, ValueError, RuntimeError) as error:
            print(f"Cannot {subcommand}: {error}", file=sys.stderr)
            return 1
    if subcommand == "clean-workspace":
        from ucagent.launcher.management import manage_task
        from ucagent.util.workspace_cleanup import clean_workspace, has_task_store
        from ucagent.util.workspace_identity import is_numbered_task_id
        from pathlib import Path
        try:
            target = Path(args.workspace).expanduser().absolute()
            if is_numbered_task_id(target.name.partition("@")[0]) and has_task_store(target.parent):
                return manage_task("delete", target.parent, target.name)
            removed = clean_workspace(args.workspace)
        except (OSError, ValueError, RuntimeError) as error:
            info(f"Cleanup refused or failed: {error}")
            return 1
        info(f"{'Removed workspace' if removed else 'Workspace already absent'}: {args.workspace}")
        return True
    if subcommand == "attach":
        from ucagent.interfaces.cli.attach import attach
        return attach(args.workspace, args.agent, args.sub, args.execution, args.attempt)
    if subcommand == "master":
        from ucagent.launcher.management import management_request, run_management
        return run_management(management_request(args))
    if run_management_commands(args):
        return True

    if args.preview and (args.explain_config or args.emulate_config
                         or args.global_session or args.web_console is not None):
        raise ValueError("--preview requires a direct workflow and cannot start a service or a controller")

    if args.preview:
        from contextlib import redirect_stdout
        import json
        from ucagent.launcher.submission import preview_cli
        with redirect_stdout(sys.stderr):
            preview = preview_cli(LaunchRequest(**parse_launch_options(args)), args)
        info(json.dumps(preview, ensure_ascii=False, indent=2))
        return 0

    if args.explain_config:
        import json
        from ucagent.core.agent.configuration import resolve_task_configuration
        from ucagent.core.agent.settings import explain_agent_config
        from contextlib import redirect_stdout
        with redirect_stdout(sys.stderr):
            request = parse_launch_options(args)
        options = request["task_options"]
        with redirect_stdout(sys.stderr):
            prepared = resolve_task_configuration(
                options["workspace"], options["dut_name"], options.get("output"),
                options.get("config_file"), options.get("cfg_override"),
                plugin_selectors=request["plugin_selectors"], applications=request["applications"], validate_executor=False,
            )
            if not request["global_session"] and prepared.workflow_ref:
                from ucagent.core.plugins import check_task_workflow, resolve_application_selection
                from ucagent.util.workspace_identity import read_workspace_identity
                identity = read_workspace_identity(options["workspace"])
                if identity:
                    _, selected = resolve_application_selection(prepared.applications, prepared.plugins)
                    check_task_workflow(identity, selected)
            report = explain_agent_config(prepared.cfg,
                None if args.explain_config == "current" else args.explain_config)
        report["launch_validated"] = False
        info(json.dumps(report, ensure_ascii=False, indent=2))
        return True

    if args.web_console is not None and \
       args.web_console_session_host is None and \
       args.web_console_session_port is None:
        from ucagent.interfaces.server.api_terminal import _serve_web_console
        return _serve_web_console(args._task_arguments,
                                  application=args._application_prefix, spec=args.web_console,
                                  capture_path=args.web_console_capture_path)

    os.environ.pop("UCAGENT_FAILURE_FD", None)
    # The Web Console wrapper forwards this descriptor; only the actual Agent consumes it.
    from ucagent.util.config import LAUNCH_CONFIG, validate_launch_config
    import json
    context_token = None
    receipt_directory = None
    descriptor = os.environ.pop("UCAGENT_LAUNCH_CONFIG_FD", None)
    if descriptor is not None:
        with os.fdopen(int(descriptor), "r", encoding="utf-8") as stream:
            context = json.load(stream)
        validate_launch_config(context)
        context_token = LAUNCH_CONFIG.set(context)

    from ucagent.launcher.launch import run_application
    from ucagent.launcher.submission import claim_worker, submit_cli, worker_launch
    try:
        worker_fd = os.environ.pop("UCAGENT_WORKER_FD", None)
        cluster_worker = os.environ.pop("UCAGENT_CLUSTER_WORKER", None)
        if worker_fd is not None or cluster_worker is not None:
            if worker_fd is not None:
                with os.fdopen(int(worker_fd), "r", encoding="utf-8") as stream:
                    worker = json.load(stream)
            else:
                worker = json.loads(cluster_worker)
                if worker.get("launch") or worker.get("agent_role") != "single":
                    raise ValueError("Cluster execution requires a scheduled Single task")
            claim_worker(worker, args)
            if cluster_worker and worker.get("launch_config"):
                context = worker["launch_config"]
                validate_launch_config(context)
                # Only the network report crosses back to Master. No management store mount.
                if any("agent_run.result_path" in item for item in context["overrides"]):
                    receipt_directory = tempfile.TemporaryDirectory(prefix="ucagent-receipt-")
                    context["overrides"].append({"agent_run.result_path": os.path.join(
                        receipt_directory.name, "run_result.json")})
                context_token = LAUNCH_CONFIG.set(context)
            if worker.get("launch"):
                return run_application(worker_launch(worker))
            # Keep the private owner credential out of argv, separate from operator observers.
            args.master.insert(0, worker["master"].split())
        request = LaunchRequest(**parse_launch_options(args))
        if worker_fd is not None or cluster_worker is not None:
            request = replace(request, workflow_owner_url="http://" + worker["master"].split()[0])
        else:
            if args.internal_super or args.internal_switch_config:
                raise ValueError("Internal launch requires a grant from the scheduling Master")
            result = submit_cli(request, args)
            if result is not None:
                return result
        return run_application(request)
    except ApplicationWorkspaceArchiveError:
        raise
    except Exception as exc:
        if capture_path := (args.web_console_capture_path or "").strip():
            try:
                os.makedirs(os.path.dirname(os.path.abspath(capture_path)), exist_ok=True)
                with open(capture_path, "a", encoding="utf-8", errors="replace") as fh:
                    fh.write(f"UCAgent encountered an error: {failure_message(exc)}\n")
            except OSError:
                pass
        raise
    finally:
        if context_token is not None:
            LAUNCH_CONFIG.reset(context_token)
        if receipt_directory is not None:
            receipt_directory.cleanup()


class _MasterDiagnosticPipe(io.FileIO):
    """Keep a managed Super alive when the Master reading its diagnostic tail exits."""

    def write(self, data):
        """Detach a disconnected diagnostic sink without affecting runtime events or task logs."""
        try:
            return super().write(data)
        except BrokenPipeError:
            # The new Master has no reader for this pipe. Redirect future writes, including flushes.
            with open(os.devnull, "wb") as sink:
                os.dup2(sink.fileno(), self.fileno())
            return len(data)


def main() -> None:
    """Main entry point with exception handling."""
    if "UCAGENT_LAUNCH_CONFIG_FD" in os.environ:
        for name in ("stdout", "stderr"):
            stream = getattr(sys, name)
            if stat.S_ISFIFO(os.fstat(stream.fileno()).st_mode):
                pipe = _MasterDiagnosticPipe(stream.fileno(), "wb", closefd=False)
                setattr(sys, name, io.TextIOWrapper(pipe, encoding=stream.encoding, errors=stream.errors,
                                                   write_through=True))
    diagnostic = os.environ.get("UCAGENT_FAILURE_FD")
    if diagnostic is not None:
        diagnostic = os.fdopen(int(diagnostic), "wb")
        os.set_inheritable(diagnostic.fileno(), False)
    try:
        with completion_channel():
            result = run()
        if result is True:
            return
        if type(result) is int:
            sys.exit(result)
    except ApplicationWorkspaceArchiveError as e:
        info(f"Workspace archive error: {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        info("\nUCAgent interrupted by user.")
        sys.exit(1)
    except Exception as e:
        message = failure_message(e)
        if diagnostic is not None and os.fstat(diagnostic.fileno()).st_size == 0:
            diagnostic.write(message.encode("utf-8")[:2048])
        info(f"UCAgent encountered an error: {message}")
        sys.exit(1)
    finally:
        if diagnostic is not None:
            os.environ.pop("UCAGENT_FAILURE_FD", None)
            diagnostic.close()
    info("UCAgent is exited.")


if __name__ == "__main__":
    main()
