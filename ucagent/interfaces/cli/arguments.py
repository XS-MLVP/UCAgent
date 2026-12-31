"""Parse applications, subcommands and grouped task options."""

import argparse
import ast
import io
import json
import tokenize
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Union

from ucagent.core.task.contracts import MAX_PARALLEL_SUBS
from ucagent.core.task.launch import DEFAULT_MASTER_PORT
from ucagent.interfaces.cli.actions import discovery_search_paths, plugin_help_text
from ucagent.util.workspace_archive import is_workspace_archive_source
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
    # Split PATH=VALUE pairs only at commas outside literals and containers.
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
            value = {"true": True, "false": False, "null": None}.get(value, value)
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


# The same paired preferences appear in several command grammars.
_PREFERENCES = {
    "skills": "skills",
    "loop": "automatic execution",
    "exit-on-completion": "exit on completion",
    "stream": "streaming model output",
    "context-tools": "context management tools",
    "force-todo": "required TODOs for Single",
    "todo-tools": "TODO tools for Single",
    "cmd-api": "the HTTP command API",
    "web-terminal": "the browser terminal",
    "log": "logging",
}


class PreferenceHelp(argparse.RawDescriptionHelpFormatter):
    """Combine visible switch pairs for display without changing the parser's actions."""

    def __init__(self, prog):
        """Leave room for the longest paired option at standard terminal widths."""
        super().__init__(prog, max_help_position=30)

    def add_arguments(self, actions):
        """Keep one-sided options literal when a command permits only one direction."""
        visible = {flag for action in actions if action.help != argparse.SUPPRESS
                   for flag in action.option_strings}
        pairs = {name for name in _PREFERENCES if {"--" + name, "--no-" + name} <= visible}
        for action in actions:
            flag = action.option_strings[0] if action.option_strings else ""
            if flag.startswith("--no-") and flag[5:] in pairs:
                continue
            name = flag.removeprefix("--")
            if name in pairs:
                action = argparse.Action([f"--[no-]{name}"], action.dest, nargs=0,
                                         help=f"Enable or disable {_PREFERENCES[name]}")
            self.add_argument(action)


def switch(parser, name, dest=None, *, default=None, disable_only=False):
    """Omission inherits a preference. The two explicit values are mutually exclusive."""
    dest = dest or name.replace("-", "_")
    group = parser.add_mutually_exclusive_group()
    for prefix, action, verb in (("", "store_true", "Enable"), ("no-", "store_false", "Disable")):
        if disable_only and not prefix:
            continue
        group.add_argument("--" + prefix + name, dest=dest, action=action, default=default,
                           help=f"{verb} {_PREFERENCES[name]}")


class Scalar(argparse.Action):
    """Track explicitly assigned values independently from parser defaults."""

    def __call__(self, parser, namespace, values, option_string=None):
        seen = vars(namespace).setdefault("_assigned", {})
        if self.dest in seen and seen[self.dest] != values:
            raise argparse.ArgumentError(self, "conflicting values for the same option")
        seen[self.dest] = values
        setattr(namespace, self.dest, values)


class CommandParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.register("action", None, Scalar)

    def _parse_optional(self, arg_string):
        # Short help is a complete option, never the first letter of a flag group.
        if arg_string.startswith("-h") and arg_string != "-h":
            self.error(f"unrecognized argument: {arg_string}")
        return super()._parse_optional(arg_string)

    def parse_known_args(self, args=None, namespace=None):
        parsed, remaining = super().parse_known_args(args, namespace)
        vars(parsed).pop("_assigned", None)
        return parsed, remaining


def address(value):
    host, sep, port = value.rpartition(":")
    if (not sep or not host or any(c.isspace() for c in host) or not port.isdecimal()
            or not 0 <= int(port) <= 65535):
        raise argparse.ArgumentTypeError("expected HOST:PORT with a port in 0..65535")
    return value


