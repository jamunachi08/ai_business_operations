"""Business data gatherers shared by briefing, dashboard, sidebar and co-movement.

Every block degrades gracefully: missing apps (HRMS, Manufacturing unused),
missing columns or empty sites never break a response.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import frappe
from frappe.utils import add_days, add_months, flt, get_first_day, getdate, nowdate

from ai_business_operations.analytics import stats


def default_company(company: str | None = None) -> str | None:
	if company and frappe.db.exists("Company", company):
		return company
	return (
		frappe.defaults.get_user_default("Company")
		or frappe.defaults.get_global_default("company")
		or frappe.db.get_value("Company", {}, "name")
	)


def has_doctype(dt: str) -> bool:
	return bool(frappe.db.exists("DocType", dt))


def has_column(dt: str, col: str) -> bool:
	try:
		return frappe.db.has_column(dt, col)
	except Exception:
		return False


def _scalar(sql: str, values: dict) -> float:
	try:
		row = frappe.db.sql(sql, values)
		return flt(row[0][0]) if row and row[0] and row[0][0] is not None else 0.0
	except Exception:
		frappe.log_error(title="AlphaX AI: snapshot query failed", message=sql)
		return 0.0


def _rows(sql: str, values: dict, as_dict: bool = True) -> list:
	try:
		return frappe.db.sql(sql, values, as_dict=as_dict)
	except Exception:
		frappe.log_error(title="AlphaX AI: snapshot query failed", message=sql)
		return []


def company_currency(company: str | None) -> str:
	return (company and frappe.get_cached_value("Company", company, "default_currency")) or ""


# ------------------------------------------------------------------ snapshot
def business_snapshot(company: str | None = None) -> dict[str, Any]:
	company = default_company(company)
	today = getdate(nowdate())
	mtd_start = get_first_day(today)
	prev_start = add_months(mtd_start, -1)
	prev_same_day = add_months(today, -1)
	v = {"company": company, "today": today, "mtd": mtd_start, "pstart": prev_start, "pday": prev_same_day,
		"d30": add_days(today, -30), "d60": add_days(today, -60), "d90": add_days(today, -90),
		"d365": add_days(today, -365)}
	snap: dict[str, Any] = {"company": company, "currency": company_currency(company), "as_of": str(today)}

	# Sales
	sales_mtd = _scalar("""select sum(base_grand_total) from `tabSales Invoice` where docstatus=1 and company=%(company)s
		and posting_date between %(mtd)s and %(today)s""", v)
	sales_prev = _scalar("""select sum(base_grand_total) from `tabSales Invoice` where docstatus=1 and company=%(company)s
		and posting_date between %(pstart)s and %(pday)s""", v)
	open_so = _rows("""select count(*) as cnt, sum(base_grand_total * (100 - per_billed) / 100) as value
		from `tabSales Order` where docstatus=1 and company=%(company)s and status not in ('Closed','Completed','On Hold')""", v)
	late_so = _scalar("""select count(*) from `tabSales Order` where docstatus=1 and company=%(company)s
		and status in ('To Deliver and Bill','To Deliver') and delivery_date < %(today)s""", v)
	snap["sales"] = {
		"invoiced_mtd": sales_mtd,
		"invoiced_prev_mtd": sales_prev,
		"mtd_change_pct": _round(stats.pct_change(sales_mtd, sales_prev)),
		"open_orders": int((open_so[0].cnt if open_so else 0) or 0),
		"open_orders_unbilled_value": flt(open_so[0].value if open_so else 0),
		"orders_past_delivery_date": int(late_so),
	}

	# Receivables ageing
	ar = _rows("""select
			sum(outstanding_amount) as total,
			sum(case when due_date < %(today)s then outstanding_amount else 0 end) as overdue,
			sum(case when due_date < %(d60)s then outstanding_amount else 0 end) as over60,
			sum(case when due_date < %(d90)s then outstanding_amount else 0 end) as over90
		from `tabSales Invoice` where docstatus=1 and company=%(company)s and outstanding_amount > 0""", v)
	a = ar[0] if ar else frappe._dict()
	top_debtors = _rows("""select customer, sum(outstanding_amount) as amount from `tabSales Invoice`
		where docstatus=1 and company=%(company)s and outstanding_amount > 0 group by customer order by amount desc limit 5""", v)
	snap["receivables"] = {
		"outstanding": flt(a.get("total")),
		"overdue": flt(a.get("overdue")),
		"overdue_60_plus": flt(a.get("over60")),
		"overdue_90_plus": flt(a.get("over90")),
		"top_debtors": [{"customer": r.customer, "amount": flt(r.amount)} for r in top_debtors],
	}

	# Payables
	ap = _scalar("""select sum(outstanding_amount) from `tabPurchase Invoice` where docstatus=1 and company=%(company)s
		and outstanding_amount > 0""", v)
	ap_due7 = _scalar("""select sum(outstanding_amount) from `tabPurchase Invoice` where docstatus=1 and company=%(company)s
		and outstanding_amount > 0 and due_date <= %(today)s""", v)
	snap["payables"] = {"outstanding": ap, "due_now": ap_due7}

	# Cash: bank and cash GL balances
	cash = _scalar("""select sum(gle.debit - gle.credit) from `tabGL Entry` gle
		join `tabAccount` acc on acc.name = gle.account
		where gle.company=%(company)s and gle.is_cancelled=0 and acc.account_type in ('Bank','Cash')""", v)
	collected_30 = _scalar("""select sum(base_paid_amount) from `tabPayment Entry` where docstatus=1 and company=%(company)s
		and payment_type='Receive' and posting_date >= %(d30)s""", v)
	paid_30 = _scalar("""select sum(base_paid_amount) from `tabPayment Entry` where docstatus=1 and company=%(company)s
		and payment_type='Pay' and posting_date >= %(d30)s""", v)
	snap["cash"] = {"bank_and_cash_balance": cash, "collected_30d": collected_30, "paid_30d": paid_30}

	# CRM
	crm: dict[str, Any] = {}
	if has_doctype("Lead"):
		crm["new_leads_30d"] = int(_scalar("select count(*) from `tabLead` where creation >= %(d30)s", v))
	if has_doctype("Opportunity"):
		amount_col = "base_opportunity_amount" if has_column("Opportunity", "base_opportunity_amount") else "opportunity_amount"
		opp = _rows(f"""select count(*) as cnt, sum({amount_col}) as value from `tabOpportunity`
			where status in ('Open','Replied','Quotation') and (company=%(company)s or company is null)""", v)
		crm["open_opportunities"] = int((opp[0].cnt if opp else 0) or 0)
		crm["open_pipeline_value"] = flt(opp[0].value if opp else 0)
		crm["lost_30d"] = int(_scalar("""select count(*) from `tabOpportunity` where status='Lost' and modified >= %(d30)s""", v))
	quot = _rows("""select
			sum(case when status='Ordered' then 1 else 0 end) as won,
			sum(case when status='Lost' then 1 else 0 end) as lost,
			count(*) as total
		from `tabQuotation` where docstatus=1 and company=%(company)s and transaction_date >= %(d365)s""", v)
	if quot and quot[0].total:
		decided = flt(quot[0].won) + flt(quot[0].lost)
		crm["quotation_win_rate_pct_365d"] = _round(flt(quot[0].won) / decided * 100) if decided else None
	snap["crm"] = crm

	# HR
	hr: dict[str, Any] = {}
	if has_doctype("Employee"):
		hr["active_employees"] = int(_scalar("select count(*) from `tabEmployee` where status='Active' and company=%(company)s", v))
		hr["joined_30d"] = int(_scalar("select count(*) from `tabEmployee` where company=%(company)s and date_of_joining >= %(d30)s", v))
		if has_column("Employee", "relieving_date"):
			hr["left_30d"] = int(_scalar("select count(*) from `tabEmployee` where company=%(company)s and relieving_date >= %(d30)s and relieving_date <= %(today)s", v))
	if has_doctype("Leave Application"):
		hr["pending_leave_applications"] = int(_scalar("select count(*) from `tabLeave Application` where docstatus=0 and status='Open' and company=%(company)s", v))
	snap["hr"] = hr

	# Manufacturing
	mfg: dict[str, Any] = {}
	if has_doctype("Work Order"):
		mfg["open_work_orders"] = int(_scalar("""select count(*) from `tabWork Order` where docstatus=1 and company=%(company)s
			and status in ('Not Started','In Process')""", v))
		mfg["overdue_work_orders"] = int(_scalar("""select count(*) from `tabWork Order` where docstatus=1 and company=%(company)s
			and status in ('Not Started','In Process') and expected_delivery_date < %(today)s""", v)) if has_column("Work Order", "expected_delivery_date") else 0
	snap["manufacturing"] = mfg

	# Concentration and AI risk events
	cust = _rows("""select customer, sum(base_grand_total) as amount from `tabSales Invoice` where docstatus=1
		and company=%(company)s and posting_date >= %(d365)s group by customer""", v)
	amounts = [flt(r.amount) for r in cust]
	total = sum(a for a in amounts if a > 0)
	top = max(cust, key=lambda r: flt(r.amount)) if cust else None
	snap["risk"] = {
		"customer_hhi_365d": _round(stats.hhi(amounts), 3),
		"top_customer": top.customer if top else None,
		"top_customer_share_pct": _round(flt(top.amount) / total * 100) if top and total else None,
		"ai_risk_blocks_7d": int(_scalar("""select count(*) from `tabAI Risk Event` where outcome='Blocked'
			and creation >= %(d7)s""", {**v, "d7": add_days(today, -7)})),
		"ai_risk_warnings_7d": int(_scalar("""select count(*) from `tabAI Risk Event` where outcome='Warned'
			and creation >= %(d7)s""", {**v, "d7": add_days(today, -7)})),
	}
	return snap


def _round(value, digits: int = 1):
	return None if value is None else round(float(value), digits)


# ------------------------------------------------------------------ weekly series
SERIES: dict[str, dict[str, str]] = {
	"sales_orders": {"label": "Sales orders booked", "doctype": "Sales Order", "date": "transaction_date", "value": "base_grand_total", "where": "docstatus=1 and company=%(company)s"},
	"sales_invoices": {"label": "Sales invoiced", "doctype": "Sales Invoice", "date": "posting_date", "value": "base_grand_total", "where": "docstatus=1 and company=%(company)s"},
	"collections": {"label": "Customer collections", "doctype": "Payment Entry", "date": "posting_date", "value": "base_paid_amount", "where": "docstatus=1 and company=%(company)s and payment_type='Receive'"},
	"purchases": {"label": "Purchases invoiced", "doctype": "Purchase Invoice", "date": "posting_date", "value": "base_grand_total", "where": "docstatus=1 and company=%(company)s"},
	"quotations": {"label": "Quotations issued", "doctype": "Quotation", "date": "transaction_date", "value": "base_grand_total", "where": "docstatus=1 and company=%(company)s"},
	"new_leads": {"label": "New leads", "doctype": "Lead", "date": "creation", "value": "1", "where": "1=1"},
	"opportunities": {"label": "New opportunities", "doctype": "Opportunity", "date": "transaction_date", "value": "1", "where": "1=1"},
	"work_orders": {"label": "Work orders released", "doctype": "Work Order", "date": "planned_start_date", "value": "1", "where": "docstatus=1 and company=%(company)s"},
	"leave_days": {"label": "Leave days taken", "doctype": "Leave Application", "date": "from_date", "value": "total_leave_days", "where": "docstatus=1 and status='Approved' and company=%(company)s"},
	"new_hires": {"label": "New hires", "doctype": "Employee", "date": "date_of_joining", "value": "1", "where": "company=%(company)s"},
}


def weekly_series(key: str, company: str, weeks: int) -> tuple[list[float], Any] | None:
	spec = SERIES.get(key)
	if not spec or not has_doctype(spec["doctype"]):
		return None
	if spec["date"] != "creation" and not has_column(spec["doctype"], spec["date"]):
		return None
	today = getdate(nowdate())
	start = stats.week_start(today) - timedelta(weeks=weeks - 1)
	value_expr = "count(*)" if spec["value"] == "1" else f"sum({spec['value']})"
	rows = _rows(
		f"""select date({spec['date']}) as d, {value_expr} as v from `tab{spec['doctype']}`
		where {spec['where']} and {spec['date']} >= %(start)s group by date({spec['date']})""",
		{"company": company, "start": start},
		as_dict=False,
	)
	return stats.bucket_weekly(rows, start, weeks), start
