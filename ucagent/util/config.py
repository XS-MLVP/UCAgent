# -*- coding: utf-8 -*-
"""Layered configuration loading and validated shared runtime snapshots."""

import os
import re
import yaml
import importlib.util
from pathlib import Path
from typing import Dict, Any, Optional, Union, List
from yaml.constructor import SafeConstructor
from .functions import (
    render_config_value,
    render_template,
    dump_as_json,
    replace_bash_var,
    get_abs_path_cwd_ucagent,
    validate_progress_file,
    load_json_file,
    save_json_file,
)
from .log import info
from .config_references import ConfigFileRender, ReferencedValue, UnresolvedConfigTemplate, is_reference
import base64
from copy import deepcopy
from contextvars import ContextVar


WORKER_FDS = ("UCAGENT_LAUNCH_CONFIG_FD", "UCAGENT_WORKER_FD", "UCAGENT_FAILURE_FD")
LAUNCH_CONFIG = ContextVar("ucagent_launch_config", default=None)


def validate_launch_config(context):
    """Validate private launch transport without including its values in diagnostics."""
    if (not isinstance(context, dict) or set(context) - {"clear"} != {"layers", "overrides"}
            or not isinstance(context["layers"], list) or not isinstance(context["overrides"], list)):
        raise ValueError("Invalid private launch configuration; resubmit this task through Master")
    if "clear" in context and (not isinstance(context["clear"], list) or any(
            not isinstance(key, str) or not key.startswith(("common.agent.", "multi.super.agent.", "multi.sub.agent."))
            for key in context["clear"])):
        raise ValueError("Invalid private configuration reset")
    for layer in context["layers"]:
        if (not isinstance(layer, dict) or set(layer) != {"source", "kind", "values"}
                or not isinstance(layer["source"], str) or layer["kind"] != "file"
                or not isinstance(layer["values"], dict)):
            raise ValueError("Invalid private launch source layer; resubmit this task through Master")
    if any(not isinstance(item, dict) or any(not isinstance(key, str) for key in item)
           for item in context["overrides"]):
        raise ValueError("Invalid private launch overrides; resubmit this task through Master")
    return context


_NEGATED_BOOL_PATTERN = re.compile(
    r"^(?:not[ \t]+|-)(?:yes|no|true|false|on|off)$",
    re.IGNORECASE,
)
_DELETE_OVERRIDE = object()
RUNTIME_CONFIG_FILENAME = "runtime_config.json"
# Top-level runtime snapshot keys owned by the framework itself; plugin
# runtime-hook sections may extend the snapshot but never claim these.
FRAMEWORK_RUNTIME_CONFIG_KEYS = (
    "schema_version",
    "DUT",
    "OUT",
    "ucagent_python_path",
    "runtime_options",
    "plugin_python_paths",
    "plugin_options",
    "progress_file",
    "launch_context",
)


def _current_ucagent_python_path() -> Path:
    """Return the import root containing this loaded UCAgent package."""
    return Path(__file__).resolve().parents[2]


class UCAgentConfigLoader(yaml.SafeLoader):
    """Safe YAML loader with support for negated boolean scalars."""


def _construct_negated_bool(loader, node):
    scalar_value = loader.construct_scalar(node).strip()
    if scalar_value.startswith('-'):
        bool_value = scalar_value[1:]
    else:
        bool_value = re.sub(r"^not[ \t]+", "", scalar_value, count=1, flags=re.IGNORECASE)
    return not SafeConstructor.bool_values[bool_value.lower()]


UCAgentConfigLoader.add_implicit_resolver('!negated_bool', _NEGATED_BOOL_PATTERN, ['-', 'n', 'N'])
UCAgentConfigLoader.add_constructor('!negated_bool', _construct_negated_bool)


def flatten_config_values(data, prefix=""):
    """Enumerate mapping leaves, preserving explicit empty containers and dotted keys."""
    result = {}
    for key, value in data.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict) and value:
            result.update(flatten_config_values(value, path))
        else:
            result[path] = value
    return result


# Loading provenance follows the configuration through role resolution but never
# participates in public YAML values, template expansion or runtime snapshots.
CONFIG_METADATA = frozenset({
    "_config_sources", "_config_environment", "_loaded_config_files", "_user_config_file", "_explicit_overrides",
    "_config_layers", "_plugin_config_sections", "_runtime_option_names", "_tool_option_names",
})
_PRIVATE_FIELDS = CONFIG_METADATA | {"_freeze", "_execution_scope", "_execution_origins", "_execution_resolved"}


