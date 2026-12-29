"""Endpoint 6 — Natural-language questions over business data.

Two model calls: (1) plan — question -> validated query plan; (2) answer —
plain-language answer from the permitted rows. Rows are fetched with
``frappe.get_list`` so the user's role and record permissions apply.

POST /api/method/ai_business_operations.api.query.query_data
     {query, context_doctypes?: [..], message_history?: [{role, content}]}
"""

from __future__ import annotations

import json
from typing import Any

import frappe
from frappe import _
from frappe.utils import getdate, nowdate

from ai_business_operations.ai import insights, llm, prompts
from ai_business_operations.ai.guard import guard, parse_json_arg
from ai_business_operations.analytics import queryplan

DEFAULT_DOCTYPES = ["Sales Order", "Sales Invoice", "Quotation", "Opportunity", "Lead", "Customer", "Supplier",
	"Purchase Order", "Purchase Invoice", "Payment Entry", "Item", "Employee", "Work Order", "Delivery Note"]
CATALOG_TYPES = {"Data", "Link", "Select", "Date", "Datetime", "Int", "Float", "Currency", "Percent", "Check", "Small Text", "Dynamic Link"}


def allowed_doctypes(settings) -> list[str]:
	configured = [r.document_type for r in (settings.get("query_doctypes") or []) if r.document_type]
	base = configured or DEFAULT_DOCTYPES
	return [d for d in base if frappe.db.exists("DocType", d) and frappe.has_permission(d, "read")]


def readable_fields(doctype: str) -> dict[str, str]:
	meta = frappe.get_meta(doctype)
	try:
		permitted = set(meta.get_permitted_fieldnames())
	except Exception:
		permitted = {df.fieldname for df in meta.fields if not df.permlevel}
	out = {df.fieldname: df.fieldtype for df in meta.fields if df.fieldtype in CATALOG_TYPES and df.fieldname in permitted}
	out.update({"name": "Data", "creation": "Datetime", "modified": "Datetime", "owner": "Data"})
	if meta.is_submittable:
		out["docstatus"] = "Int"
	return out


def _catalogue(doctypes: list[str]) -> list[dict]:
	cat = []
	for dt in doctypes:
		meta = frappe.get_meta(dt)
		fields = readable_fields(dt)
		cat.append({"doctype": dt, "fields": [
			{"f": df.fieldname, "label": df.label, "type": df.fieldtype, **({"options": df.options.split("\n")[:12]} if df.fieldtype == "Select" and df.options else {})}
			for df in meta.fields if df.fieldname in fields
		][:80] + [{"f": "creation", "type": "Datetime"}] + ([{"f": "docstatus", "type": "Int", "note": "0 draft, 1 submitted, 2 cancelled"}] if meta.is_submittable else [])})
	return cat


@frappe.whitelist()
def query_data(query: str, context_doctypes: Any = None, message_history: Any = None) -> dict[str, Any]:
	s = guard("query", cost=2)
	query = (query or "").strip()
	if not query:
		frappe.throw(_("Ask a question."))
	allowed = allowed_doctypes(s)
	requested = [d for d in (parse_json_arg(context_doctypes) or []) if d in allowed]
	scope = requested or allowed
	history = [m for m in (parse_json_arg(message_history) or []) if isinstance(m, dict) and m.get("role") in ("user", "assistant")][-6:]

	if not llm.is_configured():
		frappe.throw(_("Natural-language questions need an AI provider. Configure one in AI Operations Settings."))

	plan_msgs = [{"role": "system", "content": prompts.get_prompt("query_planner") + f"\nToday is {nowdate()}."}]
	plan_msgs += [{"role": m["role"], "content": str(m.get("content"))[:1500]} for m in history]
	plan_msgs.append({"role": "user", "content": json.dumps({"question": query, "catalogue": _catalogue(scope)}, ensure_ascii=False)})

	try:
		raw_plan, _res = llm.chat_json(plan_msgs, endpoint="query_planner", tier="smart", temperature=0, max_tokens=600, use_cache=False)
		plan = queryplan.validate_plan(raw_plan, set(scope), readable_fields, getdate(nowdate()), int(s.query_row_limit or 500))
	except queryplan.PlanError as e:
		return {"response": str(e), "context_used": [], "data_sources": [], "plan": None, "status": "unsupported"}
	except llm.LLMError as e:
		return {"response": _("The AI provider is unavailable: {0}").format(str(e)[:200]), "context_used": [], "data_sources": [], "status": "error"}

	rows = frappe.get_list(plan["doctype"], fields=plan["fields"], filters=plan["filters"], order_by=plan["order_by"], limit_page_length=plan["limit"])
	table = queryplan.aggregate_rows(rows, plan["group_by"], plan["aggregate"])
	truncated = len(rows) >= plan["limit"]

	shown = table[:60]
	answer_payload: dict[str, Any] = {"question": query, "plan": plan, "row_count": len(rows), "truncated": truncated}
	if s.send_record_data or plan["aggregate"] or plan["group_by"]:
		answer_payload["rows"] = shown
	else:
		answer_payload["note"] = "Record-level data withheld by settings; only counts are shared."
	try:
		res = llm.chat(
			[{"role": "system", "content": prompts.get_prompt("query_answer")}, {"role": "user", "content": json.dumps(answer_payload, default=str, ensure_ascii=False)}],
			endpoint="query_answer", temperature=0.2, max_tokens=700,
		)
		answer = res["text"].strip()
	except llm.LLMError:
		answer = _("Found {0} rows in {1}.").format(len(rows), _(plan["doctype"]))

	insights.save_insight("Query", query[:300], answer, payload={"plan": plan, "rows": shown[:20]})
	return {
		"response": answer,
		"context_used": [plan["doctype"]],
		"data_sources": [{"doctype": plan["doctype"], "filters": plan["filters"], "rows": len(rows), "truncated": truncated,
			"route": f"/app/{frappe.scrub(plan['doctype']).replace('_', '-')}"}],
		"plan": plan,
		"table": shown,
		"status": "ok",
	}
