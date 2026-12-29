"""Endpoint 3 — Deal / opportunity summary with bull and bear case.

POST /api/method/ai_business_operations.api.deal_summary.generate_summary
     {doctype: Opportunity|Quotation|Sales Order, docname, notes?}
"""

from __future__ import annotations

import json
from typing import Any

import frappe
from frappe import _
from frappe.utils import add_days, flt, now_datetime, nowdate, strip_html

from ai_business_operations.ai import insights, llm, prompts
from ai_business_operations.ai.guard import guard
from ai_business_operations.ai.jsonx import as_str_list, clamp01
from ai_business_operations.risk import metrics

SUPPORTED = ("Opportunity", "Quotation", "Sales Order")
HEADER_FIELDS = ("name", "status", "transaction_date", "valid_till", "delivery_date", "currency", "conversion_rate",
	"base_grand_total", "base_net_total", "grand_total", "opportunity_amount", "probability", "sales_stage",
	"opportunity_type", "source", "territory", "customer_group", "order_type", "payment_terms_template",
	"additional_discount_percentage", "expected_closing")


@frappe.whitelist()
def generate_summary(doctype: str, docname: str, notes: str | None = None) -> dict[str, Any]:
	if doctype not in SUPPORTED:
		frappe.throw(_("Deal summary supports {0}.").format(", ".join(SUPPORTED)))
	s = guard("deal_summary", doctype, docname)
	doc = frappe.get_doc(doctype, docname)
	ctx = build_context(doc, notes, record_level=bool(s.send_record_data))

	result: dict[str, Any] = {"doctype": doctype, "docname": docname, "generated_at": str(now_datetime()), "context": ctx}
	try:
		data, res = llm.chat_json(
			[{"role": "system", "content": prompts.get_prompt("deal_summary")}, {"role": "user", "content": json.dumps(ctx, default=str, ensure_ascii=False)}],
			endpoint="deal_summary", tier="smart", temperature=0.3, max_tokens=1200, reference=(doctype, docname),
		)
		sentiment = str(data.get("overall_sentiment") or "Neutral").title()
		result.update({
			"bull_case": as_str_list(data.get("bull_case"), 5),
			"bear_case": as_str_list(data.get("bear_case"), 5),
			"one_line_risk": str(data.get("one_line_risk") or "")[:300],
			"overall_sentiment": sentiment if sentiment in ("Bullish", "Neutral", "Bearish") else "Neutral",
			"win_probability": clamp01(data.get("win_probability"), 0.5),
			"next_best_action": str(data.get("next_best_action") or "")[:300],
			"source": "llm",
			"model": res["model"],
		})
	except llm.LLMError as e:
		result.update(_fallback(ctx))
		result.update({"source": "fallback", "error": str(e)})

	content = "\n".join([
		"### " + _("Bull case"), insights.markdown_list(result["bull_case"]), "",
		"### " + _("Bear case"), insights.markdown_list(result["bear_case"]), "",
		"**" + _("Biggest risk") + ":** " + (result.get("one_line_risk") or "—"),
		"**" + _("Next best action") + ":** " + (result.get("next_best_action") or "—"),
	])
	result["insight"] = insights.save_insight(
		"Deal Summary", result.get("one_line_risk") or "", content, payload={k: v for k, v in result.items() if k != "context"},
		reference=(doctype, docname), company=doc.get("company"), sentiment=result["overall_sentiment"],
		confidence=result.get("win_probability"), model=result.get("model"),
	)
	_stamp(doc, result["overall_sentiment"])
	return result


