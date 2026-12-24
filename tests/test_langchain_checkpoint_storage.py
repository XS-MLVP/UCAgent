"""Disk-backed checkpoint lifecycle, complete history and interrupted-tool recovery."""

import sqlite3
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.prebuilt import ToolNode

from test_langchain_tool_recovery import _InvalidOutputTool
from ucagent.core.backends.langchain.agent import UCAgentLangChainBackend
from ucagent.util.config import Config


@pytest.fixture
def backend(monkeypatch):
    """Prepare the production saver with an offline graph and no provider calls."""
    owner = SimpleNamespace(context_management_strategy="TrimAndSummaryMiddleware", max_summary_tokens=32,
                            max_keep_msgs=10, max_tokens=100000, tail_keep_msgs=2, stream_output=False,
                            test_tools=[], thread_id="checkpoint-test", langfuse_enable=False)
    backend = UCAgentLangChainBackend(owner, Config({'common': {'agent': {'model_type': 'offline'}}}))
    monkeypatch.setattr("ucagent.core.backends.langchain.agent.get_chat_model", lambda *args, **kwargs: object())

    def create_graph(**kwargs):
        """Use the exact saver selected by backend preparation in a real LangGraph."""
        graph = StateGraph(MessagesState)
        graph.add_node("noop", lambda state: {})
        graph.add_edge(START, "noop")
        graph.add_edge("noop", END)
        return graph.compile(checkpointer=kwargs["checkpointer"])

    monkeypatch.setattr("ucagent.core.backends.langchain.agent.create_agent", create_graph)
    backend.init()
    backend.prepare()
    yield backend
    backend.close()


def test_current_context_compaction_preserves_old_checkpoints_and_closes_storage(backend):
    """Old snapshots stay queryable after compaction, and backend shutdown releases SQLite."""
    graph = backend.agent
    config = backend.get_work_config()
    assert backend.messages_get_raw() == []
    first = None
    for index in range(40):
        graph.invoke({"messages": [HumanMessage(content=f"{index}:" + "x" * 4096)]}, config)
        if first is None:
            first = graph.get_state(config).config
    assert len(backend.messages_get_raw()) == 40
    graph.update_state(config, {"messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), HumanMessage(content="summary")]})
    assert [message.content for message in backend.messages_get_raw()] == ["summary"]
    assert len(graph.get_state(first).values["messages"]) == 1
    assert len(list(graph.get_state_history(config))) > 40
    connection = backend._checkpoint_connection
    assert connection.execute("PRAGMA page_count").fetchone()[0] > 512
    backend.close()
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_pending_tool_recovery_uses_saved_disk_state(backend):
    """A tool failure keeps the preceding call and accepts exactly one recovery result."""
    call = {"name": "InvalidOutputTool", "args": {}, "id": "pending", "type": "tool_call"}
    graph = StateGraph(MessagesState)
    graph.add_node("model", lambda state: {"messages": [AIMessage(content="", tool_calls=[call])]})
    graph.add_node("tools", ToolNode([_InvalidOutputTool()]))
    graph.add_edge(START, "model")
    graph.add_edge("model", "tools")
    graph.add_edge("tools", END)
    backend.agent = graph.compile(checkpointer=backend.agent.checkpointer)
    with pytest.raises(TypeError) as failure:
        backend.agent.invoke({"messages": [HumanMessage(content="run")]}, backend.get_work_config())
    assert backend.recover_pending_tool_calls(failure.value) == 1
    assert backend.recover_pending_tool_calls(failure.value) == 0
    messages = backend.messages_get_raw()
    assert [type(message) for message in messages] == [HumanMessage, AIMessage, ToolMessage]
    assert messages[-1].tool_call_id == "pending" and messages[-1].status == "error"


def test_sqlite_storage_error_is_not_silently_replaced_with_empty_history(backend):
    """A failed checkpoint write stops the graph instead of pretending it was persisted."""
    backend._checkpoint_connection.execute("PRAGMA query_only=ON")
    with pytest.raises(sqlite3.OperationalError):
        backend.agent.invoke({"messages": [HumanMessage(content="must persist")]}, backend.get_work_config())
