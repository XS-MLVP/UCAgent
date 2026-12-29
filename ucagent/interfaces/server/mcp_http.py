"""Construct and serve MCP transports with per-instance notification draining and logging."""

import logging
import secrets
import threading

import anyio
from rich.console import Console
from rich.logging import RichHandler
from ucagent.core.tools.uctool import to_mcp_tool
from ucagent.util.log import info
import uvicorn
from starlette.responses import PlainTextResponse


class _BearerMcpApp:
    """Bind a Sub endpoint to a random per-sub-attempt transport credential."""

    def __init__(self, app, token):
        """Keep credentials in server memory, outside tool parameters and prompts."""
        self.app, self.expected = app, ("Bearer " + token).encode()

    async def __call__(self, scope, receive, send):
        """Reject unauthenticated HTTP calls while preserving application lifespan."""
        if scope["type"] == "http":
            authorization = dict(scope.get("headers", [])).get(b"authorization", b"")
            if not secrets.compare_digest(authorization, self.expected):
                await PlainTextResponse("Unauthorized", status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class _DrainableMcpApp:
    """Own cancellation scopes for GET streams without interrupting POST tools."""

    def __init__(self, app):
        """Wrap the SDK application without accessing its private session state."""
        self.app = app
        self._streams = set()
        self._stopping = False
        self.responses_idle = threading.Event()
        self.responses_idle.set()
        self._posts = 0

    def drain(self) -> None:
        """End this instance's notification streams on their owning event loop."""
        self._stopping = True
        for scope in tuple(self._streams):
            scope.cancel()

    async def __call__(self, scope, receive, send) -> None:
        """Finish drained HTTP responses normally while preserving external errors."""
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        if self._stopping:
            await PlainTextResponse('MCP server is shutting down.', status_code=503)(scope, receive, send)
            return
        if scope['method'] != 'GET':
            # The control tool may set yielded before its HTTP reply is written.
            # Keep execution ownership until this response has left the transport.
            self._posts += 1
            self.responses_idle.clear()
            try:
                await self.app(scope, receive, send)
            finally:
                self._posts -= 1
                if not self._posts:
                    self.responses_idle.set()
            return

        response_started = False
        response_complete = False

        async def track_send(message):
            """Track response framing so a drained stream gets exactly one ending."""
            nonlocal response_started, response_complete
            await send(message)
            if message['type'] == 'http.response.start':
                response_started = True
            elif message['type'] == 'http.response.body' and not message.get('more_body', False):
                response_complete = True

        with anyio.CancelScope() as stream_scope:
            self._streams.add(stream_scope)
            try:
                await self.app(scope, receive, track_send)
            finally:
                self._streams.discard(stream_scope)
        # Only our own drain is consumed by CancelScope. Uvicorn timeouts and
        # other external cancellations still propagate. Complete the real HTTP
        # response instead of fabricating a client disconnect for a live socket.
        if stream_scope.cancel_called and not response_complete:
            if response_started:
                await send({'type': 'http.response.body', 'body': b'', 'more_body': False})
            else:
                await PlainTextResponse('MCP server is shutting down.', status_code=503)(scope, receive, send)


class McpHttpServer(uvicorn.Server):
    """Close idle GET streams before waiting for active MCP tool requests."""

    def __init__(self, config):
        """Attach one drain controller to this server's SDK application."""
        self._mcp_app = _DrainableMcpApp(config.app)
        config.app = self._mcp_app
        super().__init__(config)

    async def shutdown(self, sockets=None) -> None:
        """Drain on the server loop, then let Uvicorn finish requests and lifespan."""
        self._mcp_app.drain()
        await super().shutdown(sockets=sockets)


def create_verify_mcps(mcp_tools: list, host: str, port: int, bearer_token=None):
    """Build an instance-drained MCP server while honoring host logging."""
    from mcp.server.mcpserver import MCPServer

    converted_tools = [to_mcp_tool(tool) for tool in mcp_tools]
    info(f"create MCP server with tools: {[tool.name for tool in converted_tools]}")
    # The SDK sets up root logging on construction when the host has no handlers.
    # Install our default first. basicConfig leaves existing host handlers in place.
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=Console(stderr=True), rich_tracebacks=True, show_path=False)],
    )
    mcp = MCPServer("UCAgent", tools=converted_tools)
    app = mcp.streamable_http_app(host=host)
    if bearer_token is not None:
        app = _BearerMcpApp(app, bearer_token)
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        # All embedded servers share logging with the enclosing application.
        # Configuring Uvicorn's global handlers here would affect other services.
        log_config=None,
        log_level=None,
        ws="none",
        timeout_keep_alive=300,
        timeout_graceful_shutdown=60,
    )
    return McpHttpServer(config)


def start_verify_mcps(server):
    """Route service output through the active runtime while serving MCP."""
    from ucagent.runtime.output import OUTPUT_OWNER
    from ucagent.util.output import OUTPUT_SINK, SERVICE_ACTOR
    output = OUTPUT_OWNER.get()
    actor_token = SERVICE_ACTOR.set(getattr(server, "log_actor", None))
    sink_token = OUTPUT_SINK.set(output.events.append if output is not None else None)
    try:
        anyio.run(server.serve)
    except Exception as error:
        info(f"MCP server exit with: {error}")
        raise
    finally:
        info("MCP server stopped.")
        OUTPUT_SINK.reset(sink_token)
        SERVICE_ACTOR.reset(actor_token)


def stop_verify_mcps(server):
    """Request graceful shutdown of a running MCP HTTP server."""
    if server is not None:
        info("Stopping MCP server...")
        server.should_exit = True
    else:
        info("MCP server is not running.")
