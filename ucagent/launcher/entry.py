#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Public CLI entrypoint, launch orchestration, error presentation and exit codes."""

from ucagent.launcher.plan import LaunchRequest
import io
import os
import stat
import sys
import traceback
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
    if subcommand == "clean-workspace":
        from ucagent.util.workspace_cleanup import clean_workspace
        try:
            removed = clean_workspace(args.workspace)
        except (OSError, ValueError, RuntimeError) as error:
            info(f"Cleanup refused or failed: {error}")
            return 1
        info(f"{'Removed workspace' if removed else 'Workspace already absent'}: {args.workspace}")
        return True
    if subcommand == "attach":
        from ucagent.interfaces.cli.attach import attach
        return attach(args.workspace, args.agent, args.sub, args.execution)
    if subcommand == "prepare-workspace":
        from ucagent.launcher.prepare_workspace import prepare_workflow_workspace
        options = vars(args).copy()
        del options["subcommand"]
        target = prepare_workflow_workspace(**options)
        info(f"Prepared workspace: {target}")
        return
    if run_management_commands(args):
        return True

    if args.explain_config:
        import json
        from ucagent.core.agent.configuration import resolve_task_configuration
        from ucagent.core.agent.settings import explain_agent_config
        request = parse_launch_options(args)
        options = request["task_options"]
        prepared = resolve_task_configuration(
            options["workspace"], options["dut_name"], options.get("output"),
            options.get("config_file"), options.get("cfg_override"),
            plugin_selectors=request["plugin_selectors"], applications=request["applications"],
        )
        info(json.dumps(explain_agent_config(prepared.cfg,
            None if args.explain_config == "current" else args.explain_config), ensure_ascii=False, indent=2))
        return True

    if args.web_console is not None and \
       args.web_console_session_host is None and \
       args.web_console_session_port is None:
        from ucagent.interfaces.server.api_terminal import _serve_web_console
        try:
            return _serve_web_console(args._task_arguments,
                                      application=args._application_prefix, spec=args.web_console,
                                      capture_path=args.web_console_capture_path)
        except Exception as e:
            info(f"Failed to start Web UI: {e}")
            sys.exit(1)

    # The Web Console wrapper forwards this descriptor; only the actual Agent consumes it.
    from ucagent.util.config import LAUNCH_CONFIG, validate_launch_config
    import json
    context_token = None
    descriptor = os.environ.pop("UCAGENT_LAUNCH_CONFIG_FD", None)
    if descriptor is not None:
        with os.fdopen(int(descriptor), "r", encoding="utf-8") as stream:
            context = json.load(stream)
        validate_launch_config(context)
        context_token = LAUNCH_CONFIG.set(context)

    from ucagent.launcher.launch import run_application
    try:
        return run_application(LaunchRequest(**parse_launch_options(args)))
    except ApplicationWorkspaceArchiveError:
        raise
    except Exception as exc:
        if capture_path := (args.web_console_capture_path or "").strip():
            try:
                os.makedirs(os.path.dirname(os.path.abspath(capture_path)), exist_ok=True)
                with open(capture_path, "a", encoding="utf-8", errors="replace") as fh:
                    fh.write(f"UCAgent encountered an error: {exc}\n{traceback.format_exc()}")
            except OSError:
                pass
        raise
    finally:
        if context_token is not None:
            LAUNCH_CONFIG.reset(context_token)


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
    try:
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
        info(f"UCAgent encountered an error: {e}")
        info(traceback.format_exc(), end="")
        sys.exit(1)
    info("UCAgent is exited.")


if __name__ == "__main__":
    main()