_COMMANDS = {
    "Launch": {
        "run SOURCE": "Run a workflow from a DUT directory or archive.",
        "plan SOURCE": "Preview a workflow as JSON without starting it or allocating a task.",
        "global": "Open a Global session and optionally submit an initial workflow.",
        "desktop [ARGS...]": "Open the current project with this UCAgent environment. Use --connect for a running Global.",
        "master [ROOT]": "Open the Web Master and management console.",
    },
    "Manage tasks": {
        "tasks": "List task IDs, current executions, status and available actions.",
        "attach TASK": "Open the task TUI. q goes up one page or returns from a live root to Console.",
        "pause TASK": "Pause a running task.",
        "continue TASK": "Continue a paused task.",
        "stop TASK": "Stop the current execution and keep its workspace.",
        "cancel TASK": "Cancel pending work for a task.",
        "resume TASK": "Restart a recorded Single or Super execution.",
        "delete TASK": "Permanently delete a task, its workspace, logs and history.",
        "clean-workspace PATH": "Remove a workspace after checking its ownership and activity.",
    },
    "Configure and inspect": {
        "config ACTION": "Create, inspect, validate or test a configuration.",
        "apps": "List available workflow applications.",
        "plugins": "List applications and ordinary plugins.",
        "plugin ACTION ID": "Show a plugin's help or validate its dependencies.",
        "doctor": "Check the installation, settings files and packaged assets.",
        "upgrade": "Upgrade from the main branch using the current Python interpreter.",
        "hook message KEY": "Print a hook message for the current workspace state.",
    },
}
_DESCRIPTIONS = {syntax.split()[0]: desc for group in _COMMANDS.values() for syntax, desc in group.items()}
_ROOT_HELP = "Management root (default ./workspace)"
_PREFERENCE_HELP = "For --[no-]NAME, use --NAME to enable or --no-NAME to disable. Omit both to inherit."


def _command_summary():
    """List the public command syntax and purpose by group."""
    sections = []
    for title, commands in _COMMANDS.items():
        lines = [f"  {syntax:<21} {text}" for syntax, text in commands.items()]
        sections.append("\n".join([title, *lines]))
    return "\n\n".join([*sections, "Use ucagent COMMAND --help for details."])


def _examples(*commands):
    """Keep each shell example on its own copyable line."""
    return "Examples:\n" + "\n".join(f"  ucagent {command}" for command in commands)


def _override(parser, *, visible=True, **kwargs):
    description = "Set a dotted configuration path for this request (repeatable)"
    parser.add_argument("--override", type=get_override_dict, action="append", metavar="PATH=VALUE",
                        help=description if visible else argparse.SUPPRESS, **kwargs)


def _python_path(parser):
    parser.add_argument("--append-py-path", action="append", default=[], metavar="DIR", type=str,
                        help="Extend the Python import path (repeatable)")


def _configuration(parser, *, visible=True):
    parser.add_argument("--config", metavar="FILE",
                        help="Select a file in place of ./config.yaml" if visible else argparse.SUPPRESS)
    _override(parser, default=[], visible=visible)


