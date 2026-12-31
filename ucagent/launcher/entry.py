#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Public CLI entrypoint, launch orchestration, error presentation and exit codes."""

from dataclasses import replace
import io
import os
import stat
import sys
import traceback
import tempfile
from typing import Any


def info(*k, **w):
    """Print CLI status independently of runtime logging."""
    print(*k, **w)


def _exec_desktop(arguments) -> None:
    """Hand off `ucagent desktop` to the client executable bound to this interpreter."""
    import json
    from pathlib import Path
    import sysconfig
    from ucagent.version import __version__

    local = Path(sysconfig.get_path("scripts")) / "uc-desktop"
    executable = str(local) if local.is_file() else "uc-desktop"
    runtime = {"kind": "caller", "python": sys.executable,
               "source": str(Path(__file__).resolve().parents[2]), "version": __version__}
    env = dict(os.environ, UC_DESKTOP_RUNTIME=json.dumps(runtime))
    try:
        os.execvpe(executable, ["uc-desktop", *arguments], env)
    except FileNotFoundError:
        print("Install UCAgent[desktop] or put uc-desktop on PATH to use this command.", file=sys.stderr)
        sys.exit(127)
    except OSError as error:
        sys.exit(f"Cannot start uc-desktop: {error}")


def run(argv=None) -> bool | int | dict[str, Any] | None:
    """Submit tasks to Master and claim scheduled workers before execution."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv[:1] == ["desktop"]:
        _exec_desktop(raw_argv[1:])
    from ucagent.core.locales import RESUME_FAILURE
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.runtime.transcript import failure_message
    from ucagent.interfaces.cli.actions import run_management_commands
    from ucagent.interfaces.cli.arguments import get_args
    from ucagent.interfaces.cli.options import parse_launch_options
    from ucagent.launcher.workspace import WorkspaceArchiveError as ApplicationWorkspaceArchiveError

    args = get_args(argv)
    subcommand = getattr(args, "subcommand", None)
    if subcommand == "resume":
        from ucagent.launcher.management import resume_task
        try:
            return resume_task(**{k: v for k, v in vars(args).items() if k != "subcommand"})
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            print(str(error) if RESUME_FAILURE in str(error) else f"{RESUME_FAILURE}{error}", file=sys.stderr)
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
    if subcommand == "hook":
        from ucagent.interfaces.cli.actions import hook_message
        return hook_message(args.key)
    if subcommand == "doctor":
        from ucagent.interfaces.cli.actions import do_check
        return do_check()
    if subcommand == "config" and not getattr(args, "emulate_config", False):
        from ucagent.core.configuration.explain import configuration_command
        return configuration_command(args)
    if subcommand in ("apps", "plugins", "plugin", "upgrade"):
        return run_management_commands(args)

    if args.preview:
        from contextlib import redirect_stdout
        import json
        from ucagent.launcher.submission import preview_cli
        with redirect_stdout(sys.stderr):
            preview = preview_cli(LaunchRequest(**parse_launch_options(args)), args)
        info(json.dumps(preview, ensure_ascii=False, indent=2))
        return 0

    if args.web_console_session_host is None and args.web_console_session_port is None and not args.emulate_config:
        from ucagent.util.config import get_config, discovery_overrides
        from contextlib import redirect_stdout
        # Granted workers receive an explicit UI from their owner. Do not discover
        # another project in the worker directory before reading the private grant.
        cfg = None
        if args.ui is None or (args.ui == "web" and not (args.web_listen or os.environ.get("UCAGENT_WEB_CONSOLE"))):
            with redirect_stdout(sys.stderr):
                cfg = get_config(args.config, discovery_overrides(args.override), args.workspace, discovery=True)
        if (args.ui or cfg.get_value("ui.mode")) == "web":
            if args.global_session:
                raise ValueError("Global uses a local terminal. Choose --ui tui, console or none.")
            from ucagent.util.credentials import credential
            from ucagent.interfaces.server.api_terminal import _serve_web_console
            spec = os.environ.pop("UCAGENT_WEB_CONSOLE", None) or args.web_listen or "{}:{}".format(
                cfg.get_value("services.web_console.host", "127.0.0.1"), cfg.get_value("services.web_console.port", 0))
            if args.web_password_file:
                spec += " " + credential(args.web_password_file)
            return _serve_web_console(args._task_arguments, application=None, spec=spec,
                                      capture_path=args.web_console_capture_path)

        if args.web_listen or args.web_password_file:
            raise ValueError("Web listener options require --ui web")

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
            args.workspace, args.source = args.source, None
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
            if not request.global_session and not request.emulate_config:
                return submit_cli(request, args)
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
    if sys.argv[1:2] == ["desktop"]:
        _exec_desktop(sys.argv[2:])
    os.environ['PYTHONPYCACHEPREFIX'] = os.path.join(os.path.expanduser('~'), ".ucagent/__pycache__")
    from ucagent.runtime.automatic import completion_channel
    from ucagent.runtime.transcript import failure_message
    from ucagent.launcher.workspace import WorkspaceArchiveError as ApplicationWorkspaceArchiveError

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


if __name__ == "__main__":
    main()
