"""Parse applications, subcommands and grouped task options."""

import argparse
import ast
import io
import json
import tokenize
import re
import sys
from typing import Any, Dict, List, Optional, Union

from ucagent.core.plugins import Plugin
from ucagent.interfaces.cli.actions import CheckAction, HookMessageAction, discovery_search_paths, plugin_help_text
from ucagent.version import __version__

OverrideDict = Dict[str, Any]
OverrideValues = Union[OverrideDict, List[OverrideDict]]

def parse_preparation_options(value):
    """Parse a JSON object for the workflow's preparation options."""
    try:
        options = json.loads(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a JSON object") from exc
    if not isinstance(options, dict):
        raise argparse.ArgumentTypeError("must be a JSON object")
    return options


def get_override_dict(override_str: Optional[str]) -> OverrideValues:
    """Parse override string into dictionary.

    Args:
        override_str: String containing override settings in format A.B.C=value

    Returns:
        Dict containing parsed override settings, or a list of dicts when
        one override string contains repeated keys.
    """
    if override_str is None:
        return {}
    overrides: List[OverrideDict] = []
    seen = set()
    # The Master emits Python literals; split only separators outside containers and strings.
    separators, depth = [], 0
    offsets = [0]
    for line in override_str.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    try:
        for token in tokenize.generate_tokens(io.StringIO(override_str).readline):
            if token.type == tokenize.OP:
                if token.string in ("[", "(", "{"):
                    depth += 1
                elif token.string in ("]", ")", "}"):
                    depth -= 1
                elif token.string == "," and depth == 0:
                    separators.append(offsets[token.start[0] - 1] + token.start[1])
    except tokenize.TokenError as error:
        raise ValueError("Invalid override literal") from error
    boundaries = [-1, *separators, len(override_str)]
    for start, end in zip(boundaries, boundaries[1:]):
        item = override_str[start + 1:end]
        key, value = item.split("=", 1)
        key, value = key.strip(), value.strip()
        try:
            value = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            value = value.strip()
        overrides.append({key: value})
        seen.add(key)
    if len(overrides) == len(seen):
        return {key: value for override in overrides for key, value in override.items()}
    return overrides


def get_list_from_str(list_str: Optional[str]) -> List[str]:
    """Parse comma-separated string into list.

    Args:
        list_str: Comma-separated string

    Returns:
        List of trimmed strings
    """
    if list_str is None:
        return []
    return [item.strip() for item in list_str.split(",") if item.strip()]


def get_meta_pair(meta_str: Optional[str]):
    """Parse a hidden --meta key=value argument."""
    if meta_str is None or "=" not in meta_str:
        raise argparse.ArgumentTypeError("--meta expects key=value")
    key, value = meta_str.split("=", 1)
    key = key.strip()
    if not key:
        raise argparse.ArgumentTypeError("--meta key must not be empty")
    return key, value.strip()


def get_meta_dict(meta_args) -> Dict[str, str]:
    """Apply repeated metadata pairs in caller order."""
    meta: Dict[str, str] = {}
    for key, value in meta_args or []:
        meta[str(key)] = str(value)
    return meta


def parse_reference_files(ref_args: List[str]) -> Dict[int, List[str]]:
    """Parse reference file arguments into a dictionary.

    Args:
        ref_args: List of reference file arguments in the format [stage_index:]file_path1[,file_path2]

    Returns:
        Dictionary mapping stage indices to lists of file paths
    """
    ref_dict = {}
    for ref in ref_args:
        if ':' in ref:
            stage_str, files_str = ref.split(':', 1)
            stage_index = int(stage_str) # -1 means all stages
        else:
            stage_index = 0  # default the first stage
            files_str = ref
        file_paths = [f.strip() for f in files_str.split(',') if f.strip()]
        if stage_index not in ref_dict:
            ref_dict[stage_index] = []
        ref_dict[stage_index].extend(file_paths)
    return ref_dict


class _TaskArgumentParser(argparse.ArgumentParser):
    """Append an application's help text when argparse formats help."""

    def __init__(self, *, application: Plugin | None = None, **kwargs):
        """Bind the selected application to this task parser."""
        super().__init__(**kwargs)
        self.application = application

    def format_help(self) -> str:
        """Render framework options followed by the application's help, if any."""
        help_text = super().format_help()
        if self.application is not None:
            custom_help = plugin_help_text(self.application)
            if custom_help:
                help_text += f"\n{custom_help}\n"
        return help_text


def build_argument_parser(prog="ucagent", *, discovery=False, global_session=False, application: Plugin | None = None) -> argparse.ArgumentParser:
    """Build grouped help without reading arguments or constructing an Agent."""
    examples = ("Examples:\n"
                "  %(prog)s workspace Adder --source examples/Adder --tui\n"
                "  %(prog)s workspace Adder --source examples/Adder --mcp-server")
    if global_session:
        prog = "ucagent global"
        examples = ("Examples:\n  %(prog)s workspace --tui\n"
                    "  %(prog)s workspace Adder --source examples/Adder --application toffee-ut:ut --agent-mode multi")
    elif prog == "ucagent":
        examples = ("The default workflow for a new direct task is toffee-ut:ut.\n"
                    "Subcommands: global, attach, tasks, pause, continue, resume, stop, cancel, delete, clean-workspace. Use --list-apps to list applications.\n\n"
                    + examples + "\n  %(prog)s toffee-ut workspace Adder --source examples/Adder"
                    "\n  %(prog)s --as-master\n  %(prog)s --list-apps")
    parser = _TaskArgumentParser(
        application=application,
        description="Global terminal workflow orchestration" if global_session else "UCAgent - UnityChip Verification Agent",
        allow_abbrev=False,
        prog=prog,
        usage="%(prog)s [application | subcommand] [workspace] [dut] [options]" if prog == "ucagent"
        else "%(prog)s [workspace] [dut] [options]",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=examples,
        add_help=not discovery,
        exit_on_error=not discovery,
    )

    task = parser.add_argument_group('Task and workspace')
    configuration = parser.add_argument_group('Configuration and workflows')
    execution = parser.add_argument_group('Execution and models')
    interface = parser.add_argument_group('Interface and display')
    stages = parser.add_argument_group('Stages and history')
    resources = parser.add_argument_group('Documents, templates and file protection')
    tools = parser.add_argument_group('Tools and skills')
    services = parser.add_argument_group('MCP and HTTP services')
    master = parser.add_argument_group('Master management and connections')
    logging = parser.add_argument_group('Logs and recording')
    management = parser.add_argument_group('Checks and management')

    task.add_argument(
        "workspace",
        type=str,
        nargs="?",
        default=None,
        help=(
            "Workspace directory, local .tar.gz archive, or http(s) .tar.gz URL to run the agent in. "
            "Defaults to ./workspace. Relative paths are resolved from the launch directory."
        )
    )

    task.add_argument(
        "dut",
        type=str,
        nargs="?",
        default=None,
        help="DUT name (sub-directory name in workspace), e.g., DualPort, Adder, ALU. Optional for management commands."
    )

    task.add_argument(
        "--workspace-base",
        type=str,
        default="/tmp/ucagent_workspace_base",
        help=(
            "Base directory used when workspace is a .tar.gz archive or an http(s) .tar.gz URL. "
            "The archive is extracted under this directory and the effective workspace becomes "
            "<workspace-base>/<archive-name>/workspace. Defaults to /tmp/ucagent_workspace_base "
            "and is created automatically if missing."
        )
    )

    configuration.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to the configuration file"
    )

    configuration.add_argument(
        "--plugin",
        action="append",
        default=None,
        type=str,
        help=(
            "Activate an installed UCAgent plugin name or a local plugin project path; "
            "can be used multiple times"
        ),
    )

    configuration.add_argument(
        "--application",
        dest="applications",
        action="append",
        type=str,
        default=None,
        help="Load an application ID, optionally :workflow-name; repeat for additional applications. Multiple applications require exactly one explicit workflow",
    )

    configuration.add_argument(
        "--explain-config", nargs="?", const="current", choices=["current", "single", "global", "super", "sub"],
        help="Print resolved Agent settings and sources with secrets redacted, then exit without starting agents",
    )

    management.add_argument(
        "--list-apps",
        action="store_true",
        help="List available applications with IDs, types and brief descriptions, then exit",
    )

    management.add_argument(
        "--list-plugins",
        action="store_true",
        default=False,
        help="List discoverable extensions with IDs, types and brief descriptions, then exit",
    )

    management.add_argument(
        "--plugin-help",
        metavar="ID_OR_PATH",
        help="Show an application or plugin's description and custom help, then exit",
    )

    management.add_argument(
        "--validate-plugin",
        action="append",
        default=[],
        type=str,
        help="Validate an installed plugin name or local plugin project path and exit",
    )

    resources.add_argument(
        "--template-dir",
        type=str,
        default=None,
        help="Path to the template directory"
    )

    resources.add_argument(
        "--template-overwrite",
        action="store_true",
        default=False,
        help="Overwrite existing templates in the workspace"
    )

    resources.add_argument(
        "--template-cfg-override",
        action="append",
        default=[],
        type=str,
        help="Override template configuration settings from yaml file (can be used multiple times)"
    )

    task.add_argument(
        "--output",
        type=str,
        default=None,
        help="Output directory name for verification results; defaults to the workflow 'output' declaration, or 'output'"
    )

    configuration.add_argument(
        "--override",
        action="append",
        type=get_override_dict,
        default=[],
        help="Override configuration settings in the format A.B.C=value (can be used multiple times)"
    )

    interface.add_argument(
        "--stream-output", "-s",
        action="store_true",
        default=False,
        help="Stream output to the console"
    )

    interface.add_argument(
        "--human", "-hm",
        action="store_true",
        default=False,
        help="Enable human input mode at the beginning of the run"
    )

    execution.add_argument(
        "--interaction-mode",  "-im",
        type=str,
        choices=["standard", "enhanced", "advanced"],
        default=None,
        help="Set the interaction mode: 'standard' (default), 'enhanced' (planning & memory), or 'advanced' (adaptive strategies)"
    )

    tools.add_argument(
        "--force-todo", "-fp",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable ToDo related tools and force attaching ToDo info at every tips and workflow tool calls"
    )

    tools.add_argument(
        "--use-todo-tools", "-utt",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable ToDo related tools"
    )

    management.add_argument(
        "--emulate-config",
        action="store_true",
        default=False,
        help="Traverse configured stages and run their checks"
    )

    tools.add_argument(
        "--use-skill",
        action=argparse.BooleanOptionalAction,
        default=argparse.SUPPRESS,
        help="Enable or disable skill support (enabled by default)"
    )

    tools.add_argument(
        "--extra-skill-path",
        type=str,
        default=None,
        help="Path to an additional skills directory. Requires skill support to be enabled."
    )

    execution.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Seed for random number generation"
    )

    interface.add_argument(
        "--tui",
        action="store_true",
        default=False,
        help="Enable TUI mode (Textual UI by default)"
    )

    if global_session:
        parser.set_defaults(web_console=None, web_terminal=None)
    else:
        interface.add_argument(
            "--web-console",
            type=str,
            nargs="?",
            const="",
            default=None,
            metavar="[host[:port]] [password]",
            help=(
                "Start browser-based terminal. "
                "Bare '--web-console' uses defaults (localhost:8000, no auth). "
                "Use '--web-console [host[:port]] [password]' to customize host/port "
                "and optionally enable HTTP Basic Auth. "
                "e.g. --web-console '0.0.0.0:8000 mysecret' "
                "NOTE: --web-console runs in standalone mode and does NOT provide "
                "local command-line interaction."
            )
        )

        interface.add_argument(
            "--web-terminal",
            type=str,
            nargs="?",
            const="",
            default=None,
            metavar="[host[:port]][ password]",
            help=(
                "Start Web Terminal server (terminal_api_start) at agent startup. "
                "Bare '--web-terminal' uses defaults (localhost:8000, no auth). "
                "Use '--web-terminal [host[:port]] [password]' to customize address "
                "and optionally enable HTTP Basic Auth. "
                "e.g. --web-terminal '0.0.0.0:8818 mysecret' "
                "Unlike --web-console, --web-terminal provides BOTH web-based terminal "
                "AND local command-line interaction simultaneously."
            )
        )

    execution.add_argument(
        "--sys-tips",
        type=str,
        default="",
        help="System tips to be used in the agent"
    )

    tools.add_argument(
        "--ex-tools", "-et",
        action='append', default=[], type=str,
        help="List of external tools to be used by the agent, supported multiple times. E.g., --ex-tools my_tools.MyCustomTool,my_tools.AnotherTool"
    )

    tools.add_argument(
        "--no-embed-tools",
        nargs="?",
        const=True,
        default=argparse.SUPPRESS,
        metavar="true_or_false",
        type=lambda x: x.lower() not in ("false", "0", "no"),
        help="Disable embedded tools in the agent. Bare '--no-embed-tools' (or '--no-embed-tools true') disables them; '--no-embed-tools false' keeps them enabled."
    )

    execution.add_argument(
        "--loop", "-l",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Start or disable the agent loop immediately"
    )

    execution.add_argument(
        "--loop-msg",
        type=str,
        default=None,
        help="Message to be sent to the agent at the start of the loop"
    )

    logging.add_argument(
        "--log",
        action="store_true",
        default=False,
        help="Enable logging"
    )

    logging.add_argument(
        "--log-file",
        type=str,
        default=None,
        help="Path to the log file"
    )

    logging.add_argument(
        "--msg-file",
        type=str,
        default=None,
        help="Path to the message file"
    )

    services.add_argument(
        "--mcp-server",
        action="store_true",
        default=None,
        help="Run the MCP server"
    )

    services.add_argument(
        "--mcp-server-no-file-tools",
        action="store_true",
        default=False,
        help="Run the MCP server without file operations tools"
    )

    services.add_argument(
        "--mcp-server-host",
        type=str,
        default=None,
        help="Host for the MCP server"
    )

    services.add_argument(
        "--mcp-server-port",
        type=int,
        default=None,
        help="Port for the MCP server. Use -1 to auto-select an available port."
    )

    stages.add_argument(
        "--force-stage-index",
        type=int,
        default=None,
        help="Reset progress from a zero-based stage. Required for a completed Super. Otherwise omit to resume saved progress."
    )

    resources.add_argument(
        "--no-write", "-nw",
        type=str,
        nargs="+",
        default=None,
        help="List of files or directories that cannot be written to during the run"
    )

    resources.add_argument(
        "--gen-instruct-file", "-gif",
        type=str,
        default="AGENTS.md",
        help="Generate instruction file at the specified workspace path. If the file exists, it will be overwritten. eg: --gen-instruct-file GEMINI.md"
    )

    resources.add_argument(
        "--guide-doc-path",
        action='append', default=[], type=str,
        help="Path to the custom guide_doc directory or file to append (can be used multiple times). If no path specified, the default guide_doc from the package will be used."
    )

    execution.add_argument("--agent-mode", choices=["single", "multi"], default=None,
                        help="Execute one workflow using a Single or a Super with Subs. Use ucagent global for orchestration.")
    task.add_argument("--source", help="DUT source directory for a new task")
    if global_session:
        parser.set_defaults(preview=False, internal_super=False, internal_switch_config=False)
    else:
        parser.add_argument("--internal-super", action="store_true", help=argparse.SUPPRESS)
        parser.add_argument("--internal-switch-config", action="store_true", help=argparse.SUPPRESS)
        task.add_argument("--preview", action="store_true", help="Print redacted workflow settings without allocating a task")
    execution.add_argument("--task-name", help="Append a custom name to a new Single or Super task directory")
    execution.add_argument("--prepare-options", type=parse_preparation_options,
                           help="Workflow preparation options as a JSON object for the new task")
    execution.add_argument("--max-subs", dest="max_parallel_subs", type=int, default=None,
                        help="Maximum concurrent Subs per Super (1..128)")
    execution.add_argument(
        "--backend",
        type=str,
        default=None,
        help="Specify the backend to use (overrides config file setting)"
    )

    tools.add_argument('--append-py-path', '-app', action='append', default=[], type=str,
                        help='Append additional Python paths or files for module loading (can be used multiple times)')

    stages.add_argument('--ref', action='append', default=[], type=str,
                        help='Reference files need to read on specified stages, format: [stage_index:]file_path1[,file_path2] (can be used multiple times)')

    stages.add_argument('--skip', action='append', default=[], type=int,
                        help='Skip the specified stage index (can be used multiple times)')

    stages.add_argument('--unskip', action='append', default=[], type=int,
                        help='Unskip the specified stage index (can be used multiple times)')

    execution.add_argument("--icmd", action="append", default=[], type=str,
                        help="Initial command(s) to run at the start of the agent (can be used multiple times)")

    master.add_argument(
        "--master",
        nargs="+",
        action="append",
        default=[],
        metavar="host[:port]",
        help=(
            "Connect this agent to a Master API server (can be used multiple times). "
            "Format: host[:port] [access_key]. "
            "E.g. --master 192.168.1.10:8800 --master 192.168.1.20:8800 secretkey"
        )
    )

    master.add_argument(
        "--client-id",
        type=str,
        default=None,
        help="Client identifier used when connecting to a master. Passed to connect_master_to --id."
    )

    services.add_argument(
        "--export-cmd-api",
        type=str,
        nargs="?",
        const="",
        default=None,
        metavar="[host[:port]][ password]",
        help=(
            "Start the CMD API server (ControlApiServer) as part of agent startup. "
            "Bare '--export-cmd-api' uses default host/port (127.0.0.1:8765). "
            "'--export-cmd-api host[:port]' binds to the given address. "
            "Append a password after a space to enable HTTP Basic Auth, "
            "e.g. --export-cmd-api '0.0.0.0:8765 mysecret'."
        )
    )

    stages.add_argument("--no-history", action="store_true", default=False,
                        help="Disable history loading from previous runs in the workspace")

    tools.add_argument("--enable-context-manage-tools", action="store_true", default=False,
                        help="Enable context management tools. This is useful when you run UCAgent in the API mode.")

    execution.add_argument("--exit-on-completion", "-eoc", action=argparse.BooleanOptionalAction, default=None,
                        help="Exit automatically after all tasks complete; --no-exit-on-completion keeps the session open.")


    management.add_argument(
        "--upgrade",
        nargs="?",
        const="",
        default=None,
        metavar="pip_extra_args",
        help="Upgrade UCAgent to the latest version from GitHub main branch. "
             "Optional value is passed as extra arguments to pip install (e.g. --upgrade '--index-url https://...'). "
             "workspace and dut positional args are not required when this flag is used."
    )

    if discovery:
        parser.add_argument("-h", "--help", action="store_true", dest="_help_requested")
    else:
        management.add_argument(
            "--version", action="version", version="UCAgent Version: " + __version__,
        )
        management.add_argument(
            "--check", action=CheckAction, help="Check current default configurations and exit",
        )
        management.add_argument(
            "--hook-message", type=str, default=None, action=HookMessageAction,
            help=("Hook continue | complete key for custom prompt processing (For Code Agent use)"
                  " Format: [config_file.yaml::]continue_prompt_key[|stop_prompt_key]"),
        )

    # Internal transport options remain hidden and colocated.
    parser.add_argument(
        "--meta",
        action="append",
        default=[],
        type=get_meta_pair,
        metavar="key=value",
        help=argparse.SUPPRESS,
    )

    if global_session:
        parser.set_defaults(web_console_session_host=None, web_console_session_port=None, web_console_capture_path="")
    else:
        parser.add_argument(
            "--web-console-session-host",
            type=str,
            default=None,
            help=argparse.SUPPRESS,
        )

        parser.add_argument(
            "--web-console-session-port",
            type=int,
            default=None,
            help=argparse.SUPPRESS,
        )

        parser.add_argument(
            "--web-console-capture-path",
            type=str,
            default="",
            help=argparse.SUPPRESS,
        )

    return parser


