"""Task-free management operations and argparse actions."""

import argparse
from contextlib import redirect_stdout
import io
import json
import os
import sys
from pathlib import Path

import ucagent
from ucagent.core.plugins import Plugin, PluginError
from ucagent.version import __version__
from ucagent.util.config import discovery_overrides

current_dir = str(Path(ucagent.__file__).resolve().parent)

class CheckAction(argparse.Action):
    """Custom action for --check flag that exits after checking."""
    def __init__(self, option_strings, dest, **kwargs):
        """Configure the action arity and state."""
        super().__init__(option_strings, dest, nargs=0, **kwargs)

    def __call__(self, parser, namespace, values, option_string=None):
        """Execute the requested management action and report its exit status."""
        do_check()
        parser.exit()


class HookMessageAction(argparse.Action):
    """Custom action for --hook-message flag."""
    def __init__(self, option_strings, dest, **kwargs):
        """Configure the action arity and state."""
        super().__init__(option_strings, dest, nargs=1, **kwargs)
        self.need_agent_exit = kwargs.get("need_agent_exit", True)

    def __call__(self, parser, namespace, values, option_string=None):
        """Execute the requested management action and report its exit status."""
        from ucagent.util.functions import get_ucagent_hook_msg
        from ucagent.util.progress import read_progress, runtime_progress_path
        # Hook stdout is a protocol response; config-loading logs must not enter it.
        with redirect_stdout(io.StringIO()):
            success, continue_msg, stop_msg = get_interaction_messages(values[0])
            msg = ""
            status_data = {}
            if success:
                status_data = read_progress(runtime_progress_path("."))
                msg = get_ucagent_hook_msg(
                    msg_continue=continue_msg, msg_cmp=stop_msg, msg_exit=stop_msg,
                    msg_init=continue_msg, msg_wait_hm="", workspace=".",
                    need_agent_exit=self.need_agent_exit, status_data=status_data,
                )
        if not success:
            parser.exit(1)
        if msg:
            print(msg.strip())
            parser.exit(0)
        terminal = bool(
            status_data.get("is_agent_exit", False)
            or status_data.get("is_wait_human_check", False)
            or (
                status_data.get("all_completed", False)
                and not self.need_agent_exit
            )
        )
        if terminal:
            parser.exit(0)
        print(
            "Hook message is not configured for the current active state.",
            file=sys.stderr,
        )
        parser.exit(1)


def upgrade(extra_pip_args: str = "") -> None:
    """Upgrade using the running interpreter and configured source mirrors."""
    import subprocess
    exargs = extra_pip_args.split() if extra_pip_args.strip() else []
    print(f"Upgrading UCAgent from GitHub main branch using Python {sys.version.split()[0]}...")
    print(f"Python executable: {sys.executable}")
    for url in ["https://github.com/XS-MLVP",
                "https://www.gitlink.org.cn/XS-MLVP",
                "https://gitee.com/mirrors/"
                ]:
        try:
            # Use the same Python interpreter that is currently running
            source_url = f'git+{url}/UCAgent@main'
            print(f"Trying to upgrade from {source_url} ...")
            cmd = [sys.executable, '-m', 'pip', 'install', '--timeout', '5', '--upgrade',
                source_url] + exargs
            print(f"Running command: {' '.join(cmd)}")
            result = subprocess.run(
                cmd,
                check=True,
                text=True
            )
            print("\nUCAgent upgraded successfully!")
            print("Please restart your terminal or run 'hash -r' to refresh the command cache.")
            sys.exit(0)
        except Exception as e:
            print(f"\nUnexpected error during upgrade: {e}")
            print(f"Failed to upgrade UCAgent from {url}. Trying next source...")
    sys.exit(1)


def do_check() -> None:
    """Check current default configurations."""
    import glob
    def echo_g(msg: str):
        """Print a successful self-check observation."""
        print(f"\033[92m{msg}\033[0m")
    def echo_r(msg: str):
        """Print a failed self-check observation."""
        print(f"\033[91m{msg}\033[0m")
    def check_exist(msg, file_path: str, indent=0):
        """Report each matching path or the missing path pattern."""
        indent_str = '  ' * indent
        file_list = glob.glob(file_path)  # expand wildcards
        for f in file_list:
            echo_g(f"{indent_str}Check\t{msg}\t{f}\t[Found]")
        if len(file_list) == 0:
            echo_r(f"{indent_str}Check\t{msg}\t{file_path}\t[Error, Not Found]")
    # 1. Check default config file
    default_config_path = os.path.join(current_dir, "setting.yaml")
    default_user_config_path = os.path.join(os.path.expanduser("~"), ".ucagent/setting.yaml")
    echo_g("UCAgent version: " + __version__)
    check_exist("sys_config", default_config_path)
    check_exist("user_config", default_user_config_path)

    check_exist("core_locales", os.path.join(current_dir, "core/locales/*.yaml"))
    check_exist("application_presets", os.path.join(current_dir, "launcher/presets/*/*.yaml"))
    check_exist("backend_assets", os.path.join(current_dir, "core/backends/assets/*"))
    # exit after check
    sys.exit(0)