def build_context(doc, notes: str | None, record_level: bool = True) -> dict[str, Any]:
	header = {f: doc.get(f) for f in HEADER_FIELDS if doc.meta.has_field(f) or f == "name"}
	customer = metrics.get_customer(doc)
	party = customer or doc.get("party_name")
	header["party"] = party if record_level else ("<customer>" if party else None)
	items = [
		{"item": it.get("item_name") or it.get("item_code"), "qty": flt(it.get("qty")), "rate": flt(it.get("rate")),
			"discount_pct": flt(it.get("discount_percentage")), "amount": flt(it.get("base_amount") or it.get("amount"))}
		for it in (doc.get("items") or [])[:25]
	]
	ctx: dict[str, Any] = {
		"document_type": doc.doctype,
		"header": header,
		"items": items,
		"metrics": {
			"gross_margin_pct": metrics.get_metric(doc, "@gross_margin_pct"),
			"max_discount_pct": metrics.get_metric(doc, "@max_item_discount_pct"),
			"credit_utilization_pct": metrics.get_metric(doc, "@credit_utilization_pct"),
			"customer_outstanding": metrics.get_metric(doc, "@customer_outstanding"),
			"customer_concentration_pct": metrics.get_metric(doc, "@customer_concentration_pct"),
			"days_open": metrics.get_metric(doc, "@days_open"),
		},
		"user_notes": (notes or "")[:4000],
	}
	if customer and doc.get("company"):
		since = add_days(nowdate(), -365)
		hist = frappe.db.sql(
			"""select
				(select count(*) from `tabQuotation` where docstatus=1 and quotation_to='Customer' and party_name=%(c)s and status='Ordered' and transaction_date>=%(s)s) as quotes_won,
				(select count(*) from `tabQuotation` where docstatus=1 and quotation_to='Customer' and party_name=%(c)s and status='Lost' and transaction_date>=%(s)s) as quotes_lost,
				(select coalesce(sum(base_grand_total),0) from `tabSales Invoice` where docstatus=1 and customer=%(c)s and company=%(co)s and posting_date>=%(s)s) as invoiced_365d,
				(select count(*) from `tabSales Invoice` where docstatus=1 and customer=%(c)s and company=%(co)s and outstanding_amount>0 and due_date<%(t)s) as overdue_invoices
			""",
			{"c": customer, "co": doc.company, "s": since, "t": nowdate()},
			as_dict=True,
		)
		ctx["customer_history_365d"] = hist[0] if hist else {}
	comms = frappe.get_all(
		"Comment",
		filters={"reference_doctype": doc.doctype, "reference_name": doc.name, "comment_type": ["in", ["Comment", "Info"]]},
		fields=["content", "creation"], order_by="creation desc", limit=8,
	)
	mails = frappe.get_all(
		"Communication",
		filters={"reference_doctype": doc.doctype, "reference_name": doc.name, "communication_type": "Communication"},
		fields=["subject", "content", "sent_or_received", "creation"], order_by="creation desc", limit=5,
	)
	if record_level:
		ctx["recent_notes"] = [strip_html(c.content or "")[:400] for c in comms]
		ctx["recent_emails"] = [{"dir": m.sent_or_received, "subject": m.subject, "body": strip_html(m.content or "")[:500]} for m in mails]
	else:
		ctx["recent_notes_count"] = len(comms)
		ctx["recent_emails_count"] = len(mails)
	return ctx


def _fallback(ctx: dict) -> dict:
	m = ctx.get("metrics") or {}
	h = ctx.get("customer_history_365d") or {}
	bull, bear = [], []
	if m.get("gross_margin_pct") is not None:
		(bull if m["gross_margin_pct"] >= 20 else bear).append(_("Gross margin {0}%").format(m["gross_margin_pct"]))
	if m.get("max_discount_pct"):
		(bear if m["max_discount_pct"] > 10 else bull).append(_("Highest discount {0}%").format(round(m["max_discount_pct"], 1)))
	if m.get("credit_utilization_pct") is not None:
		(bear if m["credit_utilization_pct"] > 90 else bull).append(_("Credit utilisation {0}%").format(m["credit_utilization_pct"]))
	won, lost = flt(h.get("quotes_won")), flt(h.get("quotes_lost"))
	if won or lost:
		(bull if won >= lost else bear).append(_("Customer won {0} / lost {1} quotations in the last year").format(int(won), int(lost)))
	if flt(h.get("overdue_invoices")):
		bear.append(_("{0} overdue invoices for this customer").format(int(h["overdue_invoices"])))
	score = len(bull) - len(bear)
	return {
		"bull_case": bull or [_("No positive signals in the data")],
		"bear_case": bear or [_("No negative signals in the data")],
		"one_line_risk": bear[0] if bear else _("No material risk found in the data."),
		"overall_sentiment": "Bullish" if score > 0 else "Bearish" if score < 0 else "Neutral",
		"win_probability": 0.5 + 0.1 * max(-4, min(4, score)),
		"next_best_action": "",
	}


def _stamp(doc, sentiment: str):
	updates = {}
	if doc.meta.has_field("ai_deal_sentiment"):
		updates["ai_deal_sentiment"] = sentiment
	if doc.meta.has_field("ai_last_analyzed"):
		updates["ai_last_analyzed"] = now_datetime()
	if updates:
		frappe.db.set_value(doc.doctype, doc.name, updates, update_modified=False)
