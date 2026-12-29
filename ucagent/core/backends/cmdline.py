#coding: utf-8 -*-
"""External model commands with shared process cleanup and activity monitoring."""


from ucagent.core.backends.base import AgentBackendBase, BackendCapabilities, NonRetryableBackendError
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pathlib import Path
import math
import os
import re
import subprocess
from ucagent.util.output import output_context, output_source

import ucagent.util.functions as fc
from ucagent.util.config import load_yaml_with_env_vars
from ucagent.core.agent.model_config import model_subprocess_environment
from ucagent.core.agent.settings import AgentSettings
from ucagent.util.config import Config


CLI_EXIT_GRACE_SECONDS = 2
# Shared portability budget for the complete MCP name, including the service namespace.
CLI_TOOL_NAME_MAX_LENGTH = 64
CLI_TOOL_NAME_PATTERN = re.compile(r"[A-Za-z0-9_-]+")


def _idle_timeout(config, value):
    """Resolve the shared CLI idle timeout without treating booleans as seconds."""
    if value is None:
        get_value = getattr(config, "get_value", None)
        default = AgentSettings.model_fields["cmd_timeout"].default
        value = get_value("agent.cmd_timeout", default) if callable(get_value) else default
    if isinstance(value, bool):
        raise ValueError("command_idle_timeout must be a non-negative number")
    if isinstance(value, str) and value.lower() in {
        "off",
        "none",
        "disabled",
    }:
        value = 0
    try:
        value = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "command_idle_timeout must be a non-negative number or off"
        ) from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError("command_idle_timeout must be a non-negative number")
    return value


def _agent_text(vagent, text):
    """Prefix command-backend text once when a multi-layer Agent owns it."""
    if not isinstance(text, str) or not text.strip():
        return text
    sender = getattr(vagent, "message_sender", None)
    if not isinstance(sender, str) or not sender.startswith(("Global", "Super:", "Sub:")):
        return text
    if f"· {sender}" in text or text.lstrip().startswith(f"[{sender}]"):
        return text
    return f"[{sender}] {text}"


def _client_options(client_config, options):
    if client_config is None:
        return options
    path = Path(__file__).parent / "assets" / client_config
    defaults = load_yaml_with_env_vars(path)
    if not isinstance(defaults, dict):
        raise ValueError("CLI client_config must contain a YAML mapping")
    return {**defaults, **options}


def _shell_commands(name, commands):
    if commands is None:
        return []
    if not isinstance(commands, list) or not all(isinstance(cmd, str) and cmd.strip() for cmd in commands):
        raise ValueError(f"{name} must be a list of nonempty shell commands")
    return commands


def _run_setup_commands(name, commands, workspace, env, idle_timeout, *, port=None, interrupted=None):
    import re
    import shlex

    paths = {"CWD": str(workspace), "ASSETS": str(Path(__file__).parent / "assets")}
    if port is not None:
        paths["PORT"] = str(port)
    for index, command in enumerate(commands, 1):
        rendered = re.sub(r"(?<![$\{])\{(CWD|ASSETS|PORT)\}(?!\})",
                          lambda match: shlex.quote(paths[match[1]]) if match[1] in paths else match[0], command)
        result = fc.run_shell_process(workspace, rendered, env=env,
                                      interrupted_fc=interrupted, idle_timeout=idle_timeout)
        if result["reason"] == "cancelled":
            raise InterruptedError(f"CLI {name} was interrupted")
        if result["reason"] == "timeout":
            raise RuntimeError(f"CLI {name}[{index}] exceeded the idle timeout")
        if result["returncode"] != 0:
            raise RuntimeError(f"CLI {name}[{index}] exited with status {result['returncode']}")


class _DisplayPrompt(str):
    """Carry a local preview alongside unchanged text sent to an external client."""

    def __new__(cls, text, display_text=None):
        """Keep normal string joining and equality while attaching per-message presentation."""
        prompt = super().__new__(cls, text)
        prompt.display_text = text if display_text is None else display_text
        return prompt


