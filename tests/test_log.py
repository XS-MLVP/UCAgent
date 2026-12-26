"""File logging stays independent from root handlers and console output."""

import io
import logging
from pathlib import Path

import ucagent.util.log as log_util


def test_file_loggers_do_not_duplicate_records_through_root(tmp_path, monkeypatch):
    root = logging.getLogger()
    previous_log_logger = log_util.get_log_logger()
    previous_msg_logger = log_util.get_msg_logger()
    root_output = io.StringIO()
    capture = logging.StreamHandler(root_output)
    capture.setFormatter(logging.Formatter("%(filename)s:%(lineno)d\n%(message)s"))
    root.addHandler(capture)
    monkeypatch.setattr(log_util, "__silent__", False)

    try:
        log_path = tmp_path / "ucagent.log"
        msg_path = tmp_path / "messages.log"
        log_util.init_log_logger(name="ucagent-test-log", log_file=str(log_path))
        log_util.init_msg_logger(name="ucagent-test-msg", log_file=str(msg_path))

        log_util.log_msg("runtime event")
        log_util.msg_msg("agent message")

        assert root_output.getvalue() == ""
        assert "runtime event" in log_path.read_text(encoding="utf-8")
        assert "agent message" in msg_path.read_text(encoding="utf-8")
    finally:
        root.removeHandler(capture)
        for logger in (log_util.get_log_logger(), log_util.get_msg_logger()):
            if logger is None:
                continue
            for handler in logger.handlers:
                handler.close()
            logger.handlers.clear()
        log_util.__log_logger__ = previous_log_logger
        log_util.__msg_logger__ = previous_msg_logger


def test_closed_launch_logs_do_not_duplicate_console_warnings(tmp_path, monkeypatch, capsys):
    """After launch cleanup, file logging must not fall back to a second stderr echo."""
    from contextlib import ExitStack
    from ucagent.launcher.plan import LaunchRequest
    from ucagent.launcher.preparation import prepare_launch

    monkeypatch.setattr(log_util, "__log_logger__", None)
    monkeypatch.setattr(log_util, "__msg_logger__", None)
    monkeypatch.setattr(log_util, "get_log_time_str", lambda: "2026-12-10 12:00:00")
    from master_workspace_fixture import yaml_worker_workspace
    workspace = yaml_worker_workspace(tmp_path)
    request = LaunchRequest(task_options={"workspace": str(workspace), "dut_name": "DUT",
        "config_file": str(Path(__file__).parent / "fixtures/runtime/framework.yaml"),
        "applications": [], "cfg_override": [{"single.execution.embed_tools": "off"}]}, log=True)
    with ExitStack() as cleanup:
        prepare_launch(request, cleanup=cleanup)
        log_util.warning("before cleanup")
        log_util.msg_msg("saved message")
    system_path = workspace / "log/ucagent-log.log"
    message_path = workspace / "log/ucagent-msg.log"
    system_before = system_path.read_text()
    messages_before = message_path.read_text()
    assert "before cleanup" in system_before and "saved message" in messages_before
    capsys.readouterr()

    # Exercise both file channels even when the application's fallback accepts INFO.
    monkeypatch.setattr(logging.lastResort, "level", logging.INFO)
    log_util.warning("after cleanup")
    log_util.message("visible message")
    captured = capsys.readouterr()
    assert captured.out == ("\x1b[33m[2026-12-10 12:00:00 WARN] after cleanup\x1b[0m\n"
                            "visible message\n")
    assert captured.err == ""
    assert system_path.read_text() == system_before
    assert message_path.read_text() == messages_before
