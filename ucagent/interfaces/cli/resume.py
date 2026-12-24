"""Parse the same sparse Super changes for the shell and Global command line."""
import argparse
from pathlib import Path
from .arguments import get_override_dict


class ResumeParser(argparse.ArgumentParser):
    """Make rejected terminal options visible in the owning console."""

    def error(self, message):
        raise ValueError(f"重启失败：{message}")


def resume_arguments(arguments, *, global_session=False):
    """Omitted switches stay absent, including negative boolean values."""
    parser = ResumeParser(prog="/resume" if global_session else "ucagent resume",
                          argument_default=argparse.SUPPRESS, allow_abbrev=False,
                          add_help=not global_session)
    if not global_session:
        parser.add_argument("root", help="Management root")
        parser.add_argument("--preview", action="store_true", help="Validate and show effective options without starting")
    parser.add_argument("task", help="Stopped Super task ID")
    files = parser.add_mutually_exclusive_group()
    files.add_argument("--config", help="Load an explicit configuration overlay")
    files.add_argument("--reload-config", action="store_true", help="Reload the last selected configuration file")
    for name in ("backend", "sub-backend", "model", "sub-model"):
        parser.add_argument("--" + name)
    parser.add_argument("--force-stage-index", type=int, help="Restart from the current or a passed stage (zero-based, required for a completed Super)")
    parser.add_argument("--max-subs", type=int)
    parser.add_argument("--loop-msg", dest="instruction", help="One-time guidance")
    parser.add_argument("--loop", action=argparse.BooleanOptionalAction)
    parser.add_argument("--log", action=argparse.BooleanOptionalAction)
    parser.add_argument("--exit-on-completion", action=argparse.BooleanOptionalAction)
    parser.add_argument("--embed-tools", action=argparse.BooleanOptionalAction)
    parser.add_argument("--override", type=get_override_dict, action="append", metavar="KEY=VALUE")
    options = vars(parser.parse_args(arguments))
    if "embed_tools" in options:
        options["no_embed_tools"] = not options.pop("embed_tools")
    if "config" in options and not global_session:
        options["config"] = str(Path(options["config"]).expanduser().resolve())
    if "override" in options:
        patch = {}
        for group in options.pop("override"):
            for item in group if isinstance(group, list) else [group]:
                patch.update(item)
        options["override"] = patch
    return options