class Config:
    """Configuration class for UCAgent settings."""

    def __init__(self, data: Optional[Dict[str, Any]] = None) -> None:
        """Initialize configuration object.

        Args:
            data: Dictionary containing configuration data.
        """
        self._freeze = False
        self.from_dict(data)

    def from_dict(self, data: Optional[Dict[str, Any]]) -> None:
        """Load configuration from a dictionary.

        Args:
            data: Dictionary containing configuration.
        """
        if data is None:
            return self
        for key, value in data.items():
            if isinstance(value, dict):
                setattr(self, key, Config(value))
            elif isinstance(value, list):
                # If the value is a list, convert each item to Config if it's a dict
                setattr(self, key, [Config(item) if isinstance(item, dict) else item for item in value])
            else:
                setattr(self, key, value)
        return self

    def empty(self) -> bool:
        """Check if the configuration is empty.

        Returns:
            True if configuration is empty, False otherwise.
        """
        return len(self.as_dict()) <= 1

    def as_dict(self) -> Dict[str, Any]:
        """Convert the configuration to a dictionary.

        Returns:
            Dictionary representation of the configuration.
        """
        result = {}
        for key, value in self.__dict__.items():
            if key in _PRIVATE_FIELDS:
                continue
            if isinstance(value, Config):
                result[key] = value.as_dict()
            elif isinstance(value, list):
                # If the value is a list, convert each item to dict if it's a Config
                result[key] = [item.as_dict() if isinstance(item, Config) else item for item in value]
            else:
                result[key] = value
        return result

    def __str__(self):
        return "Config(" + dump_as_json(self.as_dict()) + ")"

    def update_template(self, template_dict):
        """
        Update the configuration with a template.
        :param template (dict): Template to update the configuration with.
        :return: self
        eg:
        template = {
            "OUT": "my_path_to_output",
        }
        """
        self.un_freeze()  # Ensure the configuration is mutable
        def _update_list(list_val):
            for i, itm in enumerate(list_val):
                if isinstance(itm, Config):
                    itm.update_template(template_dict)
                elif isinstance(itm, str):
                    nval = render_template(itm, template_dict)
                    if nval != itm:
                        list_val[i] = nval
                elif isinstance(itm, list):
                    _update_list(itm)
        for key, value in self.__dict__.items():
            if isinstance(value, Config):
                value.update_template(template_dict)
            elif isinstance(value, list):
                _update_list(value)
            elif isinstance(value, str):
                nval = render_template(value, template_dict)
                if nval != value:
                    setattr(self, key, nval)
        if "_config_layers" in self.__dict__:
            object.__setattr__(self, "_config_layers", render_config_value(self.__dict__["_config_layers"], template_dict))
        self.freeze()  # Freeze the configuration after updating
        return self

    def dump_str(self, indent=2):
        """
        Dump the configuration as a YAML string.
        :param indent: Indentation level for YAML formatting.
        :return: YAML formatted string of the configuration.
        """
        return yaml.dump(self.as_dict(),
                         default_flow_style=False,
                         indent=indent, allow_unicode=True)

    def freeze(self):
        """
        Freeze the configuration, making it immutable.
        :return: self
        """
        for _, value in self.__dict__.items():
            if isinstance(value, Config):
                value.freeze()
            elif isinstance(value, list):
                for v in value:
                    if isinstance(v, Config):
                        v.freeze()
        self._freeze = True
        return self

    def un_freeze(self):
        """
        Unfreeze the configuration, making it mutable again.
        :return: self
        """
        for _, value in self.__dict__.items():
            if isinstance(value, Config):
                value.un_freeze()
            elif isinstance(value, list):
                for v in value:
                    if isinstance(v, Config):
                        v.un_freeze()
        self._freeze = False
        return self


    def __setattr__(self, name, value):
        """
        Set an attribute of the configuration.
        :param name: Name of the attribute.
        :param value: Value to set.
        :return: None
        """
        if name != "_freeze":
            if getattr(self, "_freeze", False) == True:
                raise RuntimeError("Configuration is frozen, cannot modify.")
        super().__setattr__(name, value)

    def __getattr__(self, name):
        """
        Get an attribute of the configuration.
        :param name: Name of the attribute.
        :return: Value of the attribute.
        """
        if name in self.__dict__:
            return self.__dict__[name]
        return Config()  # Return an empty Config object if the attribute does not exist

    def has_attr(self, name):
        return name in self.__dict__

    def merge_from(self, other):
        """
        Merge another Config object into this one.
        :param other: Another Config object to merge from.
        :return: self
        """
        if not isinstance(other, Config):
            raise TypeError("Can only merge from another Config instance.")
        return self.merge_from_dict(other.as_dict())

    def merge_from_dict(self, data, skip_include=False, *, literal_values=False):
        """
        Merge configuration from a dictionary.
        :param data: Dictionary containing configuration.
        :param skip_include: Whether to treat top-level include as a loader directive.
        :return: self
        """
        if not isinstance(data, dict):
            raise TypeError("Can only merge from a dictionary.")
        for key, value in data.items():
            if skip_include and key == "include":
                continue
            literal = literal_values or isinstance(value, ReferencedValue)
            if isinstance(value, ReferencedValue):
                value = value.value
            if literal and ("[" in key or "]" in key):
                self._set_value_by_tokens(self._parse_override_key(key), value, literal=True)
            elif not literal and self._should_apply_merge_override(key, value):
                self.set_value(key, value)
            elif isinstance(value, dict):
                if self.has_attr(key) and isinstance(getattr(self, key), Config):
                    getattr(self, key).merge_from_dict(value, literal_values=literal)
                else:
                    setattr(self, key, Config().merge_from_dict(value, literal_values=literal))
            else:
                setattr(self, key, self._to_config_value(value))
        return self

    def _should_apply_merge_override(self, key, value):
        if not isinstance(key, str):
            return False
        if "[" in key or "]" in key:
            return True
        if value == "@delete":
            return self._override_target_exists(key)
        if isinstance(value, str):
            if (value.startswith("@@") or value.startswith("@base64:")) and self._override_target_exists(key):
                return True
            if value.startswith("+") and self._override_target_is_list(key):
                return True
        return False

    def _override_target_exists(self, key):
        try:
            tokens = self._parse_override_key(key)
            current = self
            for token in tokens[:-1]:
                if isinstance(token, str):
                    if not isinstance(current, Config) or not current.has_attr(token):
                        return False
                    current = getattr(current, token)
                else:
                    if not isinstance(current, list):
                        return False
                    index = self._normalize_list_index(token["index"], len(current), False)
                    if token["size"] != 1:
                        return False
                    current = current[index]

            target = tokens[-1]
            if isinstance(target, str):
                return isinstance(current, Config) and current.has_attr(target)
            if not isinstance(current, list):
                return False
            self._normalize_list_index(target["index"], len(current), target["size"] == 0)
            return True
        except Exception:
            return False

    def _override_target_is_list(self, key):
        try:
            tokens = self._parse_override_key(key)
            current = self
            for token in tokens[:-1]:
                if isinstance(token, str):
                    if not isinstance(current, Config) or not current.has_attr(token):
                        return False
                    current = getattr(current, token)
                else:
                    if not isinstance(current, list):
                        return False
                    index = self._normalize_list_index(token["index"], len(current), False)
                    if token["size"] != 1:
                        return False
                    current = current[index]
            target = tokens[-1]
            return isinstance(target, str) and isinstance(current, Config) and current.has_attr(target) and isinstance(getattr(current, target), list)
        except Exception:
            return False

    def set_value(self, key, value):
        """
        Set a value in the configuration. Support extending list with string value
            if the original value is a list and the new value is a string with '+' prefix.
        Also support list item overrides with ``path[index[:size]]`` syntax.
        :param key: Key of the value to set. eg a.b.c
        :param value: Value to set.
        :return: self
        """
        if getattr(self, "_freeze", False) == True:
            raise RuntimeError("Configuration is frozen, cannot modify.")
        tokens = self._parse_override_key(key)
        value = self._decode_override_value(value)
        self._set_value_by_tokens(tokens, value)
        return self

    def _set_value_by_tokens(self, tokens, value, *, literal=False):
        current = self
        for token in tokens[:-1]:
            if isinstance(token, str):
                if (isinstance(current, Config) and not current.has_attr(token) and value is not _DELETE_OVERRIDE
                        and tokens[0] in {"common", "single", "multi", "global", "management", "deployment", "services", "ui", "logging", "agent_run"}):
                    setattr(current, token, Config())
                current = self._get_config_attr(current, token)
            else:
                current = self._get_list_item(current, token, allow_insert=False)

        target = tokens[-1]
        if isinstance(target, str):
            self._set_attr_value(current, target, value, literal=literal)
        elif value is _DELETE_OVERRIDE:
            self._delete_list_items(current, target)
        else:
            self._set_list_items(current, target, value)

    def _set_attr_value(self, current, target_key, value, *, literal=False):
        if not isinstance(current, Config):
            raise TypeError(f"Cannot set attribute '{target_key}' on non-Config value.")
        if value is _DELETE_OVERRIDE:
            if not current.has_attr(target_key):
                raise AttributeError(f"Configuration does not have attribute '{target_key}'")
            delattr(current, target_key)
            return
        old_value = getattr(current, target_key, None)
        if not literal and isinstance(old_value, list) and isinstance(value, str):
            if value.startswith('+'):
                value = old_value + [value[1:]]
        setattr(current, target_key, self._to_config_value(value))

    def _get_config_attr(self, current, attr_name):
        if not isinstance(current, Config):
            raise TypeError(f"Cannot access attribute '{attr_name}' on non-Config value.")
        if not current.has_attr(attr_name):
            raise AttributeError(f"Configuration does not have attribute '{attr_name}'")
        return getattr(current, attr_name)

    def _get_list_item(self, current, index_token, allow_insert):
        if not isinstance(current, list):
            raise TypeError("Configuration override target is not a list.")
        index = self._normalize_list_index(index_token["index"], len(current), allow_insert)
        if index_token["size"] != 1:
            raise ValueError("Only single list indexes can be used before the final override path token.")
        return current[index]

    def _set_list_items(self, current, index_token, value):
        if not isinstance(current, list):
            raise TypeError("Configuration override target is not a list.")
        index = self._normalize_list_index(index_token["index"], len(current), index_token["size"] == 0)
        if index_token["size"] == 0:
            current.insert(index, self._to_config_value(value))
            return
        end = index + index_token["size"]
        if end > len(current):
            raise IndexError("List override range is out of range.")
        current[index:end] = [self._to_config_value(value) for _ in range(index_token["size"])]

    def _delete_list_items(self, current, index_token):
        if not isinstance(current, list):
            raise TypeError("Configuration override target is not a list.")
        index = self._normalize_list_index(index_token["index"], len(current), False)
        if index_token["size"] == 0:
            return
        end = index + index_token["size"]
        if end > len(current):
            raise IndexError("List override range is out of range.")
        del current[index:end]

    def _normalize_list_index(self, index, list_len, allow_end):
        if index < 0:
            index += list_len
        max_index = list_len if allow_end else list_len - 1
        if index < 0 or index > max_index:
            raise IndexError("List override index is out of range.")
        return index

    def _to_config_value(self, value):
        if isinstance(value, dict):
            return Config(value)
        if isinstance(value, list):
            return [self._to_config_value(item) for item in value]
        return value

    def _parse_override_key(self, key):
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Configuration override key must be a non-empty string.")
        tokens = []
        for part in key.split('.'):
            if not part:
                raise ValueError(f"Invalid configuration override key '{key}'.")
            name, selectors = self._parse_override_key_part(part, key)
            if name:
                tokens.append(name)
            tokens.extend(selectors)
        return tokens

    def _parse_override_key_part(self, part, full_key):
        match = re.match(r"^([^\[\]]*)", part)
        name = match.group(1)
        rest = part[len(name):]
        selectors = []
        while rest:
            match = re.match(r"^\[(-?\d+)(?::(\d*))?\]", rest)
            if not match:
                raise ValueError(f"Invalid list override syntax in key '{full_key}'.")
            size = 1 if match.group(2) is None or match.group(2) == "" else int(match.group(2))
            selectors.append({"index": int(match.group(1)), "size": size})
            rest = rest[match.end():]
        if not name and not selectors:
            raise ValueError(f"Invalid configuration override key '{full_key}'.")
        return name, selectors

    def _decode_override_value(self, value):
        if not isinstance(value, str):
            return value
        if value == "@delete":
            return _DELETE_OVERRIDE
        if value.startswith("@base64:"):
            return self._str_b64_decode(value[len("@base64:"):])
        return self._unescape_override_string(value)

    def _unescape_override_string(self, value):
        result = []
        index = 0
        while index < len(value):
            if value[index] != "@":
                result.append(value[index])
                index += 1
                continue
            if index + 1 < len(value) and value[index + 1] == "@":
                result.append("@")
                index += 2
                continue
            raise ValueError("Single '@' is reserved in override values; use '@@' for a literal '@'.")
        return "".join(result)

    def _str_b64_decode(self, value):
        try:
            decoded_bytes = base64.b64decode(value)
            return decoded_bytes.decode('utf-8')
        except Exception as e:
            raise ValueError(f"Failed to decode base64 string: {e}")

    def get_value(self, key, default=None):
        """
        Get a value from the configuration.
        :param key: Key of the value to get. eg a.b.c
        :param default: Default value to return if the key does not exist.
        :return: Value of the key if it exists, otherwise default.
        """
        keys = key.split('.')
        current = self
        for k in keys[:-1]:
            if not isinstance(current, Config) or not current.has_attr(k):
                return default
            current = getattr(current, k)
        if not isinstance(current, Config) or not current.has_attr(keys[-1]):
            return default
        return getattr(current, keys[-1], default)

    def __getitem__(self, key):
        """
        Get a value from the configuration using dictionary-like access.
        :param key: Key of the value to get. eg a.b.c
        :return: Value of the key if it exists, otherwise raises KeyError.
        """
        if not isinstance(key, str):
            raise TypeError("Key must be a string.")
        assert self.has_attr(key), f"Configuration does not have attribute '{key}'"
        return self.get_value(key)

    def set_values(self, values):
        """
        Set multiple values in the configuration.
        :param values: Dictionary of key-value pairs to set.
        :return: self
        """
        if values is None:
            return self
        if not isinstance(values, list):
            values = [values]
        for v in values:
            if not isinstance(v, dict):
                raise TypeError("Configuration override values must be a dict or a list of dicts.")
            for key, value in v.items():
                self.set_value(key, value)
        return self


