from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
    ToolMessageChunk,
)
from langchain_core.outputs import ChatGenerationChunk

from ucagent.core.backends.langchain.middleware.messages import (
    MessageStatistic,
    StreamedOutputCallbackHandler,
    TrimAndSummaryMiddleware,
    _raw_estimated_tokens,
    retain_skill_read_messages_as_human,
    summarize_messages,
)
from ucagent.core.backends.langchain.agent import UCAgentLangChainBackend
from ucagent import VerifyAgent
from ucagent.util.config import Config, load_yaml_with_env_vars
from ucagent.util.models import get_chat_model_openai


class _FakeSummaryModel:
    def __init__(self, content="SUMMARY", usage_metadata=None):
        self.content = content
        self.usage_metadata = usage_metadata
        self.calls = []

    def invoke(self, messages, **kwargs):
        self.calls.append((list(messages), dict(kwargs)))
        return AIMessage(
            content=self.content,
            usage_metadata=self.usage_metadata,
        )


def _middleware(
    model,
    *,
    max_summary_tokens=32,
    max_keep_msgs=10,
    max_tokens=1_000_000,
    tail_keep_msgs=2,
    tools=None,
):
    return TrimAndSummaryMiddleware(
        msg_stat=MessageStatistic(),
        max_summary_tokens=max_summary_tokens,
        max_keep_msgs=max_keep_msgs,
        max_tokens=max_tokens,
        tail_keep_msgs=tail_keep_msgs,
        model=model,
        tools=tools,
    )


def _apply_message_replacement(update):
    return [
        message
        for message in update["messages"]
        if not isinstance(message, RemoveMessage)
    ]


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_summary_tokens": 0},
        {"max_tokens": -1},
        {"max_keep_msgs": -1},
        {"tail_keep_msgs": -1},
        {"max_keep_msgs": 1, "tail_keep_msgs": 2},
    ],
)
def test_message_limits_reject_invalid_values(overrides):
    with pytest.raises(ValueError):
        _middleware(_FakeSummaryModel(), **overrides)


def test_message_statistics_separate_characters_from_provider_tokens():
    statistic = MessageStatistic()
    messages = [
        SystemMessage(content="sys", id="system"),
        HumanMessage(content="human", id="human"),
        AIMessage(
            content="answer",
            id="answer",
            usage_metadata={
                "input_tokens": 120,
                "output_tokens": 12,
                "total_tokens": 132,
                "input_token_details": {"cache_read": 20},
            },
        ),
    ]

    statistic.update_message(messages)
    statistic.update_message(messages)
    stats = statistic.get_statistics()

    assert stats["total_count_messages"] == 3
    assert stats["total_text_size_messages"] == len("syshumananswer")
    assert stats["message_in"] == len("syshuman")
    assert stats["message_out"] == len("answer")
    assert stats["provider_usage"]["main"] == {
        "responses": 1,
        "responses_with_usage": 1,
        "responses_without_usage": 0,
        "input_tokens": 120,
        "output_tokens": 12,
        "total_tokens": 132,
        "cache_read_tokens": 20,
    }


def test_stream_callback_counts_characters_and_handles_missing_chunk():
    callback = StreamedOutputCallbackHandler()

    callback.on_llm_new_token("加法器")
    callback.on_llm_new_token("abc")

    assert callback.total() == 6


def test_stream_speed_uses_observed_output_and_excludes_idle(monkeypatch):
    timestamps = iter((10.0, 11.0, 12.0, 13.0))
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: next(timestamps),
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    callback.on_llm_new_token("first")
    callback.on_llm_new_token("second")
    response = SimpleNamespace(
        generations=[
            [
                SimpleNamespace(
                    message=AIMessage(
                        content="firstsecond",
                        usage_metadata={
                            "input_tokens": 20,
                            "output_tokens": 1_000_000,
                            "total_tokens": 1_000_020,
                        },
                    )
                )
            ]
        ],
        llm_output=None,
    )

    callback.on_llm_end(response)

    assert callback.get_speed() == pytest.approx(2.0)
    assert callback.get_idle() == pytest.approx(1.0)


def test_nonstream_speed_uses_total_response_time(monkeypatch):
    timestamps = iter((20.0, 24.0))
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: next(timestamps),
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    response = SimpleNamespace(
        generations=[],
        llm_output={"token_usage": {"completion_tokens": 8}},
    )

    callback.on_llm_end(response)

    assert callback.get_speed() == pytest.approx(2.0)
    assert callback.get_idle() == pytest.approx(4.0)


