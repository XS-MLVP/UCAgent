# -*- coding: utf-8 -*-
"""Verification stage management for UCAgent."""

from ucagent.util.functions import import_class_from_str, find_files_by_pattern
import ucagent.util.functions as fc
import ucagent.util.diff_ops as diff_ops
from ucagent.core.stage.history import StageHistory
from ucagent.util.log import info, warning, message
from ucagent.util.config import Config
import ucagent.core.checkers as checkers
from collections import OrderedDict
from ucagent.util.output import output_context
from contextlib import nullcontext
from functools import wraps
import copy
import json
import time
import os
from typing import Dict, Any

SKILL_USAGE_EVIDENCE_SCHEMA_VERSION = 1


def coordinated_stage_mutation(kind, *, manager=False):
    """Wrap a domain mutation with the optional runtime admission callback."""
    def decorate(method):
        """Retain the existing domain method and its public signature."""
        @wraps(method)
        def guarded(self, *args, **kwargs):
            """Reserve mutation ownership without holding a lock during domain work."""
            owner = self if manager else getattr(self, "vmanager", None)
            access = getattr(owner, "multi_agent_access", None)
            if access is not None:
                access(kind)
            guard = getattr(owner, "control_guard", None)
            with output_context(source="stage"), (guard(kind, stage=None if manager else self) if guard is not None else nullcontext()):
                update = getattr(owner, "progress_update", None)
                with update() if update is not None else nullcontext():
                    result = method(self, *args, **kwargs)
                agent = getattr(owner, "agent", None)
                if (manager and method.__name__ in {"check", "complete"}
                        and getattr(agent, "suppress_tool_result_messages", False)):
                    from ucagent.core.stage.display import format_check_result
                    sender = kwargs.get("actor") or getattr(agent, "message_sender", "Agent")
                    agent.message_echo(format_check_result(result, sender, tool=method.__name__.title()))
                return result
        return guarded
    return decorate


def convert_task_form_cfg(data):
    if isinstance(data, Config):
       return data.as_dict()
    if isinstance(data, list):
        return [convert_task_form_cfg(d) for d in data]
    if isinstance(data, (dict, OrderedDict)):
        for k in data.keys():
            assert not isinstance(k, Config), "Config cannot be used as dict key."
            data[k] = convert_task_form_cfg(data[k])
    return data