def management_arguments(arguments):
    """Recognize an explicit management flag using argparse's option boundaries."""
    probe = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    probe.add_argument("--as-master", nargs="?", const="")
    parsed, _ = probe.parse_known_args(arguments)
    if parsed.as_master is None:
        return None
    parser = build_management_parser()
    args = parser.parse_args(arguments)
    args.override = [item for group in args.override for item in (group if isinstance(group, list) else [group])]
    return args


def build_management_parser():
    """Expose the exact operator options to CLI help and documentation checks."""
    parser = argparse.ArgumentParser(prog="ucagent", allow_abbrev=False,
        description="Open the Web listener and control console of a workspace Master.")
    parser.add_argument("workspace", nargs="?", help="Management root (default ./workspace)")
    parser.add_argument("--as-master", nargs="?", const="", required=True, metavar="HOST[:PORT]")
    parser.add_argument("--as-master-key", default="", help="Worker registration key")
    parser.add_argument("--as-master-password", default="", help="Dashboard authentication password")
    parser.add_argument("--export-cmd-api", nargs="?", const="", metavar="ADDRESS")
    parser.add_argument("--web-terminal", nargs="?", const="", metavar="ADDRESS")
    parser.add_argument("--tui", action="store_true", help="Open the management TUI")
    parser.add_argument("--backend", help="Default backend for child tasks")
    parser.add_argument("--config", help="Configuration file")
    parser.add_argument("--override", type=get_override_dict, action="append", default=[])
    parser.add_argument("--log", action="store_true")
    parser.add_argument("--log-file")
    parser.add_argument("--msg-file")
    parser.set_defaults(subcommand="master")
    return parser


