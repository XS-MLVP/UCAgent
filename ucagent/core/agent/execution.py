# -*- coding: utf-8 -*-
"""Task execution, interaction, messages and statistics for one verification Agent."""

from ucagent.util.log import echo, info, message, warning, msg_msg, MESSAGE_LOG_DEFERRED
from ucagent.util.functions import fmt_time_deta, fmt_time_stamp
from ucagent.util.functions import yam_str
import ucagent.util.functions as fc

from ucagent.core.tools.skill import _list_skills, list_skills_in_format
from ucagent.core.backends.base import NonRetryableBackendError
from ucagent.core.process import ProcessDispatcher

import time
import math
import copy
import os
import hashlib
import json

from typing import Any, Callable, Dict, List, Mapping, Optional, OrderedDict

class VerifyAgent:
    """AI-powered hardware verification agent for chip design testing."""

    def __init__(
        self,
        workspace: str,
        dut_name: str,
        output: str,
        config_file: Optional[str] = None,
        cfg_override: Optional[Dict[str, Any]] = None,
        tmp_overwrite: bool = False,
        template_dir: Optional[str] = None,
        template_cfg: Optional[Dict[str, Any]] = None,
        guide_doc_path: List[str] = [],
        stream_output: bool = False,
        seed: Optional[int] = None,
        sys_tips: str = "",
        ex_tools: Optional[List[str]] = None,
        thread_id: Optional[int] = None,
        debug: bool = False,
        no_embed_tools: bool | None = None,
        force_stage_index: int | None = None,
        force_todo: bool | None = None,
        no_write_targets: Optional[List[str]] = None,
        interaction_mode: str | None = None,
        gen_instruct_file: Optional[str] = None,
        stage_skip_list: Optional[List[int]] = None,
        stage_unskip_list: Optional[List[int]] = None,
        use_todo_tools: bool | None = None,
        reference_files: dict = None,
        no_history: bool = False,
        enable_context_manage_tools: bool | None = None,
        exit_on_completion: bool | None = None,
        meta: Optional[Dict[str, Any]] = None,
        plugins: Optional[List[Any]] = None,
        plugin_guide_doc_paths: Optional[List[str]] = None,
        plugin_skill_paths: Optional[List[tuple[str, str]]] = None,
        workflow_config_file: Optional[str] = None,
        applications: Optional[List[str]] = None,
        template_target: Optional[str] = None,
        template_context_factory: Optional[
            Callable[[Any, Mapping[str, Any]], Mapping[str, Any]]
        ] = None,
        plugin_runtime_config_keys: Optional[List[str]] = None,
        *,
        processes: ProcessDispatcher | None = None,
        _task_configuration=None,
        _emulate_config=False,
        _run_backend_startup=True,
    ):
        """Construct a task with an optional dispatcher for process calls from tools.

        Each Agent gets its own local default when processes is omitted.
        """
        parameters = locals().copy()
        from ucagent.core.agent.construction import initialize_agent
        del parameters["self"]
        initialize_agent(self, parameters)

    def get_messages_cfg(self, keys: Optional[List[str]] = None) -> Dict[str, Any]:
        """Return the public limits without exposing other middleware attributes."""
        from ucagent.core.agent.settings import SummarySettings
        node = self.message_manage_node
        if node is None:
            return {}
        limits = SummarySettings().limits()
        selected = limits if keys is None else keys
        return {"__manage_class__": type(node).__name__,
                **{key: getattr(node, key) for key in selected if key in limits}}

    def set_messages_cfg(self, cfg: Dict[str, Any]):
        """Apply valid independent fields and validate the message-count pair atomically."""
        from ucagent.core.agent.settings import SummarySettings
        node = self.message_manage_node
        if node is None:
            return {}
        limits = {key: getattr(node, key) for key in SummarySettings().limits()}
        updated = {}
        for key, value in cfg.items():
            if key not in limits or type(value) not in (int, str):
                continue
            try:
                parsed = int(value)
                SummarySettings.model_validate({key: parsed})
            except ValueError:
                continue
            updated[key] = parsed
        try:
            SummarySettings.model_validate({**limits, **updated}).limits()
        except ValueError:
            updated.pop("max_keep_msgs", None)
            updated.pop("tail_keep_msgs", None)
        for key, value in updated.items():
            setattr(node, key, value)
            setattr(self, key, value)
        return updated

    def summary_mode(self):
        if self.message_manage_node is None:
            return "None"
        return self.message_manage_node.__class__.__name__

    def summary_max_tokens(self):
        return self.max_summary_tokens

    def generate_instruction_file(self, file_path):
        """Generate workspace instructions using the shared resource writer."""
        from ucagent.core.workspace.assets import generate_instruction_file
        backend = self.cfg.get_value("agent.backend.key_name", None) if hasattr(self, "cfg") else None
        return generate_instruction_file(self.workspace, self.dut_name, self._default_system_prompt, file_path,
                                         byte_budget=32768 if backend == "codex" else None)

    def render_template(self, template_cfg=None, tmp_overwrite=False):
        """Refresh workflow templates using the shared resource renderer."""
        from ucagent.core.workspace.assets import render_workspace_template
        return render_workspace_template(self.workspace, self.cfg, self.dut_name,
            self.template, self.template_target, self.workflow_template_context, template_cfg, tmp_overwrite)

    def set_message_echo_handler(self, handler):
        """Set a custom message echo handler to process messages."""
        if not callable(handler):
            raise ValueError("Message echo handler must be callable")
        self.message_echo_handler = handler

    def unset_message_echo_handler(self):
        """Unset the custom message echo handler."""
        self.message_echo_handler = None

    def message_echo(self, msg, end="\n"):
        """Echo a message using the custom message echo handler if set."""
        if self.message_echo_handler is not None:
            # Frontends may forward through message(), which also logs. The
            # outer Agent owns this record; context-local deferral isolates Subs.
            from ucagent.util.output import defer_file_log
            token = MESSAGE_LOG_DEFERRED.set(True)
            try:
                with defer_file_log():
                    self.message_echo_handler(msg, end)
            finally:
                MESSAGE_LOG_DEFERRED.reset(token)
                msg_msg(msg, end=end)
        else:
            message(msg, end=end)



    def set_break(self, value=True):
        self._need_break = value
        if value and callable(getattr(self.backend, "cancel", None)):
            self.backend.cancel()
        service = getattr(self, "multi_agent", None)
        if not value and service is not None:
            service._workflow_stop.clear()
        if value and service is not None:
            for name, plan in list(service.plans.items()):
                if plan["state"] == "running":
                    service.cancel(name)

    def is_break(self):
        service = getattr(self, "multi_agent", None)
        return self._need_break or bool(service and service.planning_interrupted())



    def require_backend(self):
        """Only model-facing actions acquire the current execution session."""
        if getattr(self, "execution_session", None) is not None:
            return self.execution_session.acquire()
        return self.backend

    def get_current_tips(self):
        self.require_backend()
        if self._tool__call_error:
            return {"messages": copy.deepcopy(self._tool__call_error)}
        tips = self._continue_msg
        display_text = None
        if self._continue_msg is None:
            service = getattr(self, "global_service", None)
            tips = service.planning_context() if service is not None else yam_str(self.stage_manager.get_current_tips())
        else:
            self._continue_msg = None
        self._tip_index += 1
        assert isinstance(tips, str), "StageManager should return a str type tips"
        msg = []
        if self._system_message:
            msg.append(self.backend.get_system_message(copy.copy(self._system_message)))
            self._system_message = None
        msg.append(self.backend.get_human_message(tips, display_text=display_text)
                   if display_text is not None else self.backend.get_human_message(tips))
        return {"messages": msg}

    def set_system_message(self, msg: str):
        self._system_message = msg

    def get_system_message(self):
        """Get the current system message for the agent."""
        return self._system_message

    def get_default_system_prompt(self, sys_tips=None):
        """Render mission guidance with the invariant runtime-state boundary."""
        system = (sys_tips or self.cfg.mission.prompt.get_value("system", "")).strip()
        if self.cfg.skill.enabled:
            formatted_skill_list = list_skills_in_format(_list_skills(self.workspace),self.workspace,self.cfg.skill.get_value("general_skill_list", []))
            skill_prompt = self.cfg.mission.prompt.get_value("skill_system", "").replace("{general_skill_list}", formatted_skill_list)
            system = system.replace("{skill_system}", skill_prompt)
        else:
            system = system.replace("{skill_system}", "")
        runtime_boundary = (
            "The workspace `.ucagent/` directory and all its contents are "
            "read-only to you. You may read them when needed, but must not "
            "create, edit, overwrite, delete, move, rename, or change permissions "
            "on them through file tools, backend-native tools, shell commands, "
            "or scripts. This includes settings, copied Skills, runtime "
            "snapshots, checkpoints, receipts, and history. Use the documented "
            "workflow tools to record progress and evidence; their managed "
            "state updates are allowed. If runtime configuration or a tool "
            "environment blocks work, report the exact diagnostic and required "
            "operator action. Do not edit `.ucagent/` or framework/plugin "
            "source to repair the running environment. Runtime configuration "
            "changes require an operator to restart UCAgent."
        )
        if "The workspace `.ucagent/` directory and all its contents are" not in system:
            system = f"{system}\n\n{runtime_boundary}"
        warning(f"System prompt: {system}")
        return system

    def queue_guidance(self, message: str):
        """Keep operator guidance in the user message for the next planning round."""
        self.set_continue_msg(f"{self._continue_msg}\n{message}" if self._continue_msg else message)

    def set_continue_msg(self, msg: str):
        """Set the continue message for the agent."""
        if not isinstance(msg, str):
            raise ValueError("Continue message must be a string")
        try:
            msg.encode("utf-8").decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("Continue message must be a valid UTF-8 string")
        self._continue_msg = msg

    def get_stat_info(self):
        return {
            "version": self.__version__,
            "seed": self.seed,
            "dut_name": self.dut_name,
            "config_file": self.config_file,
            "workflow_config_file": self.workflow_config_file,
            "workflow_ref": self.workflow_ref,
            "stage_plan_digest": self.stage_plan_digest,
            "applications": list(self.applications),
            "plugins": [item.selector for item in self.plugins],
            "mission_name": self.cfg.mission.name,
            "meta": copy.deepcopy(self.meta),
        }

    def is_exit(self):
        if self._is_exit:
            info("Verify Agent is exited.")
        return self._is_exit


    def _sync_workspace_back_on_exit(self):
        if self._sync_workspace_back_on_exit_done:
            return
        self._sync_workspace_back_on_exit_done = True
        if not self.cfg.get_value("services.master.sync_workspace.on_exit", True):
            return
        services = getattr(self, "services", None)
        if services is not None:
            services.sync_workspace_back(reason="exit")

    def protect_files_on(self, new_files: List[str]):
        for f in new_files:
            fpath = os.path.abspath(self.workspace + os.path.sep + f)
            if not os.path.exists(fpath):
                warning(
                    f"File to protect does not exist: {f} in workspace {self.workspace}"
                )
                continue
            resources = getattr(self, "prepared_resources", None)
            if resources is not None:
                resources.permissions.remember([fpath])
            if fpath not in self.cwd_read_only_files:
                info(f"Set file to read-only: {fpath}")
                self.cwd_read_only_files.append(fpath)
        fc.chmode_ro(self.cwd_read_only_files)

    def protect_files_off(self, files: List[str]):
        off_files = []
        for f in files:
            fpath = os.path.abspath(self.workspace + os.path.sep + f)
            if fpath in self.cwd_read_only_files:
                info(f"Set file to read-write: {fpath}")
                off_files.append(fpath)
                self.cwd_read_only_files.remove(fpath)
            else:
                warning(
                    f"File to un-protect not in read-only list: {f} in workspace {self.workspace}"
                )
        if not files:
            info(
                "No files specified to un-protect, restoring all read-only files to read-write"
            )
            fc.chmode_rw(self.cwd_read_only_files)
            self.cwd_read_only_files.clear()
        else:
            fc.chmode_rw(off_files)


    def get_work_config(self):
        return self.require_backend().get_work_config()

    def pre_run(self):
        time_start = self._time_start = time.time()
        info(
            "Verify Agent started at: "
            + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time_start))
        )
        info("Seed: " + str(self.seed))
        return self

    @staticmethod
    def _validated_max_stalled_rounds(value):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(
                "single.direct.max_stalled_rounds must be a non-negative integer"
            )
        return value

    @staticmethod
    def _checker_failure_signature(check_result):
        if not isinstance(check_result, dict):
            return None
        summary = check_result.get("failure_summary")
        if not isinstance(summary, dict):
            return None
        required = (
            "stage_index",
            "stage_name",
            "failed_validation_gate_index",
            "error_code",
            "error",
        )
        if any(summary.get(key) in (None, "", [], {}) for key in required):
            return None
        diagnostic = {key: summary[key] for key in required}
        if summary.get("failure_key"):
            diagnostic["error"] = summary["failure_key"]
        serialized = json.dumps(
            diagnostic,
            ensure_ascii=True,
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        )
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def _reset_stalled_rounds(self):
        self._stalled_rounds = 0
        self._last_stall_signature = None

    def _update_stalled_rounds(self, previous_revision, previous_stage_index):
        if self._max_stalled_rounds == 0:
            return False
        current_revision = getattr(
            self.stage_manager, "validation_revision", previous_revision
        )
        if current_revision == previous_revision:
            return False
        current_stage_index = getattr(
            self.stage_manager, "stage_index", previous_stage_index
        )
        check_result = getattr(self.stage_manager, "last_check_info", {})
        if (
            current_stage_index != previous_stage_index
            or check_result.get("check_pass") is True
            or check_result.get("progress_summary")
        ):
            self._reset_stalled_rounds()
            return False
        signature = self._checker_failure_signature(check_result)
        if signature is None:
            self._reset_stalled_rounds()
            return False
        if signature == self._last_stall_signature:
            self._stalled_rounds += 1
        else:
            self._last_stall_signature = signature
            self._stalled_rounds = 1
        if self._stalled_rounds >= self._max_stalled_rounds:
            summary = check_result["failure_summary"]
            warning(
                "Detected no Checker progress after "
                f"{self._stalled_rounds} rounds with unchanged Checker diagnostic "
                f"{summary['error_code']} in stage {summary['stage_index']} "
                f"({summary['stage_name']})."
            )
            return True
        return False

    def one_loop(self, msg=None):
        """Enhanced one loop with intelligent interaction logic based on configured mode"""
        service = getattr(self, "multi_agent", None)
        if service is not None:
            instruction = msg if msg is not None else self._continue_msg
            self._continue_msg = None
            service.run_workflow(instruction)
            self.invoke_round += 1
            self._need_human = service.workflow_state == "waiting_human"
            return self
        # Use the configured interaction mode
        if self.interaction_mode == "advanced" and self.advanced_logic:
            try:
                return self.advanced_logic.advanced_one_loop(msg)
            except Exception as e:
                warning(
                    f"Advanced interaction logic failed, falling back to enhanced: {e}"
                )
                # Fall back to enhanced logic if available
                if self.enhanced_logic:
                    try:
                        return self.enhanced_logic.enhanced_one_loop(msg)
                    except Exception as e2:
                        warning(
                            f"Enhanced interaction logic also failed, using standard: {e2}"
                        )
                        # Fall back to standard logic
                        pass
        elif self.interaction_mode == "enhanced" and self.enhanced_logic:
            try:
                return self.enhanced_logic.enhanced_one_loop(msg)
            except Exception as e:
                warning(
                    f"Enhanced interaction logic failed, falling back to standard: {e}"
                )
                # Fall back to standard logic
                pass

        # Standard logic (fallback)
        if msg:
            self.set_continue_msg(msg)
        # one conversation round with retry on tool call error
        while True:
            tips = self.get_current_tips()
            if self.is_exit():
                return
            self.do_work(tips, self.get_work_config())
            if not self._tool__call_error:
                break
            if self.is_break():
                return
        self.invoke_round += 1
        return self

    def custom_chat(self, msg):
        """Discuss task state without changing a multi-agent execution plan."""
        service = getattr(self, "multi_agent", None)
        if service is not None:
            service.chat(msg)
            return
        self.do_work({"messages": [self.require_backend().get_human_message(msg)]}, self.get_work_config())

    def get_interaction_status(self):
        """Get the status of the interaction logic"""
        # Try advanced logic first
        if hasattr(self, "advanced_logic"):
            try:
                status = self.advanced_logic.get_interaction_status()
                status["logic_type"] = "advanced"
                return status
            except:
                pass

        # Fall back to enhanced logic
        if hasattr(self, "enhanced_logic"):
            try:
                status = self.enhanced_logic.get_interaction_status()
                status["logic_type"] = "enhanced"
                return status
            except:
                pass

        return {"status": "No enhanced logic available", "logic_type": "standard"}

    def set_interaction_phase(self, phase: str, sub_phase: str = "initial"):
        """Manually set the interaction phase"""
        # Try advanced logic first
        if hasattr(self, "advanced_logic"):
            try:
                self.advanced_logic.state.transition_to_phase(phase, sub_phase)
                info(f"Advanced interaction phase set to: {phase}.{sub_phase}")
                return
            except:
                pass

        # Fall back to enhanced logic
        if hasattr(self, "enhanced_logic"):
            try:
                self.enhanced_logic.state.transition_to_phase(phase)
                info(f"Enhanced interaction phase set to: {phase}")
                return
            except:
                pass

        warning("No enhanced logic available for phase setting")

    def force_reflection(self):
        """Force a reflection phase in the next loop"""
        # Try both logic systems
        success = False

        if hasattr(self, "advanced_logic"):
            try:
                self.advanced_logic.state.last_reflection_round = 0
                success = True
                info("Advanced logic: Reflection will be triggered in next loop")
            except:
                pass

        if hasattr(self, "enhanced_logic"):
            try:
                self.enhanced_logic.state.last_reflection_round = 0
                success = True
                info("Enhanced logic: Reflection will be triggered in next loop")
            except:
                pass

        if not success:
            warning("No enhanced logic available for reflection forcing")

    def use_advanced_logic(self, enable: bool = True):
        """Enable or disable advanced interaction logic for next loops"""
        self._use_advanced_logic = enable
        if enable:
            info("Advanced interaction logic will be used in subsequent loops")
        else:
            info("Advanced interaction logic disabled, will use enhanced logic")

    def get_performance_summary(self):
        """Get performance summary from advanced logic if available"""
        if hasattr(self, "advanced_logic"):
            try:
                return self.advanced_logic._get_performance_summary()
            except:
                pass
        return "Performance tracking not available"

    def do_work(self, instructions, config):
        """Perform the work using the agent."""
        self._is_work_busy = True
        self._tool__call_error = []
        try:
            if self.stream_output:
                self.do_work_stream(instructions, config)
            else:
                self.do_work_values(instructions, config)
        except Exception as work_error:
            if self.backend is None:
                raise
            recovered_tool_calls = 0
            try:
                recovered_tool_calls = self.backend.recover_pending_tool_calls(work_error)
            except Exception as recovery_error:
                warning(f"Failed to recover tool call state: {recovery_error}")
            if not self.backend.should_retry_loop_error(work_error, recovered_tool_calls):
                raise NonRetryableBackendError(
                    "Correct the rejected backend request, provider/model settings or "
                    "conversation/tool history, then resume with loop."
                ) from work_error
            raise
        finally:
            self._is_work_busy = False

    def is_work_busy(self):
        """Check if the agent is currently busy with work."""
        return self._is_work_busy

    def messages_get_raw(self):
        """Get the messages from the agent's state."""
        return self.backend.messages_get_raw() if self.backend is not None else []

    def messages_count(self):
        """Get the count of messages in the agent's state."""
        messages = self.messages_get_raw()
        return len(messages)

    def message_info(self):
        """Get information about the messages in the agent's state."""
        messages = self.messages_get_raw()
        return OrderedDict(
            {
                "count": len(messages),
                "size": sum(len(m.text) for m in messages),
                "last_20type": ">".join([m.type for m in messages[-20:]]),
                "to_llm": self.backend.get_statistics() if self.backend is not None else {},
            }
        )

    def message_summary(self):
        """Summarize all the messages"""
        if self.message_manage_node is None:
            warning("No message management node available for summarization")
            return
        if not hasattr(self.message_manage_node, "force_summary"):
            warning(
                f"{self.message_manage_node.__class__.__name__} has not function 'force_summary'"
            )
            return
        messages = self.messages_get_raw()
        if not messages:
            return
        self.require_backend().prepare()
        self.message_manage_node.force_summary(messages)

    def status_info(self):
        messages = self.backend.messages_get_status() if self.backend is not None else []
        msg_c = len(messages)
        msg_s = sum(len(message.text) for message in messages)
        msg_stat = self.backend.get_statistics() if self.backend is not None else {}
        provider_usage_by_source = msg_stat.get("provider_usage", {})
        provider_usage = provider_usage_by_source.get("all", {})
        provider_usage_available = provider_usage.get("responses_with_usage", 0) > 0
        if provider_usage_available:
            usage_status = (
                "partial"
                if provider_usage.get("responses_without_usage", 0) > 0
                else "complete"
            )
            provider_tokens = (
                f"{usage_status} "
                f"{provider_usage.get('input_tokens', 0)}/"
                f"{provider_usage.get('output_tokens', 0)}/"
                f"{provider_usage.get('total_tokens', 0)}"
            )
        else:
            provider_tokens = "unavailable"

        def backend_metric(name):
            metric = getattr(self.backend, name, None)
            if not callable(metric):
                return -1.0
            value = metric()
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
            ):
                return float(value)
            return -1.0

        token_speed = backend_metric("token_speed")
        idle = backend_metric("idle")

        context_status = "unavailable"
        compression_status = "none"
        message_node = self.message_manage_node
        if message_node is not None and hasattr(message_node, "get_context_metrics"):
            context_metrics = message_node.get_context_metrics(messages)
            context_status = (
                f"tok={context_metrics['context_tokens_estimated']}/"
                f"{context_metrics['max_tokens']},"
                f"msg={context_metrics['context_message_count']}/"
                f"{context_metrics['max_keep_msgs']}"
            )
            last_compression = context_metrics.get("last_compression")
            if last_compression:
                compression_status = (
                    f"{last_compression.get('reason', 'unknown')} "
                    f"tok={last_compression.get('before_tokens_estimated', '-')}>"
                    f"{last_compression.get('after_tokens_estimated', '-')},"
                    f"msg={last_compression.get('before_messages', '-')}>"
                    f"{last_compression.get('after_messages', '-')}"
                )

        stats = OrderedDict(
            {
                "UCAgent": self.__version__,
                "LLM": self.backend.model_name() if self.backend is not None else self.cfg.agent.backend.key_name,
                "ModelState": self.execution_session.state,
                "Temperature": self.backend.temperature() if self.backend is not None else None,
                "IsBreak": self.is_break(),
                "Stream": self.stream_output,
                "Seed": self.seed,
                "SummaryMode": self.summary_mode(),
                "MessageCount": msg_c,
                "MessageSize": msg_s,
                "Interaction Mode": self.interaction_mode,
                "AI-Message": getattr(self.backend, "_stat_msg_count_ai", None),
                "Tool-Message": getattr(self.backend, "_stat_msg_count_tool", None),
                "Sys-Message": getattr(self.backend, "_stat_msg_count_system", None),
                "ProviderTokens": provider_tokens,
                "Context": context_status,
                "Compression": compression_status,
                "Start Time": fmt_time_stamp(self._time_start),
                "Run Time": fmt_time_deta(self.stage_manager.get_time_cost()),
            }
        )
        stats["Token Speed"] = f"{max(0.0, token_speed):.2f} tok/s"
        stats["Idle"] = f"{max(0.0, idle):.2f} s"
        ledger = getattr(self, "tool_ledger", None)
        if ledger is not None:
            stats["Tool Ledger"] = ledger.status_line()
        governor = getattr(self, "tool_governor", None)
        if governor is not None:
            stats["Tool Budget"] = governor.status_line()
        service = getattr(self, "multi_agent", None)
        if service is not None:
            state = service.status()
            stats["Multi-Agent"] = (f"{state['workflow_state']} / "
                f"subs={state['running']}/{state['max_parallel_subs']} / "
                f"plans={state['metrics']['plans']} / starts={state['metrics']['sub_attempt_starts']}")
        return stats

    def message_get_str(self, index, count):
        """Render history through the same display policy as live backend messages."""
        messages = self.messages_get_raw()
        if len(messages) == 0:
            warning(f"No messages found, cannot get message. Please try later.")
            return []
        index = index % len(messages)
        formatter = getattr(self.backend, "format_message", lambda message: message.pretty_repr())
        return [formatter(m) for m in messages[index : index + count]]

    def do_work_values(self, instructions, config):
        """Use the managed session when present, retaining the single-Agent entry."""
        if getattr(self, "execution_session", None) is not None:
            return self.execution_session.run_turn(instructions, config)
        return self.backend.do_work_values(instructions, config)

    def do_work_stream(self, instructions, config):
        """Route managed streaming through the same backend lifecycle."""
        if getattr(self, "execution_session", None) is not None:
            return self.execution_session.run_turn(instructions, config, stream=True)
        return self.backend.do_work_stream(instructions, config)

    def get_tool_by_name(self, tool_name: str):
        """Get a tool by its name."""
        tools = self.test_tools
        if getattr(self, "multi_agent", None) is not None:
            from ucagent.core.multi_agent.super_agent.supervisor import STAGE_OWNER
            if STAGE_OWNER.get() is self.multi_agent.driver:
                tools = self.multi_agent_business_tools
        tool = next((tool for tool in tools if tool.name == tool_name), None)
        return tool

    def set_tool_call_time_out(self, time_out: int):
        """Set the tool call timeout in seconds."""
        if not isinstance(time_out, int) or time_out <= 0:
            raise ValueError("Tool call timeout must be a positive integer")
        for tool in self.test_tools:
            if hasattr(tool, "set_call_time_out"):
                tool.set_call_time_out(time_out)
            else:
                warning(f"Tool {tool.name} does not support setting call timeout")
        info(f"Tool call timeout set to {time_out} seconds")

    def set_tool_block_log_count(self, count: int):
        """Set the maximum blocking-wait log lines spread over one tool call timeout."""
        if not isinstance(count, int) or count <= 0:
            raise ValueError("Tool block log count must be a positive integer")
        for tool in self.test_tools:
            if hasattr(tool, "set_block_log_count"):
                tool.set_block_log_count(count)
        info(f"Tool block log count set to {count}")

    def set_tool_block_log_intervals(self, min_interval: int, max_interval: int = 0):
        """Clamp the blocking-wait log interval, in seconds."""
        if (
            not isinstance(min_interval, int)
            or isinstance(min_interval, bool)
            or min_interval < 1
        ):
            raise ValueError("Tool block log min interval must be a positive integer")
        if (
            not isinstance(max_interval, int)
            or isinstance(max_interval, bool)
            or max_interval < 0
        ):
            raise ValueError("Tool block log max interval must be a non-negative integer")
        if max_interval and max_interval < min_interval:
            raise ValueError(
                "Tool block log max interval must not be below the min interval"
            )
        for tool in self.test_tools:
            if hasattr(tool, "set_block_log_intervals"):
                tool.set_block_log_intervals(min_interval, max_interval)
        info(
            f"Tool block log interval clamped to "
            f"[{min_interval}, {max_interval or 'unlimited'}] seconds"
        )

    def set_one_tool_call_time_out(self, tool_name: str, time_out: int):
        """Set the tool call timeout for a specific tool in seconds."""
        if not isinstance(time_out, int) or time_out <= 0:
            raise ValueError("Tool call timeout must be a positive integer")
        tool = next((tool for tool in self.test_tools if tool.name == tool_name), None)
        if tool is None:
            raise ValueError(f"Tool {tool_name} not found")
        if hasattr(tool, "set_call_time_out"):
            tool.set_call_time_out(time_out)
            info(f"Tool {tool_name} call timeout set to {time_out} seconds")
        else:
            raise ValueError(f"Tool {tool_name} does not support setting call timeout")

    def list_tool_call_time_out(self):
        """List the tool call timeouts for all tools."""
        timeouts = OrderedDict()
        for tool in self.test_tools:
            if hasattr(tool, "get_call_time_out"):
                timeouts[tool.name] = tool.get_call_time_out()
            else:
                timeouts[tool.name] = None
        return timeouts

    def emulate_config(self) -> bool:
        """Check each enabled stage once in a disposable workspace, without accepting it."""
        from contextlib import nullcontext
        from ucagent.core.stage.display import format_check_result

        manager = self.stage_manager
        timeout = self.cfg.get_value("agent.call_time_out", 300)
        if not manager.stages:
            raise ValueError("No executable stages in the selected workflow")
        passed = checked = skipped = blocked = 0
        multi = getattr(self, "multi_agent", None)
        with multi.driver.ownership() if multi is not None else nullcontext():
            # Complete advances the live cursor and may reopen pending work. A
            # walkthrough has no journal or acceptance evidence to commit.
            for index, stage in enumerate(tuple(manager.stages)):
                if manager.is_break():
                    echo("Config walkthrough interrupted.")
                    return False
                if stage.is_skipped():
                    skipped += 1
                    echo(f"Skipped stage {index}: {stage.title()}")
                    continue
                # Construction already initialized the first active stage.
                if manager.stage_index != index:
                    manager.stage_index = index
                    manager.init_current_stage()
                echo(f"Stage {index}: {stage.title()}")
                if stage.entry_error:
                    blocked += 1
                    echo(f"Check | BLOCKED\n{stage.entry_error}")
                    continue
                if manager.is_break():
                    echo("Config walkthrough interrupted.")
                    return False
                details = yam_str(stage.task_info())
                echo(details if len(details) <= 4000 else details[:4000] + "\n…")
                result = manager.check(timeout=timeout, stage_args={"full_output": True})
                checked += 1
                passed += result["check_pass"] is True
                # Next steps for a live task (journal, Complete) do not apply here.
                echo(format_check_result({k: v for k, v in result.items() if k != "message"}))
        echo(f"Config walkthrough: {checked} checked, {passed} passed, {blocked} blocked, {skipped} skipped.")
        return not blocked and passed == checked and not manager.is_break()
