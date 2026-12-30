"""Update YAML descriptions and create their referenced fill files."""

from collections.abc import Callable
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from os import link
from pathlib import Path
from tempfile import NamedTemporaryFile
from textwrap import indent

import yaml


@dataclass(frozen=True)
class ConfigUpdate:
    path: Path
    original: str | None
    updated: str
    fills: tuple[Path, ...] = ()

    @property
    def changes_description(self) -> bool:
        return self.original != self.updated

    def check_current(self) -> None:
        if self.original is None:
            if self.path.exists() or self.path.is_symlink():
                raise ValueError(f"Description already exists: {self.path}")
        elif self.path.read_text(encoding="utf-8") != self.original:
            raise ValueError(f"{self.path} changed during the update. Retry the command.")


def _publish_description(update: ConfigUpdate) -> None:
    update.path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=update.path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(update.updated)
            stream.flush()
            update.check_current()
            if update.original is None:
                link(staged, update.path)
            else:
                staged.chmod(update.path.stat().st_mode & 0o777)
                staged.replace(update.path)
        finally:
            staged.unlink(missing_ok=True)


def _restore_description(update: ConfigUpdate) -> None:
    if not update.path.is_file() or update.path.read_text(encoding="utf-8") != update.updated:
        return
    if update.original is None:
        update.path.unlink()
    else:
        _publish_description(ConfigUpdate(update.path, update.updated, update.original))


def _remove_empty_fill(path: Path) -> None:
    with suppress(FileNotFoundError):
        if not path.is_symlink() and path.stat().st_size == 0:
            path.unlink()


def write_config(
    update: ConfigUpdate, *, refresh: Callable[[], list[Path]] | None = None,
) -> list[Path]:
    """Publish configuration, creating missing fills and rolling back on failure."""
    update.check_current()
    for path in update.fills:
        if (path.exists() or path.is_symlink()) and not path.is_file():
            raise ValueError(f"Fill path must refer to a file: {path}")

    written = []
    with ExitStack() as rollback:
        for path in update.fills:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with path.open("x", encoding="utf-8"):
                    pass
            except FileExistsError:
                if not path.is_file():
                    raise
            else:
                written.append(path)
                rollback.callback(_remove_empty_fill, path)

        if update.changes_description:
            _publish_description(update)
            written.append(update.path)
            rollback.callback(_restore_description, update)
        if refresh is not None:
            written.extend(refresh())
        rollback.pop_all()
    return written


def _last_yaml_value(value: yaml.Node) -> yaml.Node:
    while isinstance(value, yaml.MappingNode) and value.value and not value.flow_style:
        value = value.value[-1][1]
    return value


def _append_yaml_block(text: str, entry: str) -> str:
    end = next((token.start_mark.index for token in yaml.scan(text) if isinstance(token, yaml.DocumentEndToken)), len(text))
    prefix = text[:end]
    separator = "" if prefix.endswith("\n") else "\n"
    return prefix + separator + entry.rstrip("\n") + "\n" + text[end:]


def update_yaml_field(text: str, document: dict, field: str, *, section: tuple[str, ...] = ()) -> str:
    """Replace one field while preserving the surrounding description."""
    container = yaml.compose(text, Loader=yaml.SafeLoader)
    data = document
    for name in section:
        container = next(value for key, value in container.value if key.value == name)
        data = data[name]
    config = data[field]
    for key, value in container.value:
        if key.value != field:
            continue
        start, end = key.start_mark, _last_yaml_value(value).end_mark
        if end.index <= start.index:
            break
        entry = yaml.safe_dump({field: config}, sort_keys=False, allow_unicode=True,
                               default_flow_style=container.flow_style, width=4096).rstrip()
        if container.flow_style:
            entry = entry[1:-1]
        else:
            entry = indent(entry, " " * start.column).lstrip()
        return text[:start.index] + entry + text[end.index:]

    # Insert a missing key into the same mapping without rewriting surrounding YAML.
    entry = yaml.safe_dump({field: config}, sort_keys=False, allow_unicode=True, default_flow_style=container.flow_style)
    if field not in {key.value for key, _ in container.value}:
        if not section and not container.flow_style:
            return _append_yaml_block(text, entry)
        first_key = container.value[0][0].start_mark
        if container.flow_style:
            return text[:first_key.index] + entry.strip()[1:-1] + ", " + text[first_key.index:]
        line_start = first_key.index - first_key.column
        return text[:line_start] + indent(entry, " " * first_key.column) + text[line_start:]
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True)


def remove_yaml_field(text: str, field: str, *, section: tuple[str, ...] = ()) -> str:
    """Remove a field while preserving the remaining YAML and comments."""
    container = yaml.compose(text, Loader=yaml.SafeLoader)
    for name in section:
        container = next(value for key, value in container.value if key.value == name)
    for index, (key, value) in enumerate(container.value):
        if key.value != field:
            continue
        start = key.start_mark
        end = _last_yaml_value(value).end_mark.index
        if container.flow_style:
            if index + 1 < len(container.value):
                end = container.value[index + 1][0].start_mark.index
                return text[:start.index] + text[end:]
            begin = container.value[index - 1][1].end_mark.index if index else start.index
            return text[:begin] + text[end:]
        begin = start.index - start.column
        if text[end - 1] != "\n":
            newline = text.find("\n", end)
            end = len(text) if newline == -1 else newline + 1
        return text[:begin] + text[end:]
    return text