def get_args(argv=None) -> argparse.Namespace:
    """Parse supplied arguments, preserving explicit flags and override order."""
    from ucagent.core.plugins import PluginError, available_plugin_names, load_plugin
    arguments = list(sys.argv[1:] if argv is None else argv)
    global_session = arguments[:1] == ["global"]
    if global_session:
        arguments = arguments[1:]
    # Optional app names share the first positional slot with workspace paths.
    # Ask argparse for the leading positional and preserve the full task parser
    # when an option or the end-of-options marker comes first.
    selector = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    selector.add_argument("arguments", nargs=argparse.REMAINDER)
    parsed, leading_options = selector.parse_known_args(arguments)
    name, *remaining = parsed.arguments or [""]
    if not global_session and not leading_options and name == "resume":
        from .resume import resume_arguments
        return argparse.Namespace(subcommand="resume", **resume_arguments(remaining))
    if not global_session and not leading_options and name in {"attach", "clean-workspace", "tasks", "pause", "continue", "stop", "cancel", "delete"}:
        from .attach import add_attach_arguments

        commands = argparse.ArgumentParser(prog="ucagent")
        subparsers = commands.add_subparsers(dest="subcommand", required=True)
        add_attach_arguments(subparsers.add_parser("attach", description="Open a running workspace or its saved execution in the TUI", allow_abbrev=False))
        clean = subparsers.add_parser("clean-workspace", description="Delete one stopped workspace, including its inputs and history", allow_abbrev=False)
        clean.add_argument("--workspace", default="workspace", help="Workspace directory to delete (default: ./workspace)")
        for action, purpose in (
                ("tasks", "List managed tasks"), ("pause", "Pause the current execution"),
                ("continue", "Continue a live execution"), ("stop", "Stop and keep the task"),
                ("cancel", "Withdraw a queued submission"), ("delete", "Permanently delete a stopped task and its files")):
            command = subparsers.add_parser(action, description=purpose, allow_abbrev=False)
            command.add_argument("root", help="Management root")
            if action != "tasks":
                command.add_argument("task", help="Task ID such as task-1")
            if action == "delete":
                command.add_argument("--yes", action="store_true", help="Confirm permanent deletion without prompting")
        args = commands.parse_args(arguments)
        if args.subcommand == "attach" and args.sub and not args.agent:
            commands.error("--sub requires --agent")
        return args

    if not global_session:
        management = management_arguments(arguments)
        if management is not None:
            return management
    parser = build_argument_parser(global_session=global_session)
    application = None
    if not leading_options and re.fullmatch(r"[a-zA-Z0-9]+(?:[._-][a-zA-Z0-9]+)*(?::[a-zA-Z0-9]+(?:[._-][a-zA-Z0-9]+)*)?", name):
        candidate = name.split(":", 1)[0].casefold()
        known = candidate in available_plugin_names(include_bundled=True)
        try:
            probe, _ = build_argument_parser(discovery=True).parse_known_args(remaining)
        except argparse.ArgumentError as error:
            parser.error(str(error))
        if known or probe.dut is not None or probe._help_requested:
            paths = discovery_search_paths(probe)
            discovered = known or candidate in available_plugin_names(paths)
            if discovered:
                if probe.append_py_path:
                    from ucagent.util.functions import append_python_path
                    append_python_path(probe.append_py_path)
                try:
                    loaded = load_plugin(candidate, search_paths=paths, check_dependencies=False)
                except PluginError as error:
                    parser.error(str(error))
                if loaded is not None and loaded.plugin.kind == "application":
                    application = name.casefold()
                    parser = build_argument_parser(f"ucagent {application}", application=loaded.plugin, global_session=global_session)
    task_arguments = remaining if application else arguments
    probe, _ = build_argument_parser(discovery=True).parse_known_args(task_arguments)
    help_applications = ([application] if application else []) + (probe.applications or [])
    if probe._help_requested and help_applications:
        from ucagent.core.plugins import resolve_application_selection
        try:
            _, selected = resolve_application_selection(help_applications,
                search_paths=discovery_search_paths(probe), check_dependencies=False)
        except PluginError as error:
            parser.error(str(error))
        parser = build_argument_parser(f"ucagent {application}" if application else "ucagent",
                                       application=selected[0].plugin, global_session=global_session)
    args = parser.parse_args(task_arguments)
    if application:
        args.applications = [application, *(args.applications or [])]
    args.global_session = global_session
    args._application_prefix = application
    args._task_arguments = task_arguments
    args._no_embed_tools_explicit = hasattr(args, "no_embed_tools")
    if not args._no_embed_tools_explicit:
        args.no_embed_tools = None
    args._use_skill_explicit = hasattr(args, "use_skill")
    if not args._use_skill_explicit:
        args.use_skill = True
    merged_override = []
    for override in args.override or []:
        if isinstance(override, list):
            merged_override.extend(override)
        else:
            merged_override.append(override)
    args.override = merged_override
    args.meta = get_meta_dict(args.meta)
    return args
