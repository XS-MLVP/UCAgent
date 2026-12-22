"""Read YAML and JSON project documents with unique string keys."""

import json
from pathlib import Path

import yaml


def _unique_object(pairs: list[tuple[object, object]], *, allow_int_keys: bool = False) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if allow_int_keys and type(key) is int:
            key = str(key)
        if not isinstance(key, str):
            raise ValueError(f"Field name must be a string: {key!r}")
        if key in result:
            raise ValueError(f"Duplicate field: {key}")
        result[key] = value
    return result


class _DescriptionLoader(yaml.SafeLoader):
    allow_int_keys = False

    def construct_mapping(self, node, deep=False):
        return _unique_object(self.construct_pairs(node, deep=deep), allow_int_keys=self.allow_int_keys)


class _LineNumberLoader(_DescriptionLoader):
    allow_int_keys = True


def load_description(path: Path, *, allow_line_numbers: bool = False) -> object:
    """Read a project document and include its path in syntax diagnostics."""
    try:
        with path.open(encoding="utf-8") as source:
            if path.suffix == ".json":
                return json.load(source, object_pairs_hook=_unique_object)
            loader = _LineNumberLoader if allow_line_numbers else _DescriptionLoader
            return yaml.load(source, Loader=loader)
    except (ValueError, yaml.YAMLError) as error:
        raise ValueError(f"{path}: {error}") from error
