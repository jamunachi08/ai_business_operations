"""Risk middleware: evaluates AI Risk Limits on save, submit and workflow transitions.

Layering (adapted from portfolio risk controls):
  1. Position limits      -> per-document / per-customer quotas (AI Risk Limit)
  2. Circuit breakers     -> role-scoped daily totals and concentration caps
  3. State gates          -> limits bound to a target workflow state
Outcome per breach: Block (throw), Warn (message), Overridden (user holds override role).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import frappe
from frappe import _
from frappe.utils import flt, fmt_money

from ai_business_operations.ai import llm
from ai_business_operations.risk import metrics

LIMIT_METRIC = {
	"Max Document Amount": ("@document_amount", "max"),
	"Max Customer Outstanding": ("@customer_outstanding", "max"),
	"Max Credit Utilization %": ("@credit_utilization_pct", "max"),
	"Max Customer Concentration %": ("@customer_concentration_pct", "max"),
	"Min Gross Margin %": ("@gross_margin_pct", "min"),
	"Max Discount %": ("@max_item_discount_pct", "max"),
	"Max Daily Total per User": ("@daily_total_for_user", "max"),
}
PERCENT_LIMITS = {k for k in LIMIT_METRIC if k.endswith("%")}
CUSTOMER_LIMITS = {"Max Customer Outstanding", "Max Credit Utilization %", "Max Customer Concentration %"}
CACHE_KEY = "ai_business_operations:risk_limits"


@dataclass
class RiskResult:
	limit: str
	limit_name: str
	limit_type: str
	action: str
	measured: float | None
	threshold: float
	breached: bool
	utilisation: float
	message: str = ""
	override_role: str | None = None
	extra: dict[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------------ cache
def limits_for(doctype: str) -> list[dict]:
	c = llm.cache()
	cached = c.hget(CACHE_KEY, doctype)
	if cached is None:
		cached = frappe.get_all(
			"AI Risk Limit",
			filters={"is_active": 1, "applies_to": doctype},
			fields=["name", "limit_name", "company", "limit_type", "threshold", "action", "enforce_on",
				"workflow_state", "applies_to_role", "override_role", "message"],
		)
		c.hset(CACHE_KEY, doctype, cached)
	return cached


def clear_cache(*args, **kwargs):
	llm.cache().delete_value(CACHE_KEY)


# ------------------------------------------------------------------ evaluation
def _applies(limit: dict, doc, event: str, target_state: str | None, roles: set[str]) -> bool:
	if limit.get("company") and doc.get("company") and limit["company"] != doc.company:
		return False
	if limit.get("applies_to_role") and limit["applies_to_role"] not in roles:
		return False
	on = limit.get("enforce_on") or "Submit"
	if event == "Save":
		return on in ("Save", "Save and Submit")
	if event == "Submit":
		return on in ("Submit", "Save and Submit")
	if event == "Workflow Transition":
		if on != "Workflow Transition":
			return False
		want = (limit.get("workflow_state") or "").strip()
		return not want or (target_state or "").strip().lower() == want.lower()
	return False


def evaluate(doc, event: str, target_state: str | None = None) -> list[RiskResult]:
	doc.flags.alphax_metrics = {}
	roles = set(frappe.get_roles())
	out: list[RiskResult] = []
	for lim in limits_for(doc.doctype):
		if not _applies(lim, doc, event, target_state, roles):
			continue
		metric_key, kind = LIMIT_METRIC.get(lim["limit_type"], (None, None))
		if not metric_key:
			continue
		measured = metrics.get_metric(doc, metric_key)
		threshold = flt(lim["threshold"])
		if measured is None:
			continue
		if kind == "max":
			breached = measured > threshold
			util = (measured / threshold) if threshold else (2.0 if measured > 0 else 0.0)
		else:
			breached = measured < threshold
			util = (threshold / measured) if measured > 0 else 2.0
		out.append(
			RiskResult(
				limit=lim["name"],
				limit_name=lim["limit_name"],
				limit_type=lim["limit_type"],
				action=lim["action"] or "Block",
				measured=measured,
				threshold=threshold,
				breached=breached,
				utilisation=max(0.0, util),
				message=_render_message(lim, doc, measured, threshold),
				override_role=lim.get("override_role"),
			)
		)
	return out


def _fmt(limit_type: str, value: float, doc) -> str:
	if limit_type in PERCENT_LIMITS:
		return f"{flt(value, 2)}%"
	cur = frappe.get_cached_value("Company", doc.get("company"), "default_currency") if doc.get("company") else None
	return fmt_money(value, currency=cur)


def _render_message(lim: dict, doc, measured: float, threshold: float) -> str:
	m, t = _fmt(lim["limit_type"], measured, doc), _fmt(lim["limit_type"], threshold, doc)
	if lim.get("message"):
		try:
			return lim["message"].format(measured=m, threshold=t, doc=doc)
		except Exception:
			return lim["message"]
	kind = LIMIT_METRIC[lim["limit_type"]][1]
	rel = _("above") if kind == "max" else _("below")
	return _("{0}: {1} is {2} the limit of {3}.").format(_(lim["limit_name"]), m, rel, t)


def risk_score(results: list[RiskResult]) -> float:
	if not results:
		return 0.0
	return round(min(100.0, max(r.utilisation for r in results) * 100), 1)


# ------------------------------------------------------------------ enforcement
def enforce(doc, event: str, target_state: str | None = None, write_score: bool = True) -> list[RiskResult]:
	s = llm.get_settings()
	mode = s.get("risk_enforcement") or "Enforce"
	if mode == "Disabled" or doc.flags.get("ignore_alphax_risk"):
		return []
	results = evaluate(doc, event, target_state)
	if write_score and getattr(doc, "_action", None) != "update_after_submit":
		_write_score(doc, results)

	breaches = [r for r in results if r.breached]
	if not breaches:
		return results

	roles = set(frappe.get_roles())
	default_override = s.get("risk_override_role") or "AI Risk Approver"
	blocks: list[RiskResult] = []
	for r in breaches:
		override = r.override_role or default_override
		if r.action == "Block" and mode == "Enforce":
			if override in roles:
				_log_event(doc, r, event, "Overridden")
				frappe.msgprint(
					_("{0} — allowed because you hold the {1} role.").format(r.message, _(override)),
					indicator="orange",
					title=_("Risk limit overridden"),
					alert=True,
				)
			else:
				blocks.append(r)
		else:
			_log_event(doc, r, event, "Warned")
			frappe.msgprint(r.message, indicator="orange", title=_("Risk warning"), alert=True)

	if blocks:
		for r in blocks:
			_log_event(doc, r, event, "Blocked", deferred=True)
		lines = "".join(f"<li>{frappe.utils.escape_html(r.message)}</li>" for r in blocks)
		frappe.throw(
			_("This {0} breaches risk limits:").format(_(doc.doctype)) + f"<ul>{lines}</ul>"
			+ _("Ask a user with the {0} role to proceed, or adjust the document.").format(_(default_override)),
			title=_("Risk limit breached"),
		)
	return results


def _write_score(doc, results: list[RiskResult]):
	if doc.meta.has_field("ai_risk_score"):
		doc.ai_risk_score = risk_score(results)
	if doc.meta.has_field("ai_risk_notes"):
		notes = [r.message for r in results if r.breached or r.utilisation >= 0.8]
		doc.ai_risk_notes = "\n".join(notes)[:1000] or None


def _log_event(doc, r: RiskResult, event: str, outcome: str, deferred: bool = False):
	payload = {
		"doctype": "AI Risk Event",
		"reference_doctype": doc.doctype,
		"reference_name": _ref_name(doc),
		"risk_limit": r.limit,
		"event": event,
		"outcome": outcome,
		"measured_value": flt(r.measured),
		"threshold": r.threshold,
		"message": r.message[:500],
		"user": frappe.session.user,
		"company": doc.get("company"),
	}
	write_event(payload, deferred)


def _ref_name(doc) -> str | None:
	"""Name is assigned before validate on insert, so new documents can be referenced too."""
	name = doc.get("name")
	return None if not name or str(name).startswith("new-") else name


def write_event(payload: dict, deferred: bool = False):
	"""Blocked events are written from a background job so the record survives the rollback."""
	if deferred and not frappe.flags.in_test:
		frappe.enqueue("ai_business_operations.risk.engine.insert_event", queue="short", payload=payload, enqueue_after_commit=False)
	else:
		insert_event(payload)


def insert_event(payload: dict):
	try:
		doc = frappe.get_doc(payload)
		doc.flags.ignore_links = True  # a blocked new document was never saved
		doc.insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="AlphaX AI: risk event log failed")


@frappe.whitelist()
def dry_run(doctype: str, name: str) -> dict:
	"""Evaluate all limits for a saved document without enforcing (used by the sidebar)."""
	from ai_business_operations.ai.guard import guard

	guard("risk_dry_run", doctype, name)
	doc = frappe.get_doc(doctype, name)
	rows = []
	for event in ("Save", "Submit", "Workflow Transition"):
		for r in evaluate(doc, event):
			rows.append({
				"event": event, "limit": r.limit_name, "limit_type": r.limit_type, "action": r.action,
				"measured": r.measured, "threshold": r.threshold, "breached": r.breached,
				"utilisation_pct": round(r.utilisation * 100, 1), "message": r.message,
			})
	seen, unique = set(), []
	for row in rows:
		k = (row["limit"], row["event"])
		if k not in seen:
			seen.add(k)
			unique.append(row)
	return {"results": unique, "score": round(min(100.0, max([r["utilisation_pct"] for r in unique] or [0])), 1)}
