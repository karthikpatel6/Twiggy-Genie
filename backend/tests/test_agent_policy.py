from langchain_core.messages import ToolMessage
import pytest

from backend import agent
from backend.agent import approval_from_history, is_clear_yes


def test_only_clear_yes_counts_as_confirmation():
    assert is_clear_yes("Yes, please.")
    assert is_clear_yes("go ahead")
    assert not is_clear_yes("yes, but make it less spicy")
    assert not is_clear_yes("looks good, what is the ETA?")


def test_yes_requires_a_recent_preview_tool_result():
    preview = ToolMessage(content='{"confirmation_id":"abc","cart":{"total":250}}', tool_call_id="preview")
    ordinary = ToolMessage(content='{"cart_id":1}', tool_call_id="cart")
    assert approval_from_history([preview], "yes")
    assert not approval_from_history([ordinary], "yes")
    assert not approval_from_history([preview], "maybe")


@pytest.mark.asyncio
async def test_genie_graph_setup_is_cached_per_token(monkeypatch):
    calls = {"tool_loads": 0}

    class Client:
        def __init__(self, _connections):
            pass

        async def get_tools(self, server_name=None):
            calls["tool_loads"] += 1
            return []

    class Model:
        def bind_tools(self, _tools):
            return self

    class ModelFactory:
        def __new__(cls, **_kwargs):
            return Model()

    monkeypatch.setattr(agent, "MultiServerMCPClient", Client)
    monkeypatch.setattr(agent, "ChatGroq", ModelFactory)
    agent._GRAPH_CACHE.clear()
    first = await agent.build_genie("cache-test-token")
    second = await agent.build_genie("cache-test-token")
    assert first is second
    assert calls["tool_loads"] == 1
    agent._GRAPH_CACHE.clear()
