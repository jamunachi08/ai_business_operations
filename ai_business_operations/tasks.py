"""Scheduled jobs."""

from __future__ import annotations

import frappe
from frappe.utils import add_days, nowdate


def purge_old_logs():
	days = int(frappe.db.get_single_value("AI Operations Settings", "log_retention_days") or 0)
	if days <= 0:
		return
	cutoff = add_days(nowdate(), -days)
	for dt in ("AI Request Log", "AI Risk Event"):
		frappe.db.delete(dt, {"creation": ["<", cutoff]})
	# insights are kept 4x longer: they are the audit trail of AI advice
	frappe.db.delete("AI Insight", {"creation": ["<", add_days(nowdate(), -days * 4)]})
	frappe.db.commit()
