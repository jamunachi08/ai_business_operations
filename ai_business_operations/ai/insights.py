from __future__ import annotations

import json
from typing import Any

import frappe


def save_insight(
	insight_type: str,
	summary: str,
	content: str = "",
	payload: Any = None,
	reference: tuple[str, str] | None = None,
	company: str | None = None,
	sentiment: str | None = None,
	confidence: float | None = None,
	model: str | None = None,
) -> str | None:
	try:
		doc = frappe.get_doc(
			{
				"doctype": "AI Insight",
				"insight_type": insight_type,
				"summary": (summary or "")[:500],
				"content": content,
				"payload": json.dumps(payload, default=str, ensure_ascii=False, indent=1) if payload is not None else None,
				"reference_doctype": reference[0] if reference else None,
				"reference_name": reference[1] if reference else None,
				"company": company,
				"sentiment": sentiment if sentiment in ("Bullish", "Neutral", "Bearish") else None,
				"confidence": round(confidence * 100, 1) if confidence is not None else None,
				"generated_by": frappe.session.user,
				"model": model,
			}
		)
		doc.insert(ignore_permissions=True)
		return doc.name
	except Exception:
		frappe.log_error(title="AlphaX AI: saving insight failed")
		return None


def latest_insight(reference_doctype: str | None = None, reference_name: str | None = None, insight_type: str | None = None):
	filters: dict[str, Any] = {}
	if reference_doctype:
		filters["reference_doctype"] = reference_doctype
	if reference_name:
		filters["reference_name"] = reference_name
	if insight_type:
		filters["insight_type"] = insight_type
	rows = frappe.get_all(
		"AI Insight",
		filters=filters,
		fields=["name", "insight_type", "summary", "content", "sentiment", "confidence", "creation", "model"],
		order_by="creation desc",
		limit=1,
	)
	return rows[0] if rows else None


def markdown_list(items: list[str]) -> str:
	return "\n".join(f"- {i}" for i in items if i)
