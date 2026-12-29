"""AI metric dashboard with attribution.

Every KPI carries an attribution list: the records or groups that make up the
number, with their share. Commentary from the model is optional and cached.
"""

from __future__ import annotations

import json
from typing import Any

import frappe
from frappe import _
from frappe.utils import add_days, add_months, flt, get_first_day, getdate, nowdate

from ai_business_operations.ai import context, llm, prompts
from ai_business_operations.ai.guard import guard, parse_json_arg
from ai_business_operations.analytics import stats

LAYOUT_KEY = "alphax_ai_dashboard_layout"


def _q(sql: str, v: dict) -> list:
	try:
		return frappe.db.sql(sql, v, as_dict=True)
	except Exception:
		frappe.log_error(title="AlphaX AI: dashboard query failed", message=sql)
		return []


def _attr(rows: list, label_key: str, total: float, route_doctype: str | None = None) -> list[dict]:
	out = []
	for r in rows[:5]:
		val = flt(r.get("amount"))
		out.append({"label": r.get(label_key) or _("(not set)"), "value": val, "share_pct": round(val / total * 100, 1) if total else None,
			"route": [route_doctype, r.get(label_key)] if route_doctype and r.get(label_key) else None})
	return out


def compute_metrics(company: str) -> list[dict[str, Any]]:
	today = getdate(nowdate())
	mtd, pstart, pday = get_first_day(today), add_months(get_first_day(today), -1), add_months(today, -1)
	v = {"company": company, "today": today, "mtd": mtd, "pstart": pstart, "pday": pday, "d90": add_days(today, -90)}
	kpis: list[dict[str, Any]] = []

	# 1 revenue MTD, attribution by customer
	rev = _q("""select customer, sum(base_net_total) as amount from `tabSales Invoice` where docstatus=1 and company=%(company)s
		and posting_date between %(mtd)s and %(today)s group by customer order by amount desc""", v)
	rev_total = sum(flt(r.amount) for r in rev)
	prev = _q("""select sum(base_net_total) as amount from `tabSales Invoice` where docstatus=1 and company=%(company)s
		and posting_date between %(pstart)s and %(pday)s""", v)
	kpis.append({"id": "revenue_mtd", "label": _("Net revenue MTD"), "value": rev_total, "format": "currency",
		"change": _round(stats.pct_change(rev_total, flt(prev[0].amount if prev else 0))), "good_when": "up",
		"attribution_title": _("Top customers"), "attribution": _attr(rev, "customer", rev_total, "Customer")})

	# 2 gross margin MTD from Sales Invoice Item
	gm = _q("""select i.item_group as grp, sum(i.base_net_amount) as amount,
			sum(i.base_net_amount - coalesce(i.incoming_rate,0) * i.stock_qty) as profit
		from `tabSales Invoice Item` i join `tabSales Invoice` p on p.name=i.parent
		where p.docstatus=1 and p.company=%(company)s and p.posting_date between %(mtd)s and %(today)s and p.is_return=0
		group by i.item_group order by amount desc""", v)
	net = sum(flt(r.amount) for r in gm)
	profit = sum(flt(r.profit) for r in gm)
	kpis.append({"id": "gross_margin_mtd", "label": _("Gross margin MTD"), "value": round(profit / net * 100, 1) if net else None, "format": "percent",
		"good_when": "up", "attribution_title": _("Margin by item group"),
		"attribution": [{"label": r.grp or _("(not set)"), "value": round(flt(r.profit) / flt(r.amount) * 100, 1) if flt(r.amount) else None,
			"share_pct": round(flt(r.amount) / net * 100, 1) if net else None, "unit": "%"} for r in gm[:5]]})

	# 3 overdue receivables by customer
	od = _q("""select customer, sum(outstanding_amount) as amount from `tabSales Invoice` where docstatus=1 and company=%(company)s
		and outstanding_amount>0 and due_date < %(today)s group by customer order by amount desc""", v)
	od_total = sum(flt(r.amount) for r in od)
	kpis.append({"id": "overdue_ar", "label": _("Overdue receivables"), "value": od_total, "format": "currency", "good_when": "down",
		"attribution_title": _("Largest overdue customers"), "attribution": _attr(od, "customer", od_total, "Customer")})

	# 4 DSO (90-day)
	sales90 = flt((_q("""select sum(base_grand_total) as amount from `tabSales Invoice` where docstatus=1 and company=%(company)s
		and posting_date >= %(d90)s""", v) or [{}])[0].get("amount"))
	ar_total = flt((_q("""select sum(outstanding_amount) as amount from `tabSales Invoice` where docstatus=1 and company=%(company)s
		and outstanding_amount>0""", v) or [{}])[0].get("amount"))
	kpis.append({"id": "dso", "label": _("Days sales outstanding"), "value": round(ar_total / (sales90 / 90), 1) if sales90 else None, "format": "days",
		"good_when": "down", "attribution_title": _("Inputs"), "attribution": [
			{"label": _("Receivables"), "value": ar_total, "share_pct": None}, {"label": _("Sales last 90 days"), "value": sales90, "share_pct": None}]})

	# 5 open pipeline by stage
	if context.has_doctype("Opportunity"):
		amt = "base_opportunity_amount" if context.has_column("Opportunity", "base_opportunity_amount") else "opportunity_amount"
		pipe = _q(f"""select coalesce(sales_stage,'') as stage, sum({amt}) as amount, count(*) as cnt from `tabOpportunity`
			where status in ('Open','Replied','Quotation') and (company=%(company)s or company is null) group by sales_stage order by amount desc""", v)
		pt = sum(flt(r.amount) for r in pipe)
		kpis.append({"id": "pipeline", "label": _("Open pipeline"), "value": pt, "format": "currency", "good_when": "up",
			"attribution_title": _("By sales stage"), "attribution": _attr(pipe, "stage", pt)})

	# 6 risk events 30d by limit / rule
	ev = _q("""select coalesce(risk_limit, business_rule, '') as src, count(*) as amount from `tabAI Risk Event`
		where creation >= %(d30)s and outcome in ('Blocked','Warned','Overridden') group by coalesce(risk_limit, business_rule, '') order by amount desc""",
		{**v, "d30": add_days(today, -30)})
	et = sum(flt(r.amount) for r in ev)
	kpis.append({"id": "risk_events", "label": _("Risk events (30 days)"), "value": et, "format": "int", "good_when": "down",
		"attribution_title": _("By limit or rule"), "attribution": _attr(ev, "src", et)})

	# 7 production on time
	if context.has_doctype("Work Order") and context.has_column("Work Order", "expected_delivery_date"):
		wo = _q("""select status, count(*) as amount from `tabWork Order` where docstatus=1 and company=%(company)s
			and status in ('Not Started','In Process') and expected_delivery_date < %(today)s group by status""", v)
		wt = sum(flt(r.amount) for r in wo)
		kpis.append({"id": "late_work_orders", "label": _("Late work orders"), "value": wt, "format": "int", "good_when": "down",
			"attribution_title": _("By status"), "attribution": _attr(wo, "status", wt)})
	return kpis


