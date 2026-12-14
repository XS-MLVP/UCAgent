"""Build the stage result shared by project audits, Checkers and CASE workflows."""

from functools import wraps
from json import JSONDecodeError

import yaml

from .rules import phase_guidance
from ..failure_review.publication_records import PublicationEvidenceError
from ..workspace.spec_sources import InputChanged


CONTRACT_ERRORS = (ValueError, KeyError, TypeError, OSError, SyntaxError, yaml.YAMLError)


def success(phase, **details):
    """Report the facts checked for one phase."""
    return {"ok": True, "phase": phase, **details}


def failure(phase, error_code, error, next_action=None, **details):
    """Keep the observed fault, its effect on this stage and the repair independently readable."""
    impact, recovery = phase_guidance(phase)
    return {"ok": False, "phase": phase, "error_code": error_code,
            "error": str(error)[:2000], "impact": impact, "next_action": str(next_action or recovery)[:2000],
            **{key: value for key, value in details.items() if value is not None}}


def exception_failure(phase, error_code, exc, next_action=None, *, artifact=None):
    """Explain input and parser exceptions at the failing location; retain external diagnostics verbatim."""
    target = getattr(exc, 'filename', None) or artifact
    details = {'artifact': str(target) if target else None}
    raw = str(exc)
    if isinstance(exc, InputChanged):
        return failure(phase, error_code, raw, exc.next_action, **details)
    if isinstance(exc, PublicationEvidenceError):
        recovery = exc.followup_action if phase == 'follow_up_failed_cases' else exc.next_action
        return failure(phase, error_code, exc.problem, recovery, **details)
    if isinstance(exc, FileNotFoundError) and exc.filename:
        message = f'找不到本阶段需要的文件 {exc.filename}。'
    elif isinstance(exc, IsADirectoryError):
        message = f'这里需要读取文件，实际路径 {target} 是目录。'
    elif isinstance(exc, NotADirectoryError):
        message = f'无法读取 {target}，上级路径中的一项不是目录。'
    elif isinstance(exc, PermissionError):
        message = f'当前任务没有权限访问{target or "所需的文件"}。请核对路径和读取权限。'
    elif isinstance(exc, UnicodeDecodeError):
        message = f'文件不是有效的 {exc.encoding} 文本，在第 {exc.start + 1} 个字节处无法解码。'
    elif isinstance(exc, JSONDecodeError):
        message = f'JSON 格式有误，第 {exc.lineno} 行第 {exc.colno} 列无法解析。'
        details.update(line=exc.lineno, column=exc.colno, detail=exc.msg[:400])
    elif isinstance(exc, yaml.MarkedYAMLError):
        mark = exc.problem_mark
        message = 'YAML 格式有误，请核对缩进、引号和字段层级。'
        if mark:
            message = f'YAML 第 {mark.line + 1} 行第 {mark.column + 1} 列无法解析，请核对缩进、引号和字段层级。'
            details.update(line=mark.line + 1, column=mark.column + 1)
        details['detail'] = str(exc.problem or raw)[:600]
    elif isinstance(exc, SyntaxError):
        message = f'Python 源码有语法错误，无法读取第 {exc.lineno} 行的定义。'
        details.update(line=exc.lineno, column=exc.offset, detail=exc.msg[:400])
    elif isinstance(exc, KeyError):
        message = f'没有找到必需的字段或引用 {raw}，请核对当前材料里的名称和取值。'
    elif any('\u3400' <= c <= '\u9fff' for c in raw):
        message = raw
    else:
        # Libraries and simulators own their diagnostics. Do not translate a guessed
        # English substring: callers can inspect the exact message in detail.
        message = '读取或核对材料时遇到错误，原始诊断保存在 detail。'
        details['detail'] = raw[:2000]
    return failure(phase, error_code, message, next_action, **details)


def internal_failure(phase, exc):
    """Distinguish an unexpected checker fault from a verification failure."""
    return failure(phase, 'UT_CHECKER_INTERNAL', f'阶段检查在处理数据时发生 {type(exc).__name__} 异常。',
                   '保留本次输入和运行记录，将阶段名和 detail 交给工作流维护者排查。',
                   impact='检查没有得出结论，本次结果无法用于验收。', detail=str(exc)[:2000])


def stage(phase, error_code, next_action, *, artifact=None):
    """Project one stage rule onto the shared ``{ok, phase, ...}`` result contract.

    ``artifact`` may be a fixed value or a callable receiving the rule arguments
    so a translated failure still names the file the caller must repair.
    """
    def resolve_artifact(args, kwargs):
        """Name the repair target without letting a malformed argument hide the error."""
        try:
            return artifact(*args, **kwargs) if callable(artifact) else artifact
        except CONTRACT_ERRORS:
            return None

    def decorate(rule):
        """Apply the stage identity and repair instructions to a rule's result."""
        @wraps(rule)
        def checked(*args, **kwargs):
            """Return the phase result or a diagnostic for unreadable project evidence."""
            try:
                result = rule(*args, **kwargs)
            except CONTRACT_ERRORS as error:
                return exception_failure(phase, error_code, error, next_action,
                                         artifact=resolve_artifact(args, kwargs))
            except Exception as error:
                return internal_failure(phase, error)
            if not isinstance(result, dict):
                return failure(phase, error_code,
                               f"阶段检查返回了 {type(result).__name__}，无法读取验收结果。请保留输入和现场，交给工作流维护者核对。",
                               next_action, artifact=resolve_artifact(args, kwargs))
            return result if 'ok' in result else success(phase, **result)
        return checked
    return decorate