def test_stream_callback_reports_live_estimated_speed(monkeypatch):
    now = [30.0]
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: now[0],
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    now[0] = 31.0
    callback.on_llm_new_token("abcd")
    assert callback.get_speed() == -1.0
    now[0] = 32.0
    callback.on_llm_new_token("efgh")
    now[0] = 33.0

    assert callback.get_speed() == pytest.approx(0.5)
    assert callback.get_idle() == pytest.approx(1.0)


def test_stream_speed_is_unavailable_before_output(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: now[0],
    )
    callback = StreamedOutputCallbackHandler()

    assert callback.get_speed() == -1.0

    callback.on_chat_model_start({}, [[]])
    assert callback.get_speed() == -1.0
    now[0] = 20.0
    assert callback.get_idle() == pytest.approx(10.0)
    assert callback.get_speed() == -1.0


def test_stream_callback_counts_tool_call_as_first_output(monkeypatch):
    timestamps = iter((10.0, 11.0, 14.0))
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: next(timestamps),
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    callback.on_llm_new_token("")
    callback.on_llm_new_token(
        "",
        chunk=SimpleNamespace(
            message=SimpleNamespace(
                tool_call_chunks=[{"name": "Check", "args": ""}]
            )
        ),
    )

    assert callback.get_idle() == pytest.approx(4.0)


