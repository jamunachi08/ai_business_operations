"""Validation and execution helpers for model-generated query plans.

A plan is data (doctype, fields, filters, group_by, aggregate, order_by, limit).
It is checked against an allow-list and DocType metadata and then run through
``frappe.get_list`` (which enforces user permissions). No SQL is ever built
from model output. Pure module: no Frappe imports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

FILTER_OPS = {"=", "!=", ">", ">=", "<", "<=", "like", "not like", "in", "not in", "between", "is"}
AGG_FUNCS = {"sum", "count", "avg", "min", "max"}
RELATIVE = {"today", "yesterday", "this_week", "last_week", "this_month", "last_month", "this_quarter", "this_year", "last_year", "last_30_days", "last_90_days"}
NUMERIC = {"Int", "Float", "Currency", "Percent"}
_SAFE_FIELD = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")


class PlanError(ValueError):
	pass


def resolve_relative(token: str, today: date) -> tuple[date, date] | None:
	t = (token or "").strip().lower().replace(" ", "_")
	if t not in RELATIVE:
		return None
	if t == "today":
		return today, today
	if t == "yesterday":
		d = today - timedelta(days=1)
		return d, d
	if t == "this_week":
		s = today - timedelta(days=today.weekday())
		return s, today
	if t == "last_week":
		s = today - timedelta(days=today.weekday() + 7)
		return s, s + timedelta(days=6)
	if t == "this_month":
		return today.replace(day=1), today
	if t == "last_month":
		end = today.replace(day=1) - timedelta(days=1)
		return end.replace(day=1), end
	if t == "this_quarter":
		qm = (today.month - 1) // 3 * 3 + 1
		return today.replace(month=qm, day=1), today
	if t == "this_year":
		return today.replace(month=1, day=1), today
	if t == "last_year":
		return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
	if t == "last_30_days":
		return today - timedelta(days=30), today
	if t == "last_90_days":
		return today - timedelta(days=90), today
	return None


def validate_plan(
	plan: Mapping[str, Any],
	allowed_doctypes: set[str],
	meta_for: Any,
	today: date,
	max_limit: int = 500,
) -> dict[str, Any]:
	"""``meta_for(doctype)`` -> {fieldname: fieldtype} of readable fields."""
	if not isinstance(plan, Mapping):
		raise PlanError("Plan must be an object.")
	if plan.get("unsupported"):
		raise PlanError(str(plan.get("explanation") or "Question cannot be answered from the available data."))
	dt = str(plan.get("doctype") or "").strip()
	if dt not in allowed_doctypes:
		raise PlanError(f"DocType '{dt}' is not available for questions.")
	fields_meta: dict[str, str] = dict(meta_for(dt))
	fields_meta.setdefault("name", "Data")

	def ok_field(f: str) -> bool:
		return bool(_SAFE_FIELD.match(f or "")) and f in fields_meta

	fields = [f for f in (plan.get("fields") or []) if isinstance(f, str) and ok_field(f)]
	if "name" not in fields:
		fields.insert(0, "name")

	filters: list[list[Any]] = []
	for flt_ in plan.get("filters") or []:
		if not isinstance(flt_, (list, tuple)) or len(flt_) != 3:
			continue
		f, op, val = str(flt_[0]), str(flt_[1]).lower().strip(), flt_[2]
		if not ok_field(f) or op not in FILTER_OPS:
			continue
		ft = fields_meta[f]
		if isinstance(val, str) and ft in ("Date", "Datetime"):
			rng = resolve_relative(val, today)
			if rng:
				filters.append([f, "between", [str(rng[0]), str(rng[1])]])
				continue
		if op == "between":
			if not isinstance(val, (list, tuple)) or len(val) != 2:
				continue
			resolved = []
			for v in val:
				rng = resolve_relative(str(v), today) if isinstance(v, str) else None
				resolved.append(str(rng[0]) if rng else v)
			val = resolved
		if op in ("in", "not in") and not isinstance(val, (list, tuple)):
			val = [x.strip() for x in str(val).split(",") if x.strip()]
		if op == "is" and str(val).lower() not in ("set", "not set"):
			continue
		filters.append([f, op, val])

	group_by = str(plan.get("group_by") or "").strip()
	if group_by and not ok_field(group_by):
		group_by = ""
	agg = plan.get("aggregate") or {}
	aggregate = None
	if isinstance(agg, Mapping) and str(agg.get("function") or "").lower() in AGG_FUNCS:
		fn = str(agg["function"]).lower()
		af = str(agg.get("field") or "name")
		if fn != "count" and (not ok_field(af) or fields_meta.get(af) not in NUMERIC):
			raise PlanError(f"Cannot {fn} non-numeric field '{af}'.")
		aggregate = {"function": fn, "field": af if ok_field(af) else "name"}
		if aggregate["field"] not in fields:
			fields.append(aggregate["field"])
	if group_by and group_by not in fields:
		fields.append(group_by)

	order_by = ""
	ob = str(plan.get("order_by") or "").strip().split()
	if ob and ok_field(ob[0]):
		order_by = f"{ob[0]} {'asc' if len(ob) > 1 and ob[1].lower() == 'asc' else 'desc'}"
	try:
		limit = max(1, min(max_limit, int(plan.get("limit") or 100)))
	except (TypeError, ValueError):
		limit = 100
	if aggregate or group_by:
		limit = max_limit  # aggregate over the full permitted window

	return {"doctype": dt, "fields": fields, "filters": filters, "group_by": group_by, "aggregate": aggregate,
		"order_by": order_by or "creation desc", "limit": limit, "explanation": str(plan.get("explanation") or "")[:300]}


def aggregate_rows(rows: list[Mapping[str, Any]], group_by: str, aggregate: Mapping[str, str] | None) -> list[dict[str, Any]]:
	if not aggregate and not group_by:
		return [dict(r) for r in rows]
	fn = (aggregate or {}).get("function", "count")
	field = (aggregate or {}).get("field", "name")
	buckets: dict[Any, list[Any]] = {}
	for r in rows:
		key = r.get(group_by) if group_by else "__all__"
		buckets.setdefault(key, []).append(r.get(field))
	out = []
	for key, vals in buckets.items():
		nums = [float(v) for v in vals if isinstance(v, (int, float)) or _isnum(v)]
		if fn == "count":
			val: float | None = float(len(vals))
		elif not nums:
			val = None
		elif fn == "sum":
			val = sum(nums)
		elif fn == "avg":
			val = sum(nums) / len(nums)
		elif fn == "min":
			val = min(nums)
		else:
			val = max(nums)
		row = {"value": round(val, 2) if val is not None else None, "count": len(vals)}
		if group_by:
			row[group_by] = key
		out.append(row)
	out.sort(key=lambda x: (x["value"] is None, -(x["value"] or 0)))
	return out


def _isnum(v: Any) -> bool:
	try:
		float(v)
		return v is not None and v != ""
	except (TypeError, ValueError):
		return False
