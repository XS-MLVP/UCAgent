"""Multi text logging stays optional, actor-scoped, bounded and independent from live views."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import logging

import pytest

from ucagent.util import log
from ucagent.util.log_files import AgentFileHandler, BoundedFileHandler, sub_log_path, super_log_files, read_text_log
from ucagent.util.output import AGENT_ACTOR, OUTPUT_SINK, output_context, publish_output
from ucagent.runtime.events import EventBuffer
from test_runtime_host import make_host


@pytest.fixture
def files(tmp_path):
    """Isolate global file loggers while exercising real handlers and stream forwarding."""
    previous = log.get_log_logger(), log.get_msg_logger()
    log.init_log_logger(name="multi-test-system", log_file=str(tmp_path / "system.log"), split_agents=True)
    log.init_msg_logger(name="multi-test-messages", log_file=str(tmp_path / "messages.log"), split_agents=True)
    try:
        yield tmp_path
    finally:
        for logger in (log.get_log_logger(), log.get_msg_logger()):
            for handler in logger.handlers:
                handler.close()
            logger.handlers.clear()
        log.__log_logger__, log.__msg_logger__ = previous


def test_concurrent_subs_have_separate_files_and_attempts(files):
    """Threads never redirect their siblings, overwrite the parent or merge retry attempts."""
    log.msg_msg("parent")

    def sub(number):
        """Write a sub attempt under the same production actor context."""
        token = AGENT_ACTOR.set({"agent_role": "sub", "sub_id": f"plan/{number % 2}", "sub_attempt": number // 2 + 1})
        try:
            for _ in range(20):
                log.msg_msg(f"sub {number}", end="|")
                log.log_msg(f"system {number}")
            log.close_sub_logs(f"plan/{number % 2}", number // 2 + 1)
        finally:
            AGENT_ACTOR.reset(token)

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(sub, range(4)))
    assert (files / "messages.log").read_text() == "parent\n"
    for number in range(4):
        path = sub_log_path(files / "messages.log", f"plan/{number % 2}", number // 2 + 1)
        assert path.read_text() == f"sub {number}|" * 20
        system = sub_log_path(files / "system.log", f"plan/{number % 2}", number // 2 + 1).read_text()
        assert system.count(f"system {number}") == 20
        assert all(f"system {other}" not in system for other in range(4) if other != number)
    assert len(log.get_msg_logger().handlers[0].targets) == 1


def test_runtime_producers_write_once_and_do_not_persist_raw(files, tmp_path):
    """Messages, log helpers, plain prints, HTTP and direct tool events each reach one file."""
    host, _ = make_host(tmp_path / "workspace")
    host.events.log_output = True
    host.start()
    try:
        with host.capture_output():
            host.message_echo("one-message")
            log.info("one-system")
            print("one-plain")
            publish_output("one-tool\n", source="tool", kind="result", message_role="tool")
            host.events.append("one-http\n", view="system", source="http", level="INFO")
            host.events.append("raw-only", view="raw")
        assert (files / "messages.log").read_text().count("one-message") == 1
        assert (files / "messages.log").read_text().count("one-tool") == 1
        system = (files / "system.log").read_text()
        assert all(system.count(text) == 1 for text in ("one-system", "one-plain", "one-http"))
        assert "raw-only" not in system and "one-message" not in system
        assert not list(tmp_path.rglob("events.jsonl*"))
    finally:
        host.request_shutdown()
        host.wait(3)


def test_bounded_files_preserve_utf8_and_stream_ends(tmp_path):
    """A single oversized Unicode fragment rotates without splitting characters or adding lines."""
    path = tmp_path / "message.log"
    handler = BoundedFileHandler(path, max_bytes=32, backups=5)
    body = "界" * 25 + "DONE"
    record = logging.LogRecord("message", logging.INFO, "", 0, body, (), None)
    record.end = ""
    handler.handle(record)
    handler.close()
    paths = [p for p in [Path(str(path) + f".{n}") for n in range(5, 0, -1)] + [path] if p.exists()]
    assert all(p.stat().st_size <= 32 for p in paths)
    assert "".join(p.read_text() for p in paths) == body
    assert read_text_log(path, backup=5)["reason"] == "missing"


def test_super_paths_and_sub_path_cannot_escape(tmp_path):
    """Custom channel directories remain independent and execution IDs cannot become paths."""
    settings = {"run_id": "launch", "system": str(tmp_path / "sys/custom.log"),
                "messages": str(tmp_path / "msg/chat.log")}
    one = super_log_files(settings, tmp_path / "task-1", "client-1")
    two = super_log_files(settings, tmp_path / "task-1", "client-2")
    assert one != two
    assert Path(one["system"]).name == "custom.log"
    assert Path(one["messages"]).name == "chat.log"
    assert sub_log_path(one["system"], "../../evil", 1).is_relative_to(Path(one["system"]).parent)
    with pytest.raises(ValueError, match="identity"):
        super_log_files(settings, "../task", "client")
    path = tmp_path / "link"
    path.symlink_to(tmp_path / "private")
    with pytest.raises(ValueError, match="symbolic"):
        read_text_log(path)


def test_disabled_event_logging_never_creates_an_archive(tmp_path, monkeypatch):
    """Live events survive with logging disabled without producing output files."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(log, "__log_logger__", None)
    monkeypatch.setattr(log, "__msg_logger__", None)
    events = EventBuffer(log_output=True)
    events.append("answer")
    events.append("system", view="system")
    assert events.read("activity")["data"][0]["text"] == "answer"
    assert list(tmp_path.iterdir()) == []