class VerifyStage(object):
    from typing import Self

    def __init__(self,
                 cfg,
                 workspace,
                 name,
                 description,
                 task,
                 checker,
                 reference_files,
                 skill_list,
                 output_files,
                 force_use_skill=True,
                 prefix = "",
                 skip=False,
                 tool_read_text=None,
                 need_fail_llm_suggestion=None,
                 need_pass_llm_suggestion=None,
                 need_human_check=False,
                 substages=None,
                 pre_cmds=None,
                 post_cmds=None,
                 checker_registry=None,
                 group_only=None,
                 tool_budget=None,
                 ):
        """
        Initialize the VerifyStage.
        """
        self.cfg = cfg
        self.name = name
        from ucagent.core.tools.budget import parse_stage_tool_budget, resolve_tool_budget_config
        default_hard_overrun = resolve_tool_budget_config(self.cfg)["default_hard_overrun"]
        self.tool_budget = parse_stage_tool_budget(
            tool_budget,
            default_hard_overrun=default_hard_overrun,
            stage_name=self.name,
        )
        if not isinstance(force_use_skill, bool):
            raise ValueError(
                f"Stage '{self.name}' force_use_skill must be a boolean."
            )
        self.prefix = prefix
        self.skip = skip
        self.need_fail_llm_suggestion = need_fail_llm_suggestion
        self.need_pass_llm_suggestion = need_pass_llm_suggestion
        self.need_human_check = need_human_check
        self._hum_check_passed = None
        self._hum_check_msg = ""
        self.desc = description
        self.task_list = convert_task_form_cfg(task if isinstance(task, list) else [task])
        # Consume the same defaults as configuration validation, including unnamed checkers.
        from ucagent.core.agent.stages import CheckerBinding
        self._checker = [
            CheckerBinding.model_validate(item.as_dict() if isinstance(item, Config) else item)
            for item in checker
        ]
        self.workspace = workspace
        self.checker_registry = dict(checker_registry or {})
        self.checker = [
            (
                self.checker_registry[c.clss]
                if "." not in c.clss and c.clss in self.checker_registry
                else import_class_from_str(c.clss, checkers)
            )(**{**c.args, "cfg": self.cfg}).set_extra(
                **c.extra_args
            ).set_workspace(workspace).set_stage(self) for c in self._checker
        ]
        if not self.need_human_check:
            for c in self.checker:
                if c.is_human_check_needed():
                    self.need_human_check = True
                    break
        self.check_size = len(self.checker)
        self.check_info = [None] * self.check_size
        self.fail_count = 0
        self.succ_count = 0
        self.check_pass = False
        self.continue_fail_count = 0
        self.reference_file_patterns = [reference_files] if isinstance(reference_files, str) else list(reference_files)
        self.reference_files = {}
        self.refresh_reference_files()
        self.force_use_skill = force_use_skill
        self.skill_list = self._init_skill_list(skill_list)
        self.output_files = output_files
        self.tool_read_text = tool_read_text
        if self.tool_read_text is not None:
            self.tool_read_text.append_callback(self.on_file_read)
        self._is_reached = False
        self.substages = substages if substages is not None else []
        self._group_only = group_only
        for sub in self.substages:
            sub.parent = self
        self.parent = None
        self.time_start = None
        self.time_paused_at = None
        self.time_paused_cost = 0.0
        self.time_end = None
        self.time_prev_cost = 0.0
        self.llm_approved = True
        self.is_batch_success = False # set True when reset continue_fail_count due to batch success
        self.is_complete = False
        self.force_unactive = False
        self.vmanager = None
        self.meta_data = {}
        self._cached_stage_outcome = None
        self.last_do_check_info_fail = None
        self.last_do_check_info_pass = None
        self._on_complete_callbacks = []
        self.pre_cmds = pre_cmds
        self.entry_error = None
        self.post_cmds = post_cmds
        # history version control
        self.hist_src_dir = cfg._temp_cfg["OUT"]
        self.hist_sav_dir = fc.get_abs_path_cwd_ucagent(workspace, "history")
        self.hist_tgt_dir = os.path.join(self.hist_sav_dir, self.hist_src_dir)
        self.hist_ign_list = cfg.hist_ignore_pattern
        self.append_on_complete_callback(self._sync_workspace_back_on_complete)

    def meta_set_journal(self, journal):
        self.meta_data['journal'] = copy.deepcopy(journal)

    def meta_get_journal(self):
        return self.meta_data.get('journal', None)

    def meta_set_llm_pass_suggestion(self, suggestion):
        self.meta_data['llm_pass_suggestion'] = copy.deepcopy(suggestion)

    def meta_set_llm_fail_suggestion(self, suggestion):
        self.meta_data['llm_fail_suggestion'] = copy.deepcopy(suggestion)

    def meta_get_llm_pass_suggestion(self):
        return self.meta_data.get('llm_pass_suggestion', None)

    def meta_get_llm_fail_suggestion(self):
        return self.meta_data.get('llm_fail_suggestion', None)

    def meta_set_skill_usage(
        self,
        skill_usage: Dict[str, Any],
        validated: bool = False,
        reasons: Dict[str, str] | None = None,
    ):
        self.meta_data['skill_usage'] = {
            "schema_version": SKILL_USAGE_EVIDENCE_SCHEMA_VERSION,
            "validated": bool(validated),
            "skills": copy.deepcopy(skill_usage),
            "reasons": copy.deepcopy(reasons or {}),
        }

    def get_skill_usage(self):
        """Return the canonical list/read/use projection for stage Skills."""
        return {
            skill_name: {
                "list": bool(flags[0]),
                "read": bool(flags[1]),
                "use": bool(flags[2]),
            }
            for skill_name, flags in self.skill_list.items()
        }

    def get_skill_usage_reasons(self):
        evidence = self.meta_data.get("skill_usage")
        if not isinstance(evidence, dict):
            return {}
        reasons = evidence.get("reasons", {})
        return reasons if isinstance(reasons, dict) else {}

    def restore_skill_usage(self):
        """Restore only evidence written under the current persisted contract."""
        evidence = self.meta_data.get("skill_usage")
        if evidence is None:
            return True
        if not isinstance(evidence, dict):
            self.meta_data.pop("skill_usage", None)
            return False
        if evidence.get("schema_version") != SKILL_USAGE_EVIDENCE_SCHEMA_VERSION:
            self.meta_data.pop("skill_usage", None)
            return False
        if type(evidence.get("validated")) is not bool:
            self.meta_data.pop("skill_usage", None)
            return False
        saved_skills = evidence.get("skills")
        if not isinstance(saved_skills, dict):
            self.meta_data.pop("skill_usage", None)
            return False
        reasons = evidence.get("reasons")
        if not isinstance(reasons, dict):
            self.meta_data.pop("skill_usage", None)
            return False
        if set(saved_skills) != set(self.skill_list):
            self.meta_data.pop("skill_usage", None)
            return False
        if not set(reasons).issubset(self.skill_list):
            self.meta_data.pop("skill_usage", None)
            return False
        if any(
            not isinstance(reason, str) or not reason.strip()
            for reason in reasons.values()
        ):
            self.meta_data.pop("skill_usage", None)
            return False

        restored = {}
        expected_fields = {"list", "read", "use"}
        for skill_name in self.skill_list:
            flags = saved_skills.get(skill_name)
            if flags is None:
                continue
            if not isinstance(flags, dict) or set(flags) != expected_fields:
                self.meta_data.pop("skill_usage", None)
                return False
            if any(type(flags[field]) is not bool for field in expected_fields):
                self.meta_data.pop("skill_usage", None)
                return False
            restored[skill_name] = [
                flags["list"], flags["read"], flags["use"]
            ]

        if any(
            not restored[skill_name][0]
            or not restored[skill_name][1]
            or restored[skill_name][2]
            for skill_name in reasons
        ):
            self.meta_data.pop("skill_usage", None)
            return False
        if evidence["validated"] and getattr(self, "force_use_skill", True):
            for skill_name, (listed, read, used) in restored.items():
                if not listed or not read or (not used and skill_name not in reasons):
                    self.meta_data.pop("skill_usage", None)
                    return False

        for skill_name, flags in restored.items():
            self.skill_list[skill_name] = flags
        return True

    def is_skill_usage_validated(self):
        """Return whether SetSkillUsage validated the current evidence snapshot."""
        evidence = self.meta_data.get("skill_usage")
        if not (
            isinstance(evidence, dict)
            and evidence.get("schema_version")
            == SKILL_USAGE_EVIDENCE_SCHEMA_VERSION
            and evidence.get("validated") is True
            and evidence.get("skills") == self.get_skill_usage()
        ):
            return False
        reasons = evidence.get("reasons")
        if not isinstance(reasons, dict) or not set(reasons).issubset(self.skill_list):
            return False
        if any(
            not isinstance(reason, str) or not reason.strip()
            for reason in reasons.values()
        ):
            return False
        if any(
            not self.skill_list[skill_name][0]
            or not self.skill_list[skill_name][1]
            or self.skill_list[skill_name][2]
            for skill_name in reasons
        ):
            return False
        if getattr(self, "force_use_skill", True):
            for skill_name, (listed, read, used) in self.skill_list.items():
                if not listed or not read:
                    return False
                if not used and skill_name not in reasons:
                    return False
        return True

    def append_on_complete_callback(self, callback):
        if not callable(callback):
            raise ValueError("on_complete callback must be callable")
        self._on_complete_callbacks.append(callback)
        return callback

    def _run_on_complete_callbacks(self):
        for callback in list(self._on_complete_callbacks):
            try:
                callback(self)
            except Exception as exc:
                warning(f"[{self.__class__.__name__}.{self.name}] on_complete callback failed: {exc}")

    def _cfg_bool(self, key: str, default: bool = False) -> bool:
        value = self.cfg.get_value(key, default)
        if isinstance(value, bool):
            return value
        if value is None:
            return default
        raw = str(value).strip().lower()
        if raw in {"1", "true", "yes", "y", "on"}:
            return True
        if raw in {"0", "false", "no", "n", "off"}:
            return False
        return default

    def _sync_workspace_back_on_complete(self, _stage):
        """Save stage state before invoking the injected workspace synchronization callback."""
        if not self._cfg_bool("services.master.sync_workspace.on_stage_complete", True) or self.vmanager is None:
            return
        callback = self.vmanager.workspace_sync_callback
        if callback is None:
            return
        self.vmanager.save_stage_info()
        callback(reason=f"stage_complete:{self.name}")

    def set_usage_skill_list(
        self,
        skill_name,
        listed=False,
        read=False,
        used=False,
        validated_by_check=False,
    ):
        if skill_name in self.skill_list:
            [u,v,w] = self.skill_list[skill_name]
            updated = [listed or u, read or v, used or w]
            if updated != self.skill_list[skill_name]:
                self.skill_list[skill_name] = updated
                self.meta_set_skill_usage(
                    self.get_skill_usage(), validated=False
                )
                if not validated_by_check and hasattr(self, "check_pass"):
                    self.check_pass = False

    def hist_init(self):
        if not os.path.exists(self.hist_sav_dir):
            os.makedirs(self.hist_sav_dir, exist_ok=True)
        if diff_ops.is_git_repo(self.hist_sav_dir):
            info(f"[{self.__class__.__name__}] History init: git repo already exists in {self.hist_sav_dir}, skip init.")
            return
        diff_ops.init_git_repo(self.hist_sav_dir, ignore_existing=True)
        self.hist_sync()
        self.hist_commit(msg="Initial commit for history version control.")

    def hist_sync(self):
        src_path = os.path.abspath(self.workspace + os.path.sep + self.hist_src_dir)
        if not os.path.exists(src_path):
            info(f"[{self.__class__.__name__}] History sync: source dir {self.hist_src_dir} does not exist, skip sync.")
            return
        fc.sync_dir_to(src_path,
                       self.hist_tgt_dir,
                       self.hist_ign_list)
        self._cached_stage_outcome = None

    def hist_commit(self, msg="Auto commit"):
        self.hist_sync()
        info(f"[{self.__class__.__name__}] History commit: {msg}")
        stage_commit_str = self.title_short() + ":\n\n" + msg
        previous_commit = self.meta_data.get('commit', {})
        previous_stage_hash = previous_commit.get("hash")
        previous_has_changes = previous_commit.get("has_changes", True)
        old_hash = None
        try:
            old_hash = diff_ops.get_latest_commit_hash(self.hist_sav_dir)
        except Exception:
            old_hash = None
        new_hash = diff_ops.git_add_and_commit(self.hist_sav_dir, stage_commit_str)
        has_changes = old_hash != new_hash
        if not has_changes and previous_stage_hash == new_hash:
            has_changes = previous_has_changes
        self.meta_data['commit'] = {
           "hash": new_hash,
           "message": stage_commit_str,
           "stage_title": self.title_short(),
           "has_changes": has_changes
        }
        self._cached_stage_outcome = None

    def hist_snapshot(self, msg="Internal workflow snapshot"):
        """Commit a deterministic internal workflow checkpoint and return its hash."""

        self.hist_commit(msg=msg)
        commit = self.meta_data.get("commit", {})
        commit_hash = commit.get("hash") if isinstance(commit, dict) else None
        if not isinstance(commit_hash, str) or not commit_hash:
            raise RuntimeError("Internal stage history did not return a commit hash")
        return commit_hash

    def hist_has_commit(self, commit_hash):
        """Return whether a canonical commit hash exists in stage-owned history."""

        if (
            not isinstance(commit_hash, str)
            or len(commit_hash) != 40
            or commit_hash != commit_hash.lower()
            or any(character not in "0123456789abcdef" for character in commit_hash)
        ):
            return False
        try:
            repo = diff_ops.git.Repo(self.hist_sav_dir)
        except (
            diff_ops.git.exc.InvalidGitRepositoryError,
            diff_ops.git.exc.NoSuchPathError,
        ):
            return False
        try:
            repo.git.cat_file("-e", f"{commit_hash}^{{commit}}")
            commit = repo.commit(commit_hash)
            return commit.hexsha == commit_hash
        except (
            diff_ops.git.exc.BadName,
            diff_ops.git.exc.GitCommandError,
            ValueError,
        ):
            return False
        finally:
            repo.close()

    def hist_diff(self, target_file=".", show_diff=False,
                  start_line=1, line_count=-1, max_line_limit=500):
        self.hist_sync()
        return diff_ops.get_diff_report(self.hist_sav_dir,
                                        target_file,
                                        show_diff=show_diff,
                                        start_line=start_line,
                                        line_count=line_count,
                                        max_line_limit=max_line_limit)

    def file_matches(self, patterns):
        """Resolve declared file membership identically for reading, validation and recovery."""
        return OrderedDict((pattern, sorted(find_files_by_pattern(
            self.workspace, pattern, ignore_warn=True))) for pattern in patterns)

    def refresh_reference_files(self):
        """Reconcile read obligations with current declared inputs, preserving existing reads."""
        paths = {name for matches in self.file_matches(self.reference_file_patterns).values()
                 for name in matches}
        self.reference_files = {name: self.reference_files.get(name, False) for name in sorted(paths)}

    def add_reference_files(self, files):
        """Retain added declarations so later generated inputs participate in the same rules."""
        for pattern in ([files] if isinstance(files, str) else files):
            if pattern not in self.reference_file_patterns:
                self.reference_file_patterns.append(pattern)
        self.refresh_reference_files()

    def history_query(self):
        """Project live metadata into the same read-only query used by saved views."""
        return StageHistory(self.workspace, self.hist_sav_dir, self.output_files,
                            dict(self.meta_data.get("commit", {})),
                            self.hist_src_dir, self.hist_ign_list)

    def get_stage_outcome(self, use_cache=True):
        """Read committed artifacts or preview current output without writing history."""
        commit = self.meta_data.get("commit", {}).get("hash")
        preview = self.is_curent_active() and not self.is_completed() and commit is None
        if use_cache and not preview and self._cached_stage_outcome is not None:
            if commit == self._cached_stage_outcome.get("commit_hash"):
                return self._cached_stage_outcome
        outcome = self.history_query().outcome(preview=preview)
        if not preview:
            self._cached_stage_outcome = outcome
        return outcome

    def get_current_file_content_with_diff(self, file_path, sync_history=False):
        """Optionally synchronize explicitly, then use the shared read-only query."""
        if sync_history:
            self.hist_sync()
        suppress = self.is_curent_active() and not self.is_completed() and not sync_history
        return self.history_query().current_file(file_path, suppress_diff=suppress)

    def get_stage_file_content(self, file_path):
        """Read stage-owned history, retaining the current-view behavior before a commit."""
        suppress = self.is_curent_active() and not self.is_completed()
        return self.history_query().historical_file(file_path, suppress_diff=suppress)

    def _process_cmds(self, cmd_list, prefix=""):
        """Report the first blocked command in a walkthrough without changing live hook policy."""
        if not cmd_list:
            return
        info(f"[{self.__class__.__name__}.{self.name}] Processing {len(cmd_list)} {prefix} commands...")
        agent = getattr(self.vmanager, "agent", None)
        walkthrough = getattr(agent, "config_walkthrough", False)
        timeout = self.cfg.get_value("agent.cmd_timeout") if walkthrough else None
        for number, cmd in enumerate(cmd_list, 1):
            code, _, cancelled = fc.process_bash_cmd(
                self.workspace, cmd, message, self.vmanager.is_break if self.vmanager else None,
                idle_timeout=timeout if isinstance(timeout, (int, float)) else None,
            )
            if walkthrough and (cancelled or code):
                reason = "cancelled" if cancelled else f"exited with status {code}"
                return f"{prefix} command {number} {reason}. Check stage inputs and command output."

    def on_init(self):
        """Restore live checker state; execute entry actions only for a newly reached stage."""
        saved = {}
        if self.vmanager is not None:
            index = self.vmanager.stages.index(self)
            saved = self.vmanager.ucagent_info.get("stages_info", {}).get(str(index), {})
        # Rehydrating a reached stage must not repeat commands or stage-transition hooks.
        if self.time_start is None and not saved.get("reached", False):
            if self.vmanager is not None:
                for hook in self.vmanager.runtime_hooks:
                    on_stage_start = getattr(hook, "on_stage_start", None)
                    if callable(on_stage_start):
                        on_stage_start(self.workspace)
            self.entry_error = self._process_cmds(self.pre_cmds, "Pre-Bash")
            if self.entry_error:
                return
        self.refresh_reference_files()
        for c in self.checker:
            c.on_init()

        # Stage-specific and general Skills may install optional task hooks. General
        # Skills remain outside self.skill_list and therefore never enter its usage gate.
        setup_skill_names = self._get_skill_hook_names()
        if setup_skill_names:
            import importlib.util
            import sys
            def add_hook(method_name: str, hook_func):
                if not hasattr(self, method_name):
                    warning(f"[{self.__class__.__name__}] Cannot hook method '{method_name}', not found.")
                    return
                original_method = getattr(self, method_name)
                def hooked_method(*args, **kwargs):
                    return hook_func(original_method, *args, **kwargs)
                setattr(self, method_name, hooked_method)
            self.add_hook = add_hook
            skills_dir = fc.get_workspace_skill_root(self.workspace)
            skills_dir_abs = os.path.abspath(skills_dir)
            for skill_name in setup_skill_names:
                skill_dir = os.path.abspath(os.path.join(skills_dir_abs, skill_name))
                if os.path.commonpath([skills_dir_abs, skill_dir]) != skills_dir_abs:
                    warning(f"Skill '{skill_name}' is outside workspace skill root, skipping setup_vstage.")
                    continue
                script_dir = os.path.join(skill_dir, "scripts")
                init_file = os.path.join(script_dir, "__init__.py")
                if os.path.isdir(script_dir) and os.path.isfile(init_file) and os.path.getsize(init_file) > 0:
                    try:
                        safe_module_name = "ucskill_" + "".join(c if c.isalnum() or c == "_" else "_" for c in skill_name)
                        spec = importlib.util.spec_from_file_location(safe_module_name, init_file)
                        skill_mod = importlib.util.module_from_spec(spec)
                        sys.modules[safe_module_name] = skill_mod
                        spec.loader.exec_module(skill_mod)
                        if hasattr(skill_mod, "setup_vstage"):
                            skill_mod.setup_vstage(self)                
                    except Exception as e:
                        warning(f"Skill '{skill_name}' setup_vstage failed during init: {e}")

        if self.time_start is None:
            self.time_start = time.time()

    @coordinated_stage_mutation("human")
    def on_complete(self):
        """Commit stage completion and notify existing callbacks under mutation ownership."""
        self._process_cmds(self.post_cmds, "Post-Bash")
        if self.time_end is not None:
            return
        self.time_end = time.time()
        self.is_complete = True
        self.hist_commit(msg="Stage completed.")
        if self.vmanager and self.vmanager.agent.backend is not None:
            self.vmanager.agent.backend.on_stage_complete(self)
        self._run_on_complete_callbacks()

    @coordinated_stage_mutation("human")
    def invalidate_acceptance(self):
        """Clear acceptance evidence while preserving files and historical attempts."""
        self.time_prev_cost = self.get_time_cost()
        self.time_start = self.time_paused_at = None
        self.time_paused_cost = 0.0
        self.is_complete = False
        self.time_end = None
        self.check_pass = False
        self.check_info = [None] * self.check_size
        self._cached_stage_outcome = None
        self._hum_check_passed = None
        self._hum_check_msg = ""
        self.meta_data.pop("skill_usage", None)
        self.meta_data.pop("journal", None)
        self.meta_data.pop("llm_pass_suggestion", None)
        self.meta_data.pop("llm_fail_suggestion", None)
        self.last_do_check_info_fail = self.last_do_check_info_pass = None
        self.reference_files = dict.fromkeys(self.reference_files, False)
        self.skill_list = self._init_skill_list(list(self.skill_list))
        if self.parent is not None:
            self.parent.is_complete = False
            self.parent.time_end = None

    def is_completed(self):
        return self.is_complete

    def is_curent_active(self):
        return self.vmanager and self.vmanager.get_current_stage() == self

    def set_force_unactive(self, unactive: bool):
        self.force_unactive = unactive

    def set_approved(self, approved: bool):
        self.llm_approved = approved
        return approved

    def get_approved(self):
        return self.llm_approved

    def get_time_start_str(self):
        if self.time_start is None:
            return ""
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.time_start))

    def get_time_end_str(self):
        if self.time_end is None:
            return ""
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.time_end))

    def pause_timing(self):
        """Freeze an active stage while execution waits for operator recovery."""
        if self.time_start is not None and self.time_end is None and self.time_paused_at is None:
            self.time_paused_at = time.time()

    def resume_timing(self):
        """Exclude the paused interval without changing the recorded start timestamp."""
        if self.time_paused_at is not None:
            self.time_paused_cost += max(0, time.time() - self.time_paused_at)
            self.time_paused_at = None

    def get_time_cost(self):
        """Return cumulative stage execution time, excluding explicit recovery waits."""
        if self.time_start is None:
            return self.time_prev_cost
        end = self.time_end if self.time_end is not None else (
            self.time_paused_at if self.time_paused_at is not None else time.time())
        return end - self.time_start - self.time_paused_cost + self.time_prev_cost

    def get_time_cost_str(self):
        """Render the current duration with the same format used by remote stage clocks."""
        return fc.format_stage_elapsed(self.get_time_cost())

    @coordinated_stage_mutation("skip")
    def set_skip(self, is_skip):
        """Apply a coordinated skip flag to this stage and its substages."""
        if type(is_skip) is not bool:
            raise ValueError("Stage skip requires a boolean")
        self.skip = is_skip
        for sb in self.substages:
            sb.set_skip(is_skip)

    @coordinated_stage_mutation("flags")
    def set_llm_pass_suggestion(self, value):
        """Set the coordinated pass-suggestion override; None inherits configuration."""
        if value is not None and type(value) is not bool:
            raise ValueError("Stage review override requires a boolean or null")
        self.need_pass_llm_suggestion = value
        if value is None:
            return
        for sb in self.substages:
            sb.set_llm_pass_suggestion(value)

    @coordinated_stage_mutation("flags")
    def set_llm_fail_suggestion(self, value):
        """Set the coordinated failure-suggestion override; None inherits configuration."""
        if value is not None and type(value) is not bool:
            raise ValueError("Stage review override requires a boolean or null")
        self.need_fail_llm_suggestion = value
        if value is None:
            return
        for sb in self.substages:
            sb.set_llm_fail_suggestion(value)

    def is_skipped(self):
        return self.skip

    def set_stage_manager(self, manager):
        assert manager is not None, "Stage Manager cannot be None."
        for c in self.checker:
            c.set_stage_manager(manager)
            run_test = getattr(c, "run_test", None)
            set_paths = getattr(run_test, "set_extra_python_paths", None)
            if callable(set_paths):
                existing = list(getattr(run_test, "extra_python_paths", []) or [])
                configured = list(
                    getattr(manager, "test_python_import_roots", []) or []
                )
                merged = []
                for path in [*configured, *existing]:
                    if path not in merged:
                        merged.append(path)
                set_paths(merged)
        self.vmanager = manager

    def is_skill_path(self, file_path):
        skill_root = os.path.abspath(fc.get_workspace_skill_root(self.workspace))
        abs_file_path = os.path.abspath(
            os.path.join(self.workspace, os.fspath(file_path))
        )
        try:
            return os.path.commonpath([skill_root, abs_file_path]) == skill_root
        except ValueError:
            return False

    def _mark_reference_file_read(self, file_path):
        """Credit only a valid workspace path matching the declared reference."""
        from ucagent.core.tools.budget import match_unread_reference

        match = match_unread_reference(self.reference_files, file_path)
        if match is not None:
            ref_path, _ = match
            self.reference_files[ref_path] = True
            info(f"[{self.__class__.__name__}.{self.name}] Reference file {ref_path} has been read by the LLM.")
    
    def on_file_read(self, success, file_path, content):
        if not self.is_curent_active():
            return
        if self.force_unactive:
            return
        if not success:
            return
        self.refresh_reference_files()
        self._mark_reference_file_read(file_path)

        if self.is_skill_path(file_path):
            abs_path = os.path.abspath(
                os.path.join(self.workspace, os.fspath(file_path))
            )
            if os.path.basename(abs_path) == "SKILL.md":
                skill_root = os.path.abspath(fc.get_workspace_skill_root(self.workspace))
                skill_dir = os.path.dirname(abs_path)
                skill_name = os.path.relpath(skill_dir, skill_root).replace(os.path.sep, "/")
                if skill_name in self.skill_list:
                    self.set_usage_skill_list(skill_name, read=True)
                    if self.vmanager is not None:
                        self.vmanager.save_stage_info()
                    info(f"[{self.__class__.__name__}.{self.name}] Skill {skill_name} has been read by the LLM.")

    def __repr__(self):
        return f"VerifyStage(name={self.name}, description={self.description()}, "+\
               f"checker={'.'.join([n.name for n in self._checker])}, checker_cls={'.'.join([n.clss for n in self._checker])})"

    def do_kill(self):
        """
        Kill the current check process.
        This is used when the tool 'Check' is long time running or get stuck.
        """
        ret = []
        empt = True
        for c in self.checker:
            if c.is_processing():
                ret.append(f"{c.__class__.__name__}: {c.kill()}")
                empt = False
        if empt:
            ret.append("No check process is running.")
        return "\n".join(ret)

    def do_std(self, lines=-1):
        """
        Get the standard output of the current check process.
        This tool is only used to get the output of the running tool 'Check'.
        You can specify the number of lines to read, -1 means read all lines.
        """
        ret = []
        for c in self.checker:
            ret.append(f"{c.__class__.__name__}:\n{c.check_std(lines)}")
        return "\n".join(ret)

    def is_wait_human_check(self):
        """
        Check whether this stage is waiting for human check.
        """
        if not self.need_human_check:
            return False
        return self._hum_check_passed is not True

    @coordinated_stage_mutation("review")
    def do_hmcheck_pass(self, msg=""):
        """
        Call the hmcheck_pass method of all HumanChecker in this stage.
        """
        if not self.need_human_check:
            return f"This stage({self.name}) does not need human check."
        self._hum_check_passed = True
        self._hum_check_msg = msg
        return f"set stage '{self.name}' human check passed."

    @coordinated_stage_mutation("review")
    def do_hmcheck_fail(self, msg=""):
        """
        Call the hmcheck_fail method of all HumanChecker in this stage.
        """
        if not self.need_human_check:
            return f"This stage({self.name}) does not need human check."
        self._hum_check_passed = False
        self._hum_check_msg = msg
        return f"set stage '{self.name}' human check failed."

    def do_get_hmcheck_result(self):
        """
        Get the human check result of all HumanChecker in this stage.
        """
        if not self.need_human_check:
            return f"This stage({self.name}) does not need human check."
        if self._hum_check_passed:
            return f"This stage({self.name}) human check passed."
        else:
            return f"This stage({self.name}) human check failed."

    @coordinated_stage_mutation("flags")
    def do_set_hmcheck_needed(self, need: bool):
        """
        Set whether human check is needed for all HumanChecker in this stage.
        """
        if type(need) is not bool:
            raise ValueError("Stage review requires a boolean")
        self.need_human_check = need
        if need:
            return f"set stage '{self.name}' need human check."
        else:
            return f"set stage '{self.name}' do not need human check."

    def is_hmcheck_needed(self) -> bool:
        """
        Check whether any HumanChecker in this stage needs human check.
        """
        return self.need_human_check

    def get_hmcheck_state(self) -> tuple[bool|None, str]:
        """
        Get the human check state of this stage.
        Returns a tuple of (bool|None, str), where bool indicates pass/fail/None for not checked,
        and str is the message associated with the human check.
        """
        return self._hum_check_passed, self._hum_check_msg

    def get_last_do_check_info(self):
        """
        Get the last check result info of this stage.
        """
        return {
            "pass": self.last_do_check_info_pass,
            "fail": self.last_do_check_info_fail,
        }

    @coordinated_stage_mutation("validation")
    def do_check(self, *a, **kwargs):
        """Run the existing validation gates and retain detached result snapshots."""
        ck_pass, ck_info = self._do_check(*a, **kwargs)
        ck_info_snapshot = copy.deepcopy(ck_info)
        if ck_pass:
            self.last_do_check_info_pass = ck_info_snapshot
        else:
            self.last_do_check_info_fail = ck_info_snapshot
        return ck_pass, ck_info

    @staticmethod
    def _make_gate_failure(checker_name, checker_class, diagnostic):
        """Build a named stage-gate failure compatible with checker summaries."""
        return OrderedDict({
            "name": checker_class,
            "checker_name": checker_name,
            "checker_class": checker_class,
            "checked_in_last_run": True,
            "last_check_pass": False,
            "last_msg": OrderedDict({
                "error": diagnostic["error"],
                "diagnostic": diagnostic,
            }),
            "count_pass": 0,
            "count_fail": 1,
            "count_check": 1,
        })

    def _return_precheck_failure(self, checker_name, checker_class, diagnostic):
        """Return one named pre-check failure followed by unrun configured checkers."""
        for checker_info in self.check_info:
            if checker_info is not None:
                checker_info["checked_in_last_run"] = False
        self.check_pass = False
        self.is_batch_success = False
        self.fail_count += 1
        self.continue_fail_count += 1
        gate_failure = self._make_gate_failure(
            checker_name, checker_class, diagnostic
        )
        return False, [gate_failure, *([None] * len(self.checker))]

    def _check_forced_skill_usage(self, is_complete=False):
        """Require complete Skill evidence only for forced completion requests."""
        diagnostic = self.skill_usage_diagnostic() if is_complete else None
        if diagnostic is None:
            return None
        return self._return_precheck_failure(
            "stage_skill_usage", "SkillUsageGate", diagnostic
        )

    def skill_usage_diagnostic(self):
        """Inspect required Skill evidence without changing the latest Check result."""
        if not (
            self.cfg.skill.enabled
            and getattr(self, "force_use_skill", True)
            and self.skill_list
        ):
            return None

        incomplete_skills = OrderedDict()
        required_usage = OrderedDict()
        persisted_reasons = self.get_skill_usage_reasons()
        persisted_snapshot = self.meta_data.get("skill_usage")
        reasons_are_current = bool(
            isinstance(persisted_snapshot, dict)
            and persisted_snapshot.get("validated") is True
            and persisted_snapshot.get("skills") == self.get_skill_usage()
        )
        for skill_name, (listed, read, used) in self.skill_list.items():
            usage = OrderedDict({
                "list": bool(listed),
                "read": bool(read),
                "use": bool(used),
            })
            required_usage[skill_name] = {
                "list": True,
                "read": True,
                "use": True,
            }
            not_applicable = bool(
                reasons_are_current
                and not used
                and isinstance(persisted_reasons.get(skill_name), str)
                and persisted_reasons[skill_name].strip()
            )
            if not listed or not read or (not used and not not_applicable):
                incomplete_skills[skill_name] = usage

        usage_validated = self.is_skill_usage_validated()
        if not incomplete_skills and usage_validated:
            return None

        applied_usage_arg = json.dumps(required_usage, ensure_ascii=True)
        no_applicable_usage = OrderedDict()
        for skill_name, (_listed, _read, used) in self.skill_list.items():
            no_applicable_usage[skill_name] = OrderedDict({
                "list": True,
                "read": True,
                "use": bool(used),
            })
            if not used:
                no_applicable_usage[skill_name]["reason"] = (
                    "Explain why this checked stage has no applicable object."
                )
        no_applicable_usage_arg = json.dumps(
            no_applicable_usage, ensure_ascii=True
        )
        error_code = (
            "SKILL_USAGE_INCOMPLETE" if incomplete_skills else "SKILL_USAGE_NOT_VALIDATED"
        )
        diagnostic = OrderedDict({
            "error_code": error_code,
            "error": (
                (
                    "[Skill Usage Incomplete] Forced Skill usage evidence is incomplete "
                    f"for: {', '.join(incomplete_skills)}."
                )
                if incomplete_skills
                else "[Skill Usage Not Validated] Stage completion requires a successful SetSkillUsage call for the current evidence."
            ),
            "observed": OrderedDict({
                "incomplete_skills": incomplete_skills,
            }),
            "expected": OrderedDict({
                "applied_method_usage": required_usage,
                "no_applicable_usage": no_applicable_usage,
                "requirement": (
                    "Every forced Skill must be listed, its SKILL.md must be read, "
                    "and then it must have either use=true for an applied method or "
                    "use=false with a nonempty no-applicable-work reason after a "
                    "passing current Check."
                ),
            }),
            "next_action": (
                (
                    "For each false list/read field, call `ListSkill` and read that "
                    "Skill's `SKILL.md` with `ReadTextFile`. Then either apply the "
                    "Skill method, including a declared script only when the method "
                    "requires it, or determine that this stage has no applicable object "
                    "and no script or artifact mutation is needed. Call `Check` after "
                    "list/read and any applicable work. Then "
                )
                if any(not state["list"] or not state["read"] for state in incomplete_skills.values())
                else ""
            )
            + "call `SetSkillUsage` with one current-stage object. For applied methods: "
            + f"`SetSkillUsage(skill_usage={applied_usage_arg})`. When no Skill has an "
            "applicable object, use: "
            + f"`SetSkillUsage(skill_usage={no_applicable_usage_arg})`. A stage may mix "
            "these per-Skill outcomes. Then finish the current authorized stage.",
        })
        return diagnostic

    def _check_reference_files(self, is_complete=False):
        """Return a named failure containing every unread reference file."""
        self.refresh_reference_files()
        unread_files = [
            path for path, was_read in self.reference_files.items() if not was_read
        ]
        if not unread_files:
            return None
        read_calls = [f"ReadTextFile(path='{path}')" for path in unread_files]
        retry_tool = "Complete" if is_complete else "Check"
        diagnostic = OrderedDict({
            "error_code": "REFERENCE_FILES_UNREAD",
            "error": (
                f"[Reference Files Unread] {len(unread_files)} required reference "
                f"file(s) have not been read: {', '.join(unread_files)}."
            ),
            "observed": OrderedDict({
                "unread_files": unread_files,
            }),
            "expected": OrderedDict({
                "required_action": "Read every listed reference file before validation.",
            }),
            "next_action": (
                f"Call {', '.join(read_calls)}, then call `{retry_tool}` again. "
                "Only the workflow ReadTextFile tool registers as reading; files "
                "opened with the backend-native read/edit tools do not count."
            ),
        })
        return self._return_precheck_failure(
            "stage_reference_files", "ReferenceFileGate", diagnostic
        )

    def _invalid_stage_args_failure(self, stage_args, is_complete=False):
        """Return a named failure for a non-object stage_args value."""
        retry_tool = "Complete" if is_complete else "Check"
        diagnostic = OrderedDict({
            "error_code": "STAGE_ARGS_INVALID",
            "error": (
                "[Stage Args Invalid] stage_args must be a JSON object, but received "
                f"{type(stage_args).__name__}."
            ),
            "observed": OrderedDict({
                "type": type(stage_args).__name__,
            }),
            "expected": OrderedDict({
                "type": "object",
                "example": {},
            }),
            "next_action": (
                f"Call `{retry_tool}` again with stage_args as a JSON object; use "
                "stage_args={} when this stage requires no custom arguments."
            ),
        })
        return self._return_precheck_failure(
            "stage_arguments", "StageArgumentGate", diagnostic
        )

    def _check_output_files(self, is_complete=False):
        """Validate every resolved stage output pattern and return one diagnostic."""
        matches_by_pattern = self.file_matches(self.output_files)
        missing_patterns = [pattern for pattern, matches in matches_by_pattern.items() if not matches]

        if not missing_patterns:
            return True, None

        missing_text = ", ".join(f"'{pattern}'" for pattern in missing_patterns)
        retry_tool = "Complete" if is_complete else "Check"
        next_action = (
            "Generate at least one concrete workspace file matching each missing resolved "
            f"output pattern: {missing_text}. For patterns containing glob syntax, replace "
            "the wildcard with concrete path text; do not create a filename containing a "
            f"literal '*'. Then call `{retry_tool}` again."
        )
        diagnostic = OrderedDict({
            "error_code": "OUTPUT_FILE_PATTERN_MISSING",
            "error": (
                f"[Output File Pattern Missing] {len(missing_patterns)} of "
                f"{len(self.output_files)} required resolved output patterns matched no "
                f"workspace path: {missing_text}."
            ),
            "observed": OrderedDict({
                "workspace": os.path.abspath(self.workspace),
                "matches_by_pattern": matches_by_pattern,
            }),
            "expected": OrderedDict({
                "required_patterns": list(self.output_files),
                "missing_patterns": missing_patterns,
                "requirement": (
                    "Every resolved output pattern must match at least one workspace path."
                ),
            }),
            "next_action": next_action,
        })
        return False, self._make_gate_failure(
            "stage_output_files", "OutputFileGate", diagnostic
        )

    def _do_check(self, *a, **kwargs):
        self._is_reached = True
        is_complete = bool(kwargs.get("is_complete", False))
        skill_failure = self._check_forced_skill_usage(is_complete=is_complete)
        if skill_failure is not None:
            return skill_failure
        reference_failure = self._check_reference_files(is_complete=is_complete)
        if reference_failure is not None:
            return reference_failure
        self.check_pass = True
        stage_args = kwargs.pop("stage_args", {})
        if stage_args is None:
            stage_args = {}
        if not isinstance(stage_args, dict):
            return self._invalid_stage_args_failure(
                stage_args, is_complete=is_complete
            )
        checker_kwargs = {**stage_args, **kwargs}
        for checker_info in self.check_info:
            if checker_info is not None:
                checker_info["checked_in_last_run"] = False
        for i, c in enumerate(self.checker):
            self.is_batch_success = False
            ck_pass, ck_msg = c.check(*a, **checker_kwargs)
            if self.check_info[i] is None:
                checker_config_name = self._checker[i].name if i < len(self._checker) else ""
                self.check_info[i] = OrderedDict({
                    "name": c.__class__.__name__,
                    "checker_name": checker_config_name,
                    "checker_class": c.__class__.__name__,
                    "checked_in_last_run": True,
                    "last_check_pass": ck_pass,
                    "last_msg": ck_msg,
                    "count_pass": 0,
                    "count_fail": 0,
                    "count_check": 0,
                })
            else:
                self.check_info[i]["checked_in_last_run"] = True
                self.check_info[i]["last_check_pass"] = ck_pass
                self.check_info[i]["last_msg"] = ck_msg
            count_pass, count_fail = (1, 0) if ck_pass else (0, 1)
            if self.is_batch_success:
                count_fail = 0
            self.check_info[i]["count_pass"] += count_pass
            self.check_info[i]["count_fail"] += count_fail
            self.check_info[i]["count_check"] += 1
            if not ck_pass:
                self.check_pass = False
                if self.is_batch_success is False:
                    self.fail_count += 1
                break
        check_result = self.check_info
        if self.check_pass:
            output_pass, output_failure = self._check_output_files(
                is_complete=bool(checker_kwargs.get("is_complete", False))
            )
            if not output_pass:
                self.check_pass = False
                self.fail_count += 1
                check_result = [*self.check_info, output_failure]
        if self.check_pass:
            self.succ_count += 1
            self.continue_fail_count = 0
        else:
            self.continue_fail_count += 1
        return self.check_pass, check_result

    def reset_continue_fail_count_with_batch_pass(self):
        self.is_batch_success = True
        self.continue_fail_count = 0

    def is_reached(self):
        return self._is_reached

    def set_reached(self, reached: bool):
        self._is_reached = reached

    def set_fail_count(self, prev_fail_count: int):
        self.fail_count = prev_fail_count

    def set_time_prev_cost(self, prev_time_cost: float):
        self.time_prev_cost = prev_time_cost

    def clear(self):
        self.check_info = [None] * self.check_size

    def get_substages(self)-> list[Self]:
        ret = []
        for s in self.substages:
            ret.extend(s.get_substages())
        if not self.is_group():
            ret.append(self)
        return ret

    def is_group(self):
        from ucagent.core.agent.stages import is_group
        if self._group_only is not None:
            return self._group_only
        return is_group(self.substages, self.checker, self.output_files, self.reference_file_patterns,
                        self.pre_cmds, self.post_cmds)

    def get_substage_count(self):
        ret = 0 if self.is_group() else 1
        return sum(s.get_substage_count() for s in self.substages) + ret

    def title(self):
        tname = f"{self.name}-{self.description()}"
        if self.prefix:
            tname = self.prefix + "-" + tname
        return tname

    def title_short(self):
        tshort = f"{self.name}"
        if self.prefix:
            tshort = self.prefix + "-" + tshort
        return tshort

    def detail(self):
        """Return the complete stage state used by internal persistence and debugging."""

        return OrderedDict({
                "name": self.name,
                "task": self.task_info(),
                "section_index": self.prefix,
                "approved": self.get_approved(),
                "checker": [str(c) for c in self.checker],
                "reached": self.is_reached(),
                "is_completed": self.is_completed(),
                "check_pass": self.check_pass,
                "fail_count": self.fail_count,
                "is_skipped": self.is_skipped(),
                "needs_human_check": self.is_hmcheck_needed(),
                "last_human_check_result": self._hum_check_passed,
                "last_human_check_msg": self._hum_check_msg,
                "need_fail_llm_suggestion": self.need_fail_llm_suggestion,
                "need_pass_llm_suggestion": self.need_pass_llm_suggestion,
        })

    def restore_acceptance(self, saved):
        """Restore a completed stage only after its controls and Skill evidence have been loaded."""
        if (saved.get("reached") is not True or saved.get("check_pass") is not True
                or saved.get("approved") is not True or self.meta_get_journal() is None
                or self.is_hmcheck_needed() and self.get_hmcheck_state()[0] is not True
                or self.skill_usage_diagnostic() is not None):
            raise ValueError(f"Stage {self.name!r} lacks completion evidence. Reopen the stage and run Complete.")
        self.check_pass = True
        self.set_approved(True)
        self.is_complete = True

    def restore_control_state(self, saved):
        """Restore persisted review and flag values before runtime ownership is bound."""
        fields = {"needs_human_check": "need_human_check",
                  "last_human_check_result": "_hum_check_passed",
                  "last_human_check_msg": "_hum_check_msg",
                  "need_fail_llm_suggestion": "need_fail_llm_suggestion",
                  "need_pass_llm_suggestion": "need_pass_llm_suggestion"}
        for key, attribute in fields.items():
            if key not in saved:
                continue
            value = saved[key]
            if key == "last_human_check_msg":
                valid = isinstance(value, str)
            elif key == "needs_human_check":
                valid = type(value) is bool
            else:
                valid = value is None or type(value) is bool
            if not valid:
                raise ValueError(f"Invalid persisted stage control field: {key}")
            setattr(self, attribute, value)

    def public_detail(self):
        """Return stage guidance without validation implementation metadata."""

        return OrderedDict({
            "task": self.task_info(),
            "section_index": self.prefix,
            "reached": self.is_reached(),
            "is_completed": self.is_completed(),
            "check_pass": self.check_pass,
            "fail_count": self.fail_count,
            "is_skipped": self.is_skipped(),
            "needs_human_check": self.is_hmcheck_needed(),
            "last_human_check_result": self._hum_check_passed,
            "last_human_check_msg": self._hum_check_msg,
        })

    def description(self):
        desc = copy.deepcopy(self.desc)
        for c in self.checker:
            desc = c.filter_vstage_description(desc)
        return desc

    def task(self):
        assert isinstance(self.task_list, list), "Stage task must be a list of strings."
        task = copy.deepcopy(self.task_list)
        for c in self.checker:
            task = c.filter_vstage_task(task)
        return task

    def set_reference_file_status(self, status: dict):
        for k, v in status.items():
            if k in self.reference_files and "Readed" in v:
                self.reference_files[k] = True

    def task_info(self, with_parent=True):
        data = OrderedDict({
            "title": self.title(),
            "description": self.task(),
            "reference_files":  {k: ("Readed" if v else "Not Read") for k, v in self.reference_files.items()},
            "output_files":     self.output_files,
        })
        if self.cfg.skill.enabled and self.skill_list:
            reasons = self.get_skill_usage_reasons()
            data["skill_list"] = {
                skill_name: [
                    "Listed" if listed else "Not Listed",
                    "Read" if read else "Not Read",
                    (
                        "Used"
                        if used
                        else "Not Applicable"
                        if skill_name in reasons and self.is_skill_usage_validated()
                        else "Not Used"
                    ),
                ]
                for skill_name, [listed, read, used] in self.skill_list.items()
            }
        if with_parent:
            if self.parent:
                data["upper_task"] = self.parent.task_info(with_parent=False)
            if self.substages:
                data["notes"] = f"You have complete this stage's submissions ({', '.join([s.title() for s in self.substages])}), " + \
                                 "now you need to check this stage is complete or not."
        if self.need_human_check and self._hum_check_msg:
            data["last_human_check_result"] = self._hum_check_passed
            data["last_human_check_msg"] = self._hum_check_msg
        return data
    
    def _init_skill_list(self, skill_list):
        if not self.cfg.skill.enabled:
            return {}

        if skill_list is None:
            skill_list = []
        if not isinstance(skill_list, list):
            raise ValueError(f"Stage '{self.name}' skill_list must be a list.")

        validated_skill_list = []
        skill_root_abs = os.path.abspath(fc.get_workspace_skill_root(self.workspace))
        for skill_name in skill_list:
            if not isinstance(skill_name, str):
                raise ValueError(f"Stage '{self.name}' skill_list item must be a string: {skill_name}")
            skill_name = skill_name.strip()
            if not skill_name:
                raise ValueError(f"Stage '{self.name}' skill_list contains an empty skill name.")
            skill_dir = os.path.abspath(os.path.join(skill_root_abs, skill_name))
            if os.path.commonpath([skill_root_abs, skill_dir]) != skill_root_abs:
                raise ValueError(f"Stage '{self.name}' skill '{skill_name}' is outside the workspace skill directory.")
            if not os.path.isdir(skill_dir) or not os.path.isfile(os.path.join(skill_dir, "SKILL.md")):
                if not self.force_use_skill:
                    continue
                raise ValueError(f"Stage '{self.name}' skill '{skill_name}' is not found in workspace.")
            validated_skill_list.append(skill_name)

        return {k: [False, False, False] for k in validated_skill_list}

    def _get_skill_hook_names(self):
        """Return deduplicated stage-specific and optional general Skill hooks."""

        skill_cfg = getattr(getattr(self, "cfg", None), "skill", None)
        if not bool(getattr(skill_cfg, "enabled", False)):
            return []

        names = list(getattr(self, "skill_list", {}))
        general_skill_list = (skill_cfg.get_value("general_skill_list", []) if isinstance(skill_cfg, Config)
                              else getattr(skill_cfg, "general_skill_list", []))
        if not isinstance(general_skill_list, list):
            warning("skill.general_skill_list must be a list; skipping general Skill hooks.")
            return names
        for skill_name in general_skill_list:
            if not isinstance(skill_name, str) or not skill_name.strip():
                warning("Ignoring invalid empty or non-string general Skill hook entry.")
                continue
            skill_name = skill_name.strip()
            if skill_name not in names:
                names.append(skill_name)
        return names


