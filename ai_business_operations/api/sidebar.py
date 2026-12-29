"""Data for the desk right sidebar (Overview / Risk / Insights tabs)."""

from __future__ import annotations

from typing import Any

import frappe
from frappe import _

from ai_business_operations.ai import context, insights, llm
from ai_business_operations.ai.guard import guard, user_can_use_ai
from ai_business_operations.risk import engine

DEAL_DOCTYPES = {"Opportunity", "Quotation", "Sales Order"}


@frappe.whitelist()
def get_bootstrap() -> dict[str, Any]:
	"""Called once per page load: decides whether the sidebar renders at all."""
	if frappe.session.user == "Guest":
		return {"enabled": False}
	try:
		s = llm.get_settings()
	except Exception:
		return {"enabled": False}
	allowed = bool(s.get("enabled")) and bool(s.get("enable_sidebar")) and user_can_use_ai()
	return {
		"enabled": allowed,
		"multi_window_sync": bool(s.get("enable_multi_window_sync")),
		"llm_configured": llm.is_configured(s) if allowed else False,
		"dashboard_refresh_minutes": int(s.get("dashboard_refresh_minutes") or 5),
		"deal_doctypes": sorted(DEAL_DOCTYPES),
		"rtl": frappe.local.lang in ("ar", "fa", "he", "ur"),
	}


@frappe.whitelist()
def get_overview(company: str | None = None) -> dict[str, Any]:
	guard("sidebar", cost=0)
	company = context.default_company(company)
	snap = context.business_snapshot(company)
	s, ar, crm, risk = snap.get("sales", {}), snap.get("receivables", {}), snap.get("crm", {}), snap.get("risk", {})
	kpis = [
		{"id": "sales_mtd", "label": _("Invoiced MTD"), "value": s.get("invoiced_mtd"), "change": s.get("mtd_change_pct"), "format": "currency"},
		{"id": "ar_overdue", "label": _("Overdue receivables"), "value": ar.get("overdue"), "format": "currency"},
		{"id": "pipeline", "label": _("Open pipeline"), "value": crm.get("open_pipeline_value"), "format": "currency"},
		{"id": "late_orders", "label": _("Orders past due"), "value": s.get("orders_past_delivery_date"), "format": "int"},
	]
	latest = insights.latest_insight(insight_type="Briefing")
	return {"company": company, "currency": snap.get("currency"), "kpis": kpis, "risk": risk, "latest_briefing": latest}


@frappe.whitelist()
def get_risk(doctype: str | None = None, docname: str | None = None) -> dict[str, Any]:
	guard("sidebar", doctype if docname else None, docname, cost=0)
	out: dict[str, Any] = {}
	if doctype and docname and engine.limits_for(doctype):
		out["document"] = engine.dry_run(doctype, docname)
	filters: dict[str, Any] = {}
	if doctype and docname:
		filters = {"reference_doctype": doctype, "reference_name": docname}
	out["events"] = frappe.get_all(
		"AI Risk Event", filters=filters,
		fields=["name", "reference_doctype", "reference_name", "outcome", "message", "creation", "user"],
		order_by="creation desc", limit=15,
	)
	return out


@frappe.whitelist()
def get_insights(doctype: str | None = None, docname: str | None = None) -> dict[str, Any]:
	guard("sidebar", doctype if docname else None, docname, cost=0)
	filters = {"reference_doctype": doctype, "reference_name": docname} if doctype and docname else {}
	rows = frappe.get_all(
		"AI Insight", filters=filters,
		fields=["name", "insight_type", "summary", "content", "sentiment", "confidence", "creation", "reference_doctype", "reference_name"],
		order_by="creation desc", limit=10,
	)
	return {"insights": rows, "deal_capable": doctype in DEAL_DOCTYPES}