def test_responses_reasoning_summary_counts_as_first_output(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: now[0],
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    now[0] = 14.0
    callback.on_llm_new_token(
        "",
        chunk=SimpleNamespace(
            message=SimpleNamespace(
                content=[
                    {
                        "type": "reasoning",
                        "summary": [
                            {"type": "summary_text", "text": "inspect"}
                        ],
                    }
                ],
                tool_call_chunks=[],
            )
        ),
    )

    assert callback.get_idle() == pytest.approx(4.0)
    now[0] = 16.0
    assert callback.get_speed() == -1.0


def test_responses_function_call_content_is_tool_chunk_fallback(monkeypatch):
    now = [20.0]
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: now[0],
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    now[0] = 23.0
    callback.on_llm_new_token(
        "",
        chunk=SimpleNamespace(
            message=SimpleNamespace(
                content=[
                    {
                        "type": "function_call",
                        "name": "Read",
                        "arguments": '{"path":"dut.v"}',
                    }
                ],
                tool_call_chunks=[],
            )
        ),
    )

    assert callback.get_idle() == pytest.approx(3.0)


def test_idle_resets_for_each_model_request_and_excludes_tool_time(monkeypatch):
    now = [20.0]
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: now[0],
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    now[0] = 22.0
    callback.on_llm_new_token("first")

    assert callback.get_idle() == pytest.approx(2.0)

    now[0] = 23.0
    callback.on_llm_end(SimpleNamespace(generations=[], llm_output=None))

    # Advancing time while a tool runs does not change model-request Idle.
    now[0] = 100.0
    assert callback.get_idle() == pytest.approx(2.0)

    callback.on_chat_model_start({}, [[]])
    now[0] = 104.0
    assert callback.get_idle() == pytest.approx(4.0)
    now[0] = 105.0
    assert callback.get_idle() == pytest.approx(5.0)

    callback.on_llm_new_token("second")
    now[0] = 200.0
    assert callback.get_idle() == pytest.approx(5.0)


def test_nonstream_idle_is_live_and_freezes_at_response_end(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: now[0],
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    now[0] = 15.0
    assert callback.get_idle() == pytest.approx(5.0)
    now[0] = 25.0
    callback.on_llm_end(
        SimpleNamespace(
            generations=[],
            llm_output={"token_usage": {"completion_tokens": 8}},
        )
    )
    assert callback.get_idle() == pytest.approx(15.0)
    assert callback.get_speed() == pytest.approx(8 / 15)


def test_tool_result_content_is_not_model_output(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: now[0],
    )
    callback = StreamedOutputCallbackHandler()
    tool_chunk = ChatGenerationChunk(
        message=ToolMessageChunk(
            content="x" * 100_000,
            tool_call_id="call-1",
            name="Read",
        )
    )

    callback.on_llm_new_token(
        tool_chunk.text,
        chunk=tool_chunk,
    )

    assert callback.total() == 0
    assert callback.get_speed() == -1.0
    assert callback.get_idle() == -1.0


def test_stream_speed_uses_separate_windows_across_tool_calls(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: now[0],
    )
    callback = StreamedOutputCallbackHandler()

    callback.on_chat_model_start({}, [[]])
    now[0] = 10.0
    callback.on_llm_new_token("abcd")
    now[0] = 12.0
    callback.on_llm_new_token("efgh")
    now[0] = 20.0
    callback.on_llm_end(
        SimpleNamespace(
            generations=[],
            llm_output={"token_usage": {"completion_tokens": 80_000}},
        )
    )

    assert callback.get_speed() == pytest.approx(0.5)
    assert callback.get_idle() == pytest.approx(10.0)

    # Tool execution does not start or extend a model request.
    now[0] = 210.0
    assert callback.get_speed() == pytest.approx(0.5)
    assert callback.get_idle() == pytest.approx(10.0)

    now[0] = 220.0
    callback.on_chat_model_start({}, [[]])
    assert callback.get_speed() == pytest.approx(0.5)
    now[0] = 230.0
    assert callback.get_idle() == pytest.approx(10.0)
    callback.on_llm_new_token("abcdefgh")
    now[0] = 235.0
    callback.on_llm_new_token("ijkl")
    now[0] = 300.0
    callback.on_llm_end(
        SimpleNamespace(
            generations=[],
            llm_output={"token_usage": {"completion_tokens": 20_000}},
        )
    )

    assert callback.get_idle() == pytest.approx(10.0)
    assert callback.get_speed() == pytest.approx(0.2)


def test_single_buffered_stream_chunk_has_no_measurable_speed(monkeypatch):
    timestamps = iter((10.0, 20.0, 20.001))
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: next(timestamps),
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    callback.on_llm_new_token("x" * 100_000)
    callback.on_llm_end(
        SimpleNamespace(
            generations=[],
            llm_output={"token_usage": {"completion_tokens": 100_000}},
        )
    )

    assert callback.get_speed() == -1.0
    assert callback.get_idle() == pytest.approx(10.0)


def test_buffered_stream_burst_has_no_measurable_speed(monkeypatch):
    timestamps = iter((10.0, 20.0, 20.01, 20.02))
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.middleware.messages.time.perf_counter",
        lambda: next(timestamps),
    )
    callback = StreamedOutputCallbackHandler()
    callback.on_chat_model_start({}, [[]])
    callback.on_llm_new_token("x" * 100_000)
    callback.on_llm_new_token("y" * 100_000)
    callback.on_llm_end(
        SimpleNamespace(generations=[], llm_output=None)
    )

    assert callback.get_speed() == -1.0
    assert callback.get_idle() == pytest.approx(10.0)


def test_provider_usage_can_arrive_after_an_initial_response_without_usage():
    statistic = MessageStatistic()
    initial = AIMessage(content="answer", id="same-response")
    final = initial.model_copy(
        update={
            "usage_metadata": {
                "input_tokens": 10,
                "output_tokens": 2,
                "total_tokens": 12,
            }
        }
    )

    statistic.update_message(initial)
    statistic.update_message(final)
    usage = statistic.get_statistics()["provider_usage"]["main"]

    assert usage["responses"] == 1
    assert usage["responses_with_usage"] == 1
    assert usage["responses_without_usage"] == 0
    assert usage["total_tokens"] == 12


def test_message_limit_triggers_compression_and_previous_summary_is_not_duplicated():
    model = _FakeSummaryModel()
    middleware = _middleware(model)
    first_state = {
        "messages": [SystemMessage(content="system")]
        + [HumanMessage(content=f"old-{index}") for index in range(11)]
    }

    first_update = middleware.before_model(first_state)
    compressed_state = _apply_message_replacement(first_update)
    compressed_state.extend(
        HumanMessage(content=f"new-{index}") for index in range(8)
    )
    second_update = middleware.before_model({"messages": compressed_state})

    assert second_update
    assert len(model.calls) == 2
    assert model.calls[0][1] == {"max_tokens": 32}
    second_summary_input = model.calls[1][0][:-1]
    assert sum(message.content == "SUMMARY" for message in second_summary_input) == 1
    assert middleware.last_compression["reason"] == "message_limit"
    assert middleware.last_compression["summarized_messages"] > 0


def test_retained_skill_messages_are_deduplicated():
    prefix = "Use this skill to complete tasks:\n"
    messages = [
        HumanMessage(content=prefix + "skill body"),
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "ReadTextFile",
                    "args": {"path": ".ucagent/skills/example/SKILL.md"},
                    "id": "skill-read",
                    "type": "tool_call",
                }
            ],
        ),
        ToolMessage(
            content="skill body",
            tool_call_id="skill-read",
            name="ReadTextFile",
        ),
    ]

    retained = retain_skill_read_messages_as_human(
        messages, use_skill=True, skill_list=["example"]
    )
    retained_again = retain_skill_read_messages_as_human(
        retained, use_skill=True, skill_list=["example"]
    )

    assert [message.content for message in retained] == [prefix + "skill body"]
    assert [message.content for message in retained_again] == [
        prefix + "skill body"
    ]


