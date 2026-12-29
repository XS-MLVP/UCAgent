# -*- coding: utf-8 -*-
"""Shared runtime helpers for verification artifacts, configuration, and services."""

import copy
import shutil
import socket
import stat
from collections.abc import Sequence
from ucagent.util.log import info, warning
from ucagent.util.file_policy import is_file_writeable
import os
from typing import List, Union
import json
import importlib
import re
import time
import inspect
import fnmatch
import ast
import codecs
import locale
from pathlib import Path, PurePosixPath
import yaml
from collections import OrderedDict
from contextvars import ContextVar
import math
import subprocess
import selectors
import signal
import tempfile
import threading
import heapq


def format_stage_elapsed(seconds):
    """Format live or finished stage duration consistently for local and remote displays."""
    if seconds < 1:
        return ""
    seconds = int(seconds)
    parts = [(seconds // 3600, "h", 1), (seconds // 60 % 60, "m", 2), (seconds % 60, "s", 2)]
    return " ".join(f"{value:0{width}d}{unit}" for value, unit, width in parts if value)


def fmt_time_deta(sec: Union[int, float, str, None], abbr: bool = False) -> str:
    """
    Format time duration in seconds to a human-readable string.

    Args:
        sec: Time duration in seconds.
        abbr: Whether to use abbreviated format.

    Returns:
        Formatted string representing the time duration.
    """
    if sec is None:
        return "N/A"
    if isinstance(sec, str):
        if sec.isdigit():
            sec = int(sec)
        else:
            return sec
    sec = int(sec)
    s = sec % 60
    m = (sec // 60) % 60
    h = sec // 3600
    if h >= 24:
        days, hours = divmod(h, 24)
        hour_part = f"{hours:02d}h " if hours else ""
        return f"{days}d {hour_part}{m:02d}m {s:02d}s"
    deta_time = f"{h:02d}:{m:02d}:{s:02d}"
    if abbr:
        if h > 0:
            deta_time = f"{h}h {m:02d}m {s:02d}s"
        elif m > 0:
            deta_time = f"{m}m {s:02d}s"
        else:
            deta_time = f"{s}s"
    return deta_time


def fmt_time_stamp(sec: Union[int, float], fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """
    Format a time duration in seconds to a string.

    Args:
        sec: Time duration in seconds.
        fmt: Format string (default is "%Y-%m-%d %H:%M:%S").

    Returns:
        Formatted time string.
    """
    if sec is None:
        return "N/A"
    if isinstance(sec, str):
        return sec
    if isinstance(sec, (int, float)):
        return time.strftime(fmt, time.localtime(sec))
    raise ValueError(f"Unsupported type for sec: {type(sec)}. Expected int or float.")


def is_text_file(file_path: str) -> bool:
    """
    Check if a file is a text file by attempting to read it.

    Args:
        file_path: Path to the file.

    Returns:
        True if the file is a text file, False otherwise.
    """
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            f.read(1000)  # Read a small portion of the file
            return True
    except UnicodeDecodeError:
        return False
    except Exception:
        return False


def get_file_size(file_path):
    """
    Get the size of a file in bytes.
    :param file_path: Path to the file.
    :return: Size of the file in bytes.
    """
    try:
        return os.path.getsize(file_path)
    except OSError:
        return 0  # Return 0 if the file does not exist or is inaccessible


def bytes_to_human_readable(size):
    """
    Convert bytes to a human-readable format.
    :param size: Size in bytes.
    :return: Human-readable string representation of the size.
    """
    if size < 1024:
        return f"{size} B"
    elif size < 1024 ** 2:
        return f"{size / 1024:.2f} KB"
    elif size < 1024 ** 3:
        return f"{size / (1024 ** 2):.2f} MB"
    else:
        return f"{size / (1024 ** 3):.2f} GB"


def load_json_file(path: str):
    """
    Load a JSON file from the specified path.
    :param path: Path to the JSON file.
    :return: Parsed JSON data.
    """
    assert os.path.exists(path), f"JSON file {path} does not exist."
    json_file = os.path.join(path)
    with open(json_file, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
            return data
        except json.JSONDecodeError as e:
            raise ValueError(f"Error decoding JSON from file {json_file}: {e}")
        except Exception as e:
            raise RuntimeError(f"Unexpected error while loading JSON file {json_file}: {e}")


def save_json_file(path: str, data):
    """
    Save data to a JSON file at the specified path.
    :param path: Path to the JSON file.
    :param data: Data to be saved (should be JSON serializable).
    """
    dir_name = os.path.dirname(path)
    if dir_name and not os.path.exists(dir_name):
        os.makedirs(dir_name, exist_ok=True)
    target_dir = dir_name or os.curdir
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target_dir,
            prefix=f".{os.path.basename(path)}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            temp_name = f.name
            json.dump(data, f, indent=4, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_name, path)
    except TypeError as e:
        raise ValueError(f"Data provided is not JSON serializable: {e}")
    except Exception as e:
        raise RuntimeError(f"Unexpected error while saving JSON file {path}: {e}")
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)

def get_abs_path_cwd_ucagent(workspace, path):
    """
    Get the absolute path of a file or directory in the workspace.
    :param workspace: The workspace directory.
    :param path: The relative or absolute path to be resolved.
    :return: The absolute path.
    """
    ucagent_path = os.path.abspath(workspace + os.sep + ".ucagent")
    if not os.path.exists(ucagent_path):
        os.makedirs(ucagent_path)
    return os.path.abspath(ucagent_path + os.sep + path)


def validate_progress_file(file_name):
    """The checkpoint selector is a filename, never a relative or absolute path."""
    if not isinstance(file_name, str) or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*\.json', file_name) is None:
        raise ValueError('vmanager.progress_file must be a JSON filename in .ucagent')


def ucagent_info_path(workspace, file_name=None):
    """Resolve a workflow's progress file without creating or changing the workspace."""
    if file_name is None:
        file_name = 'ucagent_info.json'
    validate_progress_file(file_name)
    directory = Path(workspace).resolve() / '.ucagent'
    path = directory / file_name
    if path.resolve() != path:
        raise ValueError('Workflow progress must not use a symbolic link')
    return str(path)


def save_ucagent_info(workspace, info: dict, *, file_name=None):
    """
    Save UCAgent information to a JSON file in the workspace.
    :param workspace: The workspace directory where the file will be saved.
    :param info: The UCAgent information to be saved.
    """
    assert os.path.exists(workspace), f"Workspace {workspace} does not exist."
    info_path = ucagent_info_path(workspace, file_name)
    Path(info_path).parent.mkdir(exist_ok=True)
    save_json_file(info_path, info)


def load_ucagent_info(workspace, *, file_name=None) -> dict:
    """
    Load UCAgent information from a JSON file in the workspace.
    :param workspace: The workspace directory where the file is located.
    :return: The loaded UCAgent information.
    """
    from ucagent.util.progress import read_progress
    return read_progress(ucagent_info_path(workspace, file_name))



def rm_workspace_prefix(workspace: str, path: str) -> dict:
    """
    Remove the workspace prefix from the keys in a dictionary.
    :param workspace: The workspace directory to be removed from the keys.
    :param path: The path to the file or directory.
    :return: A path with the workspace prefix removed.
    """
    workspace = os.path.abspath(workspace)
    if path.startswith(os.sep):
        path = path[1:]
    abs_path = os.path.abspath(os.path.join(workspace, path))
    assert abs_path.startswith(workspace), f"Path {abs_path} is not under workspace {workspace}."
    path = abs_path.replace(workspace, "")
    if path.startswith(os.sep):
        path = path[1:]
    return path if path else "."


def import_class_from_str(class_path: str, modue: None = None):
    """
    Import a class from a string like 'module.submodule.ClassName'
    """
    if "." not in class_path:
        assert modue is not None, "Module must be provided if class_path does not contain a dot."
        return getattr(modue, class_path)
    module_path, class_name = class_path.rsplit(".", 1)
    module = importlib.import_module(module_path)
    return getattr(module, class_name)


def append_python_path(py_path: list):
    """
    Append paths to sys.path for Python module imports.
    :param py_path: List of paths to be added to sys.path.
    """
    import sys
    if isinstance(py_path, str):
        py_path = [py_path]
    for p in py_path:
        if not os.path.exists(p):
            raise FileNotFoundError(f"Path {p} does not exist.")
        if os.path.isfile(p):
            p = os.path.dirname(p)
        p = os.path.abspath(p)
        if p not in sys.path:
            sys.path.append(p)


TEMPLATE_VARIABLE = re.compile(r"\{\s*([A-Za-z_][\w.-]*)\s*\}")


def render_template(template: str, kwargs) -> str:
    """
    Render a template string with the provided keyword arguments.
    :param template: The template string to be rendered.
    :param kwargs: Keyword arguments to be used in the template.
    :return: The rendered string.
    """
    if not isinstance(template, str):
        return template
    tvalue = template.strip()
    if (tvalue.count("{") == tvalue.count("}") == 1) and \
       (tvalue.startswith("{") and tvalue.endswith("}")):
        key = tvalue.replace("}", "").replace("{", "").strip()
        if isinstance(kwargs, dict):
            target = kwargs.get(key)
        else:
            target = getattr(kwargs, key, None)
        if target is not None:
            return target
        return template
    else:
        for k in re.findall(r"\{[^{}]*\}", template):
            key = str(k).replace("}", "").replace("{", "").strip()
            if isinstance(kwargs, dict):
                target = kwargs.get(key)
            else:
                target = getattr(kwargs, key, None)
            if target is not None:
                template = template.replace(k, str(target))
        return template


def render_config_value(value, context):
    """Render YAML values, including nulls supplied as standalone template variables."""
    if isinstance(value, dict):
        return {key: render_config_value(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [render_config_value(item, context) for item in value]
    if isinstance(value, str):
        variable = TEMPLATE_VARIABLE.fullmatch(value.strip())
        if variable and variable[1] in context:
            return context[variable[1]]
        return render_template(value, context)
    return value


def fill_template(data, template_data):
    if template_data is None:
        return data
    if isinstance(data, str):
        return render_template(data, template_data)
    elif isinstance(data, list):
        return [fill_template(d, template_data) for d in data]
    elif isinstance(data, (dict, OrderedDict)):
        ret = OrderedDict()
        for k, v in data.items():
            k = render_template(k, template_data)
            v = render_template(v, template_data)
            ret[k] = v
        return ret
    return data


def find_files_by_regex(workspace, pattern):
    """
    Find files in a workspace that match a given regex pattern.
    """
    matched_files = []
    assert os.path.exists(workspace), f"Workspace {workspace} does not exist."
    abs_workspace = os.path.abspath(workspace)
    def __find(p):
        regex = re.compile(p)
        for root, dirs, files in os.walk(abs_workspace):
            for filename in files:
                if regex.search(filename):
                    f = os.path.abspath(os.path.join(root, filename))
                    matched_files.append(
                        f.removeprefix(abs_workspace + os.sep)
                    )
    if isinstance(pattern, str):
        pattern = [pattern]
    for p in pattern:
        __find(p)
    return list(set(matched_files))


def find_files_by_glob(workspace, pattern):
    """Find files in a workspace that match a given glob pattern."""
    import glob

    assert os.path.exists(workspace), f"Workspace {workspace} does not exist."
    if isinstance(pattern, str):
        pattern = [pattern]
    abs_workspace = os.path.abspath(workspace)
    ret = set()

    def __find(p):
        for f in glob.glob(os.path.join(abs_workspace, p), recursive=True):
            ret.add(f.removeprefix(abs_workspace + os.sep))

    for p in pattern:
        __find(p)
    return list(ret)


def find_files_by_pattern(workspace, pattern, ignore_warn=False):
    """Find files in a workspace that match a given pattern, which can be either a glob or regex."""

    def is_regex_pattern(s: str) -> bool:
        try:
            re.compile(s)
            return True
        except re.error:
            return False
    if isinstance(pattern, str):
        pattern = [pattern]
    ret = []
    for p in pattern:
        if os.path.isfile(workspace + os.path.sep + p):
            ret.append(p)
            continue
        # first try glob
        new_p = find_files_by_glob(workspace, p)
        # if no files found, try regex
        if not new_p and is_regex_pattern(p):
            new_p += find_files_by_regex(workspace, p)
        if len(new_p) < 1 and not ignore_warn:
            warning(f"No files found in workspace {workspace} matching pattern: {p}")
            continue
        ret += new_p
    return list(set(ret))


def dump_as_json(data):
    """
    Convert a dictionary to a JSON string with pretty formatting.
    """
    if isinstance(data, str):
        return data
    return json.dumps(data, indent=4, ensure_ascii=False) #.replace("\\n", "\n").replace("\\", "")

def copytree_incremental(src_dir, dst_dir, enable_skill_list=[], disable_skill_list=[], *, on_copy=None):
    """
    Incremental copying of directories with skill-based filtering.
    
    :param src_dir: source directory
    :param dst_dir: destination directory
    :param enable_skill_list: list of skills to include (only copy these)
    :param disable_skill_list: list of skills to exclude (copy all except these)
    :return: list of copied skills
    """
    if not os.path.exists(src_dir):
        raise ValueError(f"Source directory {src_dir} does not exist")
    if not os.path.exists(dst_dir):
        os.makedirs(dst_dir)

    # if both are not empty, enable_skill_list is first
    if enable_skill_list and disable_skill_list:
        disable_skill_list = []

    copied_skills = []
    
    # recursively discover skills by SKILL.md. Keep each directory as a separate
    # entry so different paths can contain skills with the same directory name.
    skill_entries = []
    for root, _, files in os.walk(src_dir):
        if "SKILL.md" not in files:
            continue
        skill_name = os.path.basename(root)
        skill_rel_dir = os.path.relpath(root, src_dir)
        skill_entries.append((skill_name, skill_rel_dir, root))
    skill_entries.sort(key=lambda item: item[1])
    
    # determine which skills to copy based on enable_skill_list and disable_skill_list
    skills_to_copy = []
    enable_skill_set = set(enable_skill_list or [])
    disable_skill_set = set(disable_skill_list or [])
    if enable_skill_list:
        skills_to_copy = [
            entry for entry in skill_entries
            if entry[0] in enable_skill_set or entry[1] in enable_skill_set
        ]
    elif disable_skill_list:
        skills_to_copy = [
            entry for entry in skill_entries
            if entry[0] not in disable_skill_set and entry[1] not in disable_skill_set
        ]
    else:
        skills_to_copy = skill_entries
    
    # copy skill
    for skill, skill_rel_dir, src_skill_dir in skills_to_copy:
        if not src_skill_dir or not os.path.exists(src_skill_dir):
            continue
        dst_skill_dir = os.path.join(dst_dir, skill_rel_dir)
        if not os.path.exists(dst_skill_dir):
            os.makedirs(dst_skill_dir)
        for root, dirs, files in os.walk(src_skill_dir):
            rel_path = os.path.relpath(root, src_skill_dir)
            dst_path = os.path.join(dst_skill_dir, rel_path) if rel_path != '.' else dst_skill_dir
            for dirname in dirs:
                dst_subdir = os.path.join(dst_path, dirname)
                if not os.path.exists(dst_subdir):
                    os.makedirs(dst_subdir)
            file_copied = False
            for filename in files:
                src_file = os.path.join(root, filename)
                dst_file = os.path.join(dst_path, filename)
                if os.path.exists(dst_file):
                    os.chmod(dst_file, stat.S_IRUSR | stat.S_IWUSR)
                shutil.copy2(src_file, dst_file)
                if on_copy is not None:
                    on_copy(dst_file)
                file_copied = True
                if os.path.exists(dst_file):
                    try:
                        os.chmod(dst_file, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
                    except OSError as e:
                        warning(f"Failed to set skill file read-only: {dst_file}: {e}")
            if file_copied and skill_rel_dir not in copied_skills:
                copied_skills.append(skill_rel_dir)
    
    return copied_skills


def render_template_dir(workspace, template_dir, kwargs, target_dir=None):
    """
    Render all template files in a directory with the provided keyword arguments.
    :param workspace: The workspace directory where the templates are located.
    :param template_dir: The directory containing the template files.
    :param kwargs: Keyword arguments to be used in the templates.
    :param target_dir: Optional workspace-relative destination directory.
    :return: A dictionary mapping file names to rendered content.
    """
    assert os.path.exists(workspace), f"Workspace {workspace} does not exist."
    assert os.path.exists(template_dir), f"Template directory {template_dir} does not exist."
    import jinja2
    import shutil
    workspace_path = Path(workspace).resolve()
    template_path = Path(template_dir)
    copied_relative_files = []
    for path in template_path.rglob("*"):
        relative_path = path.relative_to(template_path)
        if (
            path.is_file()
            and "__pycache__" not in relative_path.parts
            and path.suffix not in {".pyc", ".pyo"}
        ):
            copied_relative_files.append(relative_path.as_posix())
    ignore_compiled_python = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    if target_dir is None:
        dst_dir = workspace_path / os.path.basename(template_dir)
        if dst_dir.exists():
            shutil.rmtree(dst_dir)
        shutil.copytree(template_dir, dst_dir, ignore=ignore_compiled_python)
    else:
        target_value = render_template(str(target_dir), kwargs)
        target_path = Path(target_value)
        if target_path.is_absolute():
            raise ValueError("Template target must be workspace-relative")
        dst_dir = (workspace_path / target_path).resolve()
        try:
            dst_dir.relative_to(workspace_path)
        except ValueError as exc:
            raise ValueError("Template target must remain inside the workspace") from exc
        if dst_dir == workspace_path:
            raise ValueError("Template target must not be the workspace root")
        dst_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            template_dir,
            dst_dir,
            dirs_exist_ok=True,
            ignore=ignore_compiled_python,
        )
    dst_dir = str(dst_dir)
    rendered_files = []
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(dst_dir), keep_trailing_newline=True)
    for relative_file in copied_relative_files:
        abs_path = os.path.join(dst_dir, relative_file)
        root, fname = os.path.split(abs_path)
        new_fname = jinja2.Template(fname).render(**kwargs)
        new_abs_path = os.path.join(root, new_fname)
        if new_fname != fname:
            os.rename(abs_path, new_abs_path)
            abs_path = new_abs_path
        if not is_text_file(abs_path):
            continue
        info(f"Rendering template file: {abs_path}")
        with open(abs_path, "r", encoding="utf-8") as f:
            content = f.read()
        template = env.from_string(content)
        rendered_content = template.render(**kwargs)
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(rendered_content)
        rendered_files.append(os.path.relpath(abs_path, workspace))
    return rendered_files


def get_template_path(template_name: str, lang:str=None, template_path:str=None) -> str:
    """
    Get the absolute path to a template file.
    :param template_name: The name of the template file.
    :return: The absolute path to the template file.
    """
    if not template_name:
        return None
    if not template_path:
        raise ValueError("A selected template requires its workflow template directory or --template-dir.")
    assert os.path.exists(template_path), f"Template path {template_path} does not exist."
    tmp = os.path.join(template_path, template_name)
    assert os.path.exists(tmp), f"Template {template_name} does not exist at {template_path}."
    return tmp


def fill_dlist_none(data, value, keys=None, json_keys=[]):
    def _conver_json(v):
        assert isinstance(v, str)
        if not v:
            return value
        v = fix_json_string(v)
        try:
            json.loads(v)
            return v
        except json.JSONDecodeError as e:
            v = f"Find Invalid JSON string: {repr(v)} - {e}, set as empty JSON object."
            warning(v)
            return json.dumps({"error": v})
    _keys = keys
    if keys is not None:
        if isinstance(keys, str):
            _keys = [keys]
    if data is None:
        return value
    if not isinstance(data, (dict, list)):
        return data
    if isinstance(data, dict):
        for k, v in data.items():
            if v is None:
                if _keys is not None and k not in _keys:
                    continue
            if k in json_keys and isinstance(v, str):
                data[k] = _conver_json(v)
            else:
                data[k] = fill_dlist_none(v, value, _keys, json_keys)
    elif isinstance(data, list):
        for i, v in enumerate(data):
            data[i] = fill_dlist_none(v, value, _keys, json_keys)
    return data


def format_message_value(value, indent=0):
    """Render structured display data with literal text lines and nested indentation."""
    prefix = " " * indent
    if isinstance(value, dict) and value:
        lines = []
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{prefix}{key}:")
                lines.append(format_message_value(item, indent + 2))
            else:
                parts = str(item).splitlines() or [""]
                lines.append(f"{prefix}{key}: {parts[0]}")
                lines.extend(prefix + "  " + line for line in parts[1:])
        return "\n".join(lines)
    if isinstance(value, list) and value:
        lines = []
        for item in value:
            parts = format_message_value(item, indent + 2).splitlines()
            lines.append(prefix + "- " + parts[0][indent + 2:])
            lines.extend(parts[1:])
        return "\n".join(lines)
    return "\n".join(prefix + line for line in (str(value).splitlines() or [""]))


def get_ai_message_tool_call(msg):
    """Render tool calls once, including literal newlines inside nested task arguments."""
    lines = []
    for title, calls in (("Tool Calls:", msg.tool_calls), ("Invalid Tool Calls:", msg.invalid_tool_calls)):
        if not calls:
            continue
        lines.append(title)
        for call in calls:
            lines.append(f"  {call.get('name', 'Tool')} ({call.get('id')})")
            if call.get("error"):
                lines.append(format_message_value({"Error": call["error"]}, 4))
            lines.append("    Args:")
            lines.append(format_message_value(call.get("args"), 6))
    return "\n".join(lines) if lines else None


def get_func_arg_list(func):
    """
    Get the argument names of a function.
    :param func: The function to inspect.
    :return: A list of argument names.
    """
    if not callable(func):
        raise ValueError("Provided object is not callable.")
    sig = inspect.signature(func)
    return [
        param.name
        for param in sig.parameters.values()
        if param.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]


def list_files_by_mtime(
    directory: str | os.PathLike[str],
    max_files: int = 100,
    subdir: str | Sequence[str] | None = None,
    ignore_patterns: str = "*.pyc,*.log,*.tmp,*.fst,*.dat,*.vcd,*.bin,*.ini,.*",
) -> list[tuple[float, float, str]]:
    """Read a bounded recent-file projection, sharing scans for one second."""
    root = Path(directory).resolve()
    if not root.is_dir() or max_files <= 0:
        return []
    count = int(max_files)
    capacity = max(1000, count)
    targets = (subdir,) if isinstance(subdir, str) else tuple(subdir or ("",))
    key = (str(root), targets, ignore_patterns)
    with _FILE_SCAN_LOCK:
        cached = _FILE_SCAN_CACHE.get(key)
        now = time.monotonic()
        if cached is not None and now - cached[0] <= 1 and cached[1] >= count:
            _FILE_ACTIVITY_CACHE[str(root)] = (cached[0], cached[3])
            wall = time.time()
            return [(wall - mtime, mtime, path) for mtime, path in cached[2][:count]]
    patterns = [pattern.strip() for pattern in ignore_patterns.split(",") if pattern.strip()]
    latest = []
    # Keep only display candidates; never retain a tuple for every file.
    for target in targets:
        for directory_name, dirs, files in os.walk(root / target, followlinks=False):
            relative_dir = Path(directory_name).relative_to(root)
            dirs[:] = [name for name in dirs if not (Path(directory_name) / name).is_symlink() and not any(
                fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(str(relative_dir / name), pattern)
                for pattern in patterns)]
            for name in files:
                relative = str(relative_dir / name)
                if any(fnmatch.fnmatch(relative, pattern) for pattern in patterns):
                    continue
                path = Path(directory_name) / name
                try:
                    item = path.stat()
                except OSError as error:
                    warning(f"Error processing path {path}: {error}")
                    continue
                if not stat.S_ISREG(item.st_mode):
                    continue
                entry = (item.st_mtime, relative)
                if len(latest) < capacity:
                    heapq.heappush(latest, entry)
                elif entry > latest[0]:
                    heapq.heapreplace(latest, entry)
    latest.sort(reverse=True)
    newest = latest[0][0] if latest else None
    with _FILE_SCAN_LOCK:
        _FILE_SCAN_CACHE[key] = (time.monotonic(), min(capacity, 1000), latest[:1000], newest)
        _FILE_SCAN_CACHE.move_to_end(key)
        while len(_FILE_SCAN_CACHE) > 16 or sum(sum(len(path.encode("utf-8")) + 32 for _, path in value[2])
                                              for value in _FILE_SCAN_CACHE.values()) > 2 * 1024 * 1024:
            _FILE_SCAN_CACHE.popitem(last=False)
        _FILE_ACTIVITY_CACHE[str(root)] = (time.monotonic(), newest)
        while len(_FILE_ACTIVITY_CACHE) > 64:
            del _FILE_ACTIVITY_CACHE[next(iter(_FILE_ACTIVITY_CACHE))]
        wall = time.time()
        return [(wall - mtime, mtime, path) for mtime, path in latest[:count]]


_FILE_ACTIVITY_CACHE: dict[str, tuple[float, float]] = {}
_FILE_SCAN_CACHE = OrderedDict()
_FILE_SCAN_LOCK = threading.RLock()


def newest_file_mtime(
    directory: str | os.PathLike[str],
    max_age: float = 1.0,
) -> float | None:
    """Return the newest regular-file mtime under one directory, reuse-first.

    ``list_files_by_mtime`` underpins the TUI and server changed-files status
    and refreshes a shared scan cache on every call.  This accessor returns
    the cached newest mtime while that scan is younger than ``max_age`` and
    only rescans proactively when the existing logic has not run recently.
    """

    key = str(Path(directory).resolve())
    cached = _FILE_ACTIVITY_CACHE.get(key)
    if cached is not None and time.monotonic() - cached[0] <= max_age:
        return cached[1]
    list_files_by_mtime(directory)
    return _FILE_ACTIVITY_CACHE.get(key, (0.0, None))[1]


def fix_json_string(json_str):
    try:
        json.loads(json_str)
        return json_str
    except json.JSONDecodeError:
        pass
    try:
        py_obj = ast.literal_eval(json_str)
        return json.dumps(py_obj)
    except (SyntaxError, ValueError):
        pass
    fixed = json_str
    in_string = False
    quote_char = None
    i = 0
    result = []
    while i < len(fixed):
        char = fixed[i]
        if char in ["'", '"']:
            if not in_string:
                in_string = True
                quote_char = char
                result.append('"')
            elif char == quote_char and (i == 0 or fixed[i - 1] != "\\"):
                in_string = False
                result.append('"')
            else:
                result.append(char)
        else:
            result.append(char)
        i += 1
    fixed = "".join(result)
    fixed = re.sub(r"([{,])\s*([a-zA-Z0-9_]+)\s*:", r'\1"\2":', fixed)
    fixed = re.sub(r",\s*([}\]])", r"\1", fixed)
    try:
        json.loads(fixed)
        return fixed
    except json.JSONDecodeError:
        return json_str


def import_and_instance_tools(class_list: List[str], module=None):
    """
    Import a list of classes from their string representations.
    :param class_list: List of class strings in the format 'module.ClassName'.
    :param module: Optional module to import from if class_list does not contain a dot.
    :return: A list of imported classes.
    """
    if not class_list:
        return []

    def _attach_call_count(instance):
        if hasattr(instance, "call_count"):
            return instance
        warning(f"Attaching call_count to tool instance of type {type(instance)}")
        instance.__dict__["call_count"] = 0

        def get_new_invoke(old_inv):
            def new_invoke(self, input, config=None, **kwargs):
                self.call_count += 1
                return old_inv(input, config, **kwargs)
            return new_invoke
        def get_new_ainvoke(old_ainv):
            def new_ainvoke(self, input, config=None, **kwargs):
                self.call_count += 1
                return old_ainv(input, config, **kwargs)
            return new_ainvoke
        object.__setattr__(instance, 'invoke', get_new_invoke(object.__getattribute__(instance, "invoke")))
        object.__setattr__(instance, 'ainvoke', get_new_ainvoke(object.__getattribute__(instance, "ainvoke")))
        return instance
    tools = []
    for cls in class_list:
        if "." not in cls:
            assert module is not None, "Module must be provided if class does not contain a dot."
            tools.append(_attach_call_count(getattr(module, cls)()))
        else:
            module_path, class_name = cls.rsplit(".", 1)
            mod = importlib.import_module(module_path)
            tools.append(_attach_call_count(getattr(mod, class_name)()))
    return tools


def get_diff(old_lines, new_lines, file_name):
    import difflib
    diff = "".join(difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=file_name + "(old)",
        tofile=file_name + "(new)",
    ))
    if not diff:
        return "\n[DIFF]\nNo changes detected."
    return "\n[DIFF]\n" + diff


def max_str(str_data, max_size=10):
    if len(str_data) <= max_size:
        return str_data
    return str_data[:max_size] + "..."


def ordered_dict_representer(dumper, data):
    return dumper.represent_dict(data.items())
yaml.add_representer(OrderedDict, ordered_dict_representer)


def yam_str(data: dict) -> str:
    """
    Convert a dictionary to a YAML-formatted string.
    """
    class LiteralStr(str):
        """Custom string class for literal scalar representation"""
        pass
    def represent_literal_str(dumper, data):
        """Custom representer for literal strings"""
        if "\n" in data:
            # Use literal style (|) for multi-line strings
            return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
        else:
            # Use default style for single-line strings
            return dumper.represent_scalar("tag:yaml.org,2002:str", data)

    def process_strings(obj):
        if isinstance(obj, dict):
            ret = OrderedDict()
            for k, v in obj.items():
                ret[k] = process_strings(v)
            return ret
        elif isinstance(obj, list):
            return [process_strings(item) for item in obj]
        elif isinstance(obj, str) and "\n" in obj:
            return LiteralStr(obj)
        else:
            return obj

    processed_data = process_strings(data)
    yaml.add_representer(LiteralStr, represent_literal_str)
    try:
        return yaml.dump(
            processed_data,
            allow_unicode=True,
            default_flow_style=False,
            width=float("inf"),  # Prevent line wrapping
            indent=2,
        )
    finally:
        if LiteralStr in yaml.representer.Representer.yaml_representers:
            del yaml.representer.Representer.yaml_representers[LiteralStr]


def get_str_array_diff(str_list1, str_list2):
    a = sorted([s.strip() for s in str_list1 if s and s.strip()])
    b = sorted([s.strip() for s in str_list2 if s and s.strip()])
    only_in_1 = [s for s in a if s not in b]
    only_in_2 = [s for s in b if s not in a]
    return only_in_1, only_in_2


def replace_bash_var(in_str, data: dict, *, yaml_quoted=False, used_keys=None, substitutions=None):
    """
    Replace bash-like variables in the input string with values from the data dictionary.

    Args:
        in_str (str): template str, eg: "Hello, $(name: Bob)!"
        data (dict): data eg: {'name': 'Alice'}
        yaml_quoted (bool): preserve literal values in double-quoted YAML placeholders.

    Returns:
        str: replaced str eg: "Hello, Alice!"
    """
    pattern = r"\$\(\s*(?P<key>\w+)\s*:\s*(?P<default>[^)\r\n]*?)\s*\)"
    if yaml_quoted:
        pattern = pattern.replace(r"\s*(?P<key>", r"\s*(?!(?:ref|expand)\s*:)(?P<key>", 1)
        # Match surrounding quotes only when one placeholder fills the scalar.
        opening_quote = r'(?P<quoted>(?<![^\s:\[{,])")?'
        closing_quote = r'(?(quoted)"(?=\s|[\]},]|$))'
        pattern = opening_quote + pattern + closing_quote

    def replace_match(match):
        key = match.group("key")
        if used_keys is not None:
            used_keys.add(key)
        default = match.group("default").strip()
        if yaml_quoted and match.group("quoted"):
            if key in data:
                return yaml.safe_dump(str(data[key]), default_style='"', width=float("inf")).rstrip("\n")
            return f'"{default}"'
        return str(data[key]) if key in data else default

    if substitutions is None:
        return re.sub(pattern, replace_match, in_str)

    offset = 0

    def track(match):
        """Record positions in rendered YAML without retaining any substituted values."""
        nonlocal offset
        replacement = replace_match(match)
        key = match.group("key")
        substitutions.append((match.start() + offset, key, key in data))
        offset += len(replacement) - len(match.group())
        return replacement

    return re.sub(pattern, track, in_str)


def make_llm_tool_ret(ret, check_pass=True):
    """Convert the return value to a LLM tool return format."""
    if isinstance(ret, str):
        return ret
    ret_str =  yam_str(ret)
    if isinstance(ret, dict) and check_pass:
        for k in ["check_pass", "complete"]:
            if not ret.get(k, True):
                ret_str += "\n[Important]\nYou MUST check the error messages (or suggestions) above, and fix it."
                break
    return ret_str


def get_ucagent_hook_msg(
    msg_continue,
    msg_cmp,
    msg_exit,
    msg_init,
    msg_wait_hm="",
    workspace=".",
    need_agent_exit=False,
    *,
    status_data=None,
):
    """Pick the hook message for a single observed checkpoint."""
    if status_data is None:
        from ucagent.util.progress import read_progress, runtime_progress_path
        status_data = read_progress(runtime_progress_path(workspace))
    if not status_data:
        return msg_init
    if status_data.get("is_agent_exit", False):
        return msg_exit
    if not need_agent_exit:
        if status_data.get("all_completed", False):
            return msg_cmp
    if status_data.get("is_wait_human_check", False):
        return msg_wait_hm
    return msg_continue


def get_tools_from_cfg(tool_list, cfg: dict):
    """Get tools from configuration"""
    ignore_tools = cfg.get("ignore_tools", [])
    selected_tools = cfg.get("selected_tools", [])
    tools = []
    for t in tool_list:
        ignored = False
        for ig_t in ignore_tools:
            if "*" in ig_t:
                if fnmatch.fnmatch(t.name, ig_t):
                    warning(f"Tool {t.name} is ignored by configuration.")
                    ignored = True
                    break
            else:
                if t.name == ig_t:
                    warning(f"Tool {t.name} is ignored by configuration.")
                    ignored = True
                    break
        if ignored:
            continue
        if selected_tools:
            selected = False
            for sg_t in selected_tools:
                if "*" in sg_t:
                    if fnmatch.fnmatch(t.name, sg_t):
                        tools.append(t)
                        selected = True
                        break
                else:
                    if t.name == sg_t:
                        tools.append(t)
                        selected = True
                        break
            if not selected:
                warning(f"Tool {t.name} is not selected by configuration.")
        else:
            tools.append(t)
    return tools


def find_available_port(start_port=5000, end_port=65000):
    """Find an available port in the given range."""
    for port in range(start_port, end_port + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No available port found in range {start_port}-{end_port}.")


def is_port_free(host: str, port: int) -> bool:
    """Return True if *host:port* is available to bind."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


def _dir_contains_write_entry(directory: str, write_dirs) -> bool:
    """Whether a write entry may declare something strictly inside the directory.

    The check is lexical: the entry must have more segments than the directory
    and agree with it on every shared segment, allowing wildcards.
    """
    directory_parts = PurePosixPath(directory).parts
    for entry in write_dirs:
        entry_parts = PurePosixPath(str(entry)).parts
        if len(entry_parts) <= len(directory_parts):
            continue
        if all(
            fnmatch.fnmatchcase(part, entry_part)
            for part, entry_part in zip(directory_parts, entry_parts)
        ):
            return True
    return False


def chmode_ro_by_pattern(
    workspace,
    pattern_list: str,
    ignore_list: list = ["__pycache__"],
    write_dirs=None,
) -> list:
    """Change file mode to read-only.

    When write_dirs is provided, candidates the write policy allows stay
    writable, as do directories holding declared write entries, so creating
    files inside a carved-out area keeps working.
    """
    file_list = []
    path_list = []
    for file_path_pattern in pattern_list:
        for p in find_files_by_pattern(workspace, file_path_pattern):
            file_path = os.path.abspath(os.path.join(workspace, p))
            if os.path.exists(file_path):
                if os.path.isdir(file_path):
                    for dirpath, dirnames, filenames in os.walk(file_path):
                        for filename in filenames:
                            file_full_path = os.path.join(dirpath, filename)
                            file_list.append(file_full_path)
                        for dirname in dirnames:
                            dir_full_path = os.path.join(dirpath, dirname)
                            path_list.append(dir_full_path)
                    path_list.append(file_path)
                else:
                    file_list.append(file_path)
            else:
                warning(f"File not found for: {file_path}")
    all_list = file_list + path_list
    if write_dirs is not None:
        kept = []
        for candidate in all_list:
            relative = os.path.relpath(candidate, workspace).replace(os.sep, "/")
            allowed, _reason = is_file_writeable(
                relative,
                un_write_dirs=list(pattern_list),
                write_dirs=list(write_dirs),
            )
            if allowed or (
                os.path.isdir(candidate)
                and _dir_contains_write_entry(relative, write_dirs)
            ):
                info(f"Path kept writable by write_dirs policy: {candidate}")
                continue
            kept.append(candidate)
        all_list = kept
    return chmode_ro(all_list, ignore_list)


def chmode_ro(path_list: list, ignore_list: list = ["__pycache__"]):
    """Protect files from writes while preserving executable helper permissions."""
    mfile = stat.S_IREAD | stat.S_IRGRP | stat.S_IROTH
    mpath = mfile | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    for file_path in path_list:
        ignored = False
        for ig in ignore_list:
            if ig in file_path:
                ignored = True
                break
            if "*" in ig:
                if fnmatch.fnmatch(os.path.basename(file_path), ig):
                    ignored = True
                    break
        if ignored:
            info(f"File ignored for setting mode to read-only: {file_path}")
            continue
        if os.path.isdir(file_path):
            os.chmod(file_path, mpath)
        else:
            os.chmod(file_path, mfile | (os.stat(file_path).st_mode & 0o111))
    info(f"Set file mode to read-only completed ({len(path_list)} files).")
    return path_list


def chmode_rw(path_list: list, ignore_list: list = ["__pycache__"]):
    """Set file mode to read-write."""
    mfile = (
        stat.S_IREAD
        | stat.S_IWRITE
        | stat.S_IRGRP
        | stat.S_IWGRP
        | stat.S_IROTH
        | stat.S_IWOTH
    )
    mpath = mfile | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
    for file_path in path_list:
        ignored = False
        for ig in ignore_list:
            if ig in file_path:
                ignored = True
                break
            if "*" in ig:
                if fnmatch.fnmatch(os.path.basename(file_path), ig):
                    ignored = True
                    break
        if ignored:
            info(f"File ignored for setting mode to read-write: {file_path}")
            continue
        if os.path.exists(file_path):
            if os.path.isdir(file_path):
                os.chmod(file_path, mpath)
            else:
                os.chmod(file_path, mfile | (os.stat(file_path).st_mode & 0o111))
        else:
            warning(f"File not found for setting mode to read-write: {file_path}")
    info(f"Set file mode to read-write completed ({len(path_list)} files).")
    return path_list


def match_pattern_list(name: str, pattern_list: list) -> bool:
    """Match basename rules or exact source-relative path/subtree rules."""

    normalized_name = name.replace(os.sep, "/").strip("/")
    for pattern in pattern_list:
        normalized_pattern = str(pattern).replace(os.sep, "/").strip("/")
        if "/" in normalized_pattern:
            if any(character in normalized_pattern for character in "*?["):
                if fnmatch.fnmatch(normalized_name, normalized_pattern):
                    return True
            elif normalized_name == normalized_pattern or normalized_name.startswith(
                normalized_pattern + "/"
            ):
                return True
        elif any(character in normalized_pattern for character in "*?["):
            if fnmatch.fnmatch(normalized_name, normalized_pattern):
                return True
        else:
            if normalized_pattern in normalized_name:
                return True
    return False


def _remove_sync_node(path):
    """Remove one destination node without following a symbolic link."""
    if stat.S_ISDIR(os.lstat(path).st_mode):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def sync_dir_to(
    source_dir,
    target_dir,
    ignore_pattern_list=None,
    _relative_root="",
):
    """Incrementally sync a file tree, preserving symlink text without visiting targets.

    Roots must be separate real directories. Ignore patterns match basenames or
    source-relative POSIX paths. Regular files copy on newer mtime or changed permissions;
    links are compared by target text. Removed and type-changed nodes are replaced
    without following destination links. Special source nodes fail explicitly.
    """
    ignore_pattern_list = list(ignore_pattern_list or [])
    source_root = os.path.abspath(source_dir)
    target_root = os.path.abspath(target_dir)
    if os.path.realpath(source_root) != source_root or not os.path.isdir(source_root):
        raise ValueError(f"Source must be a real directory without symlink ancestors: {source_dir}")
    if os.path.realpath(target_root) != target_root:
        raise ValueError(f"Target must not have symlink ancestors: {target_dir}")
    common = os.path.commonpath([source_root, target_root])
    if common in (source_root, target_root):
        raise ValueError("Source and target directories must not overlap")
    os.makedirs(target_dir, exist_ok=True)
    source_items = set()
    for item in os.listdir(source_dir):
        relative_item = "/".join(part for part in (_relative_root, item) if part)
        if match_pattern_list(item, ignore_pattern_list) or match_pattern_list(relative_item, ignore_pattern_list):
            continue
        source_items.add(item)
        source = os.path.join(source_dir, item)
        target = os.path.join(target_dir, item)
        source_mode = os.lstat(source).st_mode
        if not (stat.S_ISREG(source_mode) or stat.S_ISDIR(source_mode) or stat.S_ISLNK(source_mode)):
            raise ValueError(f"Unsupported source node: {source}")
        target_mode = os.lstat(target).st_mode if os.path.lexists(target) else None
        same_type = target_mode is not None and stat.S_IFMT(source_mode) == stat.S_IFMT(target_mode)
        if target_mode is not None and not same_type:
            _remove_sync_node(target)
        if stat.S_ISLNK(source_mode):
            link_text = os.readlink(source)
            if not same_type or os.readlink(target) != link_text:
                if same_type:
                    os.unlink(target)
                os.symlink(link_text, target)
        elif stat.S_ISDIR(source_mode):
            sync_dir_to(source, target, ignore_pattern_list, relative_item)
        elif (not same_type or os.path.getmtime(source) > os.path.getmtime(target)
              or (source_mode ^ target_mode) & 0o7777):
            shutil.copy2(source, target, follow_symlinks=False)
    for item in os.listdir(target_dir):
        relative_item = "/".join(part for part in (_relative_root, item) if part)
        if match_pattern_list(item, ignore_pattern_list) or match_pattern_list(relative_item, ignore_pattern_list):
            continue
        if item not in source_items:
            _remove_sync_node(os.path.join(target_dir, item))
    return target_dir

def copy_skill_files(cfg, workspace, plugin_skill_paths=None, *, on_copy=None):
    """Copy configured and active-plugin Skill collections to a workspace.

    Args:
        cfg: Configuration object
        workspace: Workspace directory path
        plugin_skill_paths: Plugin-name and Skill-root pairs contributed by active plugins.
    """
    dst_path = get_workspace_skill_root(workspace)
    copy_tasks = []
    # additional skills path
    if cfg.skill.extra_path:
        extra_skill_path = os.path.abspath(cfg.skill.extra_path)
        copy_tasks.append((extra_skill_path, os.path.join(dst_path, "ext")))
    for plugin_name, plugin_skill_path in plugin_skill_paths or []:
        source = os.path.abspath(plugin_skill_path)
        target = os.path.join(dst_path, "ext", plugin_name)
        copy_tasks.append((source, target))
    # Copy skills to workspace
    for src_path, target_path in copy_tasks:
        if os.path.exists(src_path):
            copied_skills = copytree_incremental(
                src_path, target_path, enable_skill_list=cfg.skill.enable_skill_list,
                disable_skill_list=cfg.skill.disable_skill_list, on_copy=on_copy,
            )
            if copied_skills:
                info(f"Copy {len(copied_skills)} new skill file(s)")
        else:
            info(f"Skills not found at {src_path}, skipping")


def get_workspace_skill_root(workspace):
    return get_abs_path_cwd_ucagent(workspace, "skills")


# A worker sets this token for nested command-line backend calls. Each worker
# has its own context; cancellation never crosses into another operation.
PROCESS_CANCELLATION = ContextVar("ucagent_process_cancellation", default=None)


def run_shell_process(
    cwd, command, output_fc=None, *, cancel_event=None, interrupted_fc=None,
    idle_timeout=0, activity_fc=None, termination_grace=1.0, output_limit=1048576, env=None,
    timeout=0,
):
    """Run a POSIX process group. Strings use the shell, argv lists execute directly.

    A positive timeout limits total elapsed execution even during output.

    Output is delivered as decoded chunks before process exit. Any output byte
    or positive activity probe refreshes the idle deadline. Cancellation sends
    TERM, then KILL after the grace period; the direct child is always reaped.
    Background processes in this operation's group are also cleaned up when
    the shell exits. Detached daemons belong to a service owner, not this API.
    """
    if os.name != "posix":
        raise NotImplementedError("Managed shell process groups require POSIX.")
    shell = isinstance(command, str)
    if shell:
        if not command.strip():
            raise ValueError("Shell command cannot be empty")
    elif not isinstance(command, list) or not command or not all(isinstance(arg, str) for arg in command) or not command[0]:
        raise ValueError("Expected a nonempty executable and string arguments")
    for name, value in (("timeout", timeout), ("idle_timeout", idle_timeout), ("termination_grace", termination_grace)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} must be a finite non-negative number")
    if type(output_limit) is not int or output_limit < 1:
        raise ValueError("output_limit must be a positive integer")
    if cancel_event is None:
        cancel_event = PROCESS_CANCELLATION.get()
    if cancel_event is not None and cancel_event.is_set():
        return {"pid": None, "returncode": None, "reason": "cancelled", "stdout": "", "stderr": "", "truncated": False}
    decoders = {name: codecs.getincrementaldecoder(locale.getpreferredencoding(False))(errors="replace")
                for name in ("stdout", "stderr")}
    process = subprocess.Popen(command, shell=shell, cwd=cwd, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               bufsize=0, start_new_session=True, env=env)
    streams = {"stdout": process.stdout, "stderr": process.stderr}
    captured = {name: "" for name in streams}
    truncated = False
    started = last_activity = time.monotonic()
    stop_at = None
    reason = "completed"
    activity_marks = []
    try:
        with selectors.DefaultSelector() as selector:
            for name, stream in streams.items():
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ, name)
            while True:
                now = time.monotonic()
                if stop_at is None:
                    cancelled = ((cancel_event is not None and cancel_event.is_set())
                                 or (interrupted_fc is not None and interrupted_fc()))
                    if cancelled:
                        reason = "cancelled"
                        stop_at = now
                    elif process.poll() is not None:
                        stop_at = now
                    elif timeout and now - started >= timeout:
                        reason = "timeout"
                        stop_at = now
                    if stop_at is not None:
                        # Do not skip group cleanup just because the shell exited.
                        try:
                            os.killpg(process.pid, signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                if stop_at is not None and now - stop_at >= termination_grace:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    if now - stop_at > termination_grace + 1 and selector.get_map():
                        raise RuntimeError("Output pipes remained open after process-group cleanup")
                wait = 0.05
                if timeout and stop_at is None:
                    wait = min(wait, max(0, started + timeout - time.monotonic()))
                for key, _ in selector.select(timeout=wait):
                    try:
                        chunk = os.read(key.fd, 65536)
                    except BlockingIOError:
                        continue
                    if chunk:
                        last_activity = time.monotonic()
                    else:
                        selector.unregister(key.fileobj)
                    text = decoders[key.data].decode(chunk, final=not chunk)
                    if text:
                        value = captured[key.data] + text
                        truncated = truncated or len(value) > output_limit
                        captured[key.data] = value[-output_limit:]
                        if output_fc is not None:
                            output_fc(key.data, text)
                if process.poll() is not None and not selector.get_map():
                    break
                # Probe after polling: files/tools may progress during the wait.
                # Timestamp the observation after the probe, which can itself take time.
                if stop_at is None:
                    active = False
                    if activity_fc is not None:
                        try:
                            active = bool(activity_fc(activity_marks))
                        except Exception:
                            # An unavailable probe cannot establish that a tool is idle.
                            active = True
                    if active or activity_marks:
                        last_activity = time.monotonic()
                        activity_marks.clear()
                # Account for output and side-channel activity before the idle decision.
                if (stop_at is None and process.poll() is None and idle_timeout
                        and time.monotonic() - last_activity >= idle_timeout):
                    reason = "timeout"
                    stop_at = time.monotonic()
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
    except KeyboardInterrupt:
        reason = "cancelled"
    finally:
        # Exception paths (including failed output callbacks) have the same owner.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        finally:
            process.wait()
            for stream in streams.values():
                stream.close()
    return {"pid": process.pid, "returncode": process.returncode, "reason": reason,
            **captured, "truncated": truncated}


def process_bash_cmd(
    CWD, cmd, echo_func, interrupted_fc=None, idle_timeout=None, activity_fc=None,
):
    """Run a backend command using shared streaming, cancellation and group cleanup.

    Keep the backend's line-oriented return contract. A timeout remains a
    retryable failure, while explicit cancellation resets its failure budget.
    Activity probes retain the mutable marks contract used by MCP tools.
    """
    output_lines = []
    buffers = {"stdout": "", "stderr": ""}

    def on_output(stream, text):
        """Deliver complete lines while retaining partial output until stream end."""
        lines = (buffers[stream] + text).splitlines(keepends=True)
        buffers[stream] = ""
        if lines and not lines[-1].endswith(("\n", "\r")):
            buffers[stream] = lines.pop()
        for line in lines:
            line = line.strip()
            output_lines.append(line)
            if echo_func is not None:
                echo_func(line)

    info(f"Executing bash command: {cmd}")
    result = run_shell_process(CWD, cmd, on_output, interrupted_fc=interrupted_fc,
                               idle_timeout=idle_timeout or 0, activity_fc=activity_fc)
    for tail in buffers.values():
        if tail:
            output_lines.append(tail.strip())
            if echo_func is not None:
                echo_func(tail.strip())
    code = result["returncode"]
    if result["reason"] == "timeout" and not code:
        code = 124
    info(f"Bash command finished with return code {code} ({result['reason']}).")
    return code, output_lines, result["reason"] == "cancelled"


def local_ip() -> str:
    """Best-effort local IP (non-loopback)."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except Exception:
        return "127.0.0.1"
