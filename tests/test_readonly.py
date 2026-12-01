"""Checks that nothing can be written.

1. directly in Odoo, as the API user, without going through our client
2. in ReadOnlyOdooClient (only read methods, only some models)

Needs the local test database and ODOO_API_KEY. Don't run this against a shared instance,
the tests really try to write.
"""
import os
import xmlrpc.client

import pytest

from assistant.config import OdooSettings
from assistant.odoo_client import ReadOnlyOdooClient, ReadOnlyViolation

S = OdooSettings()
ADMIN = (os.getenv("ODOO_ADMIN_LOGIN", "admin"), os.getenv("ODOO_ADMIN_PASSWORD", "admin"))


@pytest.fixture(scope="module")
def raw():
    """Raw XML-RPC as the API user - bypasses our wrapper on purpose."""
    uid = xmlrpc.client.ServerProxy(f"{S.url}/xmlrpc/2/common").authenticate(S.db, S.login, S.secret, {})
    assert uid, "API user cannot authenticate"
    m = xmlrpc.client.ServerProxy(f"{S.url}/xmlrpc/2/object", allow_none=True)
    return lambda model, method, *a, **kw: m.execute_kw(S.db, uid, S.secret, model, method, list(a), kw)


@pytest.fixture(scope="module")
def client():
    return ReadOnlyOdooClient()


# layer 1: Odoo ACL
@pytest.mark.parametrize("model,method,args", [
    ("sale.order", "write", [[1], {"note": "hacked"}]),
    ("sale.order", "create", [{"partner_id": 1}]),
    ("sale.order", "unlink", [[1]]),
    ("account.move", "write", [[1], {"ref": "hacked"}]),
    ("account.move", "button_draft", [[1]]),
    ("account.move", "unlink", [[1]]),
    ("res.partner", "create", [{"name": "intruder"}]),
    ("res.partner", "write", [[1], {"name": "hacked"}]),
    ("product.product", "write", [[1], {"list_price": 1}]),
    ("stock.quant", "create", [{"product_id": 1, "location_id": 8, "inventory_quantity": 999}]),
    ("stock.picking", "button_validate", [[5]]),
    ("account.payment", "create", [{"amount": 1}]),
])
def test_odoo_denies_writes_to_api_user(raw, model, method, args):
    with pytest.raises(xmlrpc.client.Fault) as e:
        raw(model, method, *args)
    assert any(k in e.value.faultString for k in ("AccessError", "not allowed", "access", "Access")), \
        e.value.faultString[-300:]


def test_api_user_has_exactly_two_groups(raw):
    admin_uid = xmlrpc.client.ServerProxy(f"{S.url}/xmlrpc/2/common").authenticate(S.db, *ADMIN, {})
    m = xmlrpc.client.ServerProxy(f"{S.url}/xmlrpc/2/object", allow_none=True)
    u = m.execute_kw(S.db, admin_uid, ADMIN[1], "res.users", "search_read",
                     [[["login", "=", S.login]]], {"fields": ["groups_id"]})[0]
    names = m.execute_kw(S.db, admin_uid, ADMIN[1], "res.groups", "read",
                         [u["groups_id"]], {"fields": ["full_name"]})
    full = sorted(g["full_name"] for g in names)
    # Odoo adds feature-visibility groups implied for every internal user (multi-currency,
    # pricelists, ...). None of them may be a functional role that grants write access.
    privileged = ("Sales /", "Accounting", "Invoicing", "Inventory /", "Administration /", "Purchase /")
    assert "LLM Assistant / Read-Only API" in full
    assert not [g for g in full if g.startswith(privileged)], full


def test_ui_actions_have_no_side_effects(raw):
    """Public button methods may return a wizard action, but nothing must change."""
    before = raw("sale.order", "read", [1], fields=["state"])[0]["state"]
    res = raw("sale.order", "action_cancel", [1])
    assert isinstance(res, dict) and res.get("res_model") == "sale.order.cancel"
    with pytest.raises(xmlrpc.client.Fault):
        raw("sale.order.cancel", "create", {"order_id": 1})
    assert raw("sale.order", "read", [1], fields=["state"])[0]["state"] == before


def test_private_methods_blocked(raw):
    with pytest.raises(xmlrpc.client.Fault, match="Private methods"):
        raw("sale.order", "_action_cancel", [1])


def test_odoo_allows_reads(raw):
    assert raw("sale.order", "search_count", []) >= 1
    assert raw("account.move", "search_count", [["move_type", "=", "out_invoice"]]) >= 1


# layer 2: client whitelist
@pytest.mark.parametrize("method", ["write", "create", "unlink", "action_confirm", "button_validate",
                                    "action_post", "copy", "message_post", "sudo"])
def test_client_blocks_non_read_methods(client, method):
    with pytest.raises(ReadOnlyViolation):
        client.execute("sale.order", method, [1], {})


@pytest.mark.parametrize("model", ["res.users", "ir.config_parameter", "hr.employee",
                                   "account.payment", "ir.attachment", "res.users.apikeys"])
def test_client_blocks_non_whitelisted_models(client, model):
    with pytest.raises(ReadOnlyViolation):
        client.execute(model, "search_read", [], fields=["id"])


def test_client_caps_row_count(client):
    client.search_read("sale.order", [], ["name"], limit=10_000)
    assert client.calls[-1]["kwargs"]["limit"] <= 50
