"""Command-line entry point for the UVM environment generator."""

from argparse import ArgumentParser
from dataclasses import asdict
import json
from pathlib import Path

from .testbench import (
    check_testbench, configure_agent, configure_coverage, configure_tests, generate_tb, init_testbench,
    refresh_testbench_preview, list_testbench_sources,
)
from .agent import configure_sequence, generate_agent, init_agent
from .agent._preview import validate_agent_preview
from .agent._validation import check_agent


def _add_render_command(commands, name, help_text, generate, *, input_label):
    command = commands.add_parser(name, help=help_text, description=help_text)
    command.add_argument("description", type=Path, help=input_label)
    command.add_argument("-o", "--output", type=Path, help="Output directory")
    command.set_defaults(generate=generate)
    return command


def _build_parser() -> ArgumentParser:
    parser = ArgumentParser(
        prog="ucuvmgen",
        description="Generate UVM verification environments from structured descriptions.",
    )
    groups = parser.add_subparsers(required=True)
    help_command = groups.add_parser("help", help="Show the generator command overview")
    help_command.set_defaults(show_help=True)

    agent_group = groups.add_parser("agent", help="Configure, generate, or check a reusable Agent")
    agent_actions = agent_group.add_subparsers(required=True)
    agent_init = agent_actions.add_parser("init", help="Create an editable Agent scaffold")
    agent_init.add_argument("name", help="Agent name")
    agent_init.add_argument("-o", "--output", type=Path, help="Agent output directory (default: <name>_agent)")
    agent_init.add_argument("--response", action="store_true", help="Generate a separate response transaction")
    agent_init.add_argument("--sequence", dest="sequences", action="append",
                          help="Add a flat sequence scaffold for this operation (repeatable)")
    agent_init.set_defaults(generate=init_agent)
    _add_render_command(agent_actions, "generate", "Generate an Agent from its YAML and fills",
                        generate_agent, input_label="agent.yaml")
    agent_check = agent_actions.add_parser(
        "check",
        help="Check a standalone Agent and its SystemVerilog fills",
        description="Validate the Agent description, required fills, driven interface signals, and generated "
                    "SystemVerilog syntax and compare the preview. Print a JSON report. Exit with status 1 on errors.",
    )
    agent_check.add_argument("description", type=Path, help="agent.yaml")
    agent_check.set_defaults(check_command=_check_agent_command)

    sequence = agent_actions.add_parser("sequence", help="Change an Agent sequence and refresh the preview/ sources")
    sequence.add_argument("description", type=Path, help="agent.yaml")
    sequence.add_argument("operation", help="Sequence operation name")
    sequence_actions = sequence.add_mutually_exclusive_group(required=True)
    sequence_actions.add_argument("-a", "--add", dest="action", action="store_const", const="add",
                                  help="Register a sequence and create its fill")
    sequence_actions.add_argument("-d", "--delete", dest="action", action="store_const", const="remove",
                                  help="Unregister a sequence and keep its fill")
    sequence.set_defaults(generate=configure_sequence)

    tb = groups.add_parser("testbench", help="Configure, generate, or check a testbench")
    tb_actions = tb.add_subparsers(required=True)
    tb_init = tb_actions.add_parser("init", help="Create testbench.yaml, shared fills, and preview/ sources")
    tb_init.add_argument("name", help="Verification project name")
    tb_init.add_argument("-o", "--output", type=Path, help="Project directory (default: <name>_dv)")
    tb_init.set_defaults(generate=init_testbench)
    preview = tb_actions.add_parser(
        "preview",
        help="Refresh the wired testbench and local Agent previews",
        description="Regenerate preview/ sources from the current DUT wiring, Agent descriptions, and test plan.",
    )
    preview.add_argument("description", type=Path, help="testbench.yaml")
    preview.add_argument("--testplan", required=True, type=Path, help="Test plan YAML path")
    preview.set_defaults(generate=refresh_testbench_preview)

    tb_generate = _add_render_command(tb_actions, "generate", "Generate the complete testbench and tests",
                                      generate_tb, input_label="testbench.yaml")
    tb_generate.add_argument("--testplan", type=Path, help="Read plan descriptions and validate registrations against this file")

    sources = tb_actions.add_parser("sources", help="Index the generated sources on demand and print JSON")
    sources.add_argument("description", type=Path, help="testbench.yaml")
    sources.add_argument("-o", "--output", type=Path, help="Generated directory (default: tb/)")
    sources.add_argument("--testplan", type=Path, help="Report planned cases and groups missing from the index")
    sources.set_defaults(query=list_testbench_sources)

    check = tb_actions.add_parser(
        "check",
        help="Check the testbench configuration and report diagnostics",
        description="Check the skeleton, Agent references, RTL file list, DUT mappings, preview, and SystemVerilog syntax. "
                    "Print a JSON report with issues and pending entries. Exit with status 1 on errors.",
    )
    check.add_argument("description", type=Path, help="testbench.yaml")
    check.add_argument("--testplan", type=Path, help="Explicit test plan path for checks that use the plan")
    check.set_defaults(check_command=_check_testbench_command)

    agent = tb_actions.add_parser("agent", help="Change an agent instance and refresh the preview/ sources")
    agent.add_argument("description", type=Path, help="testbench.yaml")
    agent.add_argument("instance", help="Agent instance name")
    actions = agent.add_mutually_exclusive_group(required=True)
    actions.add_argument("-a", "--add", dest="action", action="store_const", const="add",
                         help="Register a new agent instance")
    actions.add_argument("-u", "--update", dest="action", action="store_const", const="update",
                         help="Change the Agent spec or mode of an existing agent")
    actions.add_argument("-d", "--delete", dest="action", action="store_const", const="remove",
                         help="Delete an agent and its DUT endpoint mappings")
    agent.add_argument("--spec", help="Existing Agent description path relative to testbench.yaml (required with --add)")
    agent.add_argument("--mode", choices=("active", "passive"), help="Agent mode (default for new instances: active)")
    agent.add_argument("--testplan", type=Path, help="Use this plan when refreshing the preview/ sources")
    agent.set_defaults(generate=configure_agent)

    for name, help_text, configure in (
        ("coverage", "Sync or remove coverage and refresh the preview/ sources", configure_coverage),
        ("tests", "Sync or remove tests and refresh the preview/ sources", configure_tests),
    ):
        command = tb_actions.add_parser(name, help=help_text, description=help_text)
        command.add_argument("description", type=Path, help="testbench.yaml")
        actions = command.add_mutually_exclusive_group()
        actions.add_argument("-s", "--sync", dest="delete", action="store_false",
                             help="Sync from the supplied test plan and create missing fills (default)")
        actions.add_argument("-d", "--delete", dest="delete", action="store_true",
                             help="Remove this section and update preview/, keeping existing fills")
        command.add_argument("--testplan", type=Path, help="Test plan YAML path (required when syncing)")
        command.set_defaults(generate=configure, delete=False)

    return parser