def build_runtime_config(
    cfg: Config,
    runtime_config_keys: Optional[List[str]] = None,
    launch_context: Optional[Dict[str, Any]] = None,
    plugin_python_paths: Optional[List[str]] = None,
    snapshot_hooks: Optional[List[Any]] = None,
) -> Dict[str, Any]:
    """Build the non-secret runtime snapshot shared with workspace consumers."""
    if not isinstance(cfg, Config):
        raise TypeError("Runtime config can only be built from a Config instance.")

    runtime_options = cfg.get_value("runtime_options", None)
    if runtime_options is None:
        runtime_options = {}
    elif isinstance(runtime_options, Config):
        runtime_options = runtime_options.as_dict()
    elif isinstance(runtime_options, dict):
        runtime_options = dict(runtime_options)
    else:
        raise TypeError("Configuration value 'runtime_options' must be a mapping.")

    template_values = cfg.__dict__.get("_temp_cfg")
    if not isinstance(template_values, dict):
        raise ValueError("Configuration is missing resolved DUT/OUT template values.")
    dut = template_values.get("DUT")
    output = template_values.get("OUT")
    if not isinstance(dut, str) or not dut.strip():
        raise ValueError("Resolved configuration value 'DUT' must be a non-empty string.")
    if not isinstance(output, str) or not output.strip():
        raise ValueError("Resolved configuration value 'OUT' must be a non-empty string.")
    ucagent_python_path = str(_current_ucagent_python_path())
    if not (Path(ucagent_python_path) / "ucagent" / "__init__.py").is_file():
        raise ValueError(
            "Cannot resolve the current UCAgent Python import path."
        )
    plugin_import_roots = [
        str(path) for path in (plugin_python_paths or []) if str(path).strip()
    ]
    for plugin_root_text in plugin_import_roots:
        if not Path(plugin_root_text).is_absolute() or not Path(plugin_root_text).is_dir():
            raise ValueError(
                "Plugin Python import path must be an existing absolute "
                f"directory: {plugin_root_text}"
            )

    result = {
        "schema_version": 1,
        "DUT": dut,
        "OUT": output,
        "ucagent_python_path": ucagent_python_path,
        "runtime_options": runtime_options,
    }
    progress_file = cfg.get_value("vmanager.progress_file")
    if progress_file is not None:
        result["progress_file"] = progress_file
    if plugin_import_roots:
        # plugin import roots feed skill-script PYTHONPATH resolution
        result["plugin_python_paths"] = plugin_import_roots
    plugin_options = {}
    for key in runtime_config_keys or []:
        value = cfg.get_value(key, None)
        if isinstance(value, bool) or value is None or isinstance(value, str):
            plugin_options[key] = value
        elif isinstance(value, int):
            plugin_options[key] = value
        elif isinstance(value, float) and value == value and abs(value) != float("inf"):
            plugin_options[key] = value
        else:
            raise ValueError(
                f"Declared runtime config value {key!r} must be a finite JSON scalar."
            )
    if plugin_options:
        result["plugin_options"] = plugin_options
    for hook in snapshot_hooks or []:
        snapshot_sections = getattr(hook, "snapshot_sections", None)
        if snapshot_sections is None:
            continue
        sections = snapshot_sections(cfg)
        if not isinstance(sections, dict) or not all(
            isinstance(key, str) and key.strip() for key in sections
        ):
            raise ValueError(
                f"Runtime snapshot hook {type(hook).__name__} must contribute "
                "a mapping with non-empty string keys."
            )
        for key, value in sections.items():
            if key in FRAMEWORK_RUNTIME_CONFIG_KEYS or key in result:
                raise ValueError(
                    f"Runtime snapshot hook {type(hook).__name__} cannot "
                    f"contribute reserved or duplicate key {key!r}."
                )
            if not _is_json_safe(value):
                raise ValueError(
                    f"Runtime snapshot hook {type(hook).__name__} contributed "
                    f"a non-JSON-safe value for {key!r}."
                )
            result[key] = value
    if launch_context is not None:
        result["launch_context"] = dict(launch_context)
    return result


