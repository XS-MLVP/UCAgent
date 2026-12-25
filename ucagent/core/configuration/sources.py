"""Project selection is bound at entry, independent of the owner's working directory."""
from pathlib import Path

from ucagent.util.config import get_config
from ucagent.core.agent.settings import plain, validate_domains


def project_file(cfg):
    path = cfg.__dict__.get("_user_config_file")
    return str(Path(path).resolve()) if path else None


def owner_config(root, settings):
    """Consume the trusted startup envelope. A missing project stays missing."""
    overrides = dict(settings or {})
    project = overrides.pop("_project_file", overrides.pop("_startup_project_file", None))
    cfg = get_config(project, overrides, str(root), discovery=True, auto_config=False)
    cfg.update_template({"WORKSPACE": str(root)})
    validate_domains(cfg, {"management"})
    return cfg


def task_file(cfg, workflow, profile=None, explicit=None):
    """Select exactly one file. Never search a worker or an uploaded DUT for a replacement."""
    targets = plain(cfg.get_value("management.target_configs", {}))
    return select_task_file(explicit, targets.get(workflow), profile, cfg.get_value("management.task_config"),
                            project_file(cfg))


def select_task_file(*candidates):
    """A declaration that is empty or missing on disk is an error, never a fallback."""
    selected = next((value for value in candidates if value is not None), None)
    if selected is None:
        return None
    path = Path(selected).expanduser()
    if not path.is_file():
        raise ValueError(f"Launch configuration not found: {path}")
    return str(path.resolve())
