"""Render YAML fragments and resolve typed references before merging configuration."""

from __future__ import annotations

from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from itertools import islice
import hashlib
import json
import os
from pathlib import Path
import re

import yaml

from .functions import TEMPLATE_VARIABLE, render_config_value


_DIRECTIVE = re.compile(r"^\$\(\s*(ref|expand)\s*:")
_APP_PATH = re.compile(r"([a-z0-9]+(?:[._-][a-z0-9]+)*):(.+)")
_KEY_PATH = re.compile(r"(?:[^.\[\]]+(?:\[\d+\])*|(?:\[\d+\])+)(?:\.[^.\[\]]+(?:\[\d+\])*)*")
CONFIG_APPLICATION_SOURCES_ENV = "UCAGENT_CONFIG_APPLICATIONS"


class ConfigReferenceError(ValueError):
    """An invalid or cyclic configuration reference."""


class UnresolvedConfigTemplate(ConfigReferenceError):
    """A file or key selector needs a value unavailable in the current render."""


@dataclass(frozen=True)
class ReferencedValue:
    """Keep values selected by ref distinct from configuration override instructions."""

    value: object


@dataclass(frozen=True)
class _Reference:
    """Keep a directive attached to its declaring file and render context."""

    text: str
    kind: str
    file: Path
    position: str
    context: dict
    application_root: Path | None


def is_reference(value):
    """Recognize a reference directive in a complete YAML scalar."""
    return isinstance(value, str) and _DIRECTIVE.match(value.strip()) is not None


def reference_templates(overwrites, values):
    """Resolve named template aliases in dependency order before selecting YAML fragments."""
    templates = dict(values)
    dependencies = TopologicalSorter()
    for key, value in overwrites.items():
        if key in values or is_reference(value):
            continue
        names = TEMPLATE_VARIABLE.findall(value) if isinstance(value, str) else ()
        dependencies.add(key, *(name for name in names if name in overwrites and name not in values
                                and not is_reference(overwrites[name])))
    try:
        for key in dependencies.static_order():
            templates[key] = render_config_value(overwrites[key], templates)
    except CycleError as error:
        raise ConfigReferenceError("Template alias cycle: " + " -> ".join(error.args[1])) from error
    return templates


def _arguments(text):
    """Split at commas outside quoted strings and YAML flow collections."""
    parts, brackets = [], []
    start, quote, escaped = 0, None, False
    for index, char in enumerate(text):
        if quote:
            if escaped:
                escaped = False
            elif char == "\\" and quote == '"':
                escaped = True
            elif char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char in "[{":
            brackets.append("]" if char == "[" else "}")
        elif char in "]}":
            if not brackets or brackets.pop() != char:
                raise ConfigReferenceError("Unbalanced brackets in reference arguments")
        elif char == "," and not brackets:
            parts.append(text[start:index].strip())
            start = index + 1
    if quote or brackets:
        raise ConfigReferenceError("Unclosed quote or collection in reference arguments")
    return [*parts, text[start:].strip()]


