"""Independent sub sessions with task-bound tools and replaceable execution runners."""

import json
import copy
import hashlib
import shutil
import os
from pathlib import Path
import time
import asyncio
from typing import Any, Literal
from uuid import uuid4

from pydantic import Field, model_validator

from ucagent.core.agent.settings import skills_enabled
from ucagent.core.tools.uctool import UCTool, EmptyArgs
from ucagent.util.config import Config
from ucagent.util.functions import get_tools_from_cfg
from .contracts import StrictModel
from .recovery import IssueReport, ExecutionCircuitOpen


class SubmitArgs(StrictModel):
    """Submit a substantive result without claiming that the stage has passed."""

    status: Literal["ready", "needs_attention"] = "ready"
    issue: IssueReport | None = None
    stage_args: dict | str | None = None
    timeout: int = Field(default=0, ge=0, description="Final Checker timeout in seconds")
    summary: str = Field(min_length=1, max_length=16000, description="Actual work and remaining issues")


    @model_validator(mode="after")
    def issue_required(self):
        """Unfinished work requires a structured reason; completed work carries no issue."""
        if (self.status == "needs_attention") != (self.issue is not None):
            raise ValueError("needs_attention requires issue; ready must not include issue")
        return self


class SubstageArgs(StrictModel):
    """Bind advancement to the current server-issued step token."""

    step_token: str = Field(description="Exact current step_token returned by CurrentTips")
    timeout: int = Field(default=0, ge=0, description="Checker timeout in seconds")
    stage_args: dict | str | None = Field(default=None, description="Current checker arguments")


class BoundTool(UCTool):
    """Expose the delegate schema while enforcing a non-forgeable task identity."""

    sub: Any = Field(exclude=True)
    delegate: Any = Field(default=None, exclude=True)
    action: str = Field(default="", exclude=True)

    def display_result(self, content):
        """Project task-control replies without filtering delegated file or Checker text."""
        from .display import control_result, tool_body
        if self.action == "check":
            from ucagent.core.stage.display import format_check_result
            return tool_body(format_check_result(content))
        return tool_body(control_result(self.action, content))

    def format_mcp_message(self, kind, content, *, elapsed):
        """Preserve the existing CLI sub tool layout at the single MCP publication boundary."""
        from ucagent.util.functions import format_message_value
        if kind == "call":
            body = f"\nTool Call: {self.name}\n{format_message_value(content)}"
        elif kind == "error":
            body = f"\nTool Error: {self.name}\n{content}"
        else:
            body = f"\nTool Result: {self.name} ({elapsed:.2f}s)\n" + self.display_result(content)
        return f"[{self.sub.message_sender}] {body}\n"

    def invoke(self, input, config=None, **kwargs):
        """Bind execution to its Sub; the MCP boundary publishes the interaction once."""
        from .view import sub_output
        with sub_output(self.sub.parent, self.sub.record):
            return super().invoke(input, config, **kwargs)

    def _run(self, **kwargs):
        """Check ownership on every invocation, including calls after submission."""
        with self.sub.record.lock:
            self.sub.record.activity = "tool:" + self.name
            try:
                result = self.sub.invoke(self.action, self.delegate, kwargs)
                if self.delegate is not None:
                    # The finished scope supplies a next action without executing the tool.
                    if isinstance(result, dict) and result.get("error_code") == "SUBTREE_FINISHED":
                        return result
                    failed = (isinstance(result, dict) and (result.get("error") or result.get("success") is False))
                    failed = failed or (isinstance(result, str) and result.startswith("[ERROR]"))
                    self._record_evidence("error" if failed else "returned", kwargs)
                    if failed:
                        if self.sub.service.observe_sub_failure(
                                self.sub.record, "tool_failure", subject=f"Tool {self.name}"):
                            raise ExecutionCircuitOpen("tool_failure", self.sub.record.key)
                    else:
                        self.sub.service.observe_sub_success(self.sub.record, "tool_failure")
                elif self.action in {"check", "substage"}:
                    self._record_evidence("returned", kwargs)
                return result
            except Exception as error:
                if self.delegate is not None and not isinstance(error, ExecutionCircuitOpen):
                    self._record_evidence("error")
                    if self.sub.service.observe_sub_failure(
                            self.sub.record, "tool_failure", subject=f"Tool {self.name}", error=error):
                        raise ExecutionCircuitOpen("tool_failure", self.sub.record.key) from error
                raise
            finally:
                self.sub.record.activity = None

    def _record_evidence(self, outcome, arguments=None):
        """Record actual invocation identity without copying sensitive tool arguments or output."""
        record = self.sub.record
        entry = {"id": uuid4().hex, "tool": self.name, "outcome": outcome, "sub_attempt": record.sub_attempt, "sequence": record.calls}
        if self.name == "ReadTextFile" and outcome == "returned" and arguments and arguments.get("count", -1) != 0:
            entry["path"] = arguments["path"]
        record.tool_evidence.append(entry)
        record.tool_evidence[:] = record.tool_evidence[-100:]
        self.sub.service.emit("tool_evidence", sub_id=record.key, evidence=entry)

    async def ainvoke(self, input, config=None, **kwargs):
        """Preserve capability errors across MCP and retain synchronous task locking."""
        arguments = dict(input)
        arguments.pop("ctx", None)
        return await asyncio.to_thread(self.invoke, arguments, config, **kwargs)


