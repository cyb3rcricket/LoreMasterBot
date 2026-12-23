import copy
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from src import bot, config
from src.tools.handlers import _cap_tool_result


def test_contracts_preserved():
    def contracts(tools):
        clean = copy.deepcopy(tools)
        for tool in clean:
            fn = tool["function"]
            fn.pop("description")
            for arg in fn["parameters"]["properties"].values():
                arg.pop("description", None)
        return clean
    assert len(bot.COMPACT_TOOL_SCHEMAS) == 29
    assert contracts(bot.COMPACT_TOOL_SCHEMAS) == contracts(bot.TOOL_SCHEMAS)


@pytest.mark.parametrize("compact", [True, False])
def test_followup_wire(monkeypatch, compact):
    def completion(text, calls=None):
        msg = SimpleNamespace(content=text, tool_calls=calls)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    monkeypatch.setattr(config, "COMPACT_CONTEXT", compact)
    monkeypatch.setattr(bot, "ensure_valid_token", lambda: "mock")
    handler = MagicMock(side_effect=["Item data received: {'id': 42, 'name': 'old_payload'}",
                                     "Item data received: {'id': 42, 'name': 'fresh_payload'}"])
    monkeypatch.setitem(bot.TOOL_HANDLERS, "lookup_item", handler)
    responses = []
    for key in ("first", "second"):
        call = bot.ToolCall(id=key, name="lookup_item", arguments='{"item_id":"42"}')
        responses.extend([completion(None, [call]), completion("An item.")])
    create = MagicMock(side_effect=responses)
    monkeypatch.setattr(bot.client.chat.completions, "create", create)
    _, history = bot.process_user_turn("Item 42", [], False)
    saved = copy.deepcopy(history)
    _, updated = bot.process_user_turn("What quality is it?", history, False)
    assert history == saved == updated[:len(saved)]
    assert handler.call_count == 2
    first, second = [c.kwargs for c in create.call_args_list[2:]]
    assert first["tool_choice"] == "required"
    assert first["tools"] == (bot.COMPACT_TOOL_SCHEMAS if compact else bot.TOOL_SCHEMAS)
    for request in (first, second):
        assert ("old_payload" in str(request)) == (not compact)
        assert "42" in str(request)
    assert second["messages"][-2]["tool_calls"][0]["id"] == "second"
    assert second["messages"][-1]["tool_call_id"] == "second"
    assert "fresh_payload" in second["messages"][-1]["content"]


def test_large_record_keeps_identity():
    result = _cap_tool_result("Item data received: ", {"id": 42, "name": "Sword",
                              "description": "a" * 9000}, 3500)
    assert len(result) <= 3500 and "Sword" in result and "42" in result
