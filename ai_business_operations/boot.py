"""Adds a small flag to the boot payload so the desk bundle can skip work for non-AI users."""

from __future__ import annotations

import frappe


def boot_session(bootinfo):
	try:
		from ai_business_operations.ai.guard import user_can_use_ai

		s = frappe.get_cached_doc("AI Operations Settings")
		bootinfo.alphax_ai = {
			"enabled": bool(s.enabled and s.enable_sidebar and user_can_use_ai()),
			"sync": bool(s.enable_multi_window_sync),
		}
	except Exception:
		bootinfo.alphax_ai = {"enabled": False, "sync": False}