def test_token_limit_can_trigger_when_message_limit_is_disabled():
    model = _FakeSummaryModel()
    middleware = _middleware(
        model,
        max_keep_msgs=0,
        max_tokens=20,
        tail_keep_msgs=1,
    )
    state = {
        "messages": [
            SystemMessage(content="system"),
            HumanMessage(content="x" * 500),
            HumanMessage(content="tail"),
        ]
    }

    update = middleware.before_model(state)

    assert update
    assert middleware.last_compression["reason"] == "token_limit"


def test_missing_system_message_is_restored_without_dropping_first_human():
    middleware = _middleware(_FakeSummaryModel())
    middleware.set_system_message(SystemMessage(content="system"))
    first_human = HumanMessage(content="first human")

    update = middleware.before_model({"messages": [first_human]})
    updated_state = _apply_message_replacement(update)

    assert [type(message) for message in updated_state] == [
        SystemMessage,
        HumanMessage,
    ]
    assert updated_state[1].content == "first human"


def test_forced_summary_replaces_history_with_the_generated_summary():
    model = _FakeSummaryModel(content="forced summary")
    middleware = _middleware(model)
    messages = [
        SystemMessage(content="system"),
        HumanMessage(content="old history"),
    ]

    middleware.force_summary(messages)
    update = middleware.before_model({"messages": messages})
    updated_state = _apply_message_replacement(update)

    assert [message.content for message in updated_state] == [
        "system",
        "forced summary",
    ]
    assert isinstance(updated_state[-1], HumanMessage)
    assert middleware.last_compression["reason"] == "manual"


def test_context_estimate_is_calibrated_by_provider_input_usage():
    model = _FakeSummaryModel()
    middleware = _middleware(model)
    messages = [
        SystemMessage(content="system"),
        HumanMessage(content="中文内容" * 20),
        AIMessage(
            content="ok",
            usage_metadata={
                "input_tokens": 400,
                "output_tokens": 1,
                "total_tokens": 401,
            },
        ),
        HumanMessage(content="next"),
    ]

    estimated = middleware.estimate_context_tokens(messages)

    assert middleware.token_estimate_scale > 1
    assert estimated > _raw_estimated_tokens(messages)