def _interface(parser, *, master=False, global_session=False):
    group = parser.add_argument_group("Interface and services")
    choices = ["none", "console", "tui"]
    if master:
        description = "tui opens the dashboard. q returns to Console. q in the launching Console closes the listeners."
    elif global_session:
        description = "tui opens the task tree. q returns to Console. q in the launching Console stops Global."
    else:
        choices.append("web")
        description = ("tui opens the task screen. web opens a browser terminal. q returns from the root TUI "
                       "to Console. In Console, q disconnects and stop ends the task.")
    group.add_argument("--ui", choices=choices,
                       help="none skips local input. console opens a prompt. " + description)
    switch(group, "cmd-api")
    group.add_argument("--cmd-listen", type=address, metavar="HOST:PORT", help="Bind the enabled command API")
    group.add_argument("--cmd-password-file", type=Path, metavar="FILE", help="Read the command API password")
    # Global may explicitly turn off an inherited browser terminal.
    switch(group, "web-terminal", "terminal_enabled", disable_only=global_session)
    if global_session:
        group.set_defaults(terminal_listen=None, terminal_password_file=None,
                           web_listen=None, web_password_file=None)
    else:
        group.add_argument("--terminal-listen", type=address, metavar="HOST:PORT",
                           help="Bind the enabled Web Terminal")
        group.add_argument("--terminal-password-file", type=Path, metavar="FILE",
                           help="Read the Web Terminal password")
        if not master:
            group.add_argument("--web-listen", type=address, metavar="HOST:PORT",
                               help="Bind the Web Console (--ui web)")
            group.add_argument("--web-password-file", type=Path, metavar="FILE",
                               help="Read the Web Console password (--ui web)")
    switch(group, "log")
    group.add_argument("--log-file", metavar="FILE", help="Write the system log to FILE")
    group.add_argument("--msg-file", metavar="FILE", help="Write the message log to FILE")


