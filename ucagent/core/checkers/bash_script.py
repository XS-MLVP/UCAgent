# -*- coding: utf-8 -*-
"""Bash script checkers for UCAgent."""


from ucagent.core.checkers.base import Checker
from ucagent.util.functions import run_shell_process
from typing import Tuple
import re
import fnmatch


class BashScriptChecker(Checker):
    """Checker for bash scripts."""

    def __init__(self, cmd: str, arguments: list[str] | None = None,
                 pass_pattern: dict | None = None, fail_pattern: dict | None = None,
                 need_human_check: bool = False, timeout: int = 0, **kw):
        super().__init__()
        if not isinstance(cmd, str) or not cmd.strip():
            raise ValueError("A nonempty script executable is required")
        if arguments is not None and (not isinstance(arguments, list) or
                                      not all(isinstance(arg, str) for arg in arguments)):
            raise ValueError("Script arguments must be a list of strings")
        self.arguments = [] if arguments is None else arguments
        self.cmd = [cmd] + self.arguments
        self.pass_pattern = {} if pass_pattern is None else pass_pattern
        self.fail_pattern = {} if fail_pattern is None else fail_pattern
        for patterns in (self.pass_pattern, self.fail_pattern):
            if not isinstance(patterns, dict) or any(
                not isinstance(key, str) or not key.strip() or not isinstance(value, str)
                for key, value in patterns.items()
            ):
                raise ValueError("Script patterns must map nonempty patterns to messages")
            for pattern in patterns:
                if not self.is_normal_str(pattern) and not self.is_global_str(pattern):
                    try:
                        re.compile(pattern)
                    except re.error as exc:
                        raise ValueError(f"Invalid script output pattern: {exc}") from exc
        self.set_human_check_needed(need_human_check)
        self.timeout = timeout

    def do_check(self, timeout=0, **kw) -> Tuple[bool, object]:
        """Require exit zero, no failure match and a success match when requested."""
        try:
            result = run_shell_process(
                self.workspace, self.cmd, timeout=timeout if timeout > 0 else self.timeout,
                interrupted_fc=self.stage_manager.is_break if self.stage_manager is not None else None,
            )
        except (OSError, ValueError) as exc:
            return False, f"Cannot run {self.cmd[0]}: {exc}"
        if result["reason"] != "completed":
            reason = "timed out" if result["reason"] == "timeout" else "was cancelled"
            return False, f"Command {self.cmd[0]} {reason}."

        streams = (result["stdout"], result["stderr"])
        failure = {"STDOUT": streams[0], "STDERR": streams[1]}
        if result["truncated"] and (self.pass_pattern or self.fail_pattern):
            return False, {**failure, "message": "Script output was truncated. Reduce output before matching patterns."}
        for pattern, message in self.fail_pattern.items():
            if any(self.pattern_search(pattern, stream) for stream in streams):
                return False, {**failure, "message": message}
        if result["returncode"] != 0:
            return False, {**failure, "message": f"Command exited with non-zero status ({result['returncode']})."}
        for pattern, message in self.pass_pattern.items():
            if any(self.pattern_search(pattern, stream) for stream in streams):
                return True, {"message": message}
        if self.pass_pattern:
            return False, {**failure, "message": "Command output did not match any required success pattern."}
        return True, "Command executed successfully."

    def pattern_search(self, pattern: str, target: str) -> bool:
        """Search for a pattern in the target string.
        
        Priority:
        1. Normal string (exact substring match)
        2. Global pattern (wildcard with * or ?)
        3. Regex pattern (any pattern with special regex chars)
        """
        # Check normal string first
        if self.is_normal_str(pattern):
            return pattern in target
        # Then check global pattern
        elif self.is_global_str(pattern):
            return fnmatch.fnmatch(target, pattern)
        # Finally try as regex
        return re.search(pattern, target) is not None

    def is_normal_str(self, pattern: str) -> bool:
        """Check if the pattern is a normal string (no special characters)."""
        special_chars = ['*', '?', '[', ']', '(', ')', '{', '}', '.', '+', '^', '$', '|', '\\']
        return not any(char in pattern for char in special_chars)

    def is_global_str(self, pattern: str) -> bool:
        """Check if the pattern is a global/wildcard string.
        
        Only consider it a wildcard pattern if it has * or ? but doesn't have
        other regex special characters (to avoid treating regex as wildcard).
        """
        has_wildcard = '*' in pattern or '?' in pattern
        if not has_wildcard:
            return False
        # If it has regex-specific chars, it's likely a regex, not a simple wildcard
        regex_specific_chars = ['[', ']', '(', ')', '{', '}', '+', '^', '$', '|', '\\']
        has_regex_chars = any(char in pattern for char in regex_specific_chars)
        return has_wildcard and not has_regex_chars
