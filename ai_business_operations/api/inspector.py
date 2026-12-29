"""Endpoint 5 — Pattern inspector.

Computes deterministic statistics for one document, finds historical analogs,
and asks the model for a four-part review (meaning, analogs, implications,
confidence).

Pattern types
  amount_anomaly    amount vs same-party history and doctype overall (z-scores)
  approval_latency  time spent in each workflow state vs peer documents
  edit_churn        how often and which fields were changed (Version log)
  discount_pattern  discounts vs the party's and the owner's history
  auto              all of the above that apply

POST /api/method/ai_business_operations.api.inspector.inspect_pattern
     {doctype, docname, pattern_type?, field_changes?}
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import frappe
from frappe import _
from frappe.utils import flt, get_datetime, now_datetime

from ai_business_operations.ai import insights, llm, prompts
from ai_business_operations.ai.guard import guard, parse_json_arg
from ai_business_operations.ai.jsonx import as_str_list, clamp01
from ai_business_operations.analytics import stats
from ai_business_operations.risk import metrics

PATTERNS = ("amount_anomaly", "approval_latency", "edit_churn", "discount_pattern")


def _party_field(doc) -> tuple[str | None, str | None]:
	for f in ("customer", "supplier", "party_name", "party", "employee"):
		if doc.meta.has_field(f) and doc.get(f):
			return f, doc.get(f)
	return None, None


def _amount_field(doc) -> str | None:
	for f in metrics.AMOUNT_FIELDS:
		if doc.meta.has_field(f):
			return f
	return None


def amount_anomaly(doc) -> dict[str, Any] | None:
	af = _amount_field(doc)
	if not af:
		return None
	amount = flt(doc.get(af))
	pf, party = _party_field(doc)
	filters: dict[str, Any] = {"name": ["!=", doc.name]}
	if frappe.get_meta(doc.doctype).is_submittable:
		filters["docstatus"] = 1
	overall = [flt(x[0]) for x in frappe.get_all(doc.doctype, filters=filters, fields=[af], order_by="creation desc", limit=300, as_list=True)]
	party_vals: list[float] = []
	analogs: list[dict] = []
	if pf:
		rows = frappe.get_all(doc.doctype, filters={**filters, pf: party}, fields=["name", af, "creation"] + (["status"] if doc.meta.has_field("status") else []), order_by="creation desc", limit=50)
		party_vals = [flt(r.get(af)) for r in rows]
		analogs = [{"name": r.name, "amount": flt(r.get(af)), "status": r.get("status"), "date": str(r.creation)[:10]}
			for r in rows if amount and abs(flt(r.get(af)) - amount) <= 0.25 * amount][:5]
	return {
		"amount": amount,
		"amount_field": af,
		"party": party,
		"party_docs": len(party_vals),
		"party_mean": round(stats.mean(party_vals), 2) if party_vals else None,
		"party_z": _r(stats.zscore(amount, party_vals)) if len(party_vals) >= 3 else None,
		"overall_median": round(stats.median(overall), 2) if overall else None,
		"overall_p95": round(stats.percentile(overall, 95), 2) if overall else None,
		"overall_z": _r(stats.zscore(amount, overall)) if len(overall) >= 5 else None,
		"analogs": analogs,
	}


def _state_durations(doctype: str, name: str) -> dict[str, float]:
	"""Hours spent in each workflow state, from Workflow comments."""
	rows = frappe.get_all("Comment", filters={"reference_doctype": doctype, "reference_name": name, "comment_type": "Workflow"},
		fields=["content", "creation"], order_by="creation asc")
	out: dict[str, float] = {}
	for i, r in enumerate(rows):
		end = get_datetime(rows[i + 1].creation) if i + 1 < len(rows) else now_datetime()
		state = frappe.utils.strip_html(r.content or "").strip() or "?"
		out[state] = out.get(state, 0.0) + (end - get_datetime(r.creation)).total_seconds() / 3600
	return out


def approval_latency(doc) -> dict[str, Any] | None:
	mine = _state_durations(doc.doctype, doc.name)
	if not mine:
		return None
	peers = frappe.db.sql(
		"""select reference_name from `tabComment` where reference_doctype=%s and comment_type='Workflow'
		and reference_name != %s group by reference_name order by max(creation) desc limit 60""",
		(doc.doctype, doc.name),
	)
	peer_states: dict[str, list[float]] = {}
	for (pname,) in peers:
		for st, hrs in _state_durations(doc.doctype, pname).items():
			peer_states.setdefault(st, []).append(hrs)
	comparison = {st: {"hours": round(h, 1), "peer_median_hours": round(stats.median(peer_states.get(st, [])), 1) if peer_states.get(st) else None,
		"peer_p90_hours": round(stats.percentile(peer_states[st], 90), 1) if peer_states.get(st) else None} for st, h in mine.items()}
	slowest = max(comparison.items(), key=lambda kv: kv[1]["hours"] / (kv[1]["peer_median_hours"] or 1))[0]
	return {"states": comparison, "bottleneck_state": slowest, "peers_compared": len(peers)}


def edit_churn(doc, field_changes: list | None = None) -> dict[str, Any]:
	versions = frappe.get_all("Version", filters={"ref_doctype": doc.doctype, "docname": doc.name}, fields=["data", "owner", "creation"], order_by="creation asc", limit=200)
	counter: Counter = Counter()
	editors: Counter = Counter()
	for v in versions:
		editors[v.owner] += 1
		try:
			data = json.loads(v.data or "{}")
		except ValueError:
			continue
		for ch in data.get("changed") or []:
			counter[ch[0]] += 1
		for ch in data.get("row_changed") or []:
			counter[f"{ch[0]} (rows)"] += 1
	for f in field_changes or []:
		counter[str(f)] += 1
	return {"versions": len(versions), "editors": len(editors), "most_changed_fields": counter.most_common(8)}


def discount_pattern(doc) -> dict[str, Any] | None:
	if doc.doctype not in ("Sales Order", "Quotation", "Sales Invoice", "Purchase Order"):
		return None
	mine = metrics.get_metric(doc, "@max_item_discount_pct")
	pf, party = _party_field(doc)
	child = {"Sales Order": "Sales Order Item", "Quotation": "Quotation Item", "Sales Invoice": "Sales Invoice Item", "Purchase Order": "Purchase Order Item"}[doc.doctype]
	def avg_disc(cond: str, val) -> float | None:
		row = frappe.db.sql(f"""select avg(i.discount_percentage) from `tab{child}` i join `tab{doc.doctype}` p on p.name=i.parent
			where p.docstatus=1 and p.name != %(n)s and {cond}""", {"n": doc.name, "v": val})
		return _r(row[0][0]) if row and row[0][0] is not None else None
	return {
		"this_doc_max_discount_pct": mine,
		"party_avg_discount_pct": avg_disc(f"p.`{pf}`=%(v)s", party) if pf else None,
		"owner_avg_discount_pct": avg_disc("p.owner=%(v)s", doc.owner),
		"overall_avg_discount_pct": avg_disc("1=1", None),
	}


def _r(v, d: int = 2):
	return None if v is None else round(float(v), d)


@frappe.whitelist()
def inspect_pattern(doctype: str, docname: str, pattern_type: str = "auto", field_changes: Any = None) -> dict[str, Any]:
	s = guard("inspector", doctype, docname)
	doc = frappe.get_doc(doctype, docname)
	wanted = PATTERNS if pattern_type in (None, "", "auto") else (pattern_type,)
	if any(p not in PATTERNS for p in wanted):
		frappe.throw(_("Unknown pattern type. Use one of: {0}").format(", ".join(("auto",) + PATTERNS)))

	fc = parse_json_arg(field_changes, [])
	computed: dict[str, Any] = {}
	for p in wanted:
		val = edit_churn(doc, fc) if p == "edit_churn" else globals()[p](doc)
		if val:
			computed[p] = val
	analogs = (computed.get("amount_anomaly") or {}).get("analogs") or []

	result: dict[str, Any] = {"doctype": doctype, "docname": docname, "pattern_type": pattern_type or "auto", "statistics": computed, "analog_documents": analogs}
	try:
		payload = {"document": {"doctype": doctype, "name": docname if s.send_record_data else "<doc>", "status": doc.get("status"), "workflow_state": doc.get("workflow_state")}, "statistics": computed}
		data, res = llm.chat_json(
			[{"role": "system", "content": prompts.get_prompt("inspector")}, {"role": "user", "content": json.dumps(payload, default=str, ensure_ascii=False)}],
			endpoint="inspector", tier="smart", temperature=0.2, max_tokens=1000, reference=(doctype, docname),
		)
		result.update({
			"analysis": str(data.get("analysis") or ""),
			"historical_analogs": str(data.get("historical_analogs") or ""),
			"implications": as_str_list(data.get("implications"), 6),
			"confidence": clamp01(data.get("confidence"), 0.5),
			"confidence_reason": str(data.get("confidence_reason") or ""),
			"source": "llm", "model": res["model"],
		})
	except llm.LLMError as e:
		result.update(_fallback(computed))
		result.update({"source": "fallback", "error": str(e)})

	content = f"{result['analysis']}\n\n**{_('Historical analogs')}:** {result['historical_analogs']}\n\n" + insights.markdown_list(result["implications"])
	result["insight"] = insights.save_insight("Pattern Inspection", result["analysis"][:400], content, payload=result,
		reference=(doctype, docname), company=doc.get("company"), confidence=result["confidence"], model=result.get("model"))
	return result


def _fallback(c: dict) -> dict:
	parts, impl = [], []
	conf = 0.5
	a = c.get("amount_anomaly")
	if a:
		z = a.get("party_z") if a.get("party_z") is not None else a.get("overall_z")
		if z is not None and abs(z) >= 2:
			parts.append(_("Amount is {0} standard deviations from the norm.").format(round(z, 1)))
			impl.append(_("Confirm pricing and quantities with the requester before approval."))
			conf = 0.7
		else:
			parts.append(_("Amount is within the normal range."))
	lat = c.get("approval_latency")
	if lat:
		b = lat["states"][lat["bottleneck_state"]]
		parts.append(_("Longest wait: {0} ({1} h vs peer median {2} h).").format(lat["bottleneck_state"], b["hours"], b["peer_median_hours"]))
		impl.append(_("Review who approves the '{0}' state and add a reminder or escalation.").format(lat["bottleneck_state"]))
	ch = c.get("edit_churn")
	if ch and ch["versions"] > 10:
		parts.append(_("Edited {0} times by {1} users.").format(ch["versions"], ch["editors"]))
		impl.append(_("Lock key fields after review to reduce rework."))
	d = c.get("discount_pattern")
	if d and d.get("this_doc_max_discount_pct") and d.get("party_avg_discount_pct") is not None and d["this_doc_max_discount_pct"] > 2 * max(1, d["party_avg_discount_pct"]):
		parts.append(_("Discount is more than twice this party's average."))
		impl.append(_("Require manager approval for discounts above the party average."))
	analogs = (a or {}).get("analogs") or []
	return {
		"analysis": " ".join(parts) or _("No unusual pattern found."),
		"historical_analogs": ", ".join(f"{x['name']} ({x['status'] or '—'})" for x in analogs) or _("No close analogs found."),
		"implications": impl,
		"confidence": conf,
		"confidence_reason": _("Rule-based statistics only (model unavailable)."),
	}