def build_argument_parser(prog="ucagent run", *, discovery=False, global_session=False, application=None):
    """Build the task grammar, also used to validate supplemental Web arguments."""
    command = "global" if global_session else "plan" if prog == "ucagent plan" else "run"
    usage = ("%(prog)s [--root DIR] [--start SOURCE] [--message TEXT] [options]" if global_session
             else "%(prog)s SOURCE [options]")
    if prog == "ucagent resume":
        usage = "%(prog)s --path TASK_DIR [options]"
    elif command == "plan":
        usage = "%(prog)s (SOURCE | --path TASK_DIR) [options]"
    examples = {
        "run": ("run Adder", "run Adder --ui tui --no-skills"),
        "plan": ("plan Adder", "plan Adder --multi --max-subs 2"),
        "global": ("global", 'global --message "List tasks" --once'),
    }
    description = [_DESCRIPTIONS[command], _PREFERENCE_HELP]
    if global_session:
        description.extend(["With --start, mode, skills and workflow inputs apply to the initial task only.",
                            "Single-specific options require --start SOURCE --single.",
                            "Use --once without a UI, startup commands or a completion policy."])
    else:
        description.append("New tasks default to Single, toffee-ut:ut and Skills enabled.")
    if prog == "ucagent resume":
        description = ["Restart a stopped task in its numbered directory under Master.", _PREFERENCE_HELP]
        examples["run"] = ("resume --path workspace/task-1@Adder@toffee-ut@ut --ui tui",)
    elif command == "run":
        description.append("For a local or HTTP(S) .tar.gz archive, use --dut NAME and omit --root.")
    p = CommandParser(prog=prog, usage=usage, description="\n".join(description),
        allow_abbrev=False, add_help=not discovery, exit_on_error=not discovery,
        epilog=plugin_help_text(application) if application else _examples(*examples[command]),
        formatter_class=PreferenceHelp)
    task = p.add_argument_group("Workflow and inputs")
    if global_session:
        task.add_argument("--start", dest="source", metavar="SOURCE",
                          help="Submit a directory as the initial task (default Multi)")
        task.add_argument("--once", action="store_true",
                          help="Exit after one message or submission (requires --message or --start)")
        task.add_argument("--message", dest="loop_msg", metavar="TEXT",
                          help="Send a Global message or guide the initial task")
    else:
        task.add_argument("source", nargs="?", metavar="SOURCE",
                          help="DUT directory" if command == "plan" else "DUT directory, .tar.gz file or archive URL")
        if command == "plan" or prog == "ucagent resume":
            task.add_argument("--path", dest="task_path", metavar="PATH",
                              help="Select an existing numbered task directory")
        else:
            p.set_defaults(task_path=None)
        task.add_argument("--loop-msg", metavar="TEXT", help="Supply the initial workflow instruction")
        p.set_defaults(once=False)
    task.add_argument("--root", metavar="DIR", help=_ROOT_HELP)
    task.add_argument("--dut", metavar="NAME", help="DUT name (default input directory name)")
    task.add_argument("--app", dest="applications", action="append", metavar="ID[:FLOW]",
                      help="Select an application (repeatable, specify one flow with multiple apps)")
    task.add_argument("--plugin", action="append", metavar="ID", help="Load an ordinary extension (repeatable)")
    task.add_argument("--name", dest="task_name", metavar="NAME", help="Label the workflow task")
    task.add_argument("--prepare", dest="prepare_options", type=parse_preparation_options, metavar="JSON",
                      help="Supply workflow preparation options as a JSON object")
    task.add_argument("--output", metavar="DIR", help="Override the workflow output directory")
    if command == "run" and prog != "ucagent resume":
        task.add_argument("--extract-dir", dest="workspace_base", metavar="DIR",
                          help="Base directory for .tar.gz extraction")
    else:
        task.set_defaults(workspace_base=None)
    _configuration(task)
    mode = task.add_mutually_exclusive_group()
    mode.add_argument("--single", dest="agent_mode", action="store_const", const="single",
                      help="Use one Single agent")
    mode.add_argument("--multi", dest="agent_mode", action="store_const", const="multi",
                      help="Use a Super with Sub agents")
    execution = p.add_argument_group("Execution and tools")
    for name, dest in (("skills", "use_skill"), ("loop", None), ("exit-on-completion", None),
                       ("stream", "stream_output"), ("context-tools", "enable_context_manage_tools")):
        switch(execution, name, dest)
    switch(execution, "force-todo")
    switch(execution, "todo-tools", "use_todo_tools")
    execution.add_argument("--skill-path", dest="extra_skill_path", metavar="DIR",
                           help="Add a directory of Skills when enabled")
    execution.add_argument("--embed-tools", choices=("auto", "on", "off"),
                           help="Select embedding tools by role and backend or force on/off")
    execution.add_argument("--max-subs", dest="max_parallel_subs", type=int, metavar="N",
                           help=f"Limit concurrent Subs (Multi only, 1..{MAX_PARALLEL_SUBS})")
    execution.add_argument("--backend", metavar="NAME",
                           help="Select the Global backend" if global_session else "Select the Single or Super backend")
    execution.add_argument("--model", metavar="NAME", help="Set the current role's model connection")
    execution.add_argument("--interaction-mode", choices=("standard", "enhanced", "advanced"),
                           help="Choose the Single interaction strategy")
    execution.add_argument("--seed", type=int, metavar="N", help="Set the random seed")
    if global_session:
        # Global has no stages. Initial tasks receive only explicitly forwarded options.
        p.set_defaults(sys_tips="", force_stage_index=None, template_dir=None, template_cfg_override=[],
                       ref=[], skip=[], unskip=[], ex_tools=[])
    else:
        execution.add_argument("--sys-tips", default="", metavar="TEXT", help="Set the Single or Super task prompt")
        execution.add_argument("--from-stage", dest="force_stage_index", type=int, metavar="N",
                               help="Start at stage N (zero-based)")
        execution.add_argument("--template-dir", metavar="DIR", help="Use a custom task template directory")
        execution.add_argument("--template-values", dest="template_cfg_override", action="append",
                               default=[], metavar="FILE", type=str, help="Read template values from YAML (repeatable)")
        execution.add_argument("--ex-tools", action="append", default=[], metavar="TOOLS", type=str,
                               help="Load comma-separated extra tools (repeatable)")
        execution.add_argument("--ref", action="append", default=[], metavar="[N:]FILES", type=str,
                               help="Add comma-separated references (stage 0 by default, -1 for all) (repeatable)")
        for name, purpose in (("skip", "Skip zero-based stage N"), ("unskip", "Enable skipped stage N")):
            execution.add_argument("--" + name, action="append", default=[], metavar="N", type=int,
                                   help=purpose + " (repeatable)")
    execution.add_argument("--gen-instruct-file", metavar="FILE", help="Generate a workspace instruction file")
    _python_path(execution)
    for name, value, purpose in (
        ("guide-doc-path", "PATH", "Add workflow guidance"),
        ("icmd", "COMMAND", "Run a startup command in argument order"),
        ("protect", "PATH", "Protect a workspace path against writes"),
    ):
        execution.add_argument("--" + name, action="append", default=[], metavar=value,
            dest="no_write" if name == "protect" else name.replace("-", "_"),
            type=str, help=purpose + " (repeatable)")
    _interface(p, global_session=global_session)
    network = p.add_argument_group("MCP and Master connections")
    network.add_argument("--mcp", choices=("full", "restricted", "off"),
                         help="Expose configured tools, exclude file tools, or disable MCP")
    network.add_argument("--mcp-host", dest="mcp_server_host", metavar="HOST", help="Set the MCP bind host")
    network.add_argument("--mcp-port", dest="mcp_server_port", type=int, metavar="PORT",
                         help="Set the MCP port (-1 for automatic allocation)")
    network.add_argument("--connect-master", dest="master", action="append", nargs=1, default=[], metavar="HOST[:PORT]",
                         help="Register with a Master (repeatable)")
    network.add_argument("--connect-key-file", type=Path, action="append", default=[], metavar="FILE",
                         help="Read one key per --connect-master in the same order")
    network.add_argument("--client-id", metavar="ID", help="Set the client ID for registration")
    p.add_argument("--meta", action="append", type=get_meta_pair, help=argparse.SUPPRESS)
    # Only workflow workers can receive a private grant or a Web Console session.
    if global_session:
        p.set_defaults(internal_super=False, internal_switch_config=False,
                       web_console_session_host=None, web_console_session_port=None, web_console_capture_path=None)
    else:
        for name in ("internal-super", "internal-switch-config"):
            p.add_argument("--" + name, action="store_true", help=argparse.SUPPRESS)
        for name in ("host", "port"):
            p.add_argument("--web-console-session-" + name, type=int if name == "port" else str, help=argparse.SUPPRESS)
        p.add_argument("--web-console-capture-path", help=argparse.SUPPRESS)
    return p