def _round(v):
	return None if v is None else round(float(v), 1)


@frappe.whitelist()
def get_metrics(company: str | None = None) -> dict[str, Any]:
	guard("dashboard", cost=0)
	company = context.default_company(company)
	kpis = compute_metrics(company)
	order = get_layout()
	if order:
		rank = {k: i for i, k in enumerate(order)}
		kpis.sort(key=lambda k: rank.get(k["id"], 999))
	return {"company": company, "currency": context.company_currency(company), "kpis": kpis, "generated_at": str(frappe.utils.now_datetime())}


@frappe.whitelist()
def get_attribution(metric_id: str, company: str | None = None) -> dict[str, Any]:
	guard("dashboard", cost=0)
	company = context.default_company(company)
	for k in compute_metrics(company):
		if k["id"] == metric_id:
			return {"metric_id": metric_id, "attribution": k["attribution"], "attribution_title": k.get("attribution_title"),
				"attribution_summary": ", ".join(f"{a['label']} {a['share_pct']}%" for a in k["attribution"][:3] if a.get("share_pct") is not None)}
	frappe.throw(_("Unknown metric."))


@frappe.whitelist()
def get_commentary(company: str | None = None, refresh: int | str = 0) -> dict[str, Any]:
	guard("dashboard")
	company = context.default_company(company)
	key = f"ai_business_operations:dash_comment:{frappe.local.site}:{company}:{frappe.local.lang}"
	if not frappe.utils.cint(refresh):
		hit = llm.cache().get_value(key)
		if hit:
			return hit
	kpis = compute_metrics(company)
	if not llm.is_configured():
		return {"insights": {}, "source": "none"}
	slim = [{"id": k["id"], "label": k["label"], "value": k["value"], "change": k.get("change"), "good_when": k.get("good_when"),
		"attribution": [{"label": a["label"], "share_pct": a.get("share_pct")} for a in k["attribution"][:3]]} for k in kpis]
	try:
		data, res = llm.chat_json([{"role": "system", "content": prompts.get_prompt("dashboard")}, {"role": "user", "content": json.dumps(slim, default=str, ensure_ascii=False)}],
			endpoint="dashboard", temperature=0.3, max_tokens=700)
		out = {"insights": {str(k): str(v)[:200] for k, v in (data.get("insights") or {}).items()}, "source": "llm", "model": res["model"]}
	except llm.LLMError as e:
		out = {"insights": {}, "source": "error", "error": str(e)[:200]}
	llm.cache().set_value(key, out, expires_in_sec=1800)
	return out


@frappe.whitelist()
def get_layout() -> list[str]:
	val = frappe.defaults.get_user_default(LAYOUT_KEY)
	return parse_json_arg(val, []) or []


@frappe.whitelist()
def save_layout(order: Any) -> dict[str, Any]:
	ids = [str(x) for x in (parse_json_arg(order, []) or [])][:30]
	frappe.defaults.set_user_default(LAYOUT_KEY, json.dumps(ids))
	return {"saved": True, "order": ids}
