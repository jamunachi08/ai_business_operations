"""Endpoint 4 — Rule builder: natural language -> validated AlphaX rule.

POST ai_business_operations.api.rule_builder.generate_rule   {description, reference_doctype}
POST ai_business_operations.api.rule_builder.preview         {reference_doctype, conditions, match}
POST ai_business_operations.api.rule_builder.test_rule       {reference_doctype, conditions, match, docname}
POST ai_business_operations.api.rule_builder.save_rule       {rule}
GET  ai_business_operations.api.rule_builder.get_field_catalog {reference_doctype}

The model never writes executable code. Its output is parsed into the rule
data model, every field is checked against DocType metadata, and the offline
heuristic parser is used as a fallback.
"""

from __future__ import annotations

import json
from typing import Any

import frappe
from frappe import _
from frappe.utils import cint

from ai_business_operations.ai import llm, prompts
from ai_business_operations.ai.guard import guard, parse_json_arg
from ai_business_operations.ai.jsonx import as_str_list, clamp01
from ai_business_operations.risk import metrics
from ai_business_operations.rules import dsl

SKIP_TYPES = {"Section Break", "Column Break", "Tab Break", "HTML", "Button", "Image", "Fold", "Heading", "Table",
	"Table MultiSelect", "Attach", "Attach Image", "Signature", "Geolocation", "Password", "Code", "JSON"}


def fields_meta(doctype: str) -> dict[str, dict[str, Any]]:
	meta = frappe.get_meta(doctype)
	out: dict[str, dict[str, Any]] = {}
	for df in meta.fields:
		if df.fieldtype in SKIP_TYPES or not df.fieldname:
			continue
		out[df.fieldname] = {"fieldtype": df.fieldtype, "label": df.label or df.fieldname, "options": df.options if df.fieldtype in ("Select", "Link") else None}
	for f in ("name", "owner", "docstatus", "creation", "modified"):
		out.setdefault(f, {"fieldtype": "Int" if f == "docstatus" else "Datetime" if f in ("creation", "modified") else "Data", "label": f.title(), "options": None})
	if meta.has_field("workflow_state") or frappe.db.has_column(doctype, "workflow_state"):
		out.setdefault("workflow_state", {"fieldtype": "Data", "label": "Workflow State", "options": None})
	return out


def _check_doctype(reference_doctype: str):
	if not reference_doctype or not frappe.db.exists("DocType", reference_doctype):
		frappe.throw(_("Choose a valid DocType."))
	if cint(frappe.get_cached_value("DocType", reference_doctype, "istable")) or cint(frappe.get_cached_value("DocType", reference_doctype, "issingle")):
		frappe.throw(_("Rules apply to regular DocTypes, not child tables or single settings."))


@frappe.whitelist()
def get_field_catalog(reference_doctype: str) -> dict[str, Any]:
	guard("rule_builder", reference_doctype)
	_check_doctype(reference_doctype)
	fm = fields_meta(reference_doctype)
	fields = [{"fieldname": k, **v} for k, v in fm.items()]
	virtual = [{"fieldname": k, "label": _(v[0]), "fieldtype": v[1], "description": _(v[2])} for k, v in dsl.VIRTUAL_FIELDS.items()]
	return {"fields": fields, "virtual": virtual, "operators": dsl.OPERATORS, "rule_types": dsl.RULE_TYPES, "workflow_states": _workflow_states(reference_doctype)}


def _workflow_states(doctype: str) -> list[str]:
	from frappe.model.workflow import get_workflow_name

	wf = get_workflow_name(doctype)
	if not wf:
		return []
	return [r.state for r in frappe.get_all("Workflow Document State", filters={"parent": wf}, fields=["state"], order_by="idx")]


