"""Endpoint 2 — Cross-module co-movement.

Computes weekly series for operational metrics (sales, collections, purchases,
leads, work orders, leave...), finds pairs that move together (Pearson r with
0-4 week lag) and asks the model to explain them in light of an optional
business event. Statistics are computed locally; the model only explains.

POST /api/method/ai_business_operations.api.co_movement.analyze
     {event?, metrics?: [keys], weeks?: 8..104, company?, min_abs_r?: 0..1}
"""

from __future__ import annotations

import json
from itertools import combinations
from typing import Any

import frappe
from frappe import _
from frappe.utils import cint, flt

from ai_business_operations.ai import context, insights, llm, prompts
from ai_business_operations.ai.guard import guard, parse_json_arg
from ai_business_operations.ai.jsonx import clamp01
from ai_business_operations.analytics import stats


@frappe.whitelist()
def list_metrics() -> list[dict]:
	guard("co_movement")
	return [{"key": k, "label": _(v["label"]), "available": context.has_doctype(v["doctype"])} for k, v in context.SERIES.items()]


@frappe.whitelist()
def analyze(event: str | None = None, metrics: Any = None, weeks: int | str = 26, company: str | None = None, min_abs_r: float | str = 0.35) -> dict[str, Any]:
	guard("co_movement")
	company = context.default_company(company)
	weeks = max(8, min(104, cint(weeks) or 26))
	threshold = max(0.0, min(1.0, flt(min_abs_r) or 0.35))
	keys = parse_json_arg(metrics) or list(context.SERIES)
	keys = [k for k in keys if k in context.SERIES]

	series: dict[str, list[float]] = {}
	start = None
	for k in keys:
		got = context.weekly_series(k, company, weeks)
		if not got:
			continue
		values, start = got
		if sum(1 for v in values if v) >= 4:  # need some signal
			series[k] = values

	pairs = []
	for a, b in combinations(series, 2):
		r, lag = stats.lagged_correlation(series[a], series[b], max_lag=4, min_points=8)
		r_rev, lag_rev = stats.lagged_correlation(series[b], series[a], max_lag=4, min_points=8)
		leader, follower = a, b
		if r_rev is not None and (r is None or abs(r_rev) > abs(r)):
			r, lag, leader, follower = r_rev, lag_rev, b, a
		if r is None or abs(r) < threshold:
			continue
		pairs.append({
			"id": f"{leader}|{follower}",
			"metric_a": leader,
			"metric_b": follower,
			"label_a": _(context.SERIES[leader]["label"]),
			"label_b": _(context.SERIES[follower]["label"]),
			"correlation": round(r, 3),
			"lag_weeks": lag,
			"direction": "same" if r > 0 else "opposite",
			"confidence": round(min(1.0, abs(r) * (1 - 0.05 * lag)), 2),
			"reasoning": _fallback_reason(leader, follower, r, lag),
			"event_related": None,
		})
	pairs.sort(key=lambda p: abs(p["correlation"]), reverse=True)
	pairs = pairs[:8]

	source, summary, model = "statistics", "", None
	if pairs and llm.is_configured():
		try:
			payload = {"event": event or None, "weeks": weeks, "pairs": [{k: p[k] for k in ("id", "label_a", "label_b", "correlation", "lag_weeks", "direction")} for p in pairs]}
			data, res = llm.chat_json(
				[{"role": "system", "content": prompts.get_prompt("co_movement")}, {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
				endpoint="co_movement", temperature=0.2, max_tokens=900,
			)
			by_id = {str(x.get("id")): x for x in (data.get("pairs") or []) if isinstance(x, dict)}
			for p in pairs:
				x = by_id.get(p["id"])
				if x:
					p["reasoning"] = str(x.get("reasoning") or p["reasoning"])[:300]
					p["confidence"] = round(min(p["confidence"], clamp01(x.get("confidence"), p["confidence"])) if x.get("confidence") is not None else p["confidence"], 2)
					p["event_related"] = bool(x.get("event_related")) if event else None
			summary = str(data.get("summary") or "")[:600]
			source, model = "llm", res["model"]
		except llm.LLMError as e:
			summary = _("Model unavailable ({0}); showing statistics only.").format(str(e)[:120])

	if not summary:
		summary = _("{0} metric pairs moved together over the last {1} weeks.").format(len(pairs), weeks) if pairs else _("No strong co-movements found over the last {0} weeks.").format(weeks)

	result = {
		"co_movements": pairs,
		"summary": summary,
		"series": {k: {"label": _(context.SERIES[k]["label"]), "values": v} for k, v in series.items()},
		"week_start": str(start) if start else None,
		"weeks": weeks,
		"event": event,
		"source": source,
		"note": _("Correlation shows metrics moving together; it does not prove one causes the other."),
	}
	insights.save_insight("Co-Movement", summary, insights.markdown_list([f"{p['label_a']} ↔ {p['label_b']}: r={p['correlation']} (lag {p['lag_weeks']}w) — {p['reasoning']}" for p in pairs]), payload={"pairs": pairs, "event": event}, company=company, model=model)
	return result


def _fallback_reason(a: str, b: str, r: float, lag: int) -> str:
	la, lb = _(context.SERIES[a]["label"]), _(context.SERIES[b]["label"])
	rel = _("rise and fall together") if r > 0 else _("move in opposite directions")
	if lag:
		return _("{0} and {1} {2}; {1} follows about {3} week(s) later.").format(la, lb, rel, lag)
	return _("{0} and {1} {2} in the same week.").format(la, lb, rel)
