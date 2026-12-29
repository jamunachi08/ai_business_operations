"""Idempotent installer: roles, settings defaults, custom fields, optional workflow template."""

from __future__ import annotations

import frappe
from frappe import _

ROLES = [
	("AI Operations Specialist", "Uses AlphaX AI features and maintains rules, limits and prompts."),
	("AI Risk Approver", "May proceed past blocking AI risk limits (logged as Overridden)."),
]
AI_FIELD_DOCTYPES = ["Sales Order", "Quotation", "Opportunity", "Sales Invoice", "Purchase Order"]
SENTIMENT_DOCTYPES = {"Sales Order", "Quotation", "Opportunity"}
AI_FIELDNAMES = ["alphax_ai_section", "ai_risk_score", "ai_risk_notes", "alphax_ai_col", "ai_deal_sentiment", "ai_last_analyzed"]
FIELD_READ_ROLES = ["System Manager", "AI Operations Specialist", "AI Risk Approver", "Sales Manager", "Accounts Manager"]


def after_install():
	ensure_roles()
	ensure_settings()
	ensure_custom_fields()
	frappe.db.commit()


def after_migrate():
	ensure_roles()
	ensure_settings()
	ensure_custom_fields()
	_clear_caches()


def before_uninstall():
	from frappe.custom.doctype.custom_field.custom_field import delete_custom_fields

	try:
		delete_custom_fields({dt: AI_FIELDNAMES for dt in AI_FIELD_DOCTYPES})
	except Exception:
		frappe.log_error(title="AlphaX AI: uninstall cleanup failed")


def _clear_caches():
	try:
		from ai_business_operations.ai.prompts import clear_prompt_cache
		from ai_business_operations.risk.engine import clear_cache as clear_limits
		from ai_business_operations.rules.runner import clear_cache as clear_rules

		clear_limits()
		clear_rules()
		clear_prompt_cache()
	except Exception:
		pass


def ensure_roles():
	for role, desc in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1, "description": desc}).insert(ignore_permissions=True)


def ensure_settings():
	s = frappe.get_single("AI Operations Settings")
	changed = False
	if not s.get("allowed_roles"):
		for r in ("System Manager", "AI Operations Specialist"):
			s.append("allowed_roles", {"role": r})
		changed = True
	defaults = {
		"provider": "OpenAI Compatible", "base_url": "https://api.openai.com/v1", "model_fast": "gpt-4o-mini", "model_smart": "gpt-4o",
		"max_tokens": 1500, "timeout_seconds": 60, "max_retries": 2, "response_language": "User Language",
		"requests_per_minute": 20, "daily_token_budget": 200000, "cache_ttl_seconds": 900, "log_retention_days": 90,
		"risk_enforcement": "Enforce", "risk_override_role": "AI Risk Approver", "query_row_limit": 500, "dashboard_refresh_minutes": 5,
	}
	for k, v in defaults.items():
		if s.get(k) in (None, ""):
			s.set(k, v)
			changed = True
	if s.get("temperature") is None:
		s.temperature = 0.3
		changed = True
	if changed or s.is_new():
		if s.get("enabled") is None:
			s.enabled = 1
		for f in ("enable_sidebar", "enable_multi_window_sync", "send_record_data"):
			if s.get(f) is None:
				s.set(f, 1)
		s.flags.ignore_mandatory = True
		s.save(ignore_permissions=True)


