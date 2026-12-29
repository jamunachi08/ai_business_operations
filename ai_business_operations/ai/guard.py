"""Access, rate and budget guard shared by every AI endpoint."""

from __future__ import annotations

import frappe
from frappe import _

from ai_business_operations.ai import llm

DEFAULT_ROLES = {"System Manager", "AI Operations Specialist"}


def allowed_roles(settings=None) -> set[str]:
	s = settings or llm.get_settings()
	roles = {r.role for r in (s.get("allowed_roles") or []) if r.role}
	return roles or DEFAULT_ROLES


def user_can_use_ai(user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	return bool(allowed_roles() & set(frappe.get_roles(user)))


def guard(endpoint: str, doctype: str | None = None, name: str | None = None, ptype: str = "read", cost: int = 1):
	"""Raise if the current user may not call ``endpoint``. Returns settings."""
	if frappe.session.user == "Guest":
		raise frappe.PermissionError(_("Login required."))
	s = llm.get_settings()
	if not s.get("enabled"):
		frappe.throw(_("AlphaX AI Operations is disabled in AI Operations Settings."), title=_("AI disabled"))
	if not user_can_use_ai():
		raise frappe.PermissionError(_("You do not have a role that may use AI features."))

	if doctype:
		if name:
			if not frappe.has_permission(doctype, ptype, doc=name):
				raise frappe.PermissionError(_("Not permitted to {0} {1} {2}").format(_(ptype), _(doctype), name))
		elif not frappe.has_permission(doctype, ptype):
			raise frappe.PermissionError(_("Not permitted to {0} {1}").format(_(ptype), _(doctype)))

	_rate_limit(endpoint, int(s.requests_per_minute or 0), cost)
	budget = int(s.daily_token_budget or 0)
	if budget and llm.tokens_spent_today() >= budget:
		frappe.throw(
			_("Your daily AI token budget ({0}) is used up. It resets at midnight.").format(budget),
			title=_("AI budget reached"),
		)
	return s


def _rate_limit(endpoint: str, per_minute: int, cost: int):
	if per_minute <= 0:
		return
	try:
		c = llm.cache()
		key = f"ai_business_operations:rl:{frappe.local.site}:{frappe.session.user}:{frappe.utils.now_datetime().strftime('%Y%m%d%H%M')}"
		count = c.incrby(key, cost)
		if count == cost:
			c.expire(key, 70)
	except Exception:
		return  # never block users because Redis hiccupped
	if count > per_minute:
		frappe.throw(
			_("Too many AI requests. Limit is {0} per minute.").format(per_minute),
			title=_("Slow down"),
			exc=frappe.RateLimitExceededError if hasattr(frappe, "RateLimitExceededError") else frappe.ValidationError,
		)


def parse_json_arg(value, default=None):
	"""Whitelisted args arrive as JSON strings from frappe.call."""
	if value is None or value == "":
		return default
	if isinstance(value, (dict, list)):
		return value
	try:
		return frappe.parse_json(value)
	except Exception:
		return default
