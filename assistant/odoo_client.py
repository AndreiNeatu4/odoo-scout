"""XML-RPC client for Odoo that only allows reads.

The API user already has read-only rights in Odoo, this is a second check in case
the user is configured wrong.
"""
from __future__ import annotations

import xmlrpc.client
from typing import Any

from .config import AGG_MAX_ROWS, MAX_ROWS, OdooSettings

READ_METHODS = frozenset({"search_read", "read", "search", "search_count", "fields_get"})

ALLOWED_MODELS = frozenset({
    "product.product",
    "stock.warehouse.orderpoint",
    "stock.picking",
    "sale.order",
    "sale.order.line",
    "account.move",
    "res.partner",
    "res.company",
})


class ReadOnlyViolation(PermissionError):
    """Raised for a non-read method or a model that is not in ALLOWED_MODELS."""


class ReadOnlyOdooClient:
    def __init__(self, settings: OdooSettings | None = None, timeout: float = 20.0):
        self.s = settings or OdooSettings()
        if not self.s.secret:
            raise ValueError("ODOO_API_KEY is not set")
        transport = _TimeoutTransport(timeout) if self.s.url.startswith("http://") else None
        kw = {"allow_none": True}
        if transport:
            kw["transport"] = transport
        common = xmlrpc.client.ServerProxy(f"{self.s.url}/xmlrpc/2/common", **kw)
        self.uid = common.authenticate(self.s.db, self.s.login, self.s.secret, {})
        if not self.uid:
            raise PermissionError("Odoo authentication failed for the API user")
        self._models = xmlrpc.client.ServerProxy(f"{self.s.url}/xmlrpc/2/object", **kw)
        self.calls: list[dict[str, Any]] = []  # per-session trace, used by the audit log

    # every call to Odoo goes through here
    def execute(self, model: str, method: str, *args, **kwargs):
        if method not in READ_METHODS:
            raise ReadOnlyViolation(f"method '{method}' is not a read operation")
        if model not in ALLOWED_MODELS:
            raise ReadOnlyViolation(f"model '{model}' is not whitelisted")
        aggregate = kwargs.pop("aggregate", False)
        if method == "search_read":
            # normally max MAX_ROWS rows. aggregate=True is only for tools that sum things up
            # (the rows themselves are not sent to the model)
            cap = AGG_MAX_ROWS if aggregate else MAX_ROWS
            kwargs["limit"] = min(int(kwargs.get("limit") or cap), cap)
        self.calls.append({"model": model, "method": method, "args": list(args),
                           "kwargs": {k: v for k, v in kwargs.items() if k != "context"}})
        return self._models.execute_kw(self.s.db, self.uid, self.s.secret, model, method,
                                       list(args), kwargs)

    # shortcuts
    def search_read(self, model, domain, fields, **kw):
        return self.execute(model, "search_read", domain, fields=fields, **kw)

    def search_count(self, model, domain):
        return self.execute(model, "search_count", domain)

    def read(self, model, ids, fields):
        return self.execute(model, "read", ids, fields=fields)


class _TimeoutTransport(xmlrpc.client.Transport):
    def __init__(self, timeout):
        super().__init__()
        self._timeout = timeout

    def make_connection(self, host):
        conn = super().make_connection(host)
        conn.timeout = self._timeout
        return conn
