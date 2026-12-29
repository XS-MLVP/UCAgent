"""Read-only, allowlisted presentation of resolved configuration and provenance."""
from contextlib import redirect_stdout
import json
from pathlib import Path
import sys

from ucagent.core.agent.configuration import resolve_task_configuration
from ucagent.core.agent.settings import agent_paths, explain_agent_config, plain
from .resolver import check_conflicts
from .sources import project_file


_PUBLIC = (
    "lang", "applications", "output", "skill.enabled", "skill.extra_path", "ui.mode", "ui.stream",
    "logging.enabled", "tools.context_management",
    "services.mcp.mode", "services.mcp.host", "services.mcp.port",
    "services.cmd.enabled", "services.cmd.host", "services.cmd.port", "services.master.host",
    "services.master.port", "services.master.display_snapshot_interval",
    "services.web_terminal.enabled", "deployment.launch_mode",
    "management.max_task_count", "management.max_parallel_supers", "runtime_options.agent_model_enabled",
)


def explain_configuration(cfg, path=None, scope=None):
    """Read public values and provenance from the supplied snapshot without reloading files."""
    report = explain_agent_config(cfg, scope)
    origins = cfg.__dict__.get("_config_sources", {})
    for key in _PUBLIC:
        if (value := cfg.get_value(key)) is not None:
            report["settings"].append(dict(field=key, value=plain(value), scope=key.split(".")[0],
                                           source=origins.get(key, "schema default")))
    if path:
        for declaration in agent_paths(report["scope"]):
            if path == declaration or path.startswith(declaration + "."):
                path = "agent" + path[len(declaration):]
                break
        rows = [row for key in ("fields", "settings") for row in report[key]
                if row["field"] == path or row["field"].startswith(path + ".")]
        if not rows:
            raise ValueError("Unknown or private configuration path")
        report = dict(scope=report["scope"], fields=rows, settings=[])
    return report


def configuration_command(args):
    """Inspect a project without allocating a task, executing Checkers or opening listeners."""
    if args.action == "init":
        target = Path(args.path or args.config or "config.yaml").expanduser()
        template = Path(__file__).resolve().parents[2] / "config.example.yaml"
        with target.open("x", encoding="utf-8") as stream:
            stream.write(template.read_text(encoding="utf-8"))
        print(target.resolve())
        return True
    if args.action == "validate" and args.path and args.config:
        raise ValueError("Select one configuration file")
    config = (args.path if args.action == "validate" else None) or args.config
    overrides = list(args.override)
    if args.role == "global":
        overrides.append({"agent_run.agent_role": "global"})
    elif args.role:
        overrides.append({"runtime_options.agent_mode": "single" if args.role == "single" else "multi"})
    check_conflicts(overrides)
    with redirect_stdout(sys.stderr):
        prepared = resolve_task_configuration(str(Path(args.root).resolve()), "DUT", config_file=config,
            cfg_override=overrides, applications=args.applications, validate_executor=False)
        cfg = prepared.cfg
        report = explain_configuration(cfg, args.path if args.action != "validate" else None, args.role)
    if args.action == "validate":
        # A settings-only file can omit the workflow entirely.
        if args.role != "global" and cfg.has_attr("stage") and not prepared.workflow_ref:
            from ucagent.core.agent.stages import validate_stage_selection
            validate_stage_selection(cfg, require_stages=True)
        print("Configuration valid")
        return True
    if args.action == "show":
        report = {row["field"]: row["value"] for key in ("fields", "settings") for row in report[key]}
    else:
        report.update(project=project_file(cfg), workflow=prepared.workflow_ref,
                      replaced_candidate=str(Path.cwd() / "config.yaml") if config else None,
                      launch_validated=False)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return True