def test_multi_cli_drains_pipes_without_private_output_files(tmp_path):
    """Large stderr cannot block stdout parsing; split UTF-8 and final output reach the live sink."""
    import sys
    from types import SimpleNamespace
    from ucagent.core.backends.cmdline import UCAgentCmdLineBackend
    from ucagent.util.config import Config
    messages = []
    owner = SimpleNamespace(workspace=str(tmp_path), is_break=lambda: False, test_tools=[],
                            message_echo=messages.append)
    script = "import os,time; os.write(2,b'diagnostic\\n'*20000); b='done 界'.encode(); os.write(1,b[:-1]); time.sleep(.05); os.write(1,b[-1:]+b'\\n')"
    backend = UCAgentCmdLineBackend(owner, Config({"runtime_options": {"agent_mode": "multi"}}),
                                    argv=[sys.executable, "-c", script])
    backend.init()
    backend.endpoint = {"url": "http://127.0.0.1:12345/mcp", "token": "test-only"}
    events = EventBuffer()
    token = OUTPUT_SINK.set(events.append)
    try:
        backend.run_turn({"messages": ["work"]})
        assert "done 界" in "".join(messages)
        assert any("diagnostic" in row["text"] for row in events.read("system")["data"])
        assert not list(tmp_path.rglob("stdout.log")) and not list(tmp_path.rglob("stderr.log"))
    finally:
        OUTPUT_SINK.reset(token)
        backend.exit()


@pytest.mark.parametrize("flags", [[], ["--log"], ["--log-file", "system/custom.log"],
                                   ["--msg-file", "messages/custom.log"],
                                   ["--log-file", "system/custom.log", "--msg-file", "messages/custom.log"]])
def test_launch_flags_preserve_top_level_files_and_resolve_child_settings(tmp_path, monkeypatch, flags):
    """Relative custom paths retain existing enable-both semantics and survive a different child cwd."""
    from contextlib import ExitStack
    from test_multi_launch import request
    from ucagent.launcher.preparation import prepare_launch
    previous = log.get_log_logger(), log.get_msg_logger()
    monkeypatch.chdir(tmp_path)
    try:
        with ExitStack() as cleanup:
            launch = request(tmp_path, "--agent-mode", "multi", *flags)
            prepare_launch(launch, cleanup=cleanup)
            files = log.multi_log_settings()
            if not flags:
                assert files == {} and not (tmp_path / "log").exists()
            else:
                system = flags[flags.index("--log-file") + 1] if "--log-file" in flags else "log/global/ucagent-log.log"
                messages = flags[flags.index("--msg-file") + 1] if "--msg-file" in flags else "log/global/ucagent-msg.log"
                assert files == {"system": str(tmp_path / system), "messages": str(tmp_path / messages)}
                assert all(Path(path).is_file() for path in files.values())
        assert not log.multi_log_settings()
    finally:
        log.__log_logger__, log.__msg_logger__ = previous


