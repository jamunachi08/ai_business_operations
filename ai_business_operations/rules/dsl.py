"""AlphaX rule language: a small, declarative condition model.

A rule is a list of conditions ``{fieldname, operator, value, value_to}`` joined
by ``match`` ("All" / "Any"). Conditions describe the situation that *triggers*
the rule (e.g. "credit utilisation above 100%").

Design choices
- The language is data, never code: AI output is parsed into this structure and
  validated against DocType metadata. Nothing the model writes is executed.
- Virtual fields (prefixed ``@``) expose computed business metrics such as gross
  margin or credit utilisation; they are resolved by ``risk.metrics``.
- ``render_expression`` emits an equivalent Python expression for Frappe
  Workflow Transition ``condition`` fields when the rule is portable (no
  virtual fields).

Pure module: no Frappe imports.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable, Mapping
from typing import Any

OPERATORS: list[str] = [
	"=",
	"!=",
	">",
	">=",
	"<",
	"<=",
	"between",
	"in",
	"not in",
	"contains",
	"not contains",
	"is set",
	"is not set",
]
UNARY_OPERATORS = {"is set", "is not set"}

NUMERIC_TYPES = {"Int", "Float", "Currency", "Percent", "Check", "Duration", "Rating"}
DATE_TYPES = {"Date", "Datetime"}

# fieldname -> (label, fieldtype, description)
VIRTUAL_FIELDS: dict[str, tuple[str, str, str]] = {
	"@document_amount": ("Document Amount (company currency)", "Currency", "Grand total / amount in company currency"),
	"@gross_margin_pct": ("Gross Margin %", "Percent", "Gross profit / net amount across items"),
	"@max_item_discount_pct": ("Max Item Discount %", "Percent", "Largest discount on any line or the document"),
	"@customer_outstanding": ("Customer Outstanding", "Currency", "Customer's open receivable incl. unbilled orders"),
	"@credit_limit": ("Customer Credit Limit", "Currency", "Credit limit for the customer and company"),
	"@credit_utilization_pct": ("Credit Utilisation %", "Percent", "(Outstanding + this document) / credit limit"),
	"@customer_concentration_pct": ("Customer Concentration %", "Percent", "Customer share of trailing-365-day sales"),
	"@days_open": ("Days Open", "Int", "Days since the document was created"),
	"@item_count": ("Line Count", "Int", "Number of item rows"),
}

OP_ALIASES = {
	"==": "=",
	"eq": "=",
	"equals": "=",
	"<>": "!=",
	"ne": "!=",
	"gt": ">",
	"gte": ">=",
	"lt": "<",
	"lte": "<=",
	"not_in": "not in",
	"is_set": "is set",
	"is not empty": "is set",
	"is empty": "is not set",
	"is_not_set": "is not set",
	"like": "contains",
}

RULE_TYPES = ["Block on Save", "Warn on Save", "Block on Submit", "Workflow Gate"]


class RuleError(ValueError):
	pass


# ---------------------------------------------------------------- coercion
def _to_float(value: Any) -> float | None:
	if value is None or value == "":
		return None
	if isinstance(value, bool):
		return 1.0 if value else 0.0
	if isinstance(value, (int, float)):
		return float(value)
	s = str(value).strip().replace(",", "").replace("%", "")
	s = re.sub(r"^[^\d\-.]+", "", s)  # strip currency symbols/codes
	try:
		return float(s)
	except ValueError:
		return None


def normalize_operator(op: str | None) -> str:
	o = (op or "").strip().lower()
	o = OP_ALIASES.get(o, o)
	if o not in OPERATORS:
		raise RuleError(f"Unsupported operator: {op!r}")
	return o


def split_list(value: Any) -> list[str]:
	if isinstance(value, (list, tuple, set)):
		return [str(v).strip() for v in value if str(v).strip()]
	return [p.strip() for p in str(value or "").split(",") if p.strip()]


def coerce(value: Any, fieldtype: str) -> Any:
	if fieldtype in NUMERIC_TYPES:
		return _to_float(value)
	if fieldtype in DATE_TYPES:
		return str(value)[:19] if value else None
	return None if value is None else str(value)


# ---------------------------------------------------------------- evaluation
def evaluate_condition(actual: Any, operator: str, value: Any, value_to: Any = None, fieldtype: str = "Data") -> bool:
	op = normalize_operator(operator)
	if op == "is set":
		return actual not in (None, "", 0, 0.0) if fieldtype not in NUMERIC_TYPES else actual is not None
	if op == "is not set":
		return actual in (None, "") if fieldtype in NUMERIC_TYPES else actual in (None, "", 0)

	numeric = fieldtype in NUMERIC_TYPES
	if numeric:
		a = _to_float(actual)
		if op in ("in", "not in"):
			opts = [_to_float(v) for v in split_list(value)]
			hit = a in opts
			return hit if op == "in" else not hit
		v = _to_float(value)
		if a is None or v is None:
			return False  # unknown metric never triggers a rule
		if op == "=":
			return abs(a - v) < 1e-9
		if op == "!=":
			return abs(a - v) >= 1e-9
		if op == ">":
			return a > v
		if op == ">=":
			return a >= v
		if op == "<":
			return a < v
		if op == "<=":
			return a <= v
		if op == "between":
			hi = _to_float(value_to)
			return hi is not None and v <= a <= hi
		if op in ("contains", "not contains"):
			hit = str(v) in str(a)
			return hit if op == "contains" else not hit
		return False

	a_s = "" if actual is None else str(actual)
	v_s = "" if value is None else str(value)
	if op == "=":
		return a_s.lower() == v_s.lower()
	if op == "!=":
		return a_s.lower() != v_s.lower()
	if op in ("in", "not in"):
		hit = a_s.lower() in [x.lower() for x in split_list(value)]
		return hit if op == "in" else not hit
	if op in ("contains", "not contains"):
		hit = v_s.lower() in a_s.lower()
		return hit if op == "contains" else not hit
	if op in (">", ">=", "<", "<=", "between"):
		if not a_s:
			return False
		if op == ">":
			return a_s > v_s
		if op == ">=":
			return a_s >= v_s
		if op == "<":
			return a_s < v_s
		if op == "<=":
			return a_s <= v_s
		return v_s <= a_s <= str(value_to or "")
	return False


def evaluate(
	conditions: list[Mapping[str, Any]],
	getter: Callable[[str], Any],
	fieldtypes: Mapping[str, str] | None = None,
	match: str = "All",
) -> tuple[bool, list[dict[str, Any]]]:
	"""Evaluate conditions. Returns (triggered, per-condition details)."""
	fieldtypes = fieldtypes or {}
	details: list[dict[str, Any]] = []
	for c in conditions:
		fn = c.get("fieldname")
		ft = fieldtypes.get(fn) or (VIRTUAL_FIELDS[fn][1] if fn in VIRTUAL_FIELDS else "Data")
		actual = getter(fn)
		ok = evaluate_condition(actual, c.get("operator"), c.get("value"), c.get("value_to"), ft)
		details.append({"fieldname": fn, "operator": c.get("operator"), "value": c.get("value"), "actual": actual, "result": ok})
	if not details:
		return False, details
	results = [d["result"] for d in details]
	triggered = any(results) if (match or "All").lower() == "any" else all(results)
	return triggered, details


# ---------------------------------------------------------------- validation
def validate_conditions(
	conditions: list[Mapping[str, Any]], fields_meta: Mapping[str, Mapping[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
	"""Keep only conditions whose field and operator are valid.

	``fields_meta``: fieldname -> {"fieldtype", "label", "options"}.
	"""
	clean: list[dict[str, Any]] = []
	warnings: list[str] = []
	for raw in conditions or []:
		fn = str(raw.get("fieldname") or "").strip()
		if fn not in fields_meta and fn not in VIRTUAL_FIELDS:
			guess = match_field(fn, fields_meta)
			if guess:
				warnings.append(f"Field '{fn}' mapped to '{guess}'.")
				fn = guess
			else:
				warnings.append(f"Unknown field '{fn}' dropped.")
				continue
		try:
			op = normalize_operator(raw.get("operator"))
		except RuleError as e:
			warnings.append(str(e) + " — condition dropped.")
			continue
		ft = (fields_meta.get(fn) or {}).get("fieldtype") or (VIRTUAL_FIELDS.get(fn, ("", "Data"))[1])
		value = raw.get("value")
		value_to = raw.get("value_to")
		if op not in UNARY_OPERATORS:
			if value in (None, ""):
				warnings.append(f"Condition on '{fn}' has no value — dropped.")
				continue
			if ft in NUMERIC_TYPES and op not in ("in", "not in", "contains", "not contains"):
				if _to_float(value) is None:
					warnings.append(f"Value '{value}' for '{fn}' is not numeric — dropped.")
					continue
				value = _num_str(_to_float(value))
				if op == "between":
					if _to_float(value_to) is None:
						warnings.append(f"'between' on '{fn}' needs an upper bound — dropped.")
						continue
					value_to = _num_str(_to_float(value_to))
			opts = (fields_meta.get(fn) or {}).get("options")
			if ft == "Select" and opts and op in ("=", "!="):
				allowed = [o for o in str(opts).split("\n") if o]
				hit = [o for o in allowed if o.lower() == str(value).lower()]
				if hit:
					value = hit[0]
				else:
					warnings.append(f"'{value}' is not an option of '{fn}'.")
		else:
			value, value_to = None, None
		if isinstance(value, (list, tuple)):
			value = ", ".join(str(v) for v in value)
		clean.append({"fieldname": fn, "operator": op, "value": None if value is None else str(value), "value_to": None if value_to in (None, "") else str(value_to)})
	return clean, warnings


def _num_str(v: float | None) -> str:
	if v is None:
		return ""
	return str(int(v)) if float(v).is_integer() else str(v)


def match_field(text: str, fields_meta: Mapping[str, Mapping[str, Any]]) -> str | None:
	"""Fuzzy map free text to a fieldname via labels and fieldnames."""
	t = (text or "").strip().lower().replace("_", " ")
	if not t:
		return None
	index: dict[str, str] = {}
	for fn, meta in fields_meta.items():
		index[fn.lower().replace("_", " ")] = fn
		label = str((meta or {}).get("label") or "").lower()
		if label:
			index[label] = fn
	for vf, (label, _ft, _d) in VIRTUAL_FIELDS.items():
		index[label.lower()] = vf
		index[vf[1:].replace("_", " ")] = vf
	if t in index:
		return index[t]
	best = difflib.get_close_matches(t, list(index.keys()), n=1, cutoff=0.78)
	return index[best[0]] if best else None


# ---------------------------------------------------------------- rendering
def _py_literal(value: Any, numeric: bool) -> str:
	if numeric:
		f = _to_float(value)
		return _num_str(f) if f is not None else "0"
	return repr(str(value))


def render_condition(c: Mapping[str, Any], fieldtype: str) -> str:
	fn = c["fieldname"]
	op = normalize_operator(c["operator"])
	numeric = fieldtype in NUMERIC_TYPES
	# computed metrics render as metric("@name"): valid Python, but only AlphaX can evaluate it
	raw = f'metric("{fn}")' if fn.startswith("@") else f'doc.get("{fn}")'
	ref = f"({raw} or 0)" if numeric else f'({raw} or "")'
	if op == "is set":
		return f"bool({raw})"
	if op == "is not set":
		return f"not {raw}"
	if op in ("in", "not in"):
		items = ", ".join(_py_literal(v, numeric) for v in split_list(c.get("value")))
		return f"{ref} {op} [{items}]"
	if op in ("contains", "not contains"):
		neg = "not " if op == "not contains" else ""
		return f"{_py_literal(c.get('value'), False)} {neg}in str({ref})"
	if op == "between":
		return f"{_py_literal(c.get('value'), numeric)} <= {ref} <= {_py_literal(c.get('value_to'), numeric)}"
	pyop = "==" if op == "=" else op
	return f"{ref} {pyop} {_py_literal(c.get('value'), numeric)}"


def render_expression(
	conditions: list[Mapping[str, Any]], fieldtypes: Mapping[str, str] | None = None, match: str = "All"
) -> tuple[str, bool]:
	"""Return (expression, portable). Portable = usable in a Workflow Transition condition."""
	fieldtypes = fieldtypes or {}
	parts: list[str] = []
	portable = True
	for c in conditions:
		fn = c.get("fieldname") or ""
		if fn.startswith("@"):
			portable = False
			ft = VIRTUAL_FIELDS.get(fn, ("", "Float"))[1]
			parts.append(render_condition(c, ft))
			continue
		ft = fieldtypes.get(fn) or "Data"
		parts.append(render_condition(c, ft))
	joiner = " or " if (match or "All").lower() == "any" else " and "
	expr = joiner.join(f"({p})" if len(parts) > 1 else p for p in parts)
	return expr, portable


# ---------------------------------------------------------------- heuristic parser
_NUM = r"\$?\s*(?P<num>-?\d[\d,]*(?:\.\d+)?)\s*(?P<mult>k|m)?\b\s*(?P<pct>%|percent)?"
_OP_WORDS: list[tuple[str, str]] = [
	(r"greater than or equal to|at least|>=|no less than|minimum of", ">="),
	(r"less than or equal to|at most|<=|no more than|maximum of|up to", "<="),
	(r"greater than|more than|above|over|exceeds?|exceeding|higher than|>", ">"),
	(r"less than|below|under|lower than|fewer than|<", "<"),
	(r"not equal to|is not|isn't|!=|<>", "!="),
	(r"equal to|equals?|=|is", "="),
]

_SUBJECT_SYNONYMS: list[tuple[str, str]] = [
	(r"gross\s*margin|margin", "@gross_margin_pct"),
	(r"discount", "@max_item_discount_pct"),
	(r"credit\s*utili[sz]ation|credit usage", "@credit_utilization_pct"),
	(r"concentration|share of sales", "@customer_concentration_pct"),
	(r"outstanding|receivable|overdue balance", "@customer_outstanding"),
	(r"credit limit", "@credit_limit"),
	(r"days open|age|older than", "@days_open"),
	(r"lines?|items? count|number of items", "@item_count"),
	(r"amount|total|value|grand total|orders?|invoices?|quotations?|deals?|opportunit(?:y|ies)|entries|po|purchase orders?", "@document_amount"),
]


def _detect_rule_type(text: str) -> str:
	t = text.lower()
	if re.search(r"\b(approv\w*|gate|before approving|transition)\b", t):
		return "Workflow Gate"
	if re.search(r"\b(on submit|before submit|when submitting)\b", t):
		return "Block on Submit"
	if re.search(r"\b(block|prevent|stop|reject|disallow|don'?t allow|do not allow|forbid)\b", t):
		return "Block on Save"
	return "Warn on Save"


def _subject_to_field(subject: str, fields_meta: Mapping[str, Mapping[str, Any]]) -> str | None:
	s = subject.lower()
	for pattern, field in _SUBJECT_SYNONYMS:
		if re.search(pattern, s):
			return field
	words = re.findall(r"[a-z][a-z ]+", s)
	for w in reversed(words):
		hit = match_field(w.strip(), fields_meta)
		if hit:
			return hit
	return None


def heuristic_parse(text: str, fields_meta: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
	"""Offline NL -> rule proposal. Used when no model is configured or as a cross-check."""
	raw = (text or "").strip()
	t = raw.lower()
	conditions: list[dict[str, Any]] = []

	if re.search(r"(credit limit (is |was )?(exceeded|breached|crossed))|over (the )?credit limit|exceeds? (the )?credit limit", t):
		conditions.append({"fieldname": "@credit_utilization_pct", "operator": ">", "value": "100"})

	op_alt = "|".join(f"(?:{p})" for p, _ in _OP_WORDS)
	pattern = re.compile(rf"(?P<subject>[a-z%$ _/'-]{{2,60}}?)\s+(?P<op>{op_alt})\s+{_NUM}", re.IGNORECASE)
	for m in pattern.finditer(t):
		subject = m.group("subject")
		if "credit limit" in subject and conditions and conditions[0]["fieldname"] == "@credit_utilization_pct":
			continue
		op_text = m.group("op").strip()
		op = next(o for p, o in _OP_WORDS if re.fullmatch(p, op_text))
		num = _to_float(m.group("num"))
		if num is None:
			continue
		mult = {"k": 1_000, "m": 1_000_000}.get((m.group("mult") or "").lower(), 1)
		field = _subject_to_field(subject, fields_meta)
		if not field:
			continue
		if field == "@document_amount" and "@document_amount" not in fields_meta:
			for cand in ("base_grand_total", "base_opportunity_amount", "total_debit", "base_paid_amount", "grand_total"):
				if cand in fields_meta:
					field = cand
					break
		conditions.append({"fieldname": field, "operator": op, "value": _num_str(num * mult)})

	clean, warnings = validate_conditions(conditions, fields_meta)
	rule_type = _detect_rule_type(t)
	expression_only = bool(re.search(r"\bauto[- ]?approv", t))
	if expression_only:
		warnings.append(
			"Auto-approval is delivered as a Workflow Transition condition to paste on the Approve transition; "
			"AlphaX never moves documents through approvals on its own."
		)
	return {
		"title": raw[:80] or "Rule",
		"rule_type": rule_type,
		"match": "All",
		"conditions": clean,
		"message": raw[:240],
		"confidence": 0.55 if clean else 0.0,
		"expression_only": expression_only,
		"warnings": warnings,
		"source": "heuristic",
	}
