"""Per-configuration backups for explicit switches within one workflow progress file."""

import hashlib
import json
from pathlib import Path
import re

from ucagent.util.config import RUNTIME_CONFIG_FILENAME, load_runtime_config
from ucagent.util.functions import ucagent_info_path
from ucagent.util.persistence import atomic_json


def runtime_progress_path(workspace):
    """Read the most recent execution's checkpoint selector without launching the workflow."""
    snapshot = Path(workspace).resolve() / ".ucagent" / RUNTIME_CONFIG_FILENAME
    if snapshot.resolve() != snapshot:
        raise ValueError(f"Runtime snapshot must not use a symbolic link: {snapshot}")
    name = load_runtime_config(str(workspace)).get("progress_file") if snapshot.is_file() else None
    return ucagent_info_path(workspace, name)


def _config_path(root, config):
    """Use the task working directory for relative Web configuration paths."""
    return str((Path(root) / Path(config).expanduser()).resolve()) if config else ""


def _backup_path(info, config):
    """Distinct progress files and absolute configuration paths must never share a backup."""
    label = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(config).name)[:100] or "default"
    digest = hashlib.sha256(f"{info.name}\0{config}".encode()).hexdigest()[:16]
    return info.with_name(f"ucagent_info_{label}_{digest}.json")


def read_progress(path):
    """Never treat damaged progress as a new task during a configuration switch."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError(f"Workflow progress must not use a symbolic link: {path}")
    if not path.exists():
        return {}

    def unique_fields(pairs):
        """Reject conflicting identities and stage records before a switch or restore."""
        record = {}
        for name, value in pairs:
            if name in record:
                raise ValueError(f"Duplicate field in workflow progress: {path}")
            record[name] = value
        return record

    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def switch_progress_config(info_path, target_config, *, launch_root, identity=None, clear=False):
    """Switch only the resolved checkpoint, under the caller's controller lease."""
    info = Path(info_path)
    current = read_progress(info)
    previous = str(current.get("config_file") or "").strip()
    target = str(target_config or "").strip()
    source_key = _config_path(launch_root, previous)
    target_key = _config_path(launch_root, target)
    switched = clear or source_key != target_key
    backup = _backup_path(info, source_key) if switched and current else None
    restore = None if clear else _backup_path(info, target_key)
    restored = False
    if switched:
        saved = read_progress(restore) if restore else {}
        if saved:
            restored = True
            saved_config = saved.get("config_file") or ""
            if _config_path(launch_root, saved_config) != target_key:
                raise ValueError(f"Configuration mismatch in progress backup: {restore}")
        if backup:
            atomic_json(backup, current)
        if not restored and not clear:
            saved = {**(identity or {}), "config_file": target}
        atomic_json(info, saved)
    return {
        "previous_config_file": previous, "target_config_file": target,
        "cleared": switched and not restored, "initialized": switched and not restored and not clear,
        "switched": switched, "backed_up": bool(backup), "restored": restored,
        "backup_path": str(backup or ""), "target_backup_path": str(restore or ""),
    }