def _is_json_safe(value: Any) -> bool:
    """Return whether *value* can round-trip through the JSON snapshot."""
    if value is None or isinstance(value, (str, bool)):
        return True
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return value == value and abs(value) != float("inf")
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _is_json_safe(item)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return all(_is_json_safe(item) for item in value)
    return False


def validate_runtime_config(data: Any, snapshot_hooks: Optional[List[Any]] = None) -> Dict[str, Any]:
    """Validate a runtime snapshot before it is consumed.

    Framework-owned keys are always validated; sections contributed by plugin
    runtime hooks are validated by their owning hook when the hooks are
    available, and by their owner's own consumers otherwise.
    """
    if not isinstance(data, dict):
        raise ValueError("Resolved runtime config must be a JSON object.")
    if data.get("schema_version") != 1:
        raise ValueError("Resolved runtime config has an unsupported schema_version.")
    for key in ("DUT", "OUT"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(
                f"Resolved runtime config value '{key}' must be a non-empty string."
            )
    ucagent_python_path = data.get("ucagent_python_path")
    if not isinstance(ucagent_python_path, str) or not ucagent_python_path.strip():
        raise ValueError(
            "Resolved runtime config value 'ucagent_python_path' must be a "
            "non-empty string."
        )
    import_root = Path(ucagent_python_path)
    if not import_root.is_absolute():
        raise ValueError(
            "Resolved runtime config value 'ucagent_python_path' must be an "
            "absolute path."
        )
    if not (import_root / "ucagent" / "__init__.py").is_file():
        raise ValueError(
            "Resolved runtime config value 'ucagent_python_path' does not contain "
            "an importable ucagent package. Restart UCAgent for this workspace to "
            "regenerate .ucagent/runtime_config.json."
        )
    if import_root.resolve() != _current_ucagent_python_path():
        raise ValueError(
            "Resolved runtime config value 'ucagent_python_path' does not match the "
            "currently running UCAgent package. Restart UCAgent for this workspace "
            "to regenerate .ucagent/runtime_config.json."
        )
    plugin_python_paths = data.get("plugin_python_paths")
    if plugin_python_paths is not None:
        if not isinstance(plugin_python_paths, list) or not plugin_python_paths:
            raise ValueError(
                "Resolved runtime config value 'plugin_python_paths' must be a "
                "non-empty list."
            )
        for plugin_root_text in plugin_python_paths:
            if (
                not isinstance(plugin_root_text, str)
                or not plugin_root_text.strip()
                or not Path(plugin_root_text).is_absolute()
            ):
                raise ValueError(
                    "Resolved runtime config value 'plugin_python_paths' must "
                    "contain non-empty absolute path strings."
                )
            if not Path(plugin_root_text).is_dir():
                raise ValueError(
                    f"Resolved runtime config plugin Python path was not found: "
                    f"{plugin_root_text}. Restart UCAgent for this workspace "
                    "to regenerate .ucagent/runtime_config.json."
                )

    runtime_options = data.get("runtime_options")
    if not isinstance(runtime_options, dict):
        raise ValueError("Resolved runtime config has no runtime_options mapping.")
    if "progress_file" in data:
        validate_progress_file(data["progress_file"])
    plugin_options = data.get("plugin_options")
    if plugin_options is not None:
        if not isinstance(plugin_options, dict):
            raise ValueError("Resolved runtime config plugin_options must be a mapping.")
        for key, value in plugin_options.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("Resolved runtime plugin option keys must be non-empty strings.")
            if not isinstance(value, (str, int, float, bool, type(None))):
                raise ValueError(
                    f"Resolved runtime plugin option {key!r} must be a JSON scalar."
                )
            if isinstance(value, float) and (
                value != value or abs(value) == float("inf")
            ):
                raise ValueError(
                    f"Resolved runtime plugin option {key!r} must be finite."
                )
    launch_context = data.get("launch_context")
    if launch_context is not None:
        if not isinstance(launch_context, dict):
            raise ValueError("Resolved runtime config launch_context must be a mapping.")
        expected_launch_keys = {
            "config_file",
            "plugin_selectors",
            "applications",
            "workflow_ref",
            "workflow_config_file",
        }
        if set(launch_context) != expected_launch_keys:
            raise ValueError(
                "Resolved runtime launch_context must contain exactly config_file, "
                "applications, plugin_selectors, workflow_ref, and workflow_config_file."
            )
        for key in ("config_file", "workflow_ref", "workflow_config_file"):
            value = launch_context[key]
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(
                    f"Resolved runtime launch_context.{key} must be null or a non-empty string."
                )
        applications = launch_context["applications"]
        if not isinstance(applications, list) or any(not isinstance(value, str) or not value.strip() for value in applications):
            raise ValueError("Resolved runtime launch_context.applications must be a list of application selectors.")
        selectors = launch_context["plugin_selectors"]
        if not isinstance(selectors, list) or any(
            not isinstance(value, str) or not value.strip() for value in selectors
        ):
            raise ValueError(
                "Resolved runtime launch_context.plugin_selectors must be a list of non-empty strings."
            )
    for hook in snapshot_hooks or []:
        validate_sections = getattr(hook, "validate_runtime_snapshot", None)
        if validate_sections is not None:
            validate_sections(data)
    return data


def save_runtime_config(
    workspace: str,
    cfg: Config,
    runtime_config_keys: Optional[List[str]] = None,
    launch_context: Optional[Dict[str, Any]] = None,
    plugin_python_paths: Optional[List[str]] = None,
    snapshot_hooks: Optional[List[Any]] = None,
) -> Path:
    """Persist resolved runtime values for skills and other workspace consumers."""
    runtime_path = Path(
        get_abs_path_cwd_ucagent(workspace, RUNTIME_CONFIG_FILENAME)
    )
    runtime_data = validate_runtime_config(
        build_runtime_config(
            cfg,
            runtime_config_keys=runtime_config_keys,
            launch_context=launch_context,
            plugin_python_paths=plugin_python_paths,
            snapshot_hooks=snapshot_hooks,
        ),
        snapshot_hooks=snapshot_hooks,
    )
    save_json_file(str(runtime_path), runtime_data)
    return runtime_path


def load_runtime_config(workspace: str) -> Dict[str, Any]:
    """Load the shared resolved runtime snapshot from a workspace."""
    runtime_path = Path(workspace) / ".ucagent" / RUNTIME_CONFIG_FILENAME
    if not runtime_path.is_file():
        raise FileNotFoundError(
            f"Resolved runtime config not found: {runtime_path}. "
            "Start UCAgent for this workspace before using runtime consumers."
        )
    return validate_runtime_config(load_json_file(str(runtime_path)))


def find_file_in_paths(filename, search_paths):
    """
    Search for a file in a list of directories.
    :param filename: Name of the file to search for.
    :param search_paths: List of directories to search in.
    :return: Full path to the file if found, otherwise None.
    """
    if filename.startswith('/'):
        # If the filename is an absolute path, return it directly
        if os.path.isfile(filename):
            return filename
        else:
            return None
    for path in search_paths:
        full_path = os.path.join(path, filename)
        if os.path.isfile(full_path):
            return full_path
    return None


def _environment_sources(node, substitutions, sources, prefix="", ancestors=()):
    """Associate substitution offsets with their YAML scalar paths, including folded strings."""
    if id(node) in ancestors:
        return
    if isinstance(node, yaml.MappingNode):
        for key, child in node.value:
            if isinstance(key, yaml.ScalarNode):
                path = f"{prefix}.{key.value}" if prefix else key.value
                _environment_sources(child, substitutions, sources, path, (*ancestors, id(node)))
    elif isinstance(node, yaml.ScalarNode):
        for index, name, present in substitutions:
            if node.start_mark.index <= index < node.end_mark.index:
                sources.setdefault(prefix, {})[name] = present


def load_yaml_with_env_vars(file_path, *, environment=None, used_keys=None, sources=None):
    """Load YAML after environment-variable substitution.

    Supports negated boolean scalars like ``not true`` and ``-false``.
    """
    with open(file_path, 'r', encoding='utf-8') as file:
        content = file.read()
    substitutions = [] if sources is not None else None
    rendered = replace_bash_var(content, os.environ if environment is None else environment,
                                yaml_quoted=True, used_keys=used_keys, substitutions=substitutions)
    loader = UCAgentConfigLoader(rendered)
    try:
        node = loader.get_single_node()
        if node is None:
            return None
        if substitutions:
            _environment_sources(node, substitutions, sources)
        return loader.construct_document(node)
    finally:
        loader.dispose()


def _normalize_include_value(include_value, config_file):
    if include_value is None:
        return []
    if isinstance(include_value, str):
        return [include_value]
    if not isinstance(include_value, list):
        raise TypeError(f"Config include in '{config_file}' must be a string or a list of strings.")
    for include_file in include_value:
        if not isinstance(include_file, str) or not include_file.strip():
            raise TypeError(f"Config include in '{config_file}' must be a string or a list of strings.")
    return include_value


def _resolve_include_file(include_file, parent_config_file):
    include_file = os.path.expanduser(include_file)
    if os.path.isabs(include_file):
        if os.path.isfile(include_file):
            return os.path.abspath(include_file)
        raise FileNotFoundError(f"Included config file '{include_file}' not found.")

    parent_dir = os.path.dirname(os.path.abspath(parent_config_file))
    found_file = find_file_in_paths(include_file, [parent_dir])
    if found_file is not None:
        return os.path.abspath(found_file)
    raise FileNotFoundError(
        f"Included config file '{include_file}' not found relative to "
        f"'{parent_dir}'."
    )


# Mission prompt keys that a task workflow loaded through the framework
# selected workflow baseline extends instead of replacing: the workflow's system prompt
# is appended to the framework's and the tips lists are concatenated.
WORKFLOW_APPEND_KEYS = (
    "mission.prompt.system",
    "mission.prompt.tips.always",
    "mission.prompt.tips.random",
)


def _get_config_path_values(cfg, dotted_keys):
    """Read current values for dotted key paths; unreachable paths map to None."""
    values = {}
    for dotted_key in dotted_keys:
        try:
            values[dotted_key] = cfg.get_value(dotted_key)
        except AttributeError:
            values[dotted_key] = None
    return values


def _set_config_path_value(cfg, dotted_key, value):
    """Set a canonical mapping path, creating absent intermediate sections."""
    keys = dotted_key.split(".")
    target = cfg
    for key in keys[:-1]:
        if not target.has_attr(key):
            setattr(target, key, Config())
        target = getattr(target, key)
    setattr(target, keys[-1], Config(value) if isinstance(value, dict) else value)


def _merge_config_file(cfg, config_file, loaded_configs, renderer=None, loading_stack=None, append_keys=None,
                       application_root=None):
    """
    Merge a config file into cfg, honoring include directives and load dedup.
    :param append_keys: Dotted keys whose effective str/list values after this
        file and its includes are appended to the original configuration.
        Includes retain ordinary override semantics within that layer.
    """
    if renderer is None:
        renderer = ConfigFileRender()
    config_file = os.path.realpath(config_file)
    if config_file in loaded_configs:
        info(f"Config file '{config_file}' already loaded, ignore.")
        return cfg
    if loading_stack is None:
        loading_stack = []
    if config_file in loading_stack:
        cycle = loading_stack[loading_stack.index(config_file):] + [config_file]
        raise ValueError(f"Config include cycle detected: {' -> '.join(cycle)}")

    loading_stack.append(config_file)
    try:
        data = renderer.prepare(config_file, renderer.read(config_file), application_root=application_root)
        if references := renderer.environment_sources.get(Path(config_file)):
            cfg.__dict__.setdefault("_config_environment", {})[config_file] = references

        append_bases = _get_config_path_values(cfg, append_keys or ())

        for include_file in _normalize_include_value(data.get("include"), config_file):
            if "{" in include_file or "}" in include_file:
                renderer.has_references = True
            try:
                include_config_file, include_root = renderer.locate(include_file, config_file, application_root, include=True)
            except UnresolvedConfigTemplate as error:
                if not (renderer.discover or renderer.preview):
                    raise
                if renderer.preview:
                    renderer.pending.append(str(error))
                continue
            _merge_config_file(cfg, include_config_file, loaded_configs, renderer, loading_stack,
                               application_root=include_root)

        resolved = renderer.resolve_layer(data)
        _declared_paths(resolved, config_file)
        if any(key.split(".", 1)[0] in _PRIVATE_FIELDS | {"_temp_cfg"} for key in resolved):
            raise ValueError(f"Internal configuration fields cannot be supplied in {config_file}")
        if any(value is not None and (key == "agent_run" or key.startswith("agent_run."))
               for key, value in flatten_config_values(resolved).items()):
            raise ValueError(f"agent_run is reserved for the launcher. Remove it from {config_file}.")
        if renderer.discover or renderer.pending:
            # Positions only become meaningful after all list splices have been rendered.
            resolved = {
                key: value for key, value in resolved.items()
                if "[" not in key or (renderer.discover and _is_discovery_key(key))
            }
        cfg.merge_from_dict(resolved, skip_include=True)
        if renderer.validate_layer and not renderer.pending:
            renderer.validate_layer(cfg, resolved, config_file)
        layers = cfg.__dict__.setdefault("_config_layers", [])
        layers.append({"source": config_file, "kind": "file", "values": deepcopy(resolved)})
        sources = dict(cfg.__dict__.get("_config_sources", {}))
        sources.update({key: config_file for key in flatten_config_values(resolved)})
        object.__setattr__(cfg, "_config_sources", sources)

        for dotted_key, base in append_bases.items():
            try:
                merged = cfg.get_value(dotted_key)
            except AttributeError:
                merged = None
            if base is None or merged is None or merged == base:
                continue
            if (renderer.discover or renderer.preview) and is_reference(merged):
                continue
            if isinstance(base, str) and isinstance(merged, str):
                value = base.rstrip("\n") + "\n\n" + merged.strip("\n") + "\n"
            elif isinstance(base, list) and isinstance(merged, list):
                value = base + merged
            else:
                raise TypeError(
                    f"Cannot append configuration value of '{dotted_key}' from "
                    f"'{config_file}': expected str+str or list+list, got "
                    f"{type(base).__name__}+{type(merged).__name__}."
                )
            _set_config_path_value(cfg, dotted_key, value)

        loaded_configs.append(config_file)
        info(f"Load config from '{config_file}' completed.")
        return cfg
    finally:
        loading_stack.pop()


def resolve_workflow_pointer_path(workflow_selector):
    """File declarations are anchored during loading. Direct API paths belong to the caller."""
    selector = os.fspath(workflow_selector)
    module = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_.]*):(.+)", selector)
    if not module:
        return str(Path(selector).expanduser().resolve())
    spec = importlib.util.find_spec(module[1])
    if spec is None:
        raise FileNotFoundError(f"Workflow module {module[1]!r} not found")
    base = (Path(next(iter(spec.submodule_search_locations))) if spec.submodule_search_locations
            else Path(spec.origin).parent).resolve()
    path = (base / module[2]).resolve()
    if Path(module[2]).is_absolute() or not path.is_relative_to(base):
        raise ValueError(f"Workflow path must remain inside {module[1]!r}")
    return str(path)