def _print_check_report(issues: list[dict[str, str]], *, pending: tuple[str, ...] = ()) -> int:
    print(json.dumps({"issues": issues, "pending": pending}, ensure_ascii=False, indent=2))
    return 1 if issues else 0


def _check_agent_command(description: Path) -> int:
    issues = []
    issue = check_agent(description)
    if issue is not None:
        check, message = issue
        issues.append({"check": check, "message": message})
    try:
        validate_agent_preview(description)
    except (OSError, ValueError) as error:
        issues.append({"check": "preview", "message": str(error)})
    return _print_check_report(issues)


def _check_testbench_command(description: Path, *, testplan: Path | None = None) -> int:
    report = check_testbench(description, testplan=testplan)
    return _print_check_report([asdict(issue) for issue in report.issues], pending=report.pending)


def main() -> None:
    parser = _build_parser()
    arguments = vars(parser.parse_args())
    if arguments.pop("show_help", False):
        parser.print_help()
        return
    check_command = arguments.pop("check_command", None)
    if check_command is not None:
        parser.exit(check_command(**arguments))
    query = arguments.pop("query", None)
    try:
        if query is not None:
            print(json.dumps(query(**arguments), ensure_ascii=False, indent=2))
            return
        generate = arguments.pop("generate")
        result = generate(**arguments)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    for path in result:
        print(path)


if __name__ == "__main__":
    main()
