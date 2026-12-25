"""Real WebSocket transport coverage for both Master API listener types."""

import asyncio
from pathlib import Path
import tempfile
import time

import aiohttp
from fastapi import WebSocket
import pytest

from ucagent.interfaces.server.api_master import MasterApiServer
from ucagent.util.config import Config


@pytest.mark.parametrize("tcp", [True, False], ids=["tcp", "unix-socket"])
def test_master_listeners_support_text_and_binary_websockets(tmp_path, tcp):
    """The configured WebSocket backend must carry terminal text and bytes."""
    # Keep the Unix socket path below the platform limit on macOS.
    with tempfile.TemporaryDirectory(prefix="uca-ws-", dir="/tmp") as socket_dir:
        socket_path = str(Path(socket_dir) / "master.sock")
        server = MasterApiServer(
            workspace=str(tmp_path), host="127.0.0.1", port=0, tcp=tcp,
            sock="" if tcp else socket_path,
            cfg=Config({'management': {'file_browser_roots': []}}).freeze(),
        )

        @server._app.websocket("/transport-test")
        async def echo(websocket: WebSocket):
            """Exercise both message types through the actual ASGI listener."""
            await websocket.accept()
            await websocket.send_text(await websocket.receive_text())
            await websocket.send_bytes(await websocket.receive_bytes())
            await websocket.close()

        try:
            ok, message = server.start()
            assert ok, message
            listener = server._tcp_server if tcp else server._sock_server
            deadline = time.monotonic() + 5
            while not listener.started and time.monotonic() < deadline:
                time.sleep(0.01)
            assert listener.started

            async def exchange():
                """Connect over the selected transport and round-trip messages."""
                if tcp:
                    port = listener.servers[0].sockets[0].getsockname()[1]
                    url = f"http://127.0.0.1:{port}/transport-test"
                    connector = None
                else:
                    url = "http://localhost/transport-test"
                    connector = aiohttp.UnixConnector(path=socket_path)
                async with aiohttp.ClientSession(
                    connector=connector, timeout=aiohttp.ClientTimeout(total=5),
                ) as session:
                    async with session.ws_connect(url) as websocket:
                        await websocket.send_str("terminal input")
                        assert (await websocket.receive()).data == "terminal input"
                        await websocket.send_bytes(b"terminal output\x00\xff")
                        assert (await websocket.receive()).data == b"terminal output\x00\xff"

            asyncio.run(exchange())
        finally:
            threads = [server._tcp_thread, server._sock_thread, server.management.monitor.thread]
            server.stop()
            for thread in threads:
                if thread is not None:
                    thread.join(timeout=5)
                    assert not thread.is_alive()


def test_master_publication_failure_releases_listener_monitor_and_writer(tmp_path, monkeypatch):
    """Failing to publish connection details must not leave an undiscoverable Master."""
    from ucagent.interfaces.server.api_master import server as server_module
    from ucagent.runtime.management import MasterManagement

    def fail_publication(*args, **kwargs):
        raise OSError("cannot publish connection details")

    cfg = Config({})
    server = MasterApiServer(workspace=str(tmp_path), host="127.0.0.1", port=0, sock="", cfg=cfg)
    monkeypatch.setattr(server_module, "atomic_json", fail_publication)
    try:
        ok, message = server.start()
        assert not ok and "cannot publish connection details" in message
        assert not server.is_ready and not server.is_running
        assert server.management.closed
        replacement = MasterManagement(tmp_path, cfg)
        assert replacement.close()
    finally:
        server.stop()


def test_http_adapter_can_detach_and_rejoin_an_independent_master(tmp_path):
    """The listener borrows a live runtime without restarting its monitor or releasing the root."""
    import httpx
    from ucagent.runtime.management import MasterManagement

    owner = MasterManagement(tmp_path, Config({}))
    owner.start_monitor(pytest.fail, interval=.05)
    monitor = owner.monitor.thread
    try:
        with pytest.raises(ValueError, match="management root"):
            MasterApiServer(management=owner, workspace=str(tmp_path / "other"))
        adapter = MasterApiServer(management=owner, host="127.0.0.1", sock="", port=0)
        duplicate = MasterApiServer(management=owner, host="127.0.0.1", sock="", port=0)
        try:
            assert adapter.start()[0]
            assert adapter.management is owner and adapter.views is owner.views
            assert adapter.is_running and adapter.is_ready and monitor is owner.monitor.thread
            assert not duplicate.start()[0] and not duplicate.is_running
            assert not owner.close(timeout=0)
            assert owner.monitor.healthy
            assert httpx.get(adapter.url() + "/api/management").json()["workspace"] == str(tmp_path)
            assert adapter.stop()[0] and not adapter.is_running
            assert not owner.closed and owner.monitor.healthy
            with pytest.raises(RuntimeError, match="active controller"):
                MasterManagement(tmp_path, Config({}))
            assert duplicate.start()[0]
            assert duplicate.management.store is owner.store and owner.monitor.thread is monitor
            assert duplicate.stop()[0]
            assert adapter.start()[0] and adapter.is_ready
        finally:
            adapter.stop()
            duplicate.stop()
        assert monitor.is_alive()
    finally:
        assert owner.close()
    assert not monitor.is_alive()


def test_http_adapter_does_not_start_or_replace_a_borrowed_monitor(tmp_path):
    """A host must start the management loop before publishing access to it."""
    from ucagent.runtime.management import MasterManagement

    owner = MasterManagement(tmp_path, Config({}))
    try:
        adapter = MasterApiServer(management=owner, host="127.0.0.1", sock="", port=0)
        ok, message = adapter.start()
        assert not ok and "monitor" in message
        assert not adapter.is_running and not owner.closed
        assert adapter.stop()[0]
    finally:
        assert owner.close()
    assert not adapter.start()[0]