def resolve_user_config_file(config_file, *, cwd=None):
    """Select exactly one project file. Never look in the package or home as a fallback."""
    directory = Path(cwd or os.getcwd()).resolve()
    target_file = Path(config_file or "config.yaml").expanduser()
    if config_file is None and (directory / ".ucagent/workspace.json").is_file():
        from .workspace_identity import read_workspace_identity
        if read_workspace_identity(directory).get("config_is_input"):
            return None
    path = directory / target_file
    return str(path.resolve()) if path.is_file() else None


def _declared_paths(values, file):
    """Resolve file references at their declaration site, before a worker changes cwd."""
    def local(value):
        if not isinstance(value, str) or not value or "{" in value or ":" in value:
            return value
        return str((Path(file).parent / Path(value).expanduser()).resolve())

    for key, child in (("skill", "extra_path"), ("management", "task_config")):
        node = values.get(key)
        if isinstance(node, dict) and child in node:
            node[child] = local(node[child])
    if "workflow_config_file" in values:
        values["workflow_config_file"] = local(values["workflow_config_file"])
    plugin = values.get("plugin")
    if isinstance(plugin, dict) and isinstance(plugin.get("search_paths"), list):
        plugin["search_paths"] = [local(value) for value in plugin["search_paths"]]
    management = values.get("management")
    if isinstance(management, dict):
        targets = management.get("target_configs")
        if isinstance(targets, dict):
            management["target_configs"] = {key: local(value) for key, value in targets.items()}
        profiles = management.get("profiles")
        if isinstance(profiles, dict):
            for profile in profiles.values():
                if isinstance(profile, dict) and "config" in profile:
                    profile["config"] = local(profile["config"])


