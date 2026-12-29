"""Parse explicit restart settings shared by the shell and Global /resume."""
from ucagent.core.task.contracts import MAX_PARALLEL_SUBS
from ucagent.core.locales import RESUME_FAILURE
import argparse
from pathlib import Path
from .arguments import CommandParser, PreferenceHelp, _PREFERENCE_HELP, _override, switch


class ResumeParser(CommandParser):
    """Make rejected terminal options visible in the owning console."""

    def error(self, message):
        raise ValueError(f"{RESUME_FAILURE}{message}")


def resume_arguments(arguments, *, global_session=False):
    """Keep omitted preferences absent so an explicit false overrides the saved value."""
    usage = "%(prog)s TASK [options]" if global_session else "%(prog)s (TASK | --path TASK_DIR) [options]"
    parser = ResumeParser(prog="/resume" if global_session else "ucagent resume",
                          argument_default=argparse.SUPPRESS, allow_abbrev=False,
                          add_help=not global_session, usage=usage, formatter_class=PreferenceHelp,
                          description=(("" if global_session else "Use ucagent resume --path TASK_DIR for run options and interactive attachment.\n")
                                      + "Restart a stopped workflow. Omitted Super options inherit the last "
                                      "successfully initialized execution.\n" + _PREFERENCE_HELP))
    if not global_session:
        parser.add_argument("--path", metavar="PATH",
                            help="Restart in a numbered directory with run options. See resume --path PATH --help.")
        parser.add_argument("--root", default="workspace", metavar="DIR",
                            help="Management root (default ./workspace)")
        parser.add_argument("--preview", action="store_true",
                            help="Validate and show effective options without starting")
    parser.add_argument("task", metavar="TASK", help="Stopped task ID from ucagent tasks")
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--config", metavar="FILE", help="Load an explicit configuration overlay")
    files.add_argument("--reload-config", action="store_true", help="Reload the last selected configuration file")
    for name, purpose in (("backend", "Select the workflow backend"), ("sub-backend", "Select the Sub backend"),
                          ("model", "Select the workflow model"), ("sub-model", "Select the Sub model")):
        parser.add_argument("--" + name, metavar="NAME", help=purpose)
    parser.add_argument("--from-stage", dest="force_stage_index", type=int, metavar="N",
                        help="Restart from the current or a passed stage (zero-based, required for a completed Super)")
    parser.add_argument("--max-subs", type=int, metavar="N", help=f"Limit concurrent Subs (1..{MAX_PARALLEL_SUBS})")
    parser.add_argument("--message", dest="instruction", metavar="TEXT",
                        help="Give one-time guidance for this execution")
    for name in ("loop", "log", "exit-on-completion"):
        switch(parser, name, default=argparse.SUPPRESS)
    parser.add_argument("--embed-tools", choices=["auto", "on", "off"], help="Select the embedding tool policy")
    _override(parser)
    options = vars(parser.parse_args(arguments))
    if "config" in options and not global_session:
        options["config"] = str(Path(options["config"]).expanduser().resolve())
    if "override" in options:
        from ucagent.core.configuration.resolver import check_conflicts
        patches = [item for group in options.pop("override") for item in (group if isinstance(group, list) else [group])]
        check_conflicts(patches)
        options["override"] = {k: v for patch in patches for k, v in patch.items()}
    return options