class ConfigFileRender:
    """Read configuration files with one task's template and file lookup policy."""

    def __init__(self, context=None, *, application_root=None, preview=False, discover=False, discovery_sections=(),
                 environment=None, check_local_path=None, used_keys=None, validate_layer=None, cache=None):
        """Allow discovery reads and a preview before workflow template values exist."""
        self.context = context or {}
        self.application_root = application_root
        self.preview = preview
        self.discover = discover
        self.environment = environment
        self.used_keys = used_keys
        self.check_local_path = check_local_path
        self.validate_layer = validate_layer
        self.staged_root = None
        self.discovery_sections = frozenset(discovery_sections)
        self.has_references = False
        self.pending = []
        self.lang = "zh"
        self._active = []
        self._raw = {}
        self.environment_sources = {}
        self._cache = cache if cache is not None else {}

    def prepare(self, file, data, context=None, application_root=None, position="", ancestors=()):
        """Render a YAML tree while recording directive locations for later assembly."""
        discovering_layer = self.discover and context is None
        render_context = self.context if context is None else context
        if isinstance(data, (dict, list)):
            if id(data) in ancestors:
                raise ConfigReferenceError(f"{file} at {position or '<root>'}: recursive YAML alias")
            ancestors = (*ancestors, id(data))
            if isinstance(data, list):
                return [self.prepare(file, value, context, application_root, f"{position}[{index}]", ancestors)
                        for index, value in enumerate(data)]
            result = {}
            for key, value in data.items():
                location = f"{position}.{key}" if position else str(key)
                # Render keys for reference selection and preserve ordinary layer keys.
                rendered_key = key if context is None else render_config_value(key, render_context)
                if not isinstance(rendered_key, str):
                    raise ConfigReferenceError(f"{file} at {location}: expected a string mapping key")
                if rendered_key in result:
                    raise ConfigReferenceError(f"{file} at {location}: duplicate rendered mapping key")
                result[rendered_key] = self.prepare(file, value, context, application_root, location, ancestors)
            return result
        if is_reference(data):
            self.has_references = True
            if discovering_layer and position.split(".", 1)[0] not in self.discovery_sections:
                return data
            return _Reference(data.strip(), _DIRECTIVE.match(data.strip())[1], Path(file),
                              position, render_context, application_root)
        return render_config_value(data, render_context)

    def read(self, file):
        """Read an environment-rendered YAML mapping once per load."""
        from .config import load_yaml_with_env_vars

        path = Path(file).resolve()
        if path not in self._cache:
            try:
                sources = {}
                data = load_yaml_with_env_vars(path, environment=self.environment, used_keys=self.used_keys,
                                               sources=sources)
            except yaml.YAMLError as error:
                mark = getattr(error, "problem_mark", None)
                location = f" at line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
                raise ConfigReferenceError(f"{path}: invalid YAML{location}") from None
            if data is None:
                data = {}
            if not isinstance(data, dict):
                raise ConfigReferenceError(f"{path}: expected a YAML mapping")
            self._cache[path] = data, sources
        self._raw[path], self.environment_sources[path] = self._cache[path]
        return self._raw[path]

    def input_digest(self, *, pinned=None):
        """Compare YAML inputs in read order, using pinned values for overridden environment defaults."""
        def project(data, sources, prefix=""):
            result = {}
            for key, value in data.items():
                path = f"{prefix}.{key}" if prefix else key
                if path in sources and path in pinned:
                    value = pinned[path]
                elif isinstance(value, dict):
                    value = project(value, sources, path)
                result[key] = value
            return result

        inputs = [project(data, self.environment_sources[path]) if pinned and self.environment_sources[path] else data
                  for path, data in self._raw.items()]
        contents = json.dumps(inputs, default=str, ensure_ascii=False)
        return hashlib.sha256(contents.encode()).hexdigest()

    def resolve_layer(self, data):
        """Resolve a configuration layer while retaining the origin of mapping values."""
        resolved = {}
        for key, value in data.items():
            if isinstance(value, dict):
                result = self.resolve_layer(value)
            else:
                result = self.resolve(value, defer=self.preview)
                if isinstance(value, _Reference):
                    result = ReferencedValue(result)
            resolved[key] = result
        return resolved

    def resolve(self, value, *, defer=False):
        """Replace ref values and splice expand values into their list positions."""
        if isinstance(value, dict):
            return {key: self.resolve(item, defer=defer) for key, item in value.items()}
        if isinstance(value, list):
            return list(self._list_items(value, resolve_items=True, defer=defer))
        if isinstance(value, _Reference):
            return self._resolve_or_defer(value, defer=defer)
        return value

    def _list_items(self, values, *, resolve_items=False, defer=False):
        """Yield positions after expansion, resolving ordinary items when requested."""
        for value in values:
            if isinstance(value, _Reference) and value.kind == "expand":
                expanded = self._resolve_or_defer(value, list_item=True, defer=defer)
                if isinstance(expanded, list):
                    yield from expanded
                else:
                    yield expanded
            else:
                yield self.resolve(value, defer=defer) if resolve_items else value

    def _resolve_or_defer(self, reference, *, list_item=False, defer=False):
        try:
            return self._resolve_reference(reference, list_item=list_item)
        except UnresolvedConfigTemplate as error:
            if not defer:
                raise
            self.pending.append(str(error))
            return reference.text

    def _resolve_reference(self, reference, *, list_item=False):
        """Render one reference's parameters, then select its target in that scope."""
        text = reference.text
        target = ""
        try:
            if not text.endswith(")") or "\n" in text:
                raise ConfigReferenceError("Expected a complete single-line reference directive")
            target, *parameters = _arguments(text[_DIRECTIVE.match(text).end():-1])
            if reference.kind == "expand" and not list_item:
                raise ConfigReferenceError("expand requires a list item")
            file_name, separator, key = target.partition("::")
            if not separator or not file_name.strip() or not key.strip():
                raise ConfigReferenceError("Expected file.yaml::key.path")
            overrides = {}
            for parameter in parameters:
                name, equal, literal = parameter.partition("=")
                name, literal = name.strip(), literal.strip()
                if not equal or not re.fullmatch(r"[A-Za-z_][\w.-]*", name) or not literal:
                    raise ConfigReferenceError("Expected template parameter NAME=value")
                if name in overrides:
                    raise ConfigReferenceError(f"Duplicate template parameter {name!r}")
                try:
                    value = literal if TEMPLATE_VARIABLE.fullmatch(literal) else yaml.safe_load(literal)
                    json.dumps(value, allow_nan=False)
                except (yaml.YAMLError, ValueError, TypeError, RecursionError):
                    raise ConfigReferenceError(f"Invalid YAML value for template parameter {name!r}") from None
                overrides[name] = render_config_value(value, reference.context)
            context = {**reference.context, **overrides}
            file_name = render_config_value(file_name.strip(), context)
            key = render_config_value(key.strip(), context)
            if not isinstance(file_name, str) or not isinstance(key, str):
                raise ConfigReferenceError("File and key selectors must render to strings")
            if "{" in file_name or "}" in file_name or "{" in key or "}" in key:
                raise UnresolvedConfigTemplate("Unresolved template variable in file or key selector")
            if not _KEY_PATH.fullmatch(key):
                raise ConfigReferenceError("Invalid key path; use dotted keys and zero-based indexes")
            file, root = self.locate(file_name, reference.file, reference.application_root)
            identity = (file, key)
            if identity in self._active:
                chain = [*self._active, identity]
                raise ConfigReferenceError("Configuration reference cycle: " + " -> ".join(
                    f"{path}::{selector}" for path, selector in chain
                ))
            self._active.append(identity)
            try:
                selected = self._document(file, context, root, [])
                for name, index in re.findall(r"([^.[\]]+)|\[(\d+)\]", key):
                    if isinstance(selected, _Reference):
                        selected = self._resolve_reference(selected)
                    if name and isinstance(selected, dict) and name in selected:
                        selected = selected[name]
                    elif index and isinstance(selected, list):
                        try:
                            position = int(index)
                            items = islice(self._list_items(selected), position, position + 1)
                        except ValueError:
                            raise ConfigReferenceError(f"List index {index} is out of range in {key!r}") from None
                        try:
                            selected = next(items)
                        except StopIteration:
                            raise ConfigReferenceError(f"List index {index} is out of range in {key!r}") from None
                    else:
                        if self.preview and isinstance(selected, str) and TEMPLATE_VARIABLE.fullmatch(selected.strip()):
                            raise UnresolvedConfigTemplate("Unresolved template variable along key path")
                        if self.preview and isinstance(selected, dict) and any(TEMPLATE_VARIABLE.search(k) for k in selected):
                            raise UnresolvedConfigTemplate("Unresolved template variable in candidate mapping keys")
                        raise ConfigReferenceError(f"Key path {key!r} does not exist")
                resolved = self.resolve(selected)
                if reference.kind == "expand" and not isinstance(resolved, list):
                    if self.preview and isinstance(resolved, str) and TEMPLATE_VARIABLE.fullmatch(resolved.strip()):
                        raise UnresolvedConfigTemplate("Unresolved template variable in expansion target")
                    raise ConfigReferenceError("expand target must be a list")
                return resolved
            finally:
                self._active.pop()
        except UnresolvedConfigTemplate as error:
            raise UnresolvedConfigTemplate(f"{reference.file} at {reference.position}: {target}: {error}") from None
        except (OSError, ValueError, TypeError, yaml.YAMLError) as error:
            raise ConfigReferenceError(f"{reference.file} at {reference.position}: {target}: {error}") from None

    def _document(self, file, context, root, stack):
        """Render and merge a referenced document's includes with their own origins."""
        from .config import Config, _normalize_include_value

        if file in stack:
            raise ConfigReferenceError("Config include cycle detected: " + " -> ".join(map(str, [*stack, file])))
        data = self.prepare(file, self.read(file), context, root)
        cfg = Config()
        for path in _normalize_include_value(data.get("include"), file):
            included, included_root = self.locate(path, file, root, include=True)
            cfg.merge_from_dict(self._document(included, context, included_root, [*stack, file]))
        cfg.merge_from_dict(data, skip_include=True)
        return cfg.as_dict()

    def locate(self, name, file, root=None, *, include=False):
        """Resolve an application-relative or local YAML path with stable precedence."""
        from .config import _resolve_include_file

        if "{" in name or "}" in name:
            raise UnresolvedConfigTemplate(f"{file}: unresolved template variable in file path")
        path = Path(name).expanduser()
        staged = (root is None and self.staged_root is not None and not path.is_absolute()
                  and Path(file).is_relative_to(self.staged_root))
        qualified = _APP_PATH.fullmatch(name) if not path.is_absolute() else None
        if qualified:
            if self.discover:
                self.has_references = True
                raise UnresolvedConfigTemplate("An application-qualified YAML path needs application discovery")
            if self.application_root is None:
                raise ConfigReferenceError(f"Application {qualified[1]!r} requires an application resolver")
            if Path(qualified[2]).is_absolute():
                raise ConfigReferenceError("Use an application-relative YAML path after the application ID")
            root = Path(self.application_root(qualified[1])).resolve()
            path = root / qualified[2]
        else:
            if root is None and self.check_local_path is not None:
                self.check_local_path(Path(file), path)
            path = Path(file).parent / path
        if root is not None:
            path = path.resolve()
            if not path.is_relative_to(root):
                raise ConfigReferenceError(f"YAML path must stay within application root {root}")
        elif staged:
            resolved = path.resolve()
            if not path.is_file() or not resolved.is_relative_to(self.staged_root) or resolved != Path(os.path.abspath(path)):
                raise ConfigReferenceError(f"Restore the selected Config file {name!r} referenced by {file}.")
        elif include:
            path = Path(_resolve_include_file(name, file))
        if path.suffix.lower() not in {".yaml", ".yml"} and (not include or qualified or root is not None):
            raise ConfigReferenceError(f"Expected a .yaml or .yml file: {path}")
        if not path.is_file():
            raise FileNotFoundError(f"YAML file {path} was not found")
        return path.resolve(), root