def ensure_custom_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	spec = {}
	for dt in AI_FIELD_DOCTYPES:
		if not frappe.db.exists("DocType", dt):
			continue
		existing = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": "alphax_ai_section"}, "insert_after")
		insert_after = existing or _last_field(dt)
		permlevel = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": "ai_risk_score"}, "permlevel") or 0
		fields = [
			dict(fieldname="alphax_ai_section", label="AlphaX AI Insights", fieldtype="Section Break", insert_after=insert_after, collapsible=1, permlevel=permlevel),
			dict(fieldname="ai_risk_score", label="AI Risk Score", fieldtype="Float", precision="1", read_only=1, no_copy=1, insert_after="alphax_ai_section",
				permlevel=permlevel, in_standard_filter=1, description="0-100: highest utilisation of any applicable AI Risk Limit"),
			dict(fieldname="ai_risk_notes", label="AI Risk Notes", fieldtype="Small Text", read_only=1, no_copy=1, insert_after="ai_risk_score", permlevel=permlevel),
			dict(fieldname="alphax_ai_col", fieldtype="Column Break", insert_after="ai_risk_notes", permlevel=permlevel),
		]
		after = "alphax_ai_col"
		if dt in SENTIMENT_DOCTYPES:
			fields.append(dict(fieldname="ai_deal_sentiment", label="AI Deal Sentiment", fieldtype="Data", read_only=1, no_copy=1, insert_after=after,
				permlevel=permlevel, in_standard_filter=1))
			after = "ai_deal_sentiment"
		fields.append(dict(fieldname="ai_last_analyzed", label="AI Last Analyzed", fieldtype="Datetime", read_only=1, no_copy=1, insert_after=after, permlevel=permlevel))
		spec[dt] = fields
	if spec:
		create_custom_fields(spec, ignore_validate=True, update=True)


def _last_field(dt: str) -> str:
	meta = frappe.get_meta(dt)
	ignore = set(AI_FIELDNAMES)
	fields = [df.fieldname for df in meta.fields if df.fieldname not in ignore]
	return fields[-1] if fields else "name"


def restrict_ai_fields() -> dict:
	"""Opt-in: move AI fields to permlevel 1 and grant read on level 1 to AI-relevant roles."""
	from frappe.permissions import add_permission

	done = []
	for dt in AI_FIELD_DOCTYPES:
		if not frappe.db.exists("DocType", dt):
			continue
		for fn in AI_FIELDNAMES:
			name = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": fn})
			if name:
				frappe.db.set_value("Custom Field", name, "permlevel", 1)
		for role in FIELD_READ_ROLES:
			if not frappe.db.exists("Role", role):
				continue
			if not frappe.db.exists("Custom DocPerm", {"parent": dt, "role": role, "permlevel": 1}):
				add_permission(dt, role, 1)
			frappe.db.set_value("Custom DocPerm", {"parent": dt, "role": role, "permlevel": 1}, "read", 1)
		frappe.clear_cache(doctype=dt)
		done.append(dt)
	return {"message": _("AI fields restricted on: {0}").format(", ".join(done))}


def install_quotation_workflow() -> dict:
	"""Creates an INACTIVE workflow so existing documents are untouched until an admin activates it."""
	name = "AlphaX Quotation Approval"
	if frappe.db.exists("Workflow", name):
		return {"message": _("Workflow {0} already exists.").format(name)}
	states = [("Draft", 0, "Sales User", "Primary"), ("Under Review", 0, "Sales Manager", "Warning"), ("Approved", 1, "Sales Manager", "Success"), ("Rejected", 0, "Sales Manager", "Danger")]
	actions = ["Submit for Review", "Approve", "Reject", "Revise"]
	for st, _ds, _role, style in states:
		if not frappe.db.exists("Workflow State", st):
			frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": st, "style": style}).insert(ignore_permissions=True)
	for a in actions:
		if not frappe.db.exists("Workflow Action Master", a):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": a}).insert(ignore_permissions=True)
	wf = frappe.get_doc({
		"doctype": "Workflow",
		"workflow_name": name,
		"document_type": "Quotation",
		"is_active": 0,
		"send_email_alert": 0,
		"workflow_state_field": "workflow_state",
		"states": [{"state": st, "doc_status": str(ds), "allow_edit": role} for st, ds, role, _s in states],
		"transitions": [
			{"state": "Draft", "action": "Submit for Review", "next_state": "Under Review", "allowed": "Sales User", "allow_self_approval": 1},
			{"state": "Under Review", "action": "Approve", "next_state": "Approved", "allowed": "Sales Manager", "allow_self_approval": 0},
			{"state": "Under Review", "action": "Reject", "next_state": "Rejected", "allowed": "Sales Manager", "allow_self_approval": 1},
			{"state": "Rejected", "action": "Revise", "next_state": "Draft", "allowed": "Sales User", "allow_self_approval": 1},
		],
	})
	wf.insert(ignore_permissions=True)
	return {"message": _("Created inactive workflow {0}. Add AI Risk Limits with 'Enforce On = Workflow Transition' and target state 'Approved', then activate it.").format(name)}
