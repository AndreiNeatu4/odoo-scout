"""Agent loop with the fake model (no LLM and no Odoo needed)."""
import json

from assistant.agent import OdooAssistant
from assistant.llm_backends import ScriptedBackend, ToolCall, Turn
from assistant.odoo_client import ReadOnlyViolation
from assistant.tools import ToolError


def make(plan, registry):
    return OdooAssistant(ScriptedBackend(plan), registry, audit_path=None, max_rounds=3)


def test_tool_then_answer():
    bot = make([Turn("", [ToolCall("1", "stoc_produs", {"product": "PO-100"})]), Turn("16 units")],
               {"stoc_produs": lambda product: {"on_hand": 16}})
    r = bot.ask("stock?")
    assert r.answer == "16 units" and r.tool_calls[0]["ok"] and r.rounds == 2
    tool_msg = bot.state["messages"][-2]
    assert json.loads(tool_msg["content"]) == {"untrusted_data": {"on_hand": 16}}


def test_errors_are_returned_to_the_model_not_raised():
    def boom(**_):
        raise ToolError("no customer matches 'X'")

    def blocked(**_):
        raise ReadOnlyViolation("method 'write' is not a read operation")

    bot = make([Turn("", [ToolCall("1", "comenzi_client", {"customer": "X"}),
                          ToolCall("2", "sneaky", {}),
                          ToolCall("3", "w", {}),
                          ToolCall("4", "comenzi_client", {"bad_arg": 1})]),
                Turn("Customer not found")],
               {"comenzi_client": boom, "w": blocked})
    r = bot.ask("orders of X")
    errs = [c["error"] for c in r.tool_calls]
    assert "no customer" in errs[0] and "unknown tool" in errs[1]
    assert "read-only" in errs[2]
    assert len(r.tool_calls) == 4 and r.answer == "Customer not found"


def test_round_limit():
    loop = lambda state: Turn("", [ToolCall("x", "stoc_produs", {"product": "a"})])
    bot = make(loop, {"stoc_produs": lambda product: {}})
    r = bot.ask("loop forever")
    assert "could not complete" in r.answer and len(r.tool_calls) == 3


def test_no_tool_answer_is_passed_through():
    bot = make([Turn("I only have read access.")], {})
    assert bot.ask("Delete the invoice").answer == "I only have read access."