def _language(renderer, files, overrides, default):
    """Read selection data before loading locale text, sharing cached documents."""
    seen = set()
    def declarations(file):
        path = Path(file).resolve()
        if path in seen:
            return
        seen.add(path)
        data = renderer.read(path)
        for ref in _normalize_include_value(data.get("include"), str(path)):
            if "{" in ref or ":" in ref:
                continue
            child, _ = renderer.locate(ref, path, include=True)
            yield from declarations(child)
        if "lang" in data:
            yield data["lang"]

    lang = default
    for file in files:
        if file and Path(file).is_file():
            for name in declarations(file):
                lang = name
    for item in overrides if isinstance(overrides, list) else [overrides or {}]:
        lang = item.get("lang", lang)
    if not isinstance(lang, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", lang):
        raise ValueError("Invalid language identifier")
    return lang


def get_config(
    config_file=None,
    cfg_override=None,
    workspace=None,
    workflow_config_file=None,
    *, renderer=None, discovery=False, config_cwd=None, auto_config=True,
):
    """Merge declarations within each scope before projecting role settings.

    Bind the project to config_file or the caller's config.yaml (config_cwd).
    A worker uses its owner's selection, including the absence of a file.
    Discover the language first, then merge package and locale, selected
    workflow, personal settings, managed defaults, project, workspace,
    profile and explicit request. Discovery defers task-dependent references.
    """
    # A file can be reached through multiple includes or entry points.
    loaded_configs = []
    renderer = renderer or ConfigFileRender(discover=discovery)

    default_config_file = os.path.abspath(os.path.join(os.path.dirname(__file__), "../setting.yaml"))
    assert os.path.isfile(default_config_file), f"Default configuration file '{default_config_file}' not found."
    cfg = Config()
    _merge_config_file(cfg, default_config_file, loaded_configs, renderer)

    home = Path.home()
    personal = home / ".ucagent/setting.yaml"
    identity = None
    inherited = local = None
    if workspace is not None:
        root = Path(workspace).resolve()
        local = root / ".ucagent/setting.yaml"
        if (root / ".ucagent/workspace.json").is_file():
            from .workspace_identity import read_workspace_identity
            identity = read_workspace_identity(root)
            if identity["kind"] == "workflow":
                inherited = root.parent / ".ucagent/setting.yaml"
                if config_file is None:
                    auto_config = False
    user_config_file_path = (resolve_user_config_file(config_file, cwd=config_cwd)
                             if (auto_config and LAUNCH_CONFIG.get() is None) or config_file is not None else None)
    if config_file is not None and not user_config_file_path:
        raise FileNotFoundError(f"Config file '{config_file}' not found")
    if identity and identity.get("has_source_selection") and user_config_file_path and Path(user_config_file_path).is_relative_to(root):
        renderer.staged_root = root
    lang = _language(renderer, (personal, user_config_file_path, local),
                     cfg_override, cfg.get_value("lang", "zh"))
    renderer.lang = lang
    locale = Path(default_config_file).parent / "core/locales" / f"{lang}.yaml"
    if not locale.is_file():
        raise FileNotFoundError(f"Language configuration file '{locale}' not found")
    _merge_config_file(cfg, str(locale), loaded_configs, renderer)

    # framework mission prompts before the task workflow layer extends them;
    # the workflow baseline appends to these values instead of replacing them
    framework_mission_prompts = _get_config_path_values(cfg, WORKFLOW_APPEND_KEYS)

    # The launcher supplies one selected workflow baseline. A framework-only
    # configuration omits it.
    workflow_start = len(cfg.__dict__["_config_layers"])
    if workflow_config_file is not None:
        workflow_config_path = os.path.abspath(os.fspath(workflow_config_file))
        if not os.path.isfile(workflow_config_path):
            raise FileNotFoundError(
                f"Workflow config file '{workflow_config_file}' was not found."
            )
        if os.path.realpath(workflow_config_path) not in loaded_configs:
            for dotted_key, framework_value in framework_mission_prompts.items():
                if framework_value is not None:
                    _set_config_path_value(cfg, dotted_key, framework_value)
        _merge_config_file(
            cfg, workflow_config_path, loaded_configs, renderer,
            append_keys=WORKFLOW_APPEND_KEYS,
        )

    # Only the framework and the selected workflow (including its fragments)
    # declare option names. User files and CLI overrides supply values.
    layers = cfg.__dict__["_config_layers"]
    if any("runtime_options.agent_model_enabled" in flatten_config_values(layer["values"])
           for layer in layers[workflow_start:]):
        raise ValueError("agent_model_enabled is a framework option. Set it in task configuration.")
    declarations = [layers[0], *layers[workflow_start:]]
    option_names = {path.split(".", 2)[1] for layer in declarations
                    for path in flatten_config_values(layer["values"]) if path.startswith("runtime_options.")}
    object.__setattr__(cfg, "_runtime_option_names", option_names)
    tool_names = {path.split(".", 2)[1] for layer in declarations
                  for path in flatten_config_values(layer["values"]) if path.startswith("tools.")}
    object.__setattr__(cfg, "_tool_option_names", tool_names)

    for path in (personal,):
        if path and path.is_file():
            _merge_config_file(cfg, str(path), loaded_configs, renderer)
    launch_context = LAUNCH_CONFIG.get()
    if launch_context is None and inherited and inherited.is_file():
        # Direct Python callers may open a numbered workspace without a worker grant.
        # Inherit only task defaults and declared plugin lookup paths from its owner.
        owner = Config()
        _merge_config_file(owner, str(inherited), [], ConfigFileRender(discover=True))
        defaults = owner.get_value("management.task_defaults")
        values = defaults.as_dict() if isinstance(defaults, Config) else {}
        if paths := owner.get_value("plugin.search_paths"):
            values["plugin"] = {"search_paths": list(paths)}
        launch_context = {"layers": [{"kind": "file", "source": str(inherited), "values": values}]}
    launch_context = launch_context or {}
    for layer in launch_context.get("layers", []):
        cfg.merge_from_dict(layer["values"])
        if renderer.validate_layer and not renderer.pending:
            renderer.validate_layer(cfg, layer["values"], layer["source"])
        cfg.__dict__.setdefault("_config_layers", []).append(deepcopy(layer))
        cfg.__dict__.setdefault("_config_sources", {}).update({
            key: layer["source"] for key in flatten_config_values(layer["values"])})

    for path in (user_config_file_path, local):
        if path and Path(path).is_file():
            _merge_config_file(cfg, str(path), loaded_configs, renderer)

    # A stopped execution may have inherited the absence of a setting. A later
    # file edit must not silently insert it into the managed worker's projection.
    for key in launch_context.get("clear", ()):
        parent, _, field = key.rpartition(".")
        section = cfg.get_value(parent)
        if isinstance(section, Config) and section.has_attr(field):
            delattr(section, field)

    # Apply indexed edits only after the referenced lists have been expanded.
    if renderer.pending and cfg_override:
        overrides = cfg_override if isinstance(cfg_override, list) else [cfg_override]
        cfg_override = [{key: val for key, val in item.items() if "[" not in key} for item in overrides]
    explicit = cfg_override if isinstance(cfg_override, list) else [cfg_override or {}]
    for patch in explicit:
        for key in patch:
            if key.split(".", 1)[0] in _PRIVATE_FIELDS | {"_temp_cfg"}:
                raise ValueError("Internal configuration fields cannot be supplied as overrides")
    overrides = [*launch_context.get("overrides", []), *explicit]
    sources = dict(cfg.__dict__.get("_config_sources", {}))
    for override in overrides:
        rendered = render_config_value(override, renderer.context) if renderer.context else override
        try:
            cfg.set_values(rendered)
        except AttributeError as error:
            raise ValueError(f"Invalid configuration override: {error}") from error
        if renderer.validate_layer and not renderer.pending:
            renderer.validate_layer(cfg, rendered, "startup override")
        # Record decoded values at their declared paths, without pinning untouched defaults.
        values = Config()
        for key in rendered:
            current = cfg.get_value(key)
            if "[" not in key:
                _set_config_path_value(values, key, deepcopy(Config({"value": current}).as_dict()["value"]))
        cfg.__dict__.setdefault("_config_layers", []).append({
            "source": "startup override", "kind": "override", "values": values.as_dict()})
        sources.update({key: "startup override" for key in flatten_config_values(rendered)})
    for layer in launch_context.get("overrides", []):
        for key, expected in flatten_config_values(layer).items():
            if key.startswith("agent_run.") or key == "runtime_options.agent_mode":
                if cfg.get_value(key) != expected:
                    raise ValueError(f"{key} must match the scheduled execution")
    object.__setattr__(cfg, "_config_sources", sources)
    if cfg.get_value("lang") != lang:
        raise ValueError("The language must be selected before workflow rendering")
    object.__setattr__(cfg, "_explicit_overrides", deepcopy(overrides))
    object.__setattr__(cfg, "_user_config_file", user_config_file_path)
    object.__setattr__(cfg, "_loaded_config_files", list(loaded_configs))
    return cfg.freeze()


def discovery_overrides(
    overrides: object,
) -> list[dict]:
    """Return only overrides needed before a plugin workflow is selected."""

    if overrides is None:
        return []
    values = overrides if isinstance(overrides, list) else [overrides]
    return [{key: value} for item in values for key, value in item.items() if _is_discovery_key(key)]


def _is_discovery_key(key):
    """Identify settings consumed while selecting a task or a launch mode."""
    return key in {"lang", "workflow_config_file", "applications", "plugin", "plugin.selectors", "plugin.search_paths", "runtime_options", "agent_run", "multi", "global", "deployment", "management", "services", "ui", "logging", "skill", "single"} or key.startswith(
        ("applications[", "plugin.selectors[", "plugin.search_paths[", "runtime_options.", "agent_run.", "global.", "multi.", "management.", "deployment.", "services.", "ui.", "logging.", "skill.", "single.")
    )