def test_source_manifest_ignores_only_owned_logs(tmp_path):
    """Active logs and rotations cannot change DUT identity or hide neighboring inputs."""
    from ucagent.core.workspace.preparation import preparation_manifest
    from ucagent.util.log_files import log_source_exclusions
    settings = {"run_id": "current", "system": str(tmp_path / "system.log"),
                "messages": str(tmp_path / "messages.log")}
    files = super_log_files(settings, tmp_path, "client")
    paths = [Path(settings["system"]), Path(settings["messages"]), Path(settings["system"] + ".1"),
             sub_log_path(files["system"], "plan/task", 1)]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("initial output")
    old = Path(super_log_files({**settings, "run_id": "previous"}, tmp_path, "client")["system"])
    old.parent.mkdir(parents=True)
    old.write_text("previous execution output")
    neighbors = [tmp_path / "dut.v", tmp_path / "system.log.keep"]
    for path in neighbors:
        path.write_text("input")
    exclusions = [tmp_path / "log", *log_source_exclusions(settings)]
    before = preparation_manifest(tmp_path, exclusions)
    assert set(before) == {"dut.v", "system.log.keep"}
    for path in paths:
        path.write_text("changed output")
    assert preparation_manifest(tmp_path, exclusions) == before
    neighbors[-1].write_text("changed DUT input")
    assert preparation_manifest(tmp_path, exclusions) != before


def test_partial_logging_initialization_closes_open_handlers(tmp_path, monkeypatch):
    """A bad message target cannot leak the already-open system log on launch failure."""
    from contextlib import ExitStack
    from test_multi_launch import request
    from ucagent.launcher.preparation import prepare_launch
    previous = log.get_log_logger(), log.get_msg_logger()
    monkeypatch.chdir(tmp_path)
    bad = tmp_path / "directory"
    bad.mkdir()
    try:
        with pytest.raises(IsADirectoryError), ExitStack() as cleanup:
            prepare_launch(request(tmp_path, "--agent-mode", "multi", "--msg-file", str(bad)), cleanup=cleanup)
        assert not log.get_log_logger().handlers
        assert not log.multi_log_settings()
    finally:
        log.__log_logger__, log.__msg_logger__ = previous


def test_log_write_error_is_visible_without_fallback_files(tmp_path, monkeypatch):
    """A full disk propagates an explicit error instead of claiming the record was saved."""
    handler = BoundedFileHandler(tmp_path / "system.log")
    def fail(text):
        """Simulate the file system rejecting a write."""
        raise OSError("disk full")
    monkeypatch.setattr(handler.stream, "write", fail)
    try:
        with pytest.raises(OSError, match="disk full"):
            handler.handle(logging.LogRecord("test", logging.INFO, "", 0, "output", (), None))
    finally:
        handler.close()
    assert [path.name for path in tmp_path.iterdir()] == ["system.log"]


def test_private_and_shared_http_logs_follow_service_owner(files, tmp_path):
    """Private Sub MCP traffic stays in Sub logs while shared listener traffic stays in Super."""
    from ucagent.util.output import SERVICE_ACTOR
    logger = logging.getLogger("uvicorn.access")
    previous_level = logger.level
    logger.setLevel(logging.INFO)
    host, _ = make_host(tmp_path / "host")
    host.events.log_output = True
    host.start()
    actor = {"agent_role": "sub", "sub_id": "plan/task", "sub_attempt": 1}
    token = AGENT_ACTOR.set(actor)
    try:
        with host.capture_output():
            service = SERVICE_ACTOR.set(actor)
            try:
                logging.getLogger("uvicorn.access").info("private MCP request")
            finally:
                SERVICE_ACTOR.reset(service)
            logging.getLogger("uvicorn.access").info("shared CMD request")
        own = sub_log_path(files / "system.log", "plan/task", 1).read_text()
        parent = (files / "system.log").read_text()
        assert own.count("private MCP request") == 1 and "shared CMD request" not in own
        assert parent.count("shared CMD request") == 1 and "private MCP request" not in parent
    finally:
        AGENT_ACTOR.reset(token)
        host.request_shutdown()
        host.wait(3)
        logger.setLevel(previous_level)