@frappe.whitelist()
def generate_rule(description: str, reference_doctype: str, target_docname: str | None = None) -> dict[str, Any]:
	guard("rule_builder", reference_doctype)
	_check_doctype(reference_doctype)
	description = (description or "").strip()
	if len(description) < 5:
		frappe.throw(_("Describe the rule in a sentence."))
	fm = fields_meta(reference_doctype)
	heuristic = dsl.heuristic_parse(description, fm)

	proposal = heuristic
	if llm.is_configured():
		catalogue = [{"fieldname": k, "label": v["label"], "type": v["fieldtype"], **({"options": v["options"]} if v["fieldtype"] == "Select" and v["options"] else {})} for k, v in fm.items()]
		catalogue += [{"fieldname": k, "label": v[0], "type": v[1], "virtual": True} for k, v in dsl.VIRTUAL_FIELDS.items()]
		user = json.dumps({"doctype": reference_doctype, "rule": description, "field_catalogue": catalogue,
			"workflow_states": _workflow_states(reference_doctype)}, ensure_ascii=False)
		try:
			data, res = llm.chat_json(
				[{"role": "system", "content": prompts.get_prompt("rule_builder")}, {"role": "user", "content": user}],
				endpoint="rule_builder", tier="smart", temperature=0.1, max_tokens=900,
			)
			clean, warnings = dsl.validate_conditions(data.get("conditions") or [], fm)
			rule_type = data.get("rule_type") if data.get("rule_type") in dsl.RULE_TYPES else heuristic["rule_type"]
			proposal = {
				"title": str(data.get("title") or description)[:120],
				"rule_type": rule_type,
				"match": "Any" if str(data.get("match")).lower() == "any" else "All",
				"workflow_state": str(data.get("workflow_state") or "")[:140],
				"conditions": clean or heuristic["conditions"],
				"message": str(data.get("message") or description)[:500],
				"confidence": clamp01(data.get("confidence"), 0.7) if clean else heuristic["confidence"],
				"expression_only": bool(data.get("expression_only")) or heuristic["expression_only"],
				"assumptions": as_str_list(data.get("assumptions"), 5),
				"warnings": warnings + ([] if clean else [_("Model output had no valid conditions; used the offline parser.")]),
				"source": "llm" if clean else "heuristic",
				"model": res["model"],
			}
		except llm.LLMError as e:
			proposal = {**heuristic, "warnings": heuristic["warnings"] + [_("Model unavailable: {0}").format(str(e)[:120])]}

	proposal["reference_doctype"] = reference_doctype
	proposal["natural_language"] = description
	proposal.update(_render(reference_doctype, proposal["conditions"], proposal["match"]))
	if target_docname:
		proposal["test"] = _test(reference_doctype, proposal["conditions"], proposal["match"], target_docname)
	return proposal


def _render(doctype: str, conditions: list[dict], match: str) -> dict[str, Any]:
	fts = {k: v["fieldtype"] for k, v in fields_meta(doctype).items()}
	expr, portable = dsl.render_expression(conditions, fts, match)
	return {"workflow_expression": expr, "portable": portable, "validation_formula": expr if portable else "", "generated_rule": expr}


@frappe.whitelist()
def preview(reference_doctype: str, conditions: Any, match: str = "All") -> dict[str, Any]:
	guard("rule_builder", reference_doctype, cost=0)
	_check_doctype(reference_doctype)
	clean, warnings = dsl.validate_conditions(parse_json_arg(conditions, []), fields_meta(reference_doctype))
	return {"conditions": clean, "warnings": warnings, **_render(reference_doctype, clean, match)}


def _test(doctype: str, conditions: list[dict], match: str, docname: str) -> dict[str, Any]:
	if not frappe.has_permission(doctype, "read", doc=docname):
		raise frappe.PermissionError
	doc = frappe.get_doc(doctype, docname)
	fts = {k: v["fieldtype"] for k, v in fields_meta(doctype).items()}
	triggered, details = dsl.evaluate(conditions, metrics.getter_for(doc), fts, match)
	return {"docname": docname, "triggered": triggered, "details": details}


@frappe.whitelist()
def test_rule(reference_doctype: str, conditions: Any, docname: str, match: str = "All") -> dict[str, Any]:
	guard("rule_builder", reference_doctype, docname, cost=0)
	clean, warnings = dsl.validate_conditions(parse_json_arg(conditions, []), fields_meta(reference_doctype))
	return {**_test(reference_doctype, clean, match, docname), "warnings": warnings}


@frappe.whitelist()
def save_rule(rule: Any) -> dict[str, Any]:
	r = parse_json_arg(rule, {})
	doctype = r.get("reference_doctype")
	guard("rule_builder", doctype)
	if not frappe.has_permission("AI Business Rule", "create" if not r.get("name") else "write"):
		raise frappe.PermissionError(_("Not permitted to save AI Business Rules."))
	_check_doctype(doctype)
	clean, warnings = dsl.validate_conditions(r.get("conditions") or [], fields_meta(doctype))
	if not clean:
		frappe.throw(_("The rule needs at least one valid condition."))
	values = {
		"title": (r.get("title") or r.get("natural_language") or "Rule")[:140],
		"reference_doctype": doctype,
		"rule_type": r.get("rule_type") if r.get("rule_type") in dsl.RULE_TYPES else "Warn on Save",
		"workflow_state": r.get("workflow_state") or None,
		"match": "Any" if str(r.get("match")).lower() == "any" else "All",
		"natural_language": r.get("natural_language"),
		"message": r.get("message") or r.get("title"),
		"generated_by_ai": 1 if r.get("source") == "llm" else 0,
		"ai_confidence": round(clamp01(r.get("confidence"), 0) * 100, 1),
		"expression_only": 1 if r.get("expression_only") else 0,
		"is_active": cint(r.get("is_active", 1)),
	}
	if r.get("name") and frappe.db.exists("AI Business Rule", r["name"]):
		doc = frappe.get_doc("AI Business Rule", r["name"])
		doc.update(values)
		doc.set("conditions", [])
	else:
		doc = frappe.new_doc("AI Business Rule")
		doc.update(values)
	for c in clean:
		doc.append("conditions", c)
	doc.save()
	return {"name": doc.name, "warnings": warnings, "generated_expression": doc.generated_expression}