def scoped_paths(cfg, directory):
    """Project literal parent paths and preserve the effective permission at the new root."""
    from ucagent.util.file_policy import is_file_writeable, normalize_relative_path, write_entry_has_wildcards

    root = Path(directory)
    policy = {k: list(cfg.get_value(k, [])) for k in ("write_dirs", "un_write_dirs")}
    projected = {k: [] for k in policy}
    for key, entries in policy.items():
        for entry in entries:
            if (not isinstance(entry, str) or write_entry_has_wildcards(entry)
                    or ".." in Path(entry.replace("\\", "/")).parts):
                raise ValueError("Scoped stages require literal workspace permission paths")
            path = Path(normalize_relative_path(entry))
            if path != root and path.is_relative_to(root):
                projected[key].append(path.relative_to(root).as_posix())
    # The file policy rejects "." as a grant. Resolve ancestors before dropping the prefix.
    # A local exclusion at depth one still wins over the inherited default at equal depth.
    if is_file_writeable(directory, **policy)[0]:
        projected["write_dirs"].append("**")
    for key, entries in projected.items():
        cfg.set_value(key, entries)


class SubSession:
    """Own only execution state; reuse prepared resources without initializing an Agent."""

    def __init__(self, service, record):
        """Create fresh mutable tools and backend state for one task attempt."""
        self.service, self.record = service, record
        self.parent = service.agent
        super_name = getattr(self.parent, "message_sender", "Super:DUT").removeprefix("Super:")
        self.message_sender = f"Sub:{super_name}/{record.key}"
        from .contracts import profile_backend_config
        self.cfg = profile_backend_config(self.parent.cfg, record.profile)
        from ucagent.core.backends import get_backend_class
        from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
        self.backend_class = UCAgentCmdLineBackend if record.profile.command else get_backend_class(self.cfg)
        record.model_rounds_available = self.backend_class.capabilities.model_rounds
        self.isolated = record.split and (
            self.backend_class.requires_mcp or record.lease.root.name in service.settings.isolated_stages
        )
        self.session_dir = service.workspace / ".ucagent" / "sessions" / self.parent.session_id.hex / record.key / str(record.sub_attempt)
        self.workspace = str(self.session_dir / "workspace" if self.isolated else service.workspace)
        self.scope = service.settings.scoped_stages.get(record.lease.root.name)
        if self.scope:
            root = service.path(self.scope.directory)
            if record.split or not root.is_dir() or record.spec.profile != self.scope.profile:
                raise ValueError("The scoped workspace or profile is no longer valid")
            self.workspace = str(root)
            self.scope_identity = root.stat()
            self.cfg.un_freeze()
            try:
                scoped_paths(self.cfg, self.scope.directory)
            finally:
                self.cfg.freeze()
        self.output_baselines = {}
        if self.isolated:
            Path(self.workspace).mkdir(parents=True, exist_ok=True, mode=0o700)
            for name in set(record.spec.inputs + record.spec.outputs):
                source = service.path(name)
                if name in record.spec.outputs:
                    self.output_baselines[name] = hashlib.sha256(source.read_bytes()).hexdigest() if source.exists() else None
                if source.exists():
                    target = self.artifact_path(name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
        self.stage_manager = self.parent.stage_manager
        self._checked_stage = None
        self._checked_args = None
        self.thread_id = uuid4().hex
        self.session_id = uuid4()
        record.session_id = self.session_id.hex
        langfuse_cfg = self.cfg.get_value("agent.langfuse", Config({}))
        self.langfuse_enable = langfuse_cfg.get_value("enable", False) is True and self.backend_class.capabilities.model_rounds
        self._release_trace = None
        self.stream_output = False
        from ucagent.core.agent.settings import initialize_message_limits
        initialize_message_limits(self)
        self._tool__call_error = []
        self.backend = None
        self.closed = False
        self.test_tools = []
        self.suppress_tool_result_messages = False
        from .view import SubDisplay
        self.display = SubDisplay(self)
        from ucagent.core.agent.session import AgentSession
        self.execution_session = AgentSession(self, directory=self.session_dir,
            before_turn=self.before_backend_turn, before_model=self.before_model,
            yielded=lambda: self.record.result is not None,
            endpoint_factory=lambda: self.service.endpoint_factory,
            yield_timeout_seconds=self.cfg.agent.session.yield_timeout_seconds,
            command=self.record.profile.command, configure=self._configure_trace)

    def artifact_path(self, name):
        """Reject symlink outputs even when an external process wrote the private copy."""
        self.service.path(str(Path(self.scope.directory) / name) if self.scope else name)
        root = Path(self.workspace)
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("Sub artifact escapes its workspace")
        if any(part.is_symlink() for part in [path, *path.parents] if part != root.parent):
            raise ValueError("Sub artifact cannot be a symlink")
        return path

    def ensure_active(self):
        """Reject cancelled, submitted, stale or exhausted task capabilities."""
        r = self.record
        if self.closed or r.cancel.is_set() or r.result is not None:
            raise PermissionError("Task execution has stopped or submitted its result")
        if r.deadline is not None and time.monotonic() >= r.deadline:
            self.timeout()
            raise TimeoutError("Task deadline exceeded")
        self.service.driver.validate(r.lease)

    def timeout(self):
        """Signal an explicitly configured deadline; the service retains the slot until return."""
        limit = self.service.sub_limit(self.record, "sub_timeout_seconds")
        if limit > 0:
            self.record.budget_error = self.service.interrupt_budget(
                "sub_timeout_seconds", limit, limit, self.record.key)
            self.record.error = str(self.record.budget_error)
        else:
            self.record.execution_issue = {"kind": "execution", "category": "sub_timeout",
                "summary": "The sub was interrupted while its task was active.",
                "next_action": "Inspect the Sub status and resume after confirming the task can continue."}
            self.record.error = self.record.execution_issue["summary"]
        self.record.cancel.set()
        self.service.emit("task_timeout", sub_id=self.record.key)

    def is_break(self):
        """Provide the existing backend cancellation contract."""
        return self.closed or self.record.cancel.is_set() or self.record.result is not None

    def message_echo(self, text, end="\n"):
        """Attribute sub output without exposing model or connection configuration."""
        rendered = str(text)
        sender = self.message_sender
        if (rendered and not rendered.isspace() and f"· {sender}" not in rendered
                and not rendered.lstrip().startswith(f"[{sender}]")):
            rendered = f"[{self.message_sender}] {rendered}"
        from .view import sub_output
        with sub_output(self.parent, self.record):
            self.parent.message_echo(rendered, end=end)

    def file_access_policy(self):
        """Describe task-local file authority independently of a backend native sandbox."""
        spec = self.record.spec
        readonly = list(self.cfg.get_value("un_write_dirs", []))
        if self.record.split:
            readonly.extend(name for name in spec.inputs if name not in spec.outputs)
        return {"write_dirs": list(spec.outputs if self.record.split else self.cfg.write_dirs),
                "un_write_dirs": list(dict.fromkeys(readonly))}

    def get_current_tips(self):
        """Expose the authorized step and cumulative budgets without changing ownership."""
        scope = self.service.driver.tips(self.record.lease)
        submission = self.submission_state()
        return {**scope,
                "submission": submission, "next_action": submission["next_action"],
                "file_access": self.file_access_policy(),
                "available_tools": (["CurrentTips", "SubmitTaskResult"] if scope["scope_done"]
                                    else list(self.record.available_tools)),
                "available_capabilities": {} if scope["scope_done"] else dict(self.record.capabilities),
                "requirement_checks": list(self.service.requirement_checks.checks),
                "recent_tool_evidence": list(self.record.tool_evidence[-10:]),
                "validation": copy.deepcopy(self.record.validation),
                "recovery_history": copy.deepcopy(self.record.budget.recovery_history[-5:]),
                "task": {"sub_id": self.record.key, "profile": self.record.spec.profile,
                         "inputs": list(self.record.spec.inputs), "outputs": list(self.record.spec.outputs)},
                "budget": self.record.budget_status(self.service.settings.limits)}

    def submission_state(self):
        """Keep unfinished batches and missing completion evidence in the current sub."""
        record = self.record
        if not record.split:
            current = self.stage_manager.get_current_stage()
            if record.lease.steps:
                if current in record.lease.steps:
                    return {"ready": False, "error_code": "SUBSTAGES_REMAIN",
                            "error": "Authorized substages remain unfinished.",
                            "next_action": "CompleteSubStage"}
            else:
                if self._checked_stage is not current or not current.check_pass:
                    return {"ready": False, "error_code": "STAGE_CHECK_REQUIRED",
                            "error": "Check must pass all current-stage batches after the latest work before submitting.",
                            "next_action": "Check"}
                diagnostic = current.skill_usage_diagnostic()
                if diagnostic is not None:
                    return {**diagnostic, "ready": False, "next_action": "SetSkillUsage",
                            "guidance": diagnostic["next_action"]}
                if not (current.meta_get_journal() or "").strip():
                    return {"ready": False, "error_code": "STAGE_JOURNAL_REQUIRED",
                            "error": "Record actual work and evidence with SetCurrentStageJournal before submitting.",
                            "next_action": "SetCurrentStageJournal"}
        return {"ready": True, "next_action": "SubmitTaskResult"}

    def build_tools(self):
        """Instantiate fresh business tools and attach only task-authorized lifecycle tools."""
        from ucagent.core.tools import fileops
        from ucagent.core.plugins import PluginContext, create_plugin_tools
        from ucagent.core.stage.vmanager import ArgsDoCheck
        r = self.record
        scoped = getattr(self, "scope", None) is not None
        policy = self.file_access_policy()
        writes, readonly = policy["write_dirs"], policy["un_write_dirs"]
        tools = []
        file_names = {"ReadTextFile", "PathList", "FindFiles", "SearchText", "GetFileInfo",
                      "EditTextFile", "ReplaceStringInFile", "DeleteTextLines", "DeleteFile",
                      "CreateDirectory", "CopyFile", "MoveFile"}
        writable = {"EditTextFile", "ReplaceStringInFile", "DeleteTextLines", "DeleteFile",
                    "CreateDirectory", "CopyFile", "MoveFile"}
        allowed = set(r.profile.allowed_tools)
        parent_names = {t.name for t in self.parent.test_tools}
        # The parent test_tools is the supervisor view after assembly; the original
        # workflow catalog supplies business-tool availability, never profile authority.
        parent_names |= set(getattr(self.parent, "multi_agent_business_names", ()))
        for name in sorted(allowed & file_names & parent_names):
            cls = getattr(fileops, name)
            kwargs = {"write_dirs": writes, "un_write_dirs": readonly} if name in writable else {}
            if name == "CreateDirectory" and r.split:
                # Permit scaffolding for exact output files; invoke still fences each directory.
                kwargs["write_dirs"] = sorted({str(parent) for output in writes
                    for parent in Path(output).parents if str(parent) != "."})
            if name in {"EditTextFile", "ReplaceStringInFile", "DeleteTextLines"}:
                kwargs["heading_companions"] = tuple(self.cfg.get_value("markdown.heading_companions", []))
            tool = cls(self.workspace, **kwargs)
            tool.protected_artifacts = dict(self.parent.managed_artifacts)
            if name == "ReadTextFile":
                if not self.isolated and not scoped:
                    for stage in self.stage_manager.stages:
                        tool.append_callback(stage.on_file_read)
                self.tool_read_text = tool
            tools.append(tool)
        if not r.split:
            if allowed - file_names:
                task_root = self.service.workspace if scoped else None
                context = PluginContext(
                    workspace=Path(self.workspace), output_dir=os.path.relpath(self.parent.output_dir, task_root or self.workspace),
                    write_dirs=tuple(writes), un_write_dirs=tuple(readonly), cfg=self.cfg,
                    plugin_root=Path(self.workspace), dut_name=self.parent.dut_name,
                    task_workspace=task_root)
                plugins = create_plugin_tools(getattr(self.parent, "plugins", []), context)
                tools.extend(t for t in plugins if t.name in allowed and t.name in parent_names)
                for name in self.cfg.get_value("manager_tools", []):
                    if name in allowed:
                        tool = self.stage_manager.manager_tool_registry[name]()
                        tools.append(tool.bind_workspace(self.stage_manager, context) if scoped
                                     else tool.bind(self.stage_manager))
            if skills_enabled(self.cfg):
                from ucagent.core.tools.skill import ListSkill, RunSkillScript
                tools.append(ListSkill(self.workspace).bind(self))
                if "RunSkillScript" in allowed and "RunSkillScript" in parent_names:
                    tools.append(RunSkillScript(self.workspace).bind(self))
            for tool in self.stage_manager.new_tools():
                if scoped and tool.name in {"StageJournal", "AllStageJournal"}:
                    continue
                if tool.name in {"SetCurrentStageJournal", "SetSkillUsage", "StageJournal", "AllStageJournal"}:
                    tools.append(tool)
        tools = get_tools_from_cfg(tools, self.cfg.tools.as_dict())
        for delegate in tools:
            delegate.set_call_time_out(self.cfg.agent.call_time_out)
            delegate.set_block_log_count(self.cfg.agent.tool_block_log_count)
            delegate.set_block_log_intervals(self.cfg.agent.tool_block_log_min_interval,
                                            self.cfg.agent.tool_block_log_max_interval)
        self.test_tools = [BoundTool(name=t.name, description=t.description, args_schema=t.args_schema,
                                    sub=self, delegate=t) for t in tools]
        actions = [
            ("CurrentTips", "Read your current authorized task step and its step_token.", EmptyArgs, "tips"),
            ("SubmitTaskResult", "Submit actual work and stop this sub. Stage tasks require all authorized substages "
             "or all stage batches checked, required Skill evidence and a journal. File-only tasks submit against their "
             "artifact contract without stage tools. needs_attention requests coordination, not automatic human waiting. "
             "Include actual prerequisites/evidence or a concrete input_request. Rejection keeps this sub active. This does not declare the stage passed.", SubmitArgs, "submit"),
        ]
        if not r.split:
            actions.append(("Check", "Validate the authorized current step and advance its batches without stopping this sub. "
                            "Continue after batch_advanced; after all checks pass, finish required Skill evidence and journal, "
                            "then follow next_action to complete the substage or submit the task.", ArgsDoCheck, "check"))
            if r.lease.steps:
                actions.append(("CompleteSubStage", "Validate and complete the authorized current substage with the latest step_token. "
                                "Finish required file review before completing the last substage. "
                                "If scope_done=true, call SubmitTaskResult directly.", SubstageArgs, "substage"))
        self.test_tools += [BoundTool(name=n, description=d, args_schema=a, sub=self, action=k)
                            for n, d, a, k in actions]
        for tool in self.test_tools:
            tool.set_call_time_out(self.cfg.agent.call_time_out)
            tool.set_block_log_count(self.cfg.agent.tool_block_log_count)
            tool.set_block_log_intervals(self.cfg.agent.tool_block_log_min_interval,
                                        self.cfg.agent.tool_block_log_max_interval)
        r.available_tools = [tool.name for tool in self.test_tools]
        r.capabilities = {}
        for tool in self.test_tools:
            for capability in getattr(tool.delegate, "capabilities", ()):
                r.capabilities.setdefault(capability, []).append(tool.name)
        return self.test_tools

    def invoke(self, action, tool, arguments):
        """Serialize each sub's tools and fence stage changes and result submission."""
        r = self.record
        with r.lock:
            self.ensure_active()
            if self.scope:
                current = self.service.path(self.scope.directory)
                if not os.path.samestat(current.stat(), self.scope_identity):
                    raise PermissionError("The assigned stage directory changed during execution")
            r.calls += 1
            self.service.save_state()
            call_limit = self.service.sub_limit(r, "sub_tool_calls")
            if call_limit > 0 and r.calls > call_limit:
                r.cancel.set()
                raise self.service.interrupt_budget("sub_tool_calls", r.calls, call_limit, r.key)
            driver = self.service.driver
            if action == "tips":
                return self.get_current_tips()
            if action == "submit":
                status = arguments.get("status", "ready")
                if status == "ready":
                    submission = self.submission_state()
                    if not submission["ready"]:
                        return {**self.get_current_tips(), **submission, "submitted": False}
                if status == "needs_attention":
                    report = IssueReport.model_validate(arguments.get("issue"))
                    decision = self.service.assess_report(report, r)
                    self.service.record_recovery_attempt(r, report.model_dump(), decision)
                    self.service.save_state()
                    if decision["disposition"] == "continue":
                        if self.service.observe_sub_failure(r, "recovery_stalled", subject="Unsubstantiated assistance request"):
                            raise ExecutionCircuitOpen("recovery_stalled", r.key)
                        return {"submitted": False, **decision}
                    arguments["issue"] = {**report.model_dump(), "source": "sub_report", **decision}
                r.result = {"summary": arguments["summary"], "status": status, "issue": arguments.get("issue"),
                            "stage_args": arguments.get("stage_args") if arguments.get("stage_args") is not None
                                else copy.deepcopy(self._checked_args), "timeout": arguments.get("timeout", 0)}
                r.state = "submitted"
                self.service.emit("task_submitted", sub_id=r.key)
                return {"submitted": True, "stop": True, "validation_pending": True,
                        "message": "Result submitted; final validation runs after this sub stops."}
            if getattr(self.parent, "_need_human", False):
                raise PermissionError("Human review is pending; submit status=needs_attention with issue.kind=review")
            if action == "check":
                self._checked_stage = None
                self._checked_args = None
                stage_index = self.stage_manager.stage_index
                result = driver.check(r.lease, arguments.get("timeout") or self.cfg.get_value("agent.call_time_out", 300),
                                     arguments.get("stage_args"), actor=self.message_sender)
                progressed = self.service.observe_batch_progress(r, result)
                if self.service.observe_checker_result(r, result, stage_index=stage_index, progressed=progressed):
                    raise ExecutionCircuitOpen("checker_repeat", r.key)
                if result.get("check_pass") is True:
                    self._checked_stage = self.stage_manager.get_current_stage()
                    self._checked_args = copy.deepcopy(arguments.get("stage_args"))
                    result = {**result, "message": "All current-stage checks passed. Finish required Skill evidence and journal before completing the authorized task."}
                submission = self.submission_state()
                return {**result, "submission": submission,
                        "next_action": submission["next_action"] if result.get("check_pass") else "Check"}
            if action == "substage":
                self._checked_stage = None
                self._checked_args = None
                stage_index = self.stage_manager.stage_index
                with self.stage_manager.progress_update():
                    result = driver.complete_substage(r.lease, arguments["step_token"],
                        arguments.get("timeout") or self.cfg.get_value("agent.call_time_out", 300), arguments.get("stage_args"),
                        actor=self.message_sender)
                    next_stage_index = self.stage_manager.stage_index
                    if next_stage_index != stage_index:
                        self.display.advance_stage(stage_index, next_stage_index)
                    self.service.save_state()
                progressed = self.service.observe_batch_progress(r, result)
                if self.service.observe_checker_result(r, result, stage_index=stage_index, progressed=progressed):
                    raise ExecutionCircuitOpen("checker_repeat", r.key)
                return {**result, "budget": r.budget_status(self.service.settings.limits)}
            if r.lease.steps and self.stage_manager.get_current_stage() not in r.lease.steps:
                if tool.name in {"ReadTextFile", "PathList", "FindFiles", "GetFileInfo", "SearchText",
                                 "StageJournal", "AllStageJournal"}:
                    return {**driver.tips(r.lease), "success": False, "error_code": "SUBTREE_FINISHED",
                            "error": "The delegated substages are complete. Call SubmitTaskResult now."}
                raise PermissionError("Subtree finished; only SubmitTaskResult is available")
            # Validate every write target against the run policy as well as the task
            # allowlist; tool-local write_dirs alone could widen a parent restriction.
            for key in ("path", "dest_path", "source_path"):
                if key in arguments and tool.name in {"EditTextFile", "ReplaceStringInFile", "DeleteTextLines",
                        "DeleteFile", "CopyFile", "MoveFile", "CreateDirectory"}:
                    if key == "source_path" and tool.name == "CopyFile":
                        continue
                    if r.split and arguments[key] in r.inputs and arguments[key] not in r.spec.outputs:
                        raise PermissionError("Write target is a read-only input; declare it as an output to update it")
                    from ucagent.util.file_policy import managed_artifact_action
                    relative = (str(Path(self.scope.directory) / arguments[key]) if self.scope else arguments[key])
                    action = managed_artifact_action(relative, self.parent.managed_artifacts,
                                                     tree=tool.name != "CreateDirectory")
                    if action:
                        return {"success": False, "error_code": "TOOL_MANAGED_ARTIFACT", "error": action,
                                "next_action": action}
                    path = self.service.path(relative, writing=True, creating=tool.name == "CreateDirectory")
                    self.artifact_path(arguments[key])
                    if r.split and str(path.relative_to(self.service.workspace)) not in r.spec.outputs:
                        # Creating a parent directory is allowed only within the configured write policy.
                        if tool.name != "CreateDirectory" or not any(self.service.path(p).is_relative_to(path) for p in r.spec.outputs):
                            raise PermissionError("Write target is outside this task's outputs")
            with driver.ownership():
                if tool.name not in {"ReadTextFile", "PathList", "FindFiles", "GetFileInfo", "SearchText",
                                     "ListSkill", "StageJournal", "AllStageJournal", "SetSkillUsage", "SetCurrentStageJournal"}:
                    self._checked_stage = None
                    self._checked_args = None
                # Stage evidence callbacks and manager tools share the original checker state.
                return tool.invoke(arguments)

    def run(self, runner_factory=None):
        """Execute through an injected test runner or a profile-selected production backend."""
        self.ensure_active()
        self.display.start()
        self.build_tools()
        if runner_factory is not None:
            runner_factory(self)
        else:
            self.run_backend()

    def observe_backend_failure(self, error, *, phase="model"):
        """Feed provider and managed-CLI failures into the shared Sub circuit."""
        opened = self.service.observe_sub_failure(self.record, "backend_failure",
            subject=f"Sub backend {phase}", error=error)
        return opened

    def observe_backend_success(self):
        """Clear a consecutive backend-error streak after a completed request."""
        self.service.observe_sub_success(self.record, "backend_failure")

    def before_backend_turn(self):
        """Count backend turns and enforce only an explicitly enabled fuse."""
        self.ensure_active()
        self.record.budget.backend_turns += 1
        self.service.save_state()
        limit = self.service.sub_limit(self.record, "sub_backend_turns")
        if limit > 0 and self.record.budget.backend_turns > limit:
            self.record.cancel.set()
            raise self.service.interrupt_budget("sub_backend_turns", self.record.budget.backend_turns, limit, self.record.key)

    def before_model(self):
        """Charge real model calls only for backends exposing a model boundary."""
        if self.record.result is not None:
            return {"jump_to": "end"}
        self.ensure_active()
        self.record.rounds += 1
        self.service.save_state()
        limit = self.service.sub_limit(self.record, "sub_model_rounds")
        if limit > 0 and self.record.rounds > limit:
            self.record.cancel.set()
            raise self.service.interrupt_budget("sub_model_rounds", self.record.rounds, limit, self.record.key)
        return None

    def _configure_trace(self, backend, resources):
        """Create per-attempt tracing only when this Sub actually starts its model."""
        record = self.record
        langfuse_cfg = self.cfg.get_value("agent.langfuse", Config({}))
        if self.langfuse_enable:
            from langfuse import Langfuse
            from langfuse.langchain import CallbackHandler
            from ucagent.core.agent.telemetry import acquire_trace_client
            self.langfuse, self._release_trace = acquire_trace_client(
                Langfuse, **{key: langfuse_cfg.get_value(key, "")
                            for key in ("public_key", "secret_key", "base_url")})
            self.langfuse_handler = CallbackHandler(public_key=langfuse_cfg.public_key)
            self.langfuse_run_name = f"Sub-Agent:{record.key}:attempt-{record.sub_attempt}"
            self.langfuse_metadata = {
                "langfuse_session_id": self.parent.session_id.hex,
                "langfuse_tags": ["sub", record.spec.profile],
                "ucagent_agent": "sub", "ucagent_plan_id": record.plan_id,
                "ucagent_sub_id": record.key, "ucagent_sub_attempt": record.sub_attempt,
                "ucagent_agent_role": "sub", "ucagent_sub_profile": record.spec.profile, "ucagent_sub_session_id": self.session_id.hex,
                "ucagent_scope_root": record.lease.root.name,
            }

    def run_backend(self):
        """Run and continue one independent backend session until accepted submission or cancellation."""
        from .display import control_result
        session = self.execution_session
        self.ensure_active()
        session.acquire()
        prompt = self.cfg.get_value("multi.sub.prompt", "")
        system = getattr(self.parent, "_business_system_prompt", "") + "\n" + self.record.profile.system + "\n" + prompt
        display = self.record.spec.instruction
        context = {"delegation_guidance": display, "task_contract": self.get_current_tips(),
                   "user_instruction": self.service._instruction,
                   "operator_guidance": [row["message"] for row in self.service.operator_instructions
                                         if row["state"] == "delivered"],
                   "validation_feedback": self.record.feedback}
        instruction = json.dumps(context, ensure_ascii=False)
        if self.record.feedback:
            display += "\n\nValidation feedback:\n" + control_result("status", self.record.feedback)
        messages = [self.backend.get_system_message(system),
                    self.backend.get_human_message(instruction, display_text=display)]
        while not self.is_break():
            session.run_turn({"messages": messages})
            if self.is_break():
                break
            continuation = ("Continue in this session. Follow the current authorized step and its next_action; "
                            "a completed substage or a text reply does not finish a subtree task.")
            messages = [self.backend.get_human_message(
                continuation + "\n" + json.dumps(self.get_current_tips(), ensure_ascii=False),
                display_text=continuation)]

    def close(self):
        """Revoke tools before releasing backend resources."""
        with self.record.lock:
            self.closed = True
        try:
            self.execution_session.close()
        finally:
            if self._release_trace is not None:
                release, self._release_trace = self._release_trace, None
                try:
                    release()
                except Exception as error:
                    # Tools are revoked and trace export cannot change task artifacts.
                    self.service.warn_sub(self.record, "trace", error)
