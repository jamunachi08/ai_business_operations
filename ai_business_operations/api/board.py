"""Pipeline board: drag Opportunities between Sales Stages (no model calls; normal Opportunity permissions).

Each move is a normal ``doc.save()``, so permissions, AI Business Rules and
risk limits apply exactly as on the form.
"""

from __future__ import annotations

from typing import Any

import frappe
from frappe import _
from frappe.utils import flt


OPEN = ("Open", "Replied", "Quotation")


@frappe.whitelist()
def get_board(company: str | None = None, owner_only: int | str = 0) -> dict[str, Any]:
	if not frappe.has_permission("Opportunity", "read"):
		raise frappe.PermissionError
	stages = [r.name for r in frappe.get_all("Sales Stage", fields=["name"], order_by="creation asc")] if frappe.db.exists("DocType", "Sales Stage") else []
	amt = "opportunity_amount"
	fields = ["name", "title", "party_name", "customer_name", "sales_stage", "status", amt, "currency", "probability", "expected_closing", "opportunity_owner", "modified"]
	meta = frappe.get_meta("Opportunity")
	fields = [f for f in fields if f in ("name", "modified") or meta.has_field(f)]
	filters: dict[str, Any] = {"status": ["in", list(OPEN)]}
	if company and meta.has_field("company"):
		filters["company"] = company
	if frappe.utils.cint(owner_only) and meta.has_field("opportunity_owner"):
		filters["opportunity_owner"] = frappe.session.user
	rows = frappe.get_list("Opportunity", fields=fields, filters=filters, order_by="modified desc", limit_page_length=400)
	columns: dict[str, list] = {s: [] for s in stages}
	columns.setdefault("", [])
	for r in rows:
		columns.setdefault(r.get("sales_stage") or "", []).append(r)
	return {
		"stages": [""] + stages if columns.get("") else stages,
		"columns": columns,
		"totals": {k: sum(flt(r.get(amt)) for r in v) for k, v in columns.items()},
		"can_write": bool(frappe.has_permission("Opportunity", "write")),
	}


@frappe.whitelist()
def move(name: str, sales_stage: str) -> dict[str, Any]:
	if not frappe.has_permission("Opportunity", "write", doc=name):
		raise frappe.PermissionError
	if sales_stage and not frappe.db.exists("Sales Stage", sales_stage):
		frappe.throw(_("Unknown sales stage {0}").format(sales_stage))
	doc = frappe.get_doc("Opportunity", name)
	doc.sales_stage = sales_stage or None
	doc.save()
	return {"name": doc.name, "sales_stage": doc.sales_stage, "ai_risk_score": doc.get("ai_risk_score"), "modified": str(doc.modified)}
