#!/usr/bin/env python3
"""Remove copied UCAgent assets so the next restart installs current versions."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ucagent.util.asset_cache import CopiedAssets, guide_cache_path
from ucagent.util.persistence import directory_scope
from ucagent.util.workspace_identity import read_workspace_identity


def _workspace_path(value: str) -> Path:
    selected = Path(value).expanduser()
    if not value.strip() or selected.is_symlink():
        raise ValueError("Select the actual task directory, not a symlink or empty path")
    workspace = selected.resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError(f"workspace is not a directory: {workspace}")
    root = Path(workspace.anchor).resolve()
    home = Path.home().resolve()
    if workspace in {root, home}:
        raise ValueError("workspace must not be the filesystem root or user home directory")
    return workspace


def _validate_target(workspace: Path, target: Path) -> None:
    if os.path.commonpath((str(workspace), str(target))) != str(workspace):
        raise ValueError(f"cache target escapes workspace: {target}")
    relative = target.relative_to(workspace)
    current = workspace
    for part in relative.parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"cache parent must not be a symlink: {current}")


def refresh_workspace_assets(workspace_value: str, guide_doc_cache: str | None = None,
                             *, dut: str | None = None) -> list[str]:
    """Hold the exclusive task lock across validation and both cache removals."""
    workspace = _workspace_path(workspace_value)
    with directory_scope(workspace, exclusive=True, create=False):
        identity = read_workspace_identity(workspace)
        if not identity or identity["kind"] != "workflow" or not identity["prepared"]:
            raise ValueError("Select a prepared numbered task directory")
        if dut is not None and identity["dut"] != dut:
            raise ValueError(f"Selected task belongs to DUT {identity['dut']}, not {dut}")
        inventory = CopiedAssets(workspace)
        if inventory.guide is None:
            raise ValueError("No copied asset inventory. Start this task and stop it before refreshing.")
        guide_path = Path(inventory.guide)
        if guide_doc_cache is not None and guide_cache_path(guide_doc_cache) != inventory.guide:
            raise ValueError("Guide cache does not match the task's installed guide path")
        return _remove_caches(workspace, guide_path, inventory)


def _remove_caches(workspace, guide_path, inventory):
    targets = (
        workspace / ".ucagent" / "skills",
        workspace.joinpath(*guide_path.parts),
    )
    for target in targets:
        _validate_target(workspace, target)
        if target.is_dir() and not target.is_symlink():
            inventory.check_tree(target)
        if target.exists() and not target.is_symlink() and not target.is_dir():
            raise ValueError(f"cache target is not a directory or symlink: {target}")

    messages = []
    for target in targets:
        relative = target.relative_to(workspace).as_posix()
        if target.is_symlink():
            target.unlink()
            messages.append(f"removed cache symlink: {relative}")
        elif target.is_dir():
            shutil.rmtree(target)
            messages.append(f"removed cache directory: {relative}")
        else:
            messages.append(f"cache already absent: {relative}")
        inventory.forget_tree(target)
    inventory.save()
    return messages


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Remove copied UCAgent Skill and guide_doc caches while preserving "
            "runtime state, checkpoints, receipts, tests, and verification artifacts."
        )
    )
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--guide-doc-cache")
    parser.add_argument("--dut")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        messages = refresh_workspace_assets(args.workspace, args.guide_doc_cache, dut=args.dut)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: {error}")
        return 2
    for message in messages:
        print(message)
    print("Restart UCAgent for this workspace to copy the current assets.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
