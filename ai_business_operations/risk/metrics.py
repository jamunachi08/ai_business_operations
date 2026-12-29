"""Computed business metrics ("virtual fields") for risk limits and rules.

Every metric returns ``None`` when it does not apply, so an inapplicable
limit never blocks a document. Values are memoised on ``doc.flags`` for the
life of one save.
"""

from __future__ import annotations

from typing import Any

import frappe
from frappe.utils import add_days, date_diff, flt, nowdate

SELLING = {"Sales Order", "Sales Invoice", "Quotation", "Opportunity", "Delivery Note"}
AMOUNT_FIELDS = ("base_grand_total", "base_opportunity_amount", "total_debit", "base_paid_amount", "base_total", "grand_total", "opportunity_amount", "paid_amount")


def get_customer(doc) -> str | None:
	if doc.get("customer"):
		return doc.customer
	if doc.doctype == "Quotation" and doc.get("quotation_to") == "Customer":
		return doc.get("party_name")
	if doc.doctype == "Opportunity" and doc.get("opportunity_from") == "Customer":
		return doc.get("party_name")
	if doc.doctype == "Payment Entry" and doc.get("party_type") == "Customer":
		return doc.get("party")
	return None


def document_amount(doc) -> float | None:
	for f in AMOUNT_FIELDS:
		if doc.meta.has_field(f) and doc.get(f) is not None:
			val = flt(doc.get(f))
			if f in ("grand_total", "opportunity_amount", "paid_amount") and doc.get("conversion_rate"):
				val = val * flt(doc.conversion_rate or 1)
			return val
	return None


def gross_margin_pct(doc) -> float | None:
	items = doc.get("items") or []
	if not items:
		return None
	net = 0.0
	profit = 0.0
	known = False
	for it in items:
		amount = flt(it.get("base_net_amount") or it.get("base_amount"))
		if not amount:
			continue
		net += amount
		rate = flt(it.get("valuation_rate") or it.get("incoming_rate"))
		if rate and it.get("gross_profit") not in (None, ""):
			profit += flt(it.gross_profit)
			known = True
			continue
		if not rate and it.get("item_code"):
			rate = flt(frappe.db.get_value("Item", it.item_code, "valuation_rate"))
		if rate:
			known = True
		profit += amount - rate * flt(it.get("stock_qty") or it.get("qty"))
	if not net or not known:
		return None
	return round(profit / net * 100, 2)


def max_item_discount_pct(doc) -> float | None:
	vals = [flt(doc.get("additional_discount_percentage"))]
	for it in doc.get("items") or []:
		vals.append(flt(it.get("discount_percentage")))
		price_list = flt(it.get("price_list_rate"))
		if price_list and it.get("rate") is not None:
			vals.append((price_list - flt(it.rate)) / price_list * 100)
	clean = [v for v in vals if v is not None]
	return round(max(clean), 2) if clean else None


def customer_outstanding(doc) -> float | None:
	customer, company = get_customer(doc), doc.get("company")
	if not customer or not company:
		return None
	try:
		from erpnext.selling.doctype.customer.customer import get_customer_outstanding

		return flt(get_customer_outstanding(customer, company))
	except Exception:
		return flt(
			frappe.db.sql(
				"""select sum(outstanding_amount) from `tabSales Invoice` where docstatus=1 and customer=%s and company=%s""",
				(customer, company),
			)[0][0]
		)


def credit_limit(doc) -> float | None:
	customer, company = get_customer(doc), doc.get("company")
	if not customer or not company:
		return None
	try:
		from erpnext.selling.doctype.customer.customer import get_credit_limit

		val = flt(get_credit_limit(customer, company))
	except Exception:
		val = flt(frappe.db.get_value("Customer Credit Limit", {"parent": customer, "company": company}, "credit_limit"))
	return val or None


def credit_utilization_pct(doc) -> float | None:
	limit = get_metric(doc, "@credit_limit")
	if not limit:
		return None
	outstanding = flt(get_metric(doc, "@customer_outstanding"))
	pending = flt(document_amount(doc)) if doc.docstatus == 0 and doc.doctype in ("Sales Order", "Sales Invoice") else 0.0
	return round((outstanding + pending) / limit * 100, 2)


def customer_concentration_pct(doc) -> float | None:
	customer, company = get_customer(doc), doc.get("company")
	if not customer or not company or doc.doctype not in SELLING:
		return None
	basis = "Sales Invoice" if doc.doctype == "Sales Invoice" else "Sales Order"
	date_field = "posting_date" if basis == "Sales Invoice" else "transaction_date"
	since = add_days(nowdate(), -365)
	rows = frappe.db.sql(
		f"""select sum(base_grand_total), sum(case when customer=%(c)s then base_grand_total else 0 end)
		from `tab{basis}` where docstatus=1 and company=%(co)s and {date_field} >= %(since)s and name != %(name)s""",
		{"c": customer, "co": company, "since": since, "name": doc.name or ""},
	)
	total, mine = flt(rows[0][0]), flt(rows[0][1])
	amount = flt(document_amount(doc))
	total += amount
	mine += amount
	if total <= 0:
		return None
	return round(mine / total * 100, 2)


def days_open(doc) -> float | None:
	return float(date_diff(nowdate(), doc.creation)) if doc.get("creation") else 0.0


def item_count(doc) -> float | None:
	return float(len(doc.get("items") or [])) if doc.meta.has_field("items") else None


def daily_total_for_user(doc) -> float | None:
	if not doc.meta.has_field("base_grand_total"):
		return None
	today = nowdate()
	val = frappe.db.sql(
		f"""select sum(base_grand_total) from `tab{doc.doctype}` where owner=%(u)s and docstatus < 2
		and creation >= %(d)s and name != %(n)s""",
		{"u": frappe.session.user, "d": today, "n": doc.name or ""},
	)[0][0]
	return flt(val) + flt(document_amount(doc))


_REGISTRY = {
	"@document_amount": document_amount,
	"@gross_margin_pct": gross_margin_pct,
	"@max_item_discount_pct": max_item_discount_pct,
	"@customer_outstanding": customer_outstanding,
	"@credit_limit": credit_limit,
	"@credit_utilization_pct": credit_utilization_pct,
	"@customer_concentration_pct": customer_concentration_pct,
	"@days_open": days_open,
	"@item_count": item_count,
	"@daily_total_for_user": daily_total_for_user,
}


def get_metric(doc, key: str) -> Any:
	memo = doc.flags.setdefault("alphax_metrics", {})
	if key in memo:
		return memo[key]
	fn = _REGISTRY.get(key)
	try:
		val = fn(doc) if fn else None
	except Exception:
		frappe.log_error(title=f"AlphaX AI: metric {key} failed for {doc.doctype}")
		val = None
	memo[key] = val
	return val


def getter_for(doc):
	def _get(fieldname: str):
		if fieldname and fieldname.startswith("@"):
			return get_metric(doc, fieldname)
		return doc.get(fieldname)

	return _get
