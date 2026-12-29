"""Endpoint 1 — AI Briefing: executive summary of business health across modules.

POST /api/method/ai_business_operations.api.briefing.get_briefing   {company?, refresh?}
(GET also accepted; POST is the default because the call writes an AI Insight
and Frappe only commits on POST/PUT.)
"""

from __future__ import annotations

import json
from typing import Any

import frappe
from frappe import _
from frappe.utils import cint, fmt_money, now_datetime

from ai_business_operations.ai import context, insights, llm, prompts
from ai_business_operations.ai.guard import guard
from ai_business_operations.ai.jsonx import as_str_list


@frappe.whitelist(methods=["GET", "POST"])
def get_briefing(company: str | None = None, refresh: int | str = 0) -> dict[str, Any]:
	guard("briefing", "Company" if company else None, company)
	company = context.default_company(company)
	if not company:
		frappe.throw(_("No company found. Create a Company first."))

	ckey = f"ai_business_operations:briefing:{frappe.local.site}:{company}:{now_datetime().strftime('%Y%m%d%H')}:{frappe.local.lang}"
	if not cint(refresh):
		hit = llm.cache().get_value(ckey)
		if hit:
			return {**hit, "cached": True}

	snap = context.business_snapshot(company)
	result: dict[str, Any] = {"generated_at": str(now_datetime()), "data_summary": snap, "company": company}
	try:
		data, res = llm.chat_json(
			[
				{"role": "system", "content": prompts.get_prompt("briefing")},
				{"role": "user", "content": "Business snapshot (amounts in " + (snap.get("currency") or "company currency") + "):\n" + json.dumps(snap, default=str)},
			],
			endpoint="briefing",
			tier="fast",
			temperature=0.3,
			max_tokens=1400,
		)
		structured = _normalise(data)
		result.update({"structured": structured, "briefing": _to_markdown(structured), "source": "llm", "model": res["model"], "status": "ok"})
	except llm.LLMError as e:
		structured = fallback_structured(snap)
		result.update({"structured": structured, "briefing": _to_markdown(structured), "source": "fallback", "status": "degraded", "error": str(e)})

	result["insight"] = insights.save_insight(
		"Briefing", structured.get("headline") or "", result["briefing"], payload=result["structured"],
		company=company, model=result.get("model"),
	)
	llm.cache().set_value(ckey, result, expires_in_sec=3600)
	return {**result, "cached": False}


def _normalise(data: dict) -> dict:
	sections = []
	for s in (data.get("sections") or [])[:6]:
		if not isinstance(s, dict):
			continue
		status = str(s.get("status") or "watch").lower()
		sections.append({
			"title": str(s.get("title") or "")[:60],
			"status": status if status in ("good", "watch", "critical") else "watch",
			"bullets": as_str_list(s.get("bullets"), 4),
		})
	return {
		"headline": str(data.get("headline") or "")[:300],
		"sections": sections,
		"top_risks": as_str_list(data.get("top_risks"), 3),
		"recommended_actions": as_str_list(data.get("recommended_actions"), 4),
	}


def _to_markdown(st: dict) -> str:
	out = [f"**{st.get('headline') or ''}**", ""]
	for s in st.get("sections", []):
		out.append(f"### {s['title']} ({s['status']})")
		out.extend(f"- {b}" for b in s["bullets"])
		out.append("")
	if st.get("top_risks"):
		out.append("### " + _("Top risks"))
		out.extend(f"- {r}" for r in st["top_risks"])
		out.append("")
	if st.get("recommended_actions"):
		out.append("### " + _("Recommended actions"))
		out.extend(f"- {a}" for a in st["recommended_actions"])
	return "\n".join(out).strip()