def build_management_parser():
    """Describe Master startup with the default root or an explicit listener."""
    p = CommandParser(prog="ucagent master", usage="%(prog)s [ROOT] [options]", allow_abbrev=False,
                      description=_DESCRIPTIONS["master"] + "\n" + _PREFERENCE_HELP,
                      formatter_class=PreferenceHelp,
                      epilog=_examples("master", "master ./workspace --listen 127.0.0.1:0"))
    p.add_argument("workspace", nargs="?", default="workspace", metavar="ROOT", help=_ROOT_HELP)
    p.add_argument("--listen", type=address, metavar="HOST:PORT",
                   help=f"Bind Master (default 127.0.0.1:{DEFAULT_MASTER_PORT}, port 0 for automatic allocation)")
    p.add_argument("--key-file", type=Path, metavar="FILE", help="Read the client registration key")
    p.add_argument("--password-file", type=Path, metavar="FILE", help="Read the Web dashboard password")
    p.add_argument("--default-backend", dest="backend", metavar="NAME",
                   help="Set the default backend for managed tasks")
    _configuration(p)
    _interface(p, master=True)
    return p


def _normalize(args):
    from ucagent.core.configuration.resolver import check_conflicts
    args.override = [item for value in args.override for item in (value if isinstance(value, list) else [value])]
    if any(key == "agent_run" or key.startswith("agent_run.") for item in args.override for key in item):
        raise ValueError("agent_run is reserved for internal launches. Select the workflow with --single or --multi.")
    check_conflicts(args.override)
    if args.config:
        args.config = str(Path(args.config).expanduser().resolve())
    return args


