"""The 8 functions the model can call.

Each one has a JSON schema (TOOL_SCHEMAS, what the model sees) and a method in OdooTools
(what actually runs). There is on purpose no generic "search any model" function.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable

from .config import MAX_ROWS
from .odoo_client import ReadOnlyOdooClient

ORDER_STATES = {"draft": "quotation", "sent": "quotation sent", "sale": "confirmed",
                "done": "locked", "cancel": "cancelled"}
PICKING_STATES = {"draft": "draft", "waiting": "waiting another operation", "confirmed": "waiting stock",
                  "assigned": "ready", "done": "done", "cancel": "cancelled"}


def _today() -> dt.date:
    return dt.date.today()


def _r(x: float) -> float:
    return round(float(x or 0.0), 2)


def _m2o(v):
    return v[1] if isinstance(v, (list, tuple)) and len(v) == 2 else None


class ToolError(Exception):
    """Errors like 'customer not found', sent back to the model as text."""


class OdooTools:
    def __init__(self, client: ReadOnlyOdooClient):
        self.c = client
        self._currency = None

    @property
    def currency(self) -> str:
        if self._currency is None:
            comp = self.c.search_read("res.company", [], ["currency_id"], limit=1)
            self._currency = _m2o(comp[0]["currency_id"]) if comp else ""
        return self._currency

    def _partner(self, name: str) -> dict:
        name = (name or "").strip()
        if len(name) < 2:
            raise ToolError("customer name is too short")
        rows = self.c.search_read("res.partner", [["name", "ilike", name], ["is_company", "=", True],
                                   ["customer_rank", ">", 0]],
                                  ["id", "name"], limit=6)
        if not rows:
            raise ToolError(f"no customer matches '{name}'")
        if len(rows) > 1:
            exact = [r for r in rows if r["name"].lower().endswith(name.lower())]
            if len(exact) != 1:
                raise ToolError("ambiguous customer name; candidates: "
                                + "; ".join(r["name"] for r in rows[:5]))
            return exact[0]
        return rows[0]

    # stock of one product
    def stoc_produs(self, product: str) -> dict:
        q = (product or "").strip()
        if len(q) < 2:
            raise ToolError("product name/code is too short")
        rows = self.c.search_read(
            "product.product",
            ["|", ["name", "ilike", q], ["default_code", "ilike", q]],
            ["default_code", "name", "qty_available", "virtual_available", "free_qty", "uom_id",
             "is_storable"], limit=5)
        if not rows:
            raise ToolError(f"no product matches '{q}'")
        return {"products": [{
            "code": r["default_code"], "name": r["name"],
            "on_hand": r["qty_available"], "free_to_use": r["free_qty"],
            "forecasted": r["virtual_available"], "uom": _m2o(r["uom_id"]),
            "tracked_in_stock": r["is_storable"]} for r in rows]}

    # low stock
    def produse_stoc_redus(self, threshold: float | None = None) -> dict:
        ops = self.c.search_read("stock.warehouse.orderpoint", [],
                                 ["product_id", "product_min_qty", "product_max_qty"], aggregate=True)
        pids = [o["product_id"][0] for o in ops]
        prods = {p["id"]: p for p in self.c.read("product.product", pids,
                 ["default_code", "name", "qty_available", "virtual_available"])} if pids else {}
        below = []
        for o in ops:
            p = prods[o["product_id"][0]]
            if p["virtual_available"] < o["product_min_qty"] or p["qty_available"] < o["product_min_qty"]:
                below.append({"code": p["default_code"], "name": p["name"],
                              "on_hand": p["qty_available"], "forecasted": p["virtual_available"],
                              "min_qty": o["product_min_qty"], "max_qty": o["product_max_qty"],
                              "suggested_reorder_qty": max(0.0, o["product_max_qty"] - p["virtual_available"])})
        limit_qty = 0.0 if threshold is None else float(threshold)
        low = self.c.search_read("product.product",
                                 [["is_storable", "=", True], ["qty_available", "<=", limit_qty]],
                                 ["default_code", "name", "qty_available", "virtual_available"], limit=50)
        n_low = self.c.search_count("product.product",
                                    [["is_storable", "=", True], ["qty_available", "<=", limit_qty]])
        return {"below_reordering_rule_count": len(below), "below_reordering_rule": below[:MAX_ROWS],
                "at_or_below_threshold_count": n_low,
                "at_or_below_threshold": [{"code": p["default_code"], "name": p["name"],
                                           "on_hand": p["qty_available"],
                                           "forecasted": p["virtual_available"]} for p in low],
                "threshold_used": limit_qty,
                "truncated": len(below) > MAX_ROWS or n_low > len(low)}

    # orders of a customer
    def comenzi_client(self, customer: str, status: str = "all", limit: int = 20) -> dict:
        p = self._partner(customer)
        dom: list[Any] = [["partner_id", "child_of", p["id"]]]
        if status == "to_deliver":
            dom += [["state", "=", "sale"], ["delivery_status", "in", ["pending", "partial"]]]
        elif status == "to_invoice":
            dom += [["invoice_status", "=", "to invoice"]]
        elif status == "confirmed":
            dom += [["state", "=", "sale"]]
        elif status == "quotation":
            dom += [["state", "in", ["draft", "sent"]]]
        rows = self.c.search_read("sale.order", dom,
                                  ["name", "date_order", "amount_untaxed", "amount_total", "state",
                                   "delivery_status", "invoice_status"],
                                  order="date_order desc", limit=max(1, min(int(limit or 20), 50)))
        total_count = self.c.search_count("sale.order", dom)
        return {"customer": p["name"], "currency": self.currency, "filter": status,
                "count": total_count, "shown": len(rows), "orders": [{
                    "order": r["name"], "date": r["date_order"][:10],
                    "untaxed": _r(r["amount_untaxed"]), "total": _r(r["amount_total"]),
                    "state": ORDER_STATES.get(r["state"], r["state"]),
                    "delivery": r["delivery_status"] or "n/a",
                    "invoicing": r["invoice_status"]} for r in rows]}

    # one order in detail
    def detalii_comanda(self, order_ref: str) -> dict:
        ref = (order_ref or "").strip().upper()
        rows = self.c.search_read("sale.order", [["name", "=", ref]],
                                  ["name", "partner_id", "date_order", "amount_untaxed", "amount_tax",
                                   "amount_total", "state", "delivery_status", "invoice_status",
                                   "order_line", "picking_ids", "invoice_ids"], limit=1)
        if not rows:
            raise ToolError(f"sales order '{order_ref}' not found")
        so = rows[0]
        lines = self.c.read("sale.order.line", so["order_line"],
                            ["product_id", "product_uom_qty", "qty_delivered", "qty_invoiced",
                             "price_unit", "price_subtotal"])
        picks = self.c.read("stock.picking", so["picking_ids"], ["name", "state", "date_done"]) \
            if so["picking_ids"] else []
        invs = self.c.read("account.move", so["invoice_ids"],
                           ["name", "state", "payment_state", "amount_total", "amount_residual",
                            "invoice_date_due"]) if so["invoice_ids"] else []
        return {"order": so["name"], "customer": _m2o(so["partner_id"]), "date": so["date_order"][:10],
                "currency": self.currency, "untaxed": _r(so["amount_untaxed"]), "tax": _r(so["amount_tax"]),
                "total": _r(so["amount_total"]), "state": ORDER_STATES.get(so["state"], so["state"]),
                "delivery": so["delivery_status"] or "n/a", "invoicing": so["invoice_status"],
                "lines": [{"product": _m2o(l["product_id"]), "ordered": l["product_uom_qty"],
                           "delivered": l["qty_delivered"], "invoiced": l["qty_invoiced"],
                           "unit_price": _r(l["price_unit"]), "subtotal": _r(l["price_subtotal"])}
                          for l in lines],
                "deliveries": [{"ref": p["name"], "state": PICKING_STATES.get(p["state"], p["state"]),
                                "done_on": (p["date_done"] or "")[:10] or None} for p in picks],
                "invoices": [{"ref": i["name"], "state": i["state"], "payment": i["payment_state"],
                              "total": _r(i["amount_total"]), "due": _r(i["amount_residual"]),
                              "due_date": i["invoice_date_due"]} for i in invs]}

    # open / overdue invoices
    def facturi_restante(self, customer: str | None = None, include_not_yet_due: bool = False) -> dict:
        today = _today()
        dom: list[Any] = [["move_type", "=", "out_invoice"], ["state", "=", "posted"],
                          ["payment_state", "in", ["not_paid", "partial"]]]
        who = None
        if customer:
            p = self._partner(customer)
            who = p["name"]
            dom.append(["partner_id", "child_of", p["id"]])
        if not include_not_yet_due:
            dom.append(["invoice_date_due", "<", today.isoformat()])
        rows = self.c.search_read("account.move", dom,
                                  ["name", "partner_id", "invoice_date", "invoice_date_due",
                                   "amount_total", "amount_residual", "payment_state"],
                                  order="invoice_date_due asc", aggregate=True)
        out = []
        for r in rows:
            due = dt.date.fromisoformat(r["invoice_date_due"])
            out.append({"invoice": r["name"], "customer": _m2o(r["partner_id"]),
                        "invoice_date": r["invoice_date"], "due_date": r["invoice_date_due"],
                        "days_overdue": max(0, (today - due).days), "total": _r(r["amount_total"]),
                        "amount_due": _r(r["amount_residual"]),
                        "payment": "partially paid" if r["payment_state"] == "partial" else "not paid"})
        by_cust: dict[str, float] = {}
        for i in out:
            by_cust[i["customer"]] = by_cust.get(i["customer"], 0.0) + i["amount_due"]
        top = max(by_cust.items(), key=lambda kv: kv[1]) if by_cust else None
        return {"as_of": today.isoformat(), "customer_filter": who, "currency": self.currency,
                "only_overdue": not include_not_yet_due, "count": len(out),
                "total_amount_due": _r(sum(i["amount_due"] for i in out)),
                "largest_debtor": {"customer": top[0], "amount_due": _r(top[1])} if top else None,
                "shown": min(len(out), MAX_ROWS), "invoices": out[:MAX_ROWS],
                **({"note": f"list truncated: {MAX_ROWS} of {len(out)} shown; use count and "
                            f"total_amount_due for totals"} if len(out) > MAX_ROWS else {})}

    # customer balance
    def sold_client(self, customer: str) -> dict:
        p = self._partner(customer)
        today = _today().isoformat()
        invs = self.c.search_read("account.move",
                                  [["partner_id", "child_of", p["id"]], ["state", "=", "posted"],
                                   ["move_type", "in", ["out_invoice", "out_refund"]]],
                                  ["move_type", "amount_total", "amount_residual", "invoice_date_due"],
                                  aggregate=True)
        sign = lambda m: -1 if m["move_type"] == "out_refund" else 1
        invoiced = sum(sign(m) * m["amount_total"] for m in invs)
        open_ = sum(sign(m) * m["amount_residual"] for m in invs)
        overdue = sum(sign(m) * m["amount_residual"] for m in invs
                      if m["amount_residual"] and m["invoice_date_due"] < today)
        to_inv = self.c.search_read("sale.order", [["partner_id", "child_of", p["id"]],
                                                   ["invoice_status", "=", "to invoice"]],
                                    ["name", "amount_total"], aggregate=True)
        return {"customer": p["name"], "currency": self.currency, "as_of": today,
                "posted_invoices": len(invs), "total_invoiced": _r(invoiced),
                "total_paid": _r(invoiced - open_), "open_balance": _r(open_),
                "overdue_balance": _r(overdue),
                "orders_not_yet_invoiced": [o["name"] for o in to_inv][:MAX_ROWS],
                "orders_not_yet_invoiced_total": _r(sum(o["amount_total"] for o in to_inv))}

    # sales in a period
    def vanzari_perioada(self, date_from: str, date_to: str, group_by: str = "none") -> dict:
        try:
            d1, d2 = dt.date.fromisoformat(date_from), dt.date.fromisoformat(date_to)
        except (TypeError, ValueError):
            raise ToolError("dates must be in ISO format YYYY-MM-DD")
        if d2 < d1:
            raise ToolError("date_to is before date_from")
        dom = [["state", "=", "sale"], ["date_order", ">=", f"{d1} 00:00:00"],
               ["date_order", "<=", f"{d2} 23:59:59"]]
        orders = self.c.search_read("sale.order", dom, ["name", "partner_id", "amount_untaxed",
                                                        "amount_total", "date_order"], aggregate=True)
        res: dict[str, Any] = {"period": [d1.isoformat(), d2.isoformat()], "currency": self.currency,
                               "confirmed_orders": len(orders),
                               "total_untaxed": _r(sum(o["amount_untaxed"] for o in orders)),
                               "total_with_tax": _r(sum(o["amount_total"] for o in orders))}
        if group_by == "customer":
            agg: dict[str, float] = {}
            for o in orders:
                k = _m2o(o["partner_id"])
                agg[k] = agg.get(k, 0.0) + o["amount_untaxed"]
            res["by_customer_untaxed"] = [{"customer": k, "untaxed": _r(v)}
                                          for k, v in sorted(agg.items(), key=lambda kv: -kv[1])][:MAX_ROWS]
        elif group_by == "month":
            agg_m: dict[str, list[float]] = {}
            for o in orders:
                k = (o.get("date_order") or "")[:7]
                a = agg_m.setdefault(k, [0, 0.0])
                a[0] += 1
                a[1] += o["amount_untaxed"]
            res["by_month_untaxed"] = [{"month": k, "orders": v[0], "untaxed": _r(v[1])}
                                       for k, v in sorted(agg_m.items())]
            if agg_m:
                best = max(agg_m.items(), key=lambda kv: kv[1][1])
                res["best_month"] = {"month": best[0], "untaxed": _r(best[1][1])}
        elif group_by == "product":
            lines = self.c.search_read("sale.order.line",
                                       [["order_id.state", "=", "sale"],
                                        ["order_id.date_order", ">=", f"{d1} 00:00:00"],
                                        ["order_id.date_order", "<=", f"{d2} 23:59:59"]],
                                       ["product_id", "product_uom_qty", "price_subtotal"], aggregate=True)
            agg2: dict[str, list[float]] = {}
            for l in lines:
                k = _m2o(l["product_id"])
                a = agg2.setdefault(k, [0.0, 0.0])
                a[0] += l["product_uom_qty"]
                a[1] += l["price_subtotal"]
            res["by_product"] = [{"product": k, "quantity": v[0], "untaxed": _r(v[1])}
                                 for k, v in sorted(agg2.items(), key=lambda kv: -kv[1][1])][:MAX_ROWS]
        return res

    # pending deliveries
    def livrari_in_asteptare(self, customer: str | None = None) -> dict:
        dom: list[Any] = [["picking_type_code", "=", "outgoing"],
                          ["state", "not in", ["done", "cancel", "draft"]]]
        who = None
        if customer:
            p = self._partner(customer)
            who = p["name"]
            dom.append(["partner_id", "child_of", p["id"]])
        picks = self.c.search_read("stock.picking", dom,
                                   ["name", "origin", "partner_id", "scheduled_date", "state",
                                    "backorder_id"], order="scheduled_date asc", aggregate=True)
        out = []
        for pk in picks:
            out.append({"delivery": pk["name"], "sales_order": pk["origin"],
                        "customer": _m2o(pk["partner_id"]), "scheduled": (pk["scheduled_date"] or "")[:10],
                        "state": PICKING_STATES.get(pk["state"], pk["state"]),
                        "is_backorder": bool(pk["backorder_id"])})
        return {"customer_filter": who, "count": len(out), "shown": min(len(out), MAX_ROWS),
                **({"note": f"list truncated: {MAX_ROWS} of {len(out)} shown; the number of pending "
                            f"deliveries is count={len(out)}"} if len(out) > MAX_ROWS else {}),
                "pending_deliveries": out[:MAX_ROWS]}


# what the model sees
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {"name": "stoc_produs",
     "description": "Stock level of a product: on hand, free to use and forecasted quantity. "
                    "Search by (part of) product name or internal code, e.g. 'PO-100' or 'pulsoximetru'.",
     "parameters": {"type": "object", "properties": {
         "product": {"type": "string", "description": "Product name fragment or internal reference"}},
         "required": ["product"]}},
    {"name": "produse_stoc_redus",
     "description": "Products that are low on stock: below their min/max reordering rule, plus "
                    "storable products whose on-hand quantity is at or below a threshold (default 0 = out of stock).",
     "parameters": {"type": "object", "properties": {
         "threshold": {"type": "number", "description": "Optional on-hand quantity threshold"}}}},
    {"name": "comenzi_client",
     "description": "List the sales orders of one customer, newest first, optionally filtered.",
     "parameters": {"type": "object", "properties": {
         "customer": {"type": "string", "description": "Customer (company) name or fragment"},
         "status": {"type": "string",
                    "enum": ["all", "confirmed", "quotation", "to_deliver", "to_invoice"],
                    "description": "Filter; default 'all'"},
         "limit": {"type": "integer", "description": "Max orders, default 20"}},
         "required": ["customer"]}},
    {"name": "detalii_comanda",
     "description": "Full details of one sales order (e.g. S00004): lines with ordered/delivered/"
                    "invoiced quantities, delivery orders and invoices.",
     "parameters": {"type": "object", "properties": {
         "order_ref": {"type": "string", "description": "Sales order reference, e.g. S00004"}},
         "required": ["order_ref"]}},
    {"name": "facturi_restante",
     "description": "Unpaid or partially paid customer invoices. By default only OVERDUE ones "
                    "(due date before today); set include_not_yet_due=true for all open invoices.",
     "parameters": {"type": "object", "properties": {
         "customer": {"type": "string", "description": "Optional customer name filter"},
         "include_not_yet_due": {"type": "boolean", "description": "Also list open invoices not yet due"}}}},
    {"name": "sold_client",
     "description": "Financial position of one customer: total invoiced, paid, open balance, "
                    "overdue balance and confirmed orders not invoiced yet.",
     "parameters": {"type": "object", "properties": {
         "customer": {"type": "string", "description": "Customer name or fragment"}},
         "required": ["customer"]}},
    {"name": "vanzari_perioada",
     "description": "Confirmed sales between two dates (inclusive) = turnover / revenue / income / "
                    "'cifra de afaceri' / 'venituri' / 'vanzari'. Optionally grouped by customer, "
                    "product or month. Use group_by='month' for questions such as 'which month had the "
                    "highest sales/income' (e.g. over the last 12 months).",
     "parameters": {"type": "object", "properties": {
         "date_from": {"type": "string", "description": "Start date YYYY-MM-DD"},
         "date_to": {"type": "string", "description": "End date YYYY-MM-DD"},
         "group_by": {"type": "string", "enum": ["none", "customer", "product", "month"]}},
         "required": ["date_from", "date_to"]}},
    {"name": "livrari_in_asteptare",
     "description": "Outgoing deliveries not yet done (waiting stock or ready), optionally for one customer.",
     "parameters": {"type": "object", "properties": {
         "customer": {"type": "string", "description": "Optional customer name filter"}}}},
]


def tool_registry(tools: OdooTools) -> dict[str, Callable[..., dict]]:
    return {s["name"]: getattr(tools, s["name"]) for s in TOOL_SCHEMAS}