def fallback_structured(snap: dict) -> dict:
	"""Deterministic briefing so the panel stays useful without a model."""
	cur = snap.get("currency")
	m = lambda v: fmt_money(v or 0, currency=cur)  # noqa: E731
	s, ar, ap, cash, crm, hr, mfg, risk = (snap.get(k) or {} for k in ("sales", "receivables", "payables", "cash", "crm", "hr", "manufacturing", "risk"))
	sections = []
	chg = s.get("mtd_change_pct")
	sections.append({
		"title": _("Sales"),
		"status": "good" if (chg or 0) >= 0 else "watch",
		"bullets": [
			_("Invoiced month-to-date {0}{1}").format(m(s.get("invoiced_mtd")), f" ({chg:+.1f}% vs last month)" if chg is not None else ""),
			_("{0} open orders, {1} still to bill").format(s.get("open_orders", 0), m(s.get("open_orders_unbilled_value"))),
			_("{0} orders past delivery date").format(s.get("orders_past_delivery_date", 0)),
		],
	})
	overdue_share = (ar.get("overdue", 0) / ar["outstanding"] * 100) if ar.get("outstanding") else 0
	sections.append({
		"title": _("Receivables"),
		"status": "critical" if overdue_share > 50 else "watch" if overdue_share > 25 else "good",
		"bullets": [
			_("Outstanding {0}, overdue {1} ({2:.0f}%)").format(m(ar.get("outstanding")), m(ar.get("overdue")), overdue_share),
			_("Over 90 days: {0}").format(m(ar.get("overdue_90_plus"))),
		] + ([_("Largest debtor: {0} ({1})").format(ar["top_debtors"][0]["customer"], m(ar["top_debtors"][0]["amount"]))] if ar.get("top_debtors") else []),
	})
	sections.append({
		"title": _("Cash and payables"),
		"status": "watch" if (cash.get("bank_and_cash_balance") or 0) < (ap.get("due_now") or 0) else "good",
		"bullets": [
			_("Bank and cash balance {0}").format(m(cash.get("bank_and_cash_balance"))),
			_("Collected {0} / paid {1} in 30 days").format(m(cash.get("collected_30d")), m(cash.get("paid_30d"))),
			_("Supplier invoices due now {0}").format(m(ap.get("due_now"))),
		],
	})
	if crm:
		sections.append({"title": _("CRM"), "status": "good", "bullets": [
			_("{0} open opportunities worth {1}").format(crm.get("open_opportunities", 0), m(crm.get("open_pipeline_value"))),
			_("{0} new leads in 30 days").format(crm.get("new_leads_30d", 0)),
		] + ([_("Quotation win rate {0}%").format(crm["quotation_win_rate_pct_365d"])] if crm.get("quotation_win_rate_pct_365d") is not None else [])})
	if hr:
		sections.append({"title": _("People"), "status": "good", "bullets": [
			_("{0} active employees, {1} joined / {2} left in 30 days").format(hr.get("active_employees", 0), hr.get("joined_30d", 0), hr.get("left_30d", 0)),
		] + ([_("{0} leave applications waiting").format(hr["pending_leave_applications"])] if hr.get("pending_leave_applications") else [])})
	if mfg.get("open_work_orders"):
		sections.append({"title": _("Manufacturing"), "status": "watch" if mfg.get("overdue_work_orders") else "good", "bullets": [
			_("{0} open work orders, {1} overdue").format(mfg.get("open_work_orders", 0), mfg.get("overdue_work_orders", 0)),
		]})
	risks = []
	if (risk.get("top_customer_share_pct") or 0) > 25:
		risks.append(_("{0} is {1}% of trailing-year sales").format(risk.get("top_customer"), risk.get("top_customer_share_pct")))
	if ar.get("overdue_90_plus"):
		risks.append(_("{0} of receivables are more than 90 days overdue").format(m(ar.get("overdue_90_plus"))))
	if risk.get("ai_risk_blocks_7d"):
		risks.append(_("{0} documents blocked by risk limits this week").format(risk["ai_risk_blocks_7d"]))
	return {
		"headline": _("Business snapshot for {0} as of {1}").format(snap.get("company"), snap.get("as_of")),
		"sections": sections,
		"top_risks": risks[:3],
		"recommended_actions": [],
	}