def get_args(argv=None):
    """Dispatch by command. Only explicit application help needs plugin discovery."""
    words = list(sys.argv[1:] if argv is None else argv)
    top = CommandParser(prog="ucagent", allow_abbrev=False, usage="ucagent COMMAND [options]",
        description=_command_summary() if words else "Use ucagent --help to list all commands.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=_examples("run Adder --ui tui", "plan Adder", "global", "master", "tasks", "apps", "config init"))
    top.add_argument("--version", action="version", version=__version__,
                     help="Print the installed version and exit")
    if not words or words[0].startswith("-"):
        top.parse_args(words or ["-h"])
    cmd, *rest = words
    if cmd == "resume" and not any(word.partition("=")[0] == "--path" for word in rest):
        from .resume import resume_arguments
        return argparse.Namespace(subcommand=cmd, **resume_arguments(rest))
    p = CommandParser(prog="ucagent " + cmd, allow_abbrev=False, description=_DESCRIPTIONS.get(cmd))
    p.set_defaults(subcommand=cmd)
    if cmd in ("tasks", "pause", "continue", "stop", "cancel", "delete", "attach", "clean-workspace"):
        if cmd == "clean-workspace":
            p.add_argument("workspace", metavar="PATH", help="Workspace directory to remove")
        else:
            p.add_argument("--root", metavar="DIR", help=_ROOT_HELP)
            if cmd == "attach":
                from .attach import add_attach_arguments
                add_attach_arguments(p)
            elif cmd != "tasks":
                p.add_argument("task", metavar="TASK", help="Task ID from ucagent tasks (for example task-1)")
            if cmd == "delete":
                p.add_argument("--yes", action="store_true",
                               help="Skip interactive confirmation of permanent deletion")
        a = p.parse_args(rest)
        if cmd == "attach":
            if a.root and a.path:
                p.error("--root cannot be combined with --path")
            a.workspace = a.path or a.root or "workspace"
        elif cmd != "clean-workspace":
            a.root = a.root or "workspace"
        return a
    if cmd == "master":
        a = _normalize(build_management_parser().parse_args(rest))
        a.subcommand = cmd
        return a
    test = cmd == "config" and rest[:1] == ["test"]
    if cmd in ("run", "resume", "plan", "global") or test:
        global_session = cmd == "global"
        p = build_argument_parser("ucagent " + cmd, global_session=global_session)
        if test:
            test_parser = CommandParser(prog="ucagent config test", allow_abbrev=False,
                                        description="Exercise enabled stages in a temporary workspace. "
                                                    "Entry commands and checkers run, so use trusted configurations. "
                                                    "Run Check once per initialized stage. Blocked or incomplete checks exit nonzero.")
            test_parser.add_argument("file", metavar="FILE", help="Configuration file to exercise")
            _python_path(test_parser)
            _override(test_parser, default=[])
            opts = test_parser.parse_args(rest[1:])
            a = p.parse_args([])
            a.config, a.override, a.append_py_path = opts.file, opts.override, opts.append_py_path
        else:
            if ("--help" in rest or "-h" in rest) and any(x == "--app" or x.startswith("--app=") for x in rest):
                from ucagent.core.plugins import resolve_application_selection
                probe, _ = build_argument_parser(discovery=True, global_session=global_session).parse_known_args(rest)
                probe.workspace = probe.root
                _, selected = resolve_application_selection(probe.applications,
                    search_paths=discovery_search_paths(probe), check_dependencies=False)
                if selected:
                    p.epilog = plugin_help_text(selected[0].plugin) or p.epilog
            a = p.parse_args(rest)
        path = getattr(a, "task_path", None)
        if path:
            if a.source or a.root or words[0] not in ("resume", "plan"):
                p.error("use resume --path TASK_DIR or plan --path TASK_DIR without SOURCE or --root")
        if not (test or global_session or a.source or path):
            p.error("SOURCE is required")
        if global_session and not a.source and any(x is not None for x in (
                a.agent_mode, a.dut, a.applications, a.plugin, a.task_name, a.prepare_options, a.max_parallel_subs,
                a.output, a.use_skill, a.extra_skill_path)):
            p.error("initial task options require --start SOURCE")
        if a.once and not (a.source or a.loop_msg):
            p.error("--once requires --message or --start")
        location = a.source or ""
        archive = is_workspace_archive_source(location)
        if not archive and location.startswith(("http://", "https://")):
            p.error("remote workspaces must be .tar.gz archives")
        if a.workspace_base is not None and not archive:
            p.error("--extract-dir requires a .tar.gz workspace archive")
        if a.source and not a.dut:
            if archive:
                p.error("archive inputs require --dut NAME")
            a.dut = Path(a.source).expanduser().resolve().name
        a.workspace = path or a.root or "workspace"
        if a.source and archive:
            if global_session or cmd == "plan" or a.root:
                p.error("archives require run SOURCE --dut NAME without --root")
        a.subcommand, a.global_session, a.preview, a.emulate_config = ("run" if cmd == "resume" else cmd), global_session, cmd == "plan", test
        if a.connect_key_file and len(a.connect_key_file) != len(a.master):
            p.error("Provide one --connect-key-file per --connect-master, or omit key files")
        a._task_arguments = words
        a.meta = get_meta_dict(a.meta)
        return _normalize(a)
    if cmd in ("doctor", "upgrade", "hook", "plugin", "apps", "plugins", "config"):
        p.set_defaults(list_apps=cmd == "apps", list_plugins=cmd == "plugins", plugin_help=None,
                       validate_plugin=None, workspace=None, dut=None, output=None, append_py_path=[])
        if cmd == "hook":
            p.add_argument("action", choices=["message"], help="Read progress and emit the matching prompt")
            p.add_argument("key", metavar="KEY", help="Use '[FILE::]CONTINUE_KEY[|STOP_KEY]'")
        if cmd == "upgrade":
            p.add_argument("--pip-args", dest="upgrade", default="", metavar="ARGS",
                           help="Pass extra arguments to pip install")
        if cmd == "plugin":
            p.add_argument("action", choices=["show", "validate"],
                           help="Show plugin help or check the plugin and its dependencies")
            p.add_argument("selector", metavar="ID", help="Plugin ID or local plugin path")
        if cmd == "config":
            p.formatter_class = argparse.RawDescriptionHelpFormatter
            p.description = """Manage project settings. Source and installed commands use ./config.yaml.

  init [FILE]      Create an example file without replacing an existing file.
  show [PATH]      Print public effective values as JSON.
  explain [PATH]   Include sources and role inheritance for public values.
  validate [FILE]  Check configuration without launching a task.
  test FILE        Exercise a temporary task. See ucagent config test --help."""
            p.epilog = _examples("config init", "config explain skill.enabled --role single")
            p.add_argument("action", choices=["init", "show", "explain", "validate", "test"],
                           help="Choose a configuration operation")
            p.add_argument("path", nargs="?", metavar="PATH",
                           help="File name or dotted field path, depending on the operation")
            p.add_argument("--role", choices=["single", "global", "super", "sub"],
                           help="Inspect the effective settings for this role")
            p.add_argument("--app", dest="applications", action="append", metavar="ID[:FLOW]",
                           help="Choose a workflow baseline (repeatable)")
            p.add_argument("--root", default="workspace", metavar="DIR", help=_ROOT_HELP)
        _configuration(p, visible=cmd in ("apps", "plugins", "plugin", "config"))
        a = p.parse_args(rest)
        if cmd == "plugin":
            if a.action == "show":
                a.plugin_help = a.selector
            else:
                a.validate_plugin = [a.selector]
        return _normalize(a)
    top.error(f"unknown command {cmd!r}")