def discovery_search_paths(args):
    """Resolve configured plugin locations for app selection and plugin management."""
    from ucagent.core.plugins import configured_plugin_search_paths
    from ucagent.util.config import get_config

    overrides = [
        item for value in args.override or []
        for item in (value if isinstance(value, list) else [value])
    ]
    with redirect_stdout(io.StringIO()):
        cfg = get_config(args.config, discovery_overrides(overrides), args.workspace, discovery=True)
    cfg.update_template({
        "WORKSPACE": os.path.abspath(args.workspace) if args.workspace else "",
        "DUT": args.dut or "",
        "OUT": args.output or "",
    })
    return configured_plugin_search_paths(cfg)


def plugin_help_text(plugin: Plugin) -> str:
    """Evaluate the extension's optional help callback on demand."""
    hook = plugin.launch_hooks.cli_help
    if hook is None:
        return ""
    try:
        text = hook()
    except Exception as exc:
        raise PluginError(f"Plugin {plugin.name!r} cli_help hook failed") from exc
    if not isinstance(text, str):
        raise PluginError(f"Plugin {plugin.name!r} cli_help must return a string")
    return text.strip("\n")


def run_management_commands(args):
    """Execute a task-free request and report whether startup is finished."""
    # --upgrade: run before workspace/dut validation, then exit
    if getattr(args, 'upgrade', None) is not None:
        upgrade(args.upgrade)
        sys.exit(0)

    if not (args.list_apps or args.list_plugins or args.plugin_help is not None or args.validate_plugin):
        return False

    if args.append_py_path:
        from ucagent.util.functions import append_python_path
        append_python_path(args.append_py_path)

    from ucagent.core.plugins import available_plugin_names, load_plugin, load_plugins, plugin_summary

    search_paths = discovery_search_paths(args)
    if args.list_apps or args.list_plugins:
        for name in available_plugin_names(search_paths, include_bundled=True):
            try:
                with redirect_stdout(sys.stderr):
                    plugin = load_plugin(name, search_paths=search_paths, check_dependencies=False).plugin
            except Exception:
                print(f"Cannot inspect {name!r}. Run ucagent --validate-plugin {name} for details.", file=sys.stderr)
                continue
            if not args.list_apps or plugin.kind == "application":
                description = " ".join(plugin.description.split())
                if len(description) > 80:
                    description = description[:77].rstrip() + "..."
                print(f"{name}\t{plugin.kind}\t{description}")
        return True

    if args.plugin_help is not None:
        plugin = load_plugin(args.plugin_help, search_paths=search_paths, check_dependencies=False).plugin
        help_text = plugin_help_text(plugin)
        print(f"{plugin.name} ({plugin.kind})\n{plugin.description}")
        if help_text:
            print(f"\n{help_text}")
        return True

    validated = load_plugins(args.validate_plugin, search_paths=search_paths)
    print(json.dumps([plugin_summary(plugin) for plugin in validated], indent=2, ensure_ascii=False))
    return True

def get_interaction_messages(key, config_file=None):
    """Get interaction prompts from default cfg"""
    # [config_file.yaml::]continue_prompt_keys[|stop_prompt_keys]
    from ucagent.util.config import get_config
    from ucagent.core.plugins import resolve_default_task_workflow
    from ucagent.util.config_references import ConfigFileRender
    import os

    if "::" in key:
        config_file, key = key.split("::", 1)
    if config_file:
        if not os.path.isfile(config_file):
            print(f"Config file '{config_file}' not found.")
            return False, None, None
    continue_key = key
    if "|" in key:
        continue_key, stop_key = key.split("|", 1)
    else:
        stop_key = None
    # hooks may be declared by the default task workflow; resolve it the way
    # the launcher does so workflow-owned hook prompts stay visible
    cfg = get_config(
        config_file,
        workflow_config_file=resolve_default_task_workflow(config_file),
        renderer=ConfigFileRender(discover=True, discovery_sections=("hooks",)),
    )
    continue_value = os.environ.get(continue_key, None)
    if continue_value is None:
        continue_value = cfg.get_value("hooks." + continue_key, None)
    stop_value = os.environ.get(stop_key, None) if stop_key else None
    if stop_value is None and stop_key:
        stop_value = cfg.get_value("hooks." + stop_key, None)
    return True, continue_value, stop_value
