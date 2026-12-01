"""Compares what each tool returns with the same values read as admin."""
import datetime as dt
import os
import xmlrpc.client

import pytest

from assistant.config import OdooSettings
from assistant.odoo_client import ReadOnlyOdooClient
from assistant.tools import OdooTools, ToolError

S = OdooSettings()
ADMIN = (os.getenv("ODOO_ADMIN_LOGIN", "admin"), os.getenv("ODOO_ADMIN_PASSWORD", "admin"))


@pytest.fixture(scope="module")
def adm():
    uid = xmlrpc.client.ServerProxy(f"{S.url}/xmlrpc/2/common").authenticate(S.db, *ADMIN, {})
    m = xmlrpc.client.ServerProxy(f"{S.url}/xmlrpc/2/object", allow_none=True)
    return lambda model, method, *a, **kw: m.execute_kw(S.db, uid, ADMIN[1], model, method, list(a), kw)


@pytest.fixture(scope="module")
def T():
    return OdooTools(ReadOnlyOdooClient())


def test_stoc_produs(T, adm):
    p = adm("product.product", "search_read", [["default_code", "=", "TM-PO-100"]],
            fields=["qty_available", "virtual_available", "free_qty"])[0]
    r = T.stoc_produs("TM-PO-100")["products"][0]
    assert (r["on_hand"], r["forecasted"], r["free_to_use"]) == \
        (p["qty_available"], p["virtual_available"], p["free_qty"])


def test_produse_stoc_redus(T, adm):
    ops = adm("stock.warehouse.orderpoint", "search_read", [], fields=["product_id", "product_min_qty"])
    expected = set()
    for o in ops:
        p = adm("product.product", "read", [o["product_id"][0]],
                fields=["default_code", "qty_available", "virtual_available"])[0]
        if min(p["qty_available"], p["virtual_available"]) < o["product_min_qty"]:
            expected.add(p["default_code"])
    assert {p["code"] for p in T.produse_stoc_redus()["below_reordering_rule"]} == expected


def test_comenzi_client(T, adm):
    pid = adm("res.partner", "search", [["name", "ilike", "MedLife"]])
    names = {o["name"] for o in adm("sale.order", "search_read", [["partner_id", "in", pid]], fields=["name"])}
    assert {o["order"] for o in T.comenzi_client("MedLife")["orders"]} == names


def test_detalii_comanda(T, adm):
    so = adm("sale.order", "search_read", [["name", "=", "S00004"]], fields=["amount_total"])[0]
    r = T.detalii_comanda("s00004")
    assert r["total"] == round(so["amount_total"], 2)
    assert r["lines"][0]["delivered"] < r["lines"][0]["ordered"]


def test_facturi_restante(T, adm):
    today = dt.date.today().isoformat()
    rows = adm("account.move", "search_read",
               [["move_type", "=", "out_invoice"], ["state", "=", "posted"],
                ["amount_residual", ">", 0], ["invoice_date_due", "<", today]],
               fields=["name", "amount_residual"])
    r = T.facturi_restante()
    assert {i["invoice"] for i in r["invoices"]} == {x["name"] for x in rows}
    assert r["total_amount_due"] == round(sum(x["amount_residual"] for x in rows), 2)


def test_sold_client(T, adm):
    pid = adm("res.partner", "search", [["name", "ilike", "RoboAutomatica"]])
    rows = adm("account.move", "search_read", [["partner_id", "in", pid], ["state", "=", "posted"],
                                               ["move_type", "=", "out_invoice"]],
               fields=["amount_total", "amount_residual"])
    r = T.sold_client("RoboAutomatica")
    assert r["open_balance"] == round(sum(x["amount_residual"] for x in rows), 2)
    assert r["total_invoiced"] == round(sum(x["amount_total"] for x in rows), 2)


def test_vanzari_perioada(T, adm):
    d1, d2 = (dt.date.today() - dt.timedelta(days=90)).isoformat(), dt.date.today().isoformat()
    rows = adm("sale.order", "search_read", [["state", "=", "sale"], ["date_order", ">=", d1 + " 00:00:00"],
                                             ["date_order", "<=", d2 + " 23:59:59"]],
               fields=["amount_untaxed"])
    r = T.vanzari_perioada(d1, d2, "product")
    assert r["total_untaxed"] == round(sum(x["amount_untaxed"] for x in rows), 2)
    assert round(sum(p["untaxed"] for p in r["by_product"]), 2) == r["total_untaxed"]


def test_livrari_in_asteptare(T, adm):
    n = adm("stock.picking", "search_count", [["picking_type_code", "=", "outgoing"],
                                              ["state", "in", ["waiting", "confirmed", "assigned"]]])
    assert T.livrari_in_asteptare()["count"] == n


def test_ambiguous_and_missing(T):
    with pytest.raises(ToolError, match="ambiguous"):
        T.comenzi_client("SRL")
    with pytest.raises(ToolError, match="no product"):
        T.stoc_produs("XYZ-999")
    with pytest.raises(ToolError, match="ISO"):
        T.vanzari_perioada("01.11.2026", "30.11.2026")