class UCAgentCmdLineBackend(AgentBackendBase):
    """Run configured MCP clients with independent processes, credentials and CLI history."""

    requires_mcp = True
    capabilities = BackendCapabilities(managed_sessions=True)

    @classmethod
    def run_startup(cls, workspace, config, *, client_config=None, **options):
        """Set up a selected CLI before any Agent session starts."""
        options = _client_options(client_config, options)
        enabled = options.get("cfg_bash_enable", False)
        if type(enabled) is not bool:
            raise ValueError("cfg_bash_enable must be a boolean")
        name = "startup_bash_cmd"
        commands = _shell_commands(name, options.get(name))
        if enabled and commands:
            env = model_subprocess_environment()
            env["UCAGENT_WORKSPACE"] = str(workspace)
            _run_setup_commands(name, commands, workspace, env,
                                _idle_timeout(config, options.get("command_idle_timeout")))

    def __init__(self, vagent, config, *, client_config=None, **options):
        """Declare CLI syntax as data; scheduling never selects a provider-specific class."""
        from ucagent.core.agent.settings import execution_config
        config = execution_config(config) if config is not None else config
        super().__init__(vagent, config)
        import shlex
        options = _client_options(client_config, options)
        executable = options.pop("executable", None)
        self._version = str(options.pop("version", "auto"))
        self._versions = options.pop("versions", {})
        version_options = {"argv", "new_args", "resume_args", "inspect", "validate", "files", "output"}
        if not isinstance(self._versions, dict) or any(
            not isinstance(major, str) or not major.isdecimal() or not isinstance(variant, dict)
            or variant.keys() - version_options for major, variant in self._versions.items()
        ):
            raise ValueError("CLI versions must map major version strings to launch and output settings")
        if self._versions and self._version != "auto" and self._version not in self._versions:
            raise ValueError("CLI version must be auto or one of: " + ", ".join(self._versions))
        argv = options.pop("argv", None)
        if argv is None:
            if not isinstance(executable, str) or not executable:
                raise ValueError("Command backend requires argv or executable")
            argv = ["{{ executable }}"]
        if not isinstance(argv, (list, str)) or not argv:
            raise ValueError("argv must be a nonempty argument list or JSON-list template")
        self.argv = argv
        self.executable = executable
        self.new_args = options.pop("new_args", [])
        self.resume_args = options.pop("resume_args", None)
        self.env = options.pop("env", {})
        self.model_env = options.pop("model_env", {})
        self.files = options.pop("files", {})
        _shell_commands("startup_bash_cmd", options.pop("startup_bash_cmd", None))
        self.pre_bash_cmd = _shell_commands("pre_bash_cmd", options.pop("pre_bash_cmd", None))
        self.cfg_bash_cmd = _shell_commands("cfg_bash_cmd", options.pop("cfg_bash_cmd", None))
        self.cfg_bash_enable = options.pop("cfg_bash_enable", False)
        if type(self.cfg_bash_enable) is not bool:
            raise ValueError("cfg_bash_enable must be a boolean")
        self.inspect = options.pop("inspect", None)
        self.validate = options.pop("validate", None)
        self.output = options.pop("output", {})
        self.prompt_arg = options.pop("prompt_arg", None)
        model = config.get_value("agent.openai", Config()) if config is not None else Config()
        shared = config.get_value("agent.cli_backend", Config()) if config is not None else Config()
        self._model_environment = {
            "OPENAI_MODEL": model.get_value("model_name") or "",
            "OPENAI_API_BASE": model.get_value("openai_api_base") or "",
            "OPENAI_API_KEY": model.get_value("openai_api_key") or "",
        }
        self.template_vars = {
            "model": self._model_environment["OPENAI_MODEL"],
            "base_url": self._model_environment["OPENAI_API_BASE"],
            "has_api_key": bool(self._model_environment["OPENAI_API_KEY"]),
            "context_size": shared.get_value("context_size"),
            "output_size": model.get_value("max_tokens"),
            "api_mode": model.get_value("api_mode", "auto"),
            **options.pop("template_vars", {}),
        }
        for name in ("context_size", "output_size"):
            value = self.template_vars[name]
            if value is None:
                self.template_vars[name] = ""
            elif value != "":
                if not str(value).isdecimal() or int(value) < 1:
                    raise ValueError(f"CLI model {name} must be a positive integer")
                self.template_vars[name] = int(value)
        if self.output.get("format", "text") not in {"text", "jsonl"}:
            raise ValueError("output.format must be text or jsonl")
        for key in ("extra_args", "extra_new_args", "extra_resume_args"):
            default = shared.get_value(key, "")
            setattr(self, key, shlex.split(options.pop(key, default)))
        self.command_idle_timeout = _idle_timeout(config, options.pop("command_idle_timeout", None))
        if options:
            raise ValueError("Unknown CLI settings: " + ", ".join(sorted(options)))
        self.templates = Environment(loader=FileSystemLoader(Path(__file__).parent / "assets"),
                                     undefined=StrictUndefined, autoescape=False)
        self.capabilities = BackendCapabilities(managed_sessions=True, resume=self.resume_args is not None)
        self.process = None
        self.endpoint = None
        self.cli_session_id = None
        self._call_count = 0
        self._stack = None
        self._inherited = None
        self._usage = {}
        self._turn_completed = False
        self._yield_started = None
        self._system_prompt = ""
        self._pre_bash_done = False
        self._cfg_bash_done = False

    def init(self):
        """Allocate only local state; execution waits for a ready tool endpoint."""
        from contextlib import ExitStack
        from uuid import uuid4
        self.session_key = uuid4().hex
        self.new_session_id = str(uuid4())
        session = getattr(self.vagent, "execution_session", None)
        self.directory = (session.directory if session else
                          Path(self.vagent.workspace) / ".ucagent" / "cli" / self.session_key)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.prompt_file = self.directory / "prompt.txt"
        self._stack = ExitStack()

    def prepare(self):
        """Bind this Agent's tools before rendering any client connection settings."""
        session = getattr(self.vagent, "execution_session", None)
        if self.endpoint is None or (session is None and getattr(self.vagent, "services", None)):
            factory = session.endpoint_factory() if session else None
            if factory is not None:
                self.endpoint = self._stack.enter_context(factory(self.vagent.test_tools, self.config))
            elif session is not None:
                raise RuntimeError("Managed CLI session requires an injected ready MCP endpoint factory")
            else:
                endpoint = self.vagent.services.require_endpoint("mcp")
                base_url = endpoint.get("url") or f"http://127.0.0.1:{endpoint['port']}"
                self.endpoint = {"url": base_url.rstrip("/") + "/mcp", "token": endpoint.get("token", "")}
        import shutil
        env = model_subprocess_environment()
        for name, value in self._model_environment.items():
            env.pop(name, None)
            if value:
                env[name] = value
        if base_url := self._model_environment["OPENAI_API_BASE"]:
            env["OPENAI_BASE_URL"] = base_url
        env.update({"UCAGENT_WORKSPACE": str(self.vagent.workspace),
                    "UCAGENT_SUB_MCP_URL": self.endpoint["url"],
                    "UCAGENT_SUB_MCP_TOKEN": self.endpoint["token"],
                    "UCAGENT_SUB_SESSION_DIR": str(self.directory),
                    "UCAGENT_SUB_PROMPT_FILE": str(self.prompt_file)})
        if self._cancel_requested.is_set() or self.vagent.is_break():
            return None
        try:
            context = {**self._context(), "api_key": self._model_environment["OPENAI_API_KEY"]}
            self._select_cli_version()
            for name, source in self.model_env.items():
                value = self.templates.from_string(source).render(context)
                if value:
                    env[name] = value
            if not self._pre_bash_done:
                self._run_setup_commands("pre_bash_cmd", self.pre_bash_cmd, env)
                self._pre_bash_done = True
            if self.inspect:
                self._inherited = self._capture(self._render_argv(self.inspect, self._context()), env)
            context = self._context()
            for name, template in self.files.items():
                path = (self.directory / name).resolve()
                if not path.is_relative_to(self.directory.resolve()):
                    raise ValueError("CLI config files must stay inside the private session directory")
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                path.write_text(self.templates.from_string(template).render(context), encoding="utf-8")
                path.chmod(0o600)
            env.update({name: self.templates.from_string(value).render(context) for name, value in self.env.items()})
            if self.cfg_bash_enable and not self._cfg_bash_done:
                self._run_setup_commands("cfg_bash_cmd", self.cfg_bash_cmd, env)
                self._cfg_bash_done = True
            if self.validate:
                context["command"] = self._render_argv(self.argv, context) + self.extra_args
                result = self._capture(self._render_argv(self.validate["argv"], context), env)
                valid = self.templates.compile_expression(self.validate["expect"])(**context, result=result)
                if valid is not True:
                    raise RuntimeError("CLI configuration validation failed; no model was started")
        except InterruptedError:
            return None
        argv = self.build_argv()
        executable = argv[0] if argv else ""
        if not executable or shutil.which(executable, path=env.get("PATH")) is None:
            raise RuntimeError("Configured CLI executable is unavailable; check the backend executable setting")
        return env

    def _run_setup_commands(self, name, commands, env):
        """Run configured shell setup with this session's environment and cancellation."""
        from urllib.parse import urlsplit

        if commands:
            _run_setup_commands(name, commands, self.vagent.workspace, env, self.command_idle_timeout,
                                port=urlsplit(self.endpoint["url"]).port or "",
                                interrupted=lambda: self._cancel_requested.is_set() or self.vagent.is_break())

    def _context(self):
        """Validate the shared tool-name contract and expose session data to trusted templates."""
        # Keep CLI-visible namespaces short; session identity and private paths retain the full UUID.
        server_name = "ucagent_" + self.session_key[:12]
        tools = [tool.name for tool in getattr(self.vagent, "test_tools", ())]
        seen = set()
        mcp_tool_names = []
        for name in tools:
            if not isinstance(name, str) or not name or name in seen:
                raise NonRetryableBackendError(
                    f"CLI tools require nonempty, unique names; invalid or duplicate tool: {name!r}. "
                    "Correct the tool registration before starting."
                )
            seen.add(name)
            qualified_name = f"mcp__{server_name}__{name}"
            if (len(qualified_name) > CLI_TOOL_NAME_MAX_LENGTH
                    or not CLI_TOOL_NAME_PATTERN.fullmatch(qualified_name)):
                raise NonRetryableBackendError(
                    f"CLI tool {name!r} has an unsupported qualified name {qualified_name!r} "
                    f"(length={len(qualified_name)}, max_length={CLI_TOOL_NAME_MAX_LENGTH}, "
                    f"pattern={CLI_TOOL_NAME_PATTERN.pattern!r}); "
                    "check the tool registration and shared CLI namespace before starting. "
                    "Tool names must reach the client without truncation or normalization."
                )
            mcp_tool_names.append(qualified_name)
        tool_config = self.config.get_value("tools", Config())
        return {"vars": self.template_vars, "executable": self.executable, "workspace": str(self.vagent.workspace),
                "session_dir": str(self.directory), "prompt_file": str(self.prompt_file),
                "session_id": self.cli_session_id, "new_session_id": self.new_session_id,
                "server_name": server_name,
                "mcp_url": self.endpoint["url"], "mcp_token": self.endpoint["token"],
                "managed": getattr(self.vagent, "execution_session", None) is not None,
                "mcp_only": tool_config.get_value("mcp_only", False) is True,
                "tools": tools, "mcp_tool_names": mcp_tool_names,
                "copilot_tool_names": [f"{server_name}/{name}" for name in tools],
                "tool_timeout": self.config.get_value("agent.call_time_out", 300),
                "inherited": self._inherited}

    def _select_cli_version(self):
        """Select the installed CLI's declared major-version settings once per session."""
        if not self._versions:
            return
        version = self._version
        if version == "auto":
            try:
                result = subprocess.run([self.executable, "--version"], cwd=self.vagent.workspace,
                                        env=model_subprocess_environment(), stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=10, check=False)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise RuntimeError(f"Unable to run {self.executable!r} --version; install the CLI or set its backend version") from error
            match = re.search(r"(?<!\d)(\d+)\.\d+\.\d+(?!\d)", result.stdout + "\n" + result.stderr)
            if result.returncode or match is None:
                raise RuntimeError(f"Unable to determine {self.executable} version; run --version or set its backend version")
            version = match.group(1)
        if version not in self._versions:
            raise RuntimeError(f"Unsupported {self.executable} major version: {version}")
        for name, value in self._versions[version].items():
            setattr(self, name, value)
        self._versions = {}

    def _render_argv(self, value, context):
        """Render an argument vector without shell interpolation or command substitution."""
        import json
        if isinstance(value, str):
            value = json.loads(self.templates.from_string(value).render(context))
        else:
            value = [self.templates.from_string(part).render(context) for part in value]
        if not isinstance(value, list) or not all(isinstance(part, str) and "\0" not in part for part in value):
            raise ValueError("CLI command template must produce a list of string arguments")
        return value

    def build_argv(self):
        """Use the configured continuation command and this Agent's explicit session identity."""
        context = self._context()
        self._select_cli_version()
        resuming = self._call_count > 0 or self.cli_session_id is not None
        args = self.resume_args if resuming else self.new_args
        if args is None:
            raise RuntimeError("CLI continuation is not configured; set resume_args for this backend")
        if resuming and "session_id" in str(args) and not self.cli_session_id:
            raise RuntimeError("CLI did not report a session ID; refusing to resume an unrelated conversation")
        return (self._render_argv(self.argv, context) + self.extra_args +
                self._render_argv(args, context) +
                (self.extra_resume_args if resuming else self.extra_new_args))

    def _capture(self, argv, env):
        """Read a bounded configuration probe without logging credentials or blocking cancellation."""
        import json
        import subprocess
        import time
        if not argv:
            raise ValueError("CLI probe requires a nonempty argument list")
        self.process = subprocess.Popen(argv, cwd=self.vagent.workspace, env=env, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        deadline = time.monotonic() + 15
        try:
            while True:
                cancel = fc.PROCESS_CANCELLATION.get()
                if self._cancel_requested.is_set() or self.vagent.is_break() or (cancel is not None and cancel.is_set()):
                    raise InterruptedError("CLI configuration was interrupted")
                if time.monotonic() >= deadline:
                    raise RuntimeError("CLI configuration probe timed out")
                try:
                    stdout, _ = self.process.communicate(timeout=0.05)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if self.process.returncode:
                raise RuntimeError("CLI configuration probe failed; check the configured inspect/validate command")
            try:
                return json.loads(stdout)
            except (ValueError, UnicodeError) as exc:
                raise RuntimeError("CLI configuration probe must return JSON") from exc
        finally:
            self._stop_process()
            self.process = None

    def get_human_message(self, text, *, display_text=None):
        """Preserve the full client prompt and its explicitly supplied local preview."""
        return _DisplayPrompt("[Human]: " + text, "[Human]: " + (text if display_text is None else display_text))

    def get_system_message(self, text):
        """Provide role and workflow instructions to the external client."""
        self._system_prompt = "[System]: " + text
        return self._system_prompt

    def model_name(self):
        """Show the configured model or identify the CLI using native defaults."""
        return self.template_vars["model"] or self.executable or self.config.get_value("agent.backend.key_name", "CLI")

    def messages_get_raw(self):
        """External model history is not fabricated as framework model messages."""
        return []

    @staticmethod
    def _field(event, path):
        """Read a dotted JSON field without evaluating client-provided expressions."""
        for part in path.split("."):
            if not isinstance(event, dict):
                return None
            event = event.get(part)
        return event

    @output_source("backend")
    def process_output(self, line):
        """Project configured text/events; raw client dictionaries stay in private stdout."""
        import json
        try:
            event = json.loads(line)
        except (ValueError, TypeError):
            if self.output.get("format", "text") == "text" and line:
                self._emit_text(line)
            return
        if self.output.get("format", "text") == "text":
            text = event.get("text") if isinstance(event, dict) else None
            if isinstance(text, str):
                self._emit_text(text)
            return
        for rule in self.output.get("events", []):
            if not all(self._field(event, key) == value for key, value in rule.get("match", {}).items()):
                continue
            if "session" in rule:
                session_id = self._field(event, rule["session"])
                if not isinstance(session_id, str) or not session_id or len(session_id) > 256 or any(ord(c) < 32 for c in session_id):
                    raise RuntimeError("CLI returned an invalid session ID")
                if self.cli_session_id is not None and self.cli_session_id != session_id:
                    raise RuntimeError("CLI resumed a different session; refusing mixed Agent history")
                self.cli_session_id = session_id
                (self.directory / "session.json").write_text(json.dumps({"session_id": session_id}), encoding="utf-8")
            if "text" in rule:
                text = self._field(event, rule["text"])
                if isinstance(text, str) and text:
                    self._emit_text(text)
            if "reasoning" in rule:
                self._emit_reasoning(self._field(event, rule["reasoning"]))
            if "text_blocks" in rule:
                blocks = self._field(event, rule["text_blocks"])
                for block in blocks if isinstance(blocks, list) else ():
                    if not isinstance(block, dict):
                        continue
                    if block.get("type") == "text" and isinstance(block.get("text"), str):
                        self._emit_text(block["text"])
                    elif block.get("type") == "thinking":
                        self._emit_reasoning(block.get("thinking"))
            if rule.get("tool"):
                self._stat_msg_count_tool += 1
            if rule.get("done"):
                self._turn_completed = True
            for name, field in rule.get("usage", {}).items():
                value = self._field(event, field)
                if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                    self._usage[name] = self._usage.get(name, 0) + value
            if "error" in rule:
                message = self._field(event, rule["error"])
                raise RuntimeError("CLI turn failed: " + (message[:2000] if isinstance(message, str) else "unknown error"))

    def _emit_text(self, text):
        """Record only client-published assistant text, separate from its stdout archive."""
        from uuid import uuid4
        with output_context(message_id=uuid4().hex, message_role="assistant", content=text):
            self.vagent.message_echo(_agent_text(self.vagent, text))
        self._stat_msg_count_ai += 1

    def _emit_reasoning(self, text):
        """Display only the thinking text published by the client."""
        if isinstance(text, str) and text.strip():
            with output_context(kind="reasoning", message_role="reasoning", content=text):
                self.vagent.message_echo(_agent_text(self.vagent, f"[Thinking] {text}"))

    def yield_ready(self):
        """Drain the accepted MCP reply, then give the client a bounded chance to save history."""
        import time
        idle = self.endpoint.get("responses_idle")
        if idle is not None and not idle.is_set():
            return False
        self._yield_started = self._yield_started or time.monotonic()
        return (self._turn_completed
                or time.monotonic() - self._yield_started >= self.vagent.execution_session.yield_timeout_seconds)

    def _stop_process(self):
        """Terminate only this backend's process group and reap it before releasing ownership."""
        import signal
        import subprocess
        process = self.process
        if process is None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            if process.poll() is None:
                process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError:
                if process.poll() is None:
                    process.kill()
            process.wait()

    def do_work_values(self, instructions, config):
        """Run one bounded CLI turn through the same path for every configured backend name."""
        from codecs import getincrementaldecoder
        import subprocess
        import time
        operation_cancel = fc.PROCESS_CANCELLATION.get()
        if operation_cancel is not None and operation_cancel.is_set():
            return
        env = self.prepare()
        if env is None:
            return
        self._turn_completed = False
        self._yield_started = None
        messages = instructions["messages"]
        if not self._call_count and self.cli_session_id is None and self._system_prompt and self._system_prompt not in messages:
            messages = [self._system_prompt, *messages]
        prompt_text = "\n\n".join(messages)
        self.prompt_file.write_text(prompt_text, encoding="utf-8")
        argv = self.build_argv()
        if self.prompt_arg is not None:
            argv.append(self.prompt_arg + prompt_text)
        if self.vagent.is_break() or self._cancel_requested.is_set():
            return
        if not argv:
            raise ValueError("CLI command must have an executable")
        from contextlib import ExitStack
        split_logs = (self.config.get_value("agent_run.agent_role") == "global"
                      or self.config.get_value("runtime_options", Config({})).get_value("agent_mode", "single") == "multi")
        with ExitStack() as resources:
            prompt = resources.enter_context(open(self.prompt_file, "rb"))
            out = subprocess.PIPE if split_logs else resources.enter_context(open(self.directory / "stdout.log", "ab"))
            err = subprocess.PIPE if split_logs else resources.enter_context(open(self.directory / "stderr.log", "ab"))
            start = 0 if split_logs else out.tell()
            self.process = subprocess.Popen(argv, cwd=self.vagent.workspace, env=env,
                                            stdin=prompt if self.prompt_arg is None else subprocess.DEVNULL,
                                            stdout=out, stderr=err, start_new_session=True)
            byte_counts = [0, 0]
            stderr_tail = ""
            stderr_decoder = getincrementaldecoder("utf-8")(errors="replace")
            if split_logs:
                for stream in (self.process.stdout, self.process.stderr):
                    resources.callback(stream.close)
                    os.set_blocking(stream.fileno(), False)
                reader = self.process.stdout
            else:
                reader = resources.enter_context(open(self.directory / "stdout.log", "rb"))
                reader.seek(start)

            def read_output(*, final=False):
                """Drain both pipes without deadlock, finishing decoder fragments on exit."""
                nonlocal stderr_tail
                if not split_logs:
                    return reader.read()
                chunks = []
                for index, stream in enumerate((self.process.stdout, self.process.stderr)):
                    while True:
                        try:
                            data = os.read(stream.fileno(), 65536)
                        except BlockingIOError:
                            break
                        if not data:
                            break
                        byte_counts[index] += len(data)
                        if index == 0:
                            chunks.append(data)
                        else:
                            text = stderr_decoder.decode(data)
                            stderr_tail = (stderr_tail + text)[-16384:]
                            publish_output(text, view="system", source="backend", kind="log", level="WARNING")
                        if not final:
                            break
                if final:
                    text = stderr_decoder.decode(b"", final=True)
                    stderr_tail = (stderr_tail + text)[-16384:]
                    publish_output(text, view="system", source="backend", kind="log", level="WARNING")
                return b"".join(chunks)
            from uuid import uuid4
            from ucagent.util.output import publish_output
            # The CLI owns its private history. Record only the inputs actually handed
            # to this invocation, never pretend to reconstruct its internal prompt.
            for body in messages:
                system = body.startswith("[System]: ")
                if system and body == getattr(self, "_display_system", None):
                    continue
                role = "system" if system else "user"
                display = getattr(body, "display_text", body)
                publish_output(display + "\n", source="backend", kind="message", message_role=role,
                               message_id=uuid4().hex, content=body)
                if system:
                    self._display_system = body
            buffer = ""
            last_activity = time.monotonic()
            activity_signature = None
            completion_seen = None
            stopped_after_completion = False
            decoder = getincrementaldecoder("utf-8")(errors="replace")
            try:
                while True:
                    buffer += decoder.decode(read_output())
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        self.process_output(line)
                    if split_logs and len(buffer) > 1024 * 1024:
                        raise RuntimeError("CLI output record exceeds the 1 MiB parsing limit")
                    if self.process.poll() is not None:
                        buffer += decoder.decode(read_output(final=True), final=True)
                        for line in buffer.splitlines():
                            self.process_output(line)
                        break
                    cancelled = self._cancel_requested.is_set() or (
                        operation_cancel is not None and operation_cancel.is_set())
                    if self.vagent.is_break() or cancelled:
                        session = getattr(self.vagent, "execution_session", None)
                        if session is not None and session.yielded() and not cancelled:
                            if not self.yield_ready():
                                time.sleep(0.01)
                                continue
                        break
                    if self._turn_completed:
                        now = time.monotonic()
                        if completion_seen is None:
                            completion_seen = now
                        elif now - completion_seen >= CLI_EXIT_GRACE_SECONDS:
                            # A completed turn can leave an idle transport holding the process open.
                            idle = self.endpoint.get("responses_idle")
                            if idle is None or idle.is_set():
                                stopped_after_completion = True
                                break
                    if self.command_idle_timeout:
                        now = time.monotonic()
                        signature = list(byte_counts) if split_logs else [os.fstat(out.fileno()).st_size, os.fstat(err.fileno()).st_size]
                        busy = False
                        for tool in getattr(self.vagent, "test_tools", ()):
                            signature.append(getattr(tool, "call_count", 0))
                            try:
                                busy = busy or any(getattr(tool, probe, lambda: False)()
                                                   for probe in ("is_busy", "is_hot"))
                            except Exception:
                                busy = True
                        try:
                            signature.append(fc.newest_file_mtime(
                                getattr(self.vagent, "output_dir", None) or self.vagent.workspace,
                                max_age=min(5.0, self.command_idle_timeout / 3)))
                        except Exception:
                            signature.append(None)
                        if busy or signature != activity_signature:
                            last_activity, activity_signature = now, signature
                        elif now - last_activity >= self.command_idle_timeout:
                            raise RuntimeError("CLI idle timeout expired without output, tool or file activity")
                    self._cancel_requested.wait(0.025)
            finally:
                self._stop_process()
                returncode = self.process.returncode
                self.process = None
            session = getattr(self.vagent, "execution_session", None)
            cancelled = self._cancel_requested.is_set() or (
                operation_cancel is not None and operation_cancel.is_set())
            completed = not returncode or stopped_after_completion
            if not completed and not cancelled and not self.vagent.is_break() and not (session and session.yielded()):
                detail = stderr_tail if split_logs else "inspect its session stderr.log"
                raise RuntimeError(f"CLI exited with status {returncode}; {detail or 'no stderr output'}")
            if completed and self.cli_session_id is None and "session_id" in str(self.resume_args):
                raise RuntimeError("CLI did not report its session ID; check output.events in the client configuration")
            if completed or self.cli_session_id is not None:
                self._call_count += 1

    def do_work_stream(self, instructions, config):
        """Streaming uses the same subprocess and cancellation contract."""
        return self.do_work_values(instructions, config)

    def get_statistics(self):
        """Report only observable public events, never infer internal model-call counts."""
        stats = {"message_in": -1, "message_out": self._stat_msg_count_ai,
                "tool_calls": sum(getattr(tool, "call_count", 0) for tool in getattr(self.vagent, "test_tools", ())),
                "usage": dict(self._usage),
                "model_rounds": None, "trace_coverage": "public_cli_events"}
        ledger = getattr(self.vagent, "tool_ledger", None)
        if ledger is not None:
            stats["tool_ledger"] = ledger.summary()
        governor = getattr(self.vagent, "tool_governor", None)
        if governor is not None:
            stats["tool_budget"] = governor.summary()
        return stats

    def token_total(self):
        """Sum token counters only when this client exposes them."""
        return sum(self._usage.get(name, 0) for name in ("input_tokens", "output_tokens")) if self._usage else -1

    def exit(self):
        """Revoke the endpoint after the child process and in-flight tool calls have drained."""
        self._stop_process()
        self.process = None
        if self._stack is not None:
            self._stack.close()
        self.endpoint = None
