"""Command-line entry point for the UVM environment generator."""

from argparse import ArgumentParser
from dataclasses import asdict
import json
from pathlib import Path

from .testbench import (
    check_testbench, configure_agent, configure_coverage, configure_tests, generate_tb, init_testbench,
    refresh_testbench_preview,
)
from .vip import configure_sequence, generate_agent, init_vip
from .vip._preview import validate_vip_preview
from .vip._validation import check_vip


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

    vip = groups.add_parser("vip", help="Configure, generate, or check a reusable VIP")
    vip_actions = vip.add_subparsers(required=True)
    vip_init = vip_actions.add_parser("init", help="Create an editable VIP scaffold")
    vip_init.add_argument("name", help="VIP name")
    vip_init.add_argument("-o", "--output", type=Path, help="VIP output directory (default: <name>_vip)")
    vip_init.add_argument("--response", action="store_true", help="Generate a separate response transaction")
    vip_init.add_argument("--sequence", dest="sequences", action="append",
                          help="Add a flat sequence scaffold for this operation (repeatable)")
    vip_init.set_defaults(generate=init_vip)
    _add_render_command(vip_actions, "generate", "Generate a VIP from its YAML and fills",
                        generate_agent, input_label="vip.yaml")
    vip_check = vip_actions.add_parser(
        "check",
        help="Check a standalone VIP and its SystemVerilog fills",
        description="Validate the VIP description, required fills, driven interface signals, and generated "
                    "SystemVerilog syntax and compare the preview. Print a JSON report. Exit with status 1 on errors.",
    )
    vip_check.add_argument("description", type=Path, help="vip.yaml")
    vip_check.set_defaults(check_command=_check_vip_command)

    sequence = vip_actions.add_parser("sequence", help="Change a VIP sequence and refresh the preview/ sources")
    sequence.add_argument("description", type=Path, help="vip.yaml")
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
        help="Refresh the wired testbench and local VIP previews",
        description="Regenerate preview/ sources from the current DUT wiring, VIP descriptions, and test plan.",
    )
    preview.add_argument("description", type=Path, help="testbench.yaml")
    preview.add_argument("--testplan", required=True, type=Path, help="Test plan YAML path")
    preview.set_defaults(generate=refresh_testbench_preview)

    tb_generate = _add_render_command(tb_actions, "generate", "Generate the complete testbench and tests",
                                      generate_tb, input_label="testbench.yaml")
    tb_generate.add_argument("--testplan", type=Path, help="Read plan descriptions and validate registrations against this file")

    check = tb_actions.add_parser(
        "check",
        help="Check the testbench configuration and report diagnostics",
        description="Check the skeleton, VIP references, RTL file list, DUT mappings, preview, and SystemVerilog syntax. "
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
                         help="Change the VIP spec or mode of an existing agent")
    actions.add_argument("-d", "--delete", dest="action", action="store_const", const="remove",
                         help="Delete an agent and its DUT endpoint mappings")
    agent.add_argument("--spec", help="Existing VIP description path relative to testbench.yaml (required with --add)")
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


def _check_vip_command(description: Path) -> int:
    issues = []
    issue = check_vip(description)
    if issue is not None:
        check, message = issue
        issues.append({"check": check, "message": message})
    try:
        validate_vip_preview(description)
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
    generate = arguments.pop("generate")
    try:
        result = generate(**arguments)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    for path in result:
        print(path)


if __name__ == "__main__":
    main()
