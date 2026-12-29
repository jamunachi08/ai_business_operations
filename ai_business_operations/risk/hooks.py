"""Doc-event entry points wired in hooks.py.

Frappe event mapping for the spec's validation hooks:
  spec "on_update"   -> ``validate``          (runs before the write, can block)
  spec "on_submit"   -> ``before_submit``     (``on_submit`` runs after the write)
  spec "on_triggers" -> workflow transition gate. Frappe has no transition hook;
                        ``apply_workflow`` sets the state field and then calls
                        save()/submit(), so the gate detects the state change in
                        ``validate`` (draft documents) and in
                        ``before_update_after_submit`` (submitted documents).
"""

from __future__ import annotations

import frappe

from ai_business_operations.risk import engine


def _workflow_field(doc) -> str | None:
	try:
		from frappe.model.workflow import get_workflow_name

		wf = get_workflow_name(doc.doctype)
		if not wf:
			return None
		return frappe.get_cached_value("Workflow", wf, "workflow_state_field") or "workflow_state"
	except Exception:
		return None


def detect_transition(doc) -> str | None:
	"""Return the new workflow state if it changed in this save, else None."""
	field = _workflow_field(doc)
	if not field or not doc.meta.has_field(field):
		return None
	before = doc.get_doc_before_save()
	new = doc.get(field)
	if before is not None and before.get(field) != new and new:
		return new
	return None


def on_validate(doc, method=None):
	if frappe.flags.in_install or frappe.flags.in_migrate or frappe.flags.in_patch or frappe.flags.in_import:
		return
	engine.enforce(doc, "Save")
	state = detect_transition(doc)
	if state and doc.flags.get("alphax_risk_transition") != state:
		doc.flags.alphax_risk_transition = state
		engine.enforce(doc, "Workflow Transition", state)


def on_before_submit(doc, method=None):
	if frappe.flags.in_install or frappe.flags.in_migrate:
		return
	engine.enforce(doc, "Submit")


def on_before_update_after_submit(doc, method=None):
	if frappe.flags.in_install or frappe.flags.in_migrate:
		return
	state = detect_transition(doc)
	if state and doc.flags.get("alphax_risk_transition") != state:
		doc.flags.alphax_risk_transition = state
		# submitted document: AI fields are not allow-on-submit, so do not touch them here
		engine.enforce(doc, "Workflow Transition", state, write_score=False)
