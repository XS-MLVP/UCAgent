"""Load component descriptions and prepare SystemVerilog fills."""

from collections.abc import Callable
from dataclasses import dataclass
import json
from os.path import relpath
from pathlib import Path
import re
from textwrap import indent

import yaml


SV_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_$]*"
SV_QUALIFIED_IDENTIFIER = rf"{SV_IDENTIFIER}(?:::{SV_IDENTIFIER})*"
_SV_COMMENT = re.compile(r"//[^\n]*|/\*[\s\S]*?\*/")


def item_type_arguments(item_type: str, response_type: str | None) -> str:
    if response_type is None or response_type == item_type:
        return item_type
    return f"{item_type}, {response_type}"


def _unique_object(pairs: list[tuple[object, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if not isinstance(key, str):
            raise ValueError(f"Field name must be a string: {key!r}")
        if key in result:
            raise ValueError(f"Duplicate field: {key}")
        result[key] = value
    return result


class _DescriptionLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        return _unique_object(self.construct_pairs(node, deep=deep))


def load_description(path: Path) -> object:
    try:
        with path.open(encoding="utf-8") as source:
            if path.suffix == ".json":
                return json.load(source, object_pairs_hook=_unique_object)
            return yaml.load(source, Loader=_DescriptionLoader)
    except (ValueError, yaml.YAMLError) as error:
        raise ValueError(f"{path}: {error}") from error


def validate_fields(
    path: Path,
    section: str,
    values: dict,
    fields: dict[str, str | None],
    *,
    groups: tuple[str, ...] = (),
) -> None:
    if not isinstance(values, dict):
        raise ValueError(f"{path}: {section} must be a mapping")
    expected = fields.keys() | set(groups)
    if missing := expected - values.keys():
        raise ValueError(f"{path}: {section} is missing fields: {', '.join(sorted(missing))}")
    if unknown := values.keys() - expected:
        raise ValueError(f"{path}: {section} contains unknown fields: {', '.join(sorted(unknown))}")
    for name, pattern in fields.items():
        value = values[name]
        if not isinstance(value, str) or not value:
            raise ValueError(f"{path}: {section}.{name} must be a nonempty string")
        if pattern is not None and re.fullmatch(pattern, value) is None:
            raise ValueError(f"{path}: {section}.{name} must be a valid SystemVerilog name")


@dataclass(frozen=True)
class Fill:
    path: Path
    source: str


FillLoader = Callable[[Path, str, str], Fill]


def relative_input_path(path: Path, field: str, fill: object) -> Path:
    if not isinstance(fill, str) or not fill or re.search(r'["\\\x00-\x1f\x7f]', fill):
        raise ValueError(f"{path}: {field} must be a relative file path")
    fill_path = Path(fill)
    if fill_path.is_absolute():
        raise ValueError(f"{path}: {field} must be relative to the description file")
    return fill_path


def load_fill(path: Path, field: str, fill: str) -> Fill:
    fill_path = relative_input_path(path, field, fill)
    source_path = path.parent / fill_path
    if not source_path.is_file():
        raise ValueError(f"{path}: {field} references a missing file: {fill}")
    return Fill(fill_path, source_path.read_text(encoding="utf-8"))


def load_nonempty_fill(description: Path, field: str, filename: str) -> Fill:
    fill = load_fill(description, field, filename)
    if not _SV_COMMENT.sub("", fill.source).strip():
        raise ValueError(f"{description}: {field} still needs an implementation ({fill.path})")
    return fill


def load_fill_as_include(
    description: Path, field: str, filename: str, *, relative_to: Path | None = None,
    allow_missing: bool = False,
) -> Fill:
    path = relative_input_path(description, field, filename)
    if not allow_missing or (description.parent / path).exists():
        load_fill(description, field, filename)
    include = path
    if relative_to is not None:
        include = Path(relpath(description.parent / path, relative_to))
    include_path = include.as_posix()
    if re.search(r'["\\\x00-\x1f\x7f]', include_path):
        raise ValueError(f"{description}: {field} contains unsupported characters in its include path: {include_path!r}")
    return Fill(path, f'`include "{include_path}"\n')


def render_fill(fill: Fill, role: str, padding: str) -> str:
    """Render the original content between stable role and source markers."""
    begin = f"{padding}// BEGIN fill {role} [{fill.path.as_posix()}]"
    end = f"{padding}// END fill {role}"
    body = indent(fill.source, padding).removesuffix("\n")
    return "\n".join((begin, body, end))
