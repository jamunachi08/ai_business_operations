"""Executes AI Business Rules on any DocType.

Hooked on "*" but short-circuits through a cached set of DocTypes that have
active rules, so documents without rules pay only one Redis lookup.
"""

from __future__ import annotations

import frappe
from frappe import _

from ai_business_operations.ai import llm
from ai_business_operations.risk import engine as risk_engine
from ai_business_operations.risk import metrics
from ai_business_operations.risk.hooks import detect_transition
from ai_business_operations.rules import dsl

CACHE_KEY = "ai_business_operations:business_rules"
SKIP_DOCTYPES = {"AI Business Rule", "AI Rule Condition", "AI Request Log", "AI Risk Event", "AI Insight",
	"Version", "Comment", "Error Log", "Activity Log", "Access Log", "Scheduled Job Log", "Communication"}


def _all_rules() -> dict[str, list[dict]]:
	c = llm.cache()
	data = c.get_value(CACHE_KEY)
	if data is None:
		data = {}
		if frappe.db.table_exists("AI Business Rule"):
			for r in frappe.get_all(
				"AI Business Rule",
				filters={"is_active": 1, "expression_only": 0},
				fields=["name", "title", "reference_doctype", "rule_type", "workflow_state", "match", "message"],
			):
				r["conditions"] = frappe.get_all(
					"AI Rule Condition",
					filters={"parent": r["name"], "parenttype": "AI Business Rule"},
					fields=["fieldname", "operator", "value", "value_to"],
					order_by="idx asc",
				)
				data.setdefault(r["reference_doctype"], []).append(r)
		c.set_value(CACHE_KEY, data)
	return data


def clear_cache(*args, **kwargs):
	llm.cache().delete_value(CACHE_KEY)


def _fieldtypes(doctype: str) -> dict[str, str]:
	return {df.fieldname: df.fieldtype for df in frappe.get_meta(doctype).fields}


def _skip(doc) -> bool:
	return (
		doc.doctype in SKIP_DOCTYPES
		or frappe.flags.in_install
		or frappe.flags.in_migrate
		or frappe.flags.in_patch
		or frappe.flags.in_import
		or bool(doc.flags.get("ignore_alphax_rules"))
	)


def run(doc, rule_types: set[str], event: str, target_state: str | None = None):
	if _skip(doc):
		return
	rules = _all_rules().get(doc.doctype)
	if not rules:
		return
	doc.flags.alphax_metrics = {}
	getter = metrics.getter_for(doc)
	fts = _fieldtypes(doc.doctype)
	blocks: list[str] = []
	for rule in rules:
		if rule["rule_type"] not in rule_types:
			continue
		if rule["rule_type"] == "Workflow Gate":
			want = (rule.get("workflow_state") or "").strip().lower()
			if want and want != (target_state or "").strip().lower():
				continue
		triggered, _details = dsl.evaluate(rule["conditions"], getter, fts, rule.get("match") or "All")
		if not triggered:
			continue
		msg = _format(rule, doc)
		is_block = rule["rule_type"] != "Warn on Save"
		risk_engine.write_event(
			{
				"doctype": "AI Risk Event",
				"reference_doctype": doc.doctype,
				"reference_name": risk_engine._ref_name(doc),
				"business_rule": rule["name"],
				"event": event,
				"outcome": "Blocked" if is_block else "Warned",
				"message": msg[:500],
				"user": frappe.session.user,
				"company": doc.get("company"),
			},
			deferred=is_block,
		)
		if is_block:
			blocks.append(msg)
		else:
			frappe.msgprint(msg, indicator="orange", title=_("Business rule: {0}").format(rule["title"]), alert=True)
	if blocks:
		lines = "".join(f"<li>{frappe.utils.escape_html(m)}</li>" for m in blocks)
		frappe.throw(f"<ul>{lines}</ul>", title=_("Blocked by business rule"))


def _format(rule: dict, doc) -> str:
	msg = rule.get("message") or rule.get("title") or _("Business rule triggered")
	try:
		return msg.format(doc=doc, **{k: doc.get(k) for k in ("name", "customer", "supplier", "grand_total", "base_grand_total") if doc.get(k) is not None})
	except Exception:
		return msg


# ---------------------------------------------------------------- doc events
def on_validate(doc, method=None):
	if _skip(doc) or doc.doctype not in _all_rules():
		return
	run(doc, {"Block on Save", "Warn on Save"}, "Save")
	state = detect_transition(doc)
	if state and doc.flags.get("alphax_rule_transition") != state:
		doc.flags.alphax_rule_transition = state
		run(doc, {"Workflow Gate"}, "Workflow Transition", state)


def on_before_submit(doc, method=None):
	if _skip(doc) or doc.doctype not in _all_rules():
		return
	run(doc, {"Block on Submit"}, "Submit")


def on_before_update_after_submit(doc, method=None):
	if _skip(doc) or doc.doctype not in _all_rules():
		return
	state = detect_transition(doc)
	if state and doc.flags.get("alphax_rule_transition") != state:
		doc.flags.alphax_rule_transition = state
		run(doc, {"Workflow Gate"}, "Workflow Transition", state)