def test_context_estimate_includes_bound_tool_schemas():
    model = _FakeSummaryModel()
    tools = [
        {
            "type": "function",
            "function": {
                "name": "LongTool",
                "description": "d" * 400,
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]
    middleware = _middleware(model, tools=tools)
    messages = [SystemMessage(content="system"), HumanMessage(content="run")]

    assert middleware.estimate_context_tokens(messages) > _raw_estimated_tokens(
        messages
    )


def test_backend_binds_tools_after_verify_agent_finishes_tool_setup(monkeypatch):
    model = _FakeSummaryModel()
    created = {}
    negotiations = []
    model_calls = []
    vagent = SimpleNamespace(
        stream_output=False,
        context_management_strategy="TrimAndSummaryMiddleware",
        max_summary_tokens=32,
        max_keep_msgs=10,
        max_tokens=1_000_000,
        tail_keep_msgs=2,
        thread_id="thread",
        session_id=SimpleNamespace(hex="session"),
        langfuse_enable=False,
    )

    monkeypatch.setattr(
        "ucagent.core.backends.langchain.agent.negotiate_openai_api_mode",
        lambda config, **kwargs: negotiations.append(config) or "responses",
    )
    monkeypatch.setattr(
        "ucagent.core.backends.langchain.agent.get_chat_model",
        lambda config, callbacks, openai_api_mode=None, streaming=None: (
            model_calls.append(
                {
                    "callbacks": callbacks,
                    "openai_api_mode": openai_api_mode,
                    "streaming": streaming,
                }
            )
            or model
        ),
    )

    def fake_create_agent(**kwargs):
        created.update(kwargs)
        return object()

    monkeypatch.setattr(
        "ucagent.core.backends.langchain.agent.create_agent", fake_create_agent
    )

    backend = UCAgentLangChainBackend(
        vagent,
        Config({"common": {"agent": {"model_type": "openai"}}}),
    )
    assert backend.message_manage_node.tools == []
    assert negotiations == [] and model_calls == [] and created == {}
    vagent.test_tools = [{"type": "function", "function": {"name": "Read"}}]
    backend.init()
    assert negotiations == [] and model_calls == [] and created == {}
    backend.prepare()
    backend.prepare()
    assert negotiations == [backend.config]
    assert [call["openai_api_mode"] for call in model_calls] == [
        "responses",
        "responses",
    ]
    assert [call["streaming"] for call in model_calls] == [False, False]
    assert model_calls[0]["callbacks"] == [
        backend.cb_stream_output,
        backend.cb_runtime_output,
    ]
    assert model_calls[1]["callbacks"] == [
        backend.cb_summary_stream_output,
        backend.cb_runtime_output,
    ]

    assert backend.message_manage_node.tools == vagent.test_tools
    assert created["tools"] == vagent.test_tools
    assert "callbacks" not in backend.get_work_config()

    vagent.langfuse_enable = True
    vagent.langfuse_handler = object()
    assert backend.get_work_config()["callbacks"] == [vagent.langfuse_handler]

    tool_message = ToolMessage(
        content="done", tool_call_id="call-1", name="Read"
    )
    snapshot = [HumanMessage(content="run"), tool_message]
    backend._status_messages = tuple(snapshot)
    backend.state_record_mesg(tool_message)
    assert backend.messages_get_status() == snapshot
    assert backend.messages_get_status() is not backend.messages_get_status()

    backend.cb_runtime_output.on_chat_model_start({}, [[]])
    assert backend.idle() >= 0.0


def test_compression_does_not_recalibrate_from_usage_for_the_old_context():
    model = _FakeSummaryModel()
    middleware = _middleware(model)
    state = {
        "messages": [SystemMessage(content="system")]
        + [HumanMessage(content=f"old-{index}") for index in range(10)]
        + [
            AIMessage(
                content="last answer",
                usage_metadata={
                    "input_tokens": 200,
                    "output_tokens": 2,
                    "total_tokens": 202,
                },
            )
        ]
    }

    update = middleware.before_model(state)
    scale_after_compression = middleware.token_estimate_scale
    compressed_state = _apply_message_replacement(update)
    middleware.estimate_context_tokens(compressed_state)

    assert middleware.token_estimate_scale == scale_after_compression


def test_summary_output_budget_is_sent_and_enforced_if_model_ignores_it():
    model = _FakeSummaryModel(content="x" * 1000)

    summary = summarize_messages(
        [HumanMessage(content="source")],
        summarization_size=20,
        model=model,
    )

    assert model.calls[0][1] == {"max_tokens": 20}
    assert _raw_estimated_tokens(summary.content) <= 20
    assert len(summary.content) < 1000


def test_runtime_message_config_only_updates_current_fields():
    """Only max_tokens controls the live middleware token limit."""
    agent = VerifyAgent.__new__(VerifyAgent)
    agent.message_manage_node = _middleware(
        _FakeSummaryModel(),
        max_tokens=100,
        max_summary_tokens=10,
        max_keep_msgs=20,
        tail_keep_msgs=5,
    )
    agent.max_tokens = 100
    agent.max_summary_tokens = 10
    agent.context_management_strategy = "TrimAndSummaryMiddleware"

    assert agent.set_messages_cfg({"unknown": "200", "model": 1}) == {}
    assert agent.message_manage_node.max_tokens == agent.max_tokens == 100
    updated = agent.set_messages_cfg(
        {"max_tokens": "200", "max_keep_msgs": "40", "tail_keep_msgs": -1}
    )

    assert updated == {"max_tokens": 200, "max_keep_msgs": 40}
    assert agent.message_manage_node.max_tokens == 200
    assert agent.message_manage_node.max_keep_msgs == 40
    assert agent.max_tokens == 200
    assert agent.summary_mode() == "TrimAndSummaryMiddleware"
    assert agent.set_messages_cfg({"max_keep_msgs": 4}) == {}


def test_status_keeps_token_and_compression_metrics_compact():
    agent = VerifyAgent.__new__(VerifyAgent)
    middleware = _middleware(
        _FakeSummaryModel(), max_tokens=1000, max_keep_msgs=10
    )
    middleware.last_compression = {
        "reason": "token_limit",
        "before_tokens_estimated": 1200,
        "before_messages": 12,
        "after_tokens_estimated": 300,
        "after_messages": 3,
    }
    messages = [SystemMessage(content="system"), HumanMessage(content="run")]
    provider_usage = {
        "responses": 1,
        "responses_with_usage": 1,
        "responses_without_usage": 0,
        "input_tokens": 120,
        "output_tokens": 12,
        "total_tokens": 132,
        "cache_read_tokens": 0,
    }
    agent.__version__ = "test"
    agent.execution_session = SimpleNamespace(state="ready")
    agent.backend = SimpleNamespace(
        model_name=lambda: "test-model",
        temperature=lambda: 0,
        token_speed=lambda: 12.345,
        idle=lambda: 8.765,
        messages_get_status=lambda: messages,
        get_statistics=lambda: {"provider_usage": {"all": provider_usage}},
        _stat_msg_count_ai=1,
        _stat_msg_count_tool=0,
        _stat_msg_count_system=1,
    )
    agent.message_manage_node = middleware
    agent.messages_get_raw = lambda: (_ for _ in ()).throw(
        AssertionError("status rendering must not read live graph state")
    )
    agent.is_break = lambda: False
    agent.stream_output = True
    agent.seed = 1
    agent.interaction_mode = "standard"
    agent._time_start = 0
    agent.stage_manager = SimpleNamespace(get_time_cost=lambda: 1)

    status = agent.status_info()

    assert len(status) == 21 and status["ModelState"] == "ready"
    assert status["SummaryMode"] == "TrimAndSummaryMiddleware"
    assert status["ProviderTokens"] == "complete 120/12/132"
    assert status["Context"].endswith("/1000,msg=1/10")
    assert status["Compression"] == "token_limit tok=1200>300,msg=12>3"
    assert status["Token Speed"] == "12.35 tok/s"
    assert status["Idle"] == "8.77 s"
    assert "TTFT" not in status
    assert "Gap" not in status
    assert not {
        "ProviderInputTokens",
        "MainProviderInputTokens",
        "StreamedOutputChars",
        "TokenEstimateScale",
        "LastCompression",
    }.intersection(status)

    agent.backend.token_speed = lambda: -1.0

    assert agent.status_info()["Token Speed"] == "0.00 tok/s"

    agent.backend.idle = lambda: -1.0

    assert agent.status_info()["Idle"] == "0.00 s"


@pytest.mark.parametrize("reverse", [False, True])
def test_message_limits_apply_as_one_patch(reverse):
    """Field order and pre-existing middleware attributes cannot change the writable keys."""
    agent = VerifyAgent.__new__(VerifyAgent)
    node = agent.message_manage_node = _middleware(_FakeSummaryModel(), max_keep_msgs=20, tail_keep_msgs=5)
    fields = {"max_tokens": 321, "max_summary_tokens": 10, "max_keep_msgs": 3, "tail_keep_msgs": 2}
    patch = dict(reversed(fields.items())) if reverse else fields
    assert agent.set_messages_cfg(patch) == fields
    assert agent.get_messages_cfg() == {"__manage_class__": type(node).__name__, **fields}
    assert agent.set_messages_cfg({"model": 1, "arbitrary": 0, "max_tokens": True, "tail_keep_msgs": 0.5}) == {}
    assert agent.set_messages_cfg({"max_keep_msgs": 1, "tail_keep_msgs": 4, "max_tokens": 0}) == {"max_tokens": 0}
    assert (node.max_tokens, node.max_keep_msgs, node.tail_keep_msgs) == (0, 3, 2)
    assert agent.set_messages_cfg({"max_keep_msgs": 0, "tail_keep_msgs": 4}) == {"max_keep_msgs": 0, "tail_keep_msgs": 4}


def test_message_limits_validate_only_after_merging_sparse_scopes():
    """A role may lower an inherited tail together with the active message limit."""
    from ucagent.core.agent.settings import resolve_agent_config
    from ucagent.util.config import Config
    common = {"agent": {"conversation_summary": {"max_keep_msgs": 3, "tail_keep_msgs": 4}}}
    with pytest.raises(ValueError, match="tail_keep_msgs"):
        resolve_agent_config(Config({"common": common}))
    cfg = Config({"common": common, "single": {"agent": {"conversation_summary": {"tail_keep_msgs": 2}}}})
    assert resolve_agent_config(cfg).agent.conversation_summary.tail_keep_msgs == 2


def test_conversation_summary_defaults_and_disabled_limits_parse(monkeypatch):
    setting_path = Path(__file__).parents[1] / "ucagent" / "setting.yaml"
    env_names = (
        "SUMMARY_MAX_CTX_TOKEN",
        "SUMMARY_MAX_SUM_TOKEN",
        "SUMMARY_MAX_KEEP_MSG",
        "SUMMARY_TAIL_KEEP_MSG",
        "OPENAI_CONTEXT_SIZE",
    )
    for name in env_names:
        monkeypatch.delenv(name, raising=False)

    defaults = load_yaml_with_env_vars(setting_path)["common"]["agent"]["conversation_summary"]

    assert defaults["max_tokens"] is None
    assert defaults["model_context_size"] == 204800
    assert defaults["max_summary_tokens"] == 8192
    assert defaults["max_keep_msgs"] == 100
    assert defaults["tail_keep_msgs"] == 1

    monkeypatch.setenv("SUMMARY_MAX_CTX_TOKEN", "0")
    monkeypatch.setenv("SUMMARY_MAX_KEEP_MSG", "0")
    disabled = load_yaml_with_env_vars(setting_path)["common"]["agent"]["conversation_summary"]

    assert disabled["max_tokens"] == 0
    assert disabled["max_keep_msgs"] == 0


def test_openai_streaming_requests_provider_usage(monkeypatch):
    captured = {}

    class _FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("langchain_openai.ChatOpenAI", _FakeChatOpenAI)
    cfg = SimpleNamespace(
        openai=SimpleNamespace(
            as_dict=lambda: {
                "model_name": "test-model",
                "openai_api_key": "test-key",
                "model_kwargs": {
                    "stop": ["END"],
                    "extra_body_option": "value",
                },
            }
        ),
        seed=1,
    )

    cfg = SimpleNamespace(agent=cfg, seed=cfg.seed)
    get_chat_model_openai(cfg, callbacks=[object()], rate_limiter=None)

    assert captured["streaming"] is True
    assert captured["stream_usage"] is True
    assert captured["stop"] == ["END"]
    assert captured["model_kwargs"] == {"extra_body_option": "value"}


def test_openai_callbacks_do_not_force_explicit_non_streaming(monkeypatch):
    captured = {}

    class _FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("langchain_openai.ChatOpenAI", _FakeChatOpenAI)
    cfg = SimpleNamespace(
        openai=SimpleNamespace(
            as_dict=lambda: {
                "model_name": "test-model",
                "openai_api_key": "test-key",
            }
        ),
        seed=1,
    )
    callback = object()

    cfg = SimpleNamespace(agent=cfg, seed=cfg.seed)
    get_chat_model_openai(
        cfg,
        callbacks=[callback],
        rate_limiter=None,
        streaming=False,
    )

    assert captured["callbacks"] == [callback]
    assert captured["streaming"] is False
    assert "stream_usage" not in captured


def test_openai_without_callbacks_preserves_configured_streaming(monkeypatch):
    captured = {}

    class _FakeChatOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("langchain_openai.ChatOpenAI", _FakeChatOpenAI)
    cfg = SimpleNamespace(
        openai=SimpleNamespace(
            as_dict=lambda: {
                "model_name": "test-model",
                "openai_api_key": "test-key",
                "streaming": True,
            }
        ),
        seed=1,
    )

    cfg = SimpleNamespace(agent=cfg, seed=cfg.seed)
    get_chat_model_openai(cfg, callbacks=None, rate_limiter=None)

    assert captured["streaming"] is True
    assert "stream_usage" not in captured