def parse_vstage(
    root_cfg, cfg, workspace, tool_read_text, prefix="", checker_registry=None
):
    """Parse configured verification stages with an optional plugin Checker registry."""

    if cfg is None:
        return []
    from ucagent.core.agent.stages import is_group, stage_declarations
    if not prefix:
        stage_declarations(cfg)
    ret = []
    for i, stage in enumerate(cfg):
        assert hasattr(stage, 'name'), "Each stage configuration must have a 'name' attribute."
        assert hasattr(stage, 'desc'), "Each stage configuration must have a 'desc' attribute."
        assert hasattr(stage, 'task'), "Each stage configuration must have a 'task' attribute."
        checker = stage.get_value('checker', [])
        output_files = stage.get_value('output_files', [])
        reference_files = stage.get_value('reference_files', [])
        skill_list = stage.get_value('skill_list', [])
        force_use_skill = stage.get_value('force_use_skill', True)
        skip = stage.get_value('skip', False)
        ignore = stage.get_value('ignore', False)
        need_fail_llm_suggestion=stage.get_value('need_fail_llm_suggestion', None)
        need_pass_llm_suggestion=stage.get_value('need_pass_llm_suggestion', None)
        need_human_check = stage.get_value('need_human_check', False)

        if ignore:
            warning(f"Stage '{stage.name}' is set to be ignored, skipping its parsing.")
            continue
        index = i + 1
        substages = parse_vstage(
            root_cfg,
            stage.get_value('stage', None),
            workspace,
            tool_read_text,
            prefix + f"{index}.",
            checker_registry,
        )
        if skip:
            warning(f"Stage '{stage.name}' is set to be skipped.")
            for sb in substages:
                sb.set_skip(True)
        if need_fail_llm_suggestion is not None:
            for sb in substages:
                sb.set_llm_fail_suggestion(need_fail_llm_suggestion)
        if need_pass_llm_suggestion is not None:
            for sb in substages:
                sb.set_llm_pass_suggestion(need_pass_llm_suggestion)
        ret.append(VerifyStage(
            cfg=root_cfg,
            workspace=workspace,
            name=stage.name,
            description=stage.desc,
            task=stage.task,
            checker=checker,
            reference_files=reference_files,
            skill_list=skill_list,
            force_use_skill=force_use_skill,
            output_files=output_files,
            tool_read_text=tool_read_text,
            substages=substages,
            prefix=prefix + f"{index}",
            skip=skip,
            need_fail_llm_suggestion=need_fail_llm_suggestion,
            need_pass_llm_suggestion=need_pass_llm_suggestion,
            need_human_check=need_human_check,
            pre_cmds=stage.get_value('pre_cmds', None),
            post_cmds=stage.get_value('post_cmds', None),
            checker_registry=checker_registry,
            # Ignoring every child must not promote its container to a leaf.
            group_only=is_group(stage.get_value("stage", []), checker, output_files, reference_files,
                                stage.get_value("pre_cmds"), stage.get_value("post_cmds")),
            tool_budget=stage.get_value('tool_budget', None),
        ))
    return ret


def get_root_stage(cfg, workspace, tool_read_text, checker_registry=None):
    """Create the root stage and parse children with registered plugin Checkers."""

    root = VerifyStage(
        cfg=cfg,
        workspace=workspace,
        name="root",
        group_only=True,
        description=cfg.mission.name,
        task=[],
        checker=[],
        reference_files=[],
        skill_list=[],
        force_use_skill=False,
        output_files=[],
        checker_registry=checker_registry,
    )
    root.substages = parse_vstage(
        cfg, cfg.stage, workspace, tool_read_text, checker_registry=checker_registry
    )
    return root
