from langchain_core.messages import ToolMessage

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
