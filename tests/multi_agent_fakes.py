"""Scripted Super models using the production LangChain graph and tool dispatch."""

import json
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field


class PlannerModel(BaseChatModel):
    """Record model inputs and make a caller-supplied planning decision without networking."""

    decide: Any
    contexts: list = Field(default_factory=list)

    @property
    def _llm_type(self):
        """Identify this deterministic test model to the graph."""
        return "test-supervisor"

    def bind_tools(self, tools, **kwargs):
        """Assert the production Super capability boundary before binding tools."""
        assert not {"EditTextFile", "Complete", "Exit", "RunTestCases"} & {t.name for t in tools}
        return self

    def get_num_tokens_from_messages(self, messages, tools=None):
        """Avoid optional tokenizer downloads during deterministic acceptance."""
        return 20

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        """Read the newest structured planning context and exercise real tool calling."""
        context = json.loads(next(m.content for m in reversed(messages) if isinstance(m, HumanMessage)))
        self.contexts.append(context)
        message = self.decide(context, len(self.contexts))
        return ChatResult(generations=[ChatGeneration(message=message)])


def install_planner(agent, monkeypatch, decide=None, *, confirm_external=False):
    """Attach a real LangChain backend with scripted planning to an offline test Agent."""
    import ucagent.core.backends.langchain.agent as backend_module

    confirmed = set()

    def sequential(context, turn):
        """Delegate actual stages and produce a final summary only after all gates pass."""
        report = (context.get("previous_result") or {}).get("coordination_required")
        if confirm_external and report and report["disposition"] == "external" and report["task_id"] not in confirmed:
            confirmed.add(report["task_id"])
            task = next(row for row in context["previous_result"]["tasks"] if row["task_id"] == report["task_id"])
            issue = task["issue"]
            return AIMessage(content="Reviewed prerequisite and authorized alternatives.", tool_calls=[{
                "name": "PauseWorkflow", "id": f"pause-{turn}", "args": {
                    "reason": issue["summary"], "kind": issue["kind"], "next_action": issue["next_action"],
                    "planning_token": context["planning_token"], "task_id": report["task_id"],
                    "conditions": issue["conditions"], "evidence_ids": issue["evidence_ids"],
                    "input_request": issue["input_request"],
                    "coordination": "The required external input cannot be produced by an authorized worker."}}])
        if context["workflow_complete"]:
            return AIMessage(content="All stage checks passed.")
        return AIMessage(content="Delegate the authorized scope.", tool_calls=[{
            "name": "SubAgentTool", "id": f"plan-{turn}", "args": {
                "plan_id": f"plan-{turn}", "planning_token": context["planning_token"],
                "tasks": [{"id": "work", "instruction": ("Inspect the previous validation and attempted actions, correct the identified cause, then Check."
                                                       if context.get("previous_result") else "Complete the authorized stage.")}]}}])

    planner = PlannerModel(decide=decide or sequential)
    monkeypatch.setattr(backend_module, "get_chat_model", lambda *args, **kwargs: planner)
    monkeypatch.setattr(backend_module, "negotiate_openai_api_mode", lambda cfg, **kwargs: None)
    agent.backend = backend_module.UCAgentLangChainBackend(agent, agent.cfg)
    agent.backend.init()
    agent._startup_cleanup.callback(agent.backend.exit)
    return planner


def require_external_file(agent, path="authority.txt"):
    """Declare a trusted fixture obligation whose absence cannot be cured by a textual reply."""
    def inspect(service, record, value):
        """Only the fixture's actual required input can carry external admission authority."""
        return {"satisfied": service.path(value).is_file(),
                "required_by": "Fixture authoritative input contract" if value == path else None,
                "external": True, "next_action": f"Provide the required authoritative file {path}."}
    agent.multi_agent.requirement_checks.register("authoritative_input", inspect)
    return [{"kind": "authoritative_input", "value": path}]
