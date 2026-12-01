#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Public CLI entrypoint, launch orchestration, error presentation and exit codes."""

from ucagent.launcher.plan import LaunchRequest
import os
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
    if subcommand == "attach":
        from ucagent.interfaces.cli.attach import attach
        return attach(args.session_dir, args.agent)
    if subcommand == "prepare-workspace":
        from ucagent.launcher.prepare_workspace import prepare_workflow_workspace
        options = vars(args).copy()
        del options["subcommand"]
        target = prepare_workflow_workspace(**options)
        info(f"Prepared workspace: {target}")
        return

    if run_management_commands(args):
        return True

    if args.web_console is not None and \
       args.web_console_session_host is None and \
       args.web_console_session_port is None:
        from ucagent.interfaces.server.api_terminal import _serve_web_console
        try:
            return _serve_web_console(args._task_arguments,
                                      application=args.application, spec=args.web_console,
                                      capture_path=args.web_console_capture_path)
        except Exception as e:
            info(f"Failed to start Web UI: {e}")
            sys.exit(1)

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


def main() -> None:
    """Main entry point with exception handling."""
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
