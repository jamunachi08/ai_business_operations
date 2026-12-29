"""Unit tests for the framework-free core (rule language, stats, JSON parsing).

Run inside a bench:   bench --site <site> run-tests --module ai_business_operations.tests.test_pure_core
Run standalone:       python -m unittest ai_business_operations.tests.test_pure_core
"""

import unittest
from datetime import date

from ai_business_operations.ai import jsonx
from ai_business_operations.analytics import queryplan, stats
from ai_business_operations.rules import dsl

SO_META = {
	"base_grand_total": {"fieldtype": "Currency", "label": "Grand Total (Company Currency)"},
	"grand_total": {"fieldtype": "Currency", "label": "Grand Total"},
	"customer": {"fieldtype": "Link", "label": "Customer"},
	"status": {"fieldtype": "Select", "label": "Status", "options": "Draft\nTo Deliver and Bill\nCompleted\nClosed"},
	"order_type": {"fieldtype": "Select", "label": "Order Type", "options": "Sales\nMaintenance\nShopping Cart"},
	"delivery_date": {"fieldtype": "Date", "label": "Delivery Date"},
}


class TestJsonX(unittest.TestCase):
	def test_fenced(self):
		self.assertEqual(jsonx.extract_json('Sure!\n```json\n{"a": 1}\n```\nDone'), {"a": 1})

	def test_embedded_with_trailing_comma(self):
		self.assertEqual(jsonx.extract_json('Result: {"a": [1, 2,], "b": "x}"} thanks', dict), {"a": [1, 2], "b": "x}"})

	def test_expect_list(self):
		self.assertEqual(jsonx.extract_json('{"k":1} and [1,2]', list), [1, 2])

	def test_none(self):
		self.assertIsNone(jsonx.extract_json("no json here"))

	def test_clamp(self):
		self.assertEqual(jsonx.clamp01(75), 0.75)
		self.assertEqual(jsonx.clamp01("x"), 0.5)


class TestStats(unittest.TestCase):
	def test_pearson(self):
		self.assertAlmostEqual(stats.pearson([1, 2, 3, 4], [2, 4, 6, 8]), 1.0)
		self.assertAlmostEqual(stats.pearson([1, 2, 3, 4], [8, 6, 4, 2]), -1.0)
		self.assertIsNone(stats.pearson([1, 1, 1], [1, 2, 3]))

	def test_lag(self):
		xs = [0, 1, 0, 3, 0, 5, 0, 2, 0, 4, 0, 1, 0]
		ys = [0] + xs[:-1]  # ys lags xs by one period
		r, lag = stats.lagged_correlation(xs, ys, max_lag=3, min_points=6)
		self.assertEqual(lag, 1)
		self.assertGreater(r, 0.99)

	def test_bucket(self):
		rows = [(date(2026, 12, 7), 10), ("2026-12-09", 5), (date(2026, 12, 14), 1)]
		self.assertEqual(stats.bucket_weekly(rows, date(2026, 12, 7), 3), [15.0, 1.0, 0.0])

	def test_hhi_and_z(self):
		self.assertAlmostEqual(stats.hhi([50, 50]), 0.5)
		self.assertAlmostEqual(stats.zscore(10, [1, 2, 3, 4, 5]), (10 - 3) / stats.stdev([1, 2, 3, 4, 5]))
		self.assertEqual(stats.median([3, 1, 2, 10]), 2.5)


class TestRuleDSL(unittest.TestCase):
	def test_evaluate_numeric_and_select(self):
		doc = {"base_grand_total": 1500, "status": "Draft"}
		conds = [
			{"fieldname": "base_grand_total", "operator": ">", "value": "1000"},
			{"fieldname": "status", "operator": "=", "value": "draft"},
		]
		ok, details = dsl.evaluate(conds, doc.get, {k: v["fieldtype"] for k, v in SO_META.items()})
		self.assertTrue(ok)
		self.assertEqual(len(details), 2)

	def test_unknown_metric_never_triggers(self):
		ok, _ = dsl.evaluate([{"fieldname": "@credit_utilization_pct", "operator": ">", "value": "100"}], lambda f: None)
		self.assertFalse(ok)

	def test_any_match(self):
		ok, _ = dsl.evaluate(
			[{"fieldname": "a", "operator": ">", "value": 5}, {"fieldname": "b", "operator": "=", "value": "x"}],
			{"a": 1, "b": "x"}.get,
			{"a": "Float"},
			match="Any",
		)
		self.assertTrue(ok)

	def test_between_and_in(self):
		self.assertTrue(dsl.evaluate_condition(15, "between", 10, 20, "Float"))
		self.assertTrue(dsl.evaluate_condition("Sales", "in", "Sales, Maintenance", None, "Select"))
		self.assertTrue(dsl.evaluate_condition("", "is not set", None, None, "Data"))

	def test_validate_maps_and_drops(self):
		clean, warnings = dsl.validate_conditions(
			[
				{"fieldname": "Grand Total", "operator": "gt", "value": "1,000"},
				{"fieldname": "nonsense_xyz", "operator": "=", "value": 1},
				{"fieldname": "status", "operator": "=", "value": "closed"},
				{"fieldname": "base_grand_total", "operator": ">", "value": "abc"},
			],
			SO_META,
		)
		self.assertEqual(clean[0], {"fieldname": "grand_total", "operator": ">", "value": "1000", "value_to": None})
		self.assertEqual(clean[1]["value"], "Closed")
		self.assertEqual(len(clean), 2)
		self.assertTrue(any("dropped" in w for w in warnings))

	def test_render_expression(self):
		expr, portable = dsl.render_expression(
			[
				{"fieldname": "base_grand_total", "operator": ">", "value": "1000"},
				{"fieldname": "status", "operator": "in", "value": "Draft, Closed"},
			],
			{"base_grand_total": "Currency", "status": "Select"},
		)
		self.assertTrue(portable)
		doc = {"base_grand_total": 5000, "status": "Draft"}
		self.assertTrue(eval(expr, {}, {"doc": doc}))  # noqa: S307 - test only
		doc["status"] = "Completed"
		self.assertFalse(eval(expr, {}, {"doc": doc}))  # noqa: S307
		expr2, portable2 = dsl.render_expression([{"fieldname": "@gross_margin_pct", "operator": "<", "value": "20"}, {"fieldname": "status", "operator": "is set"}])
		self.assertFalse(portable2)
		compile(expr2, "<rule>", "eval")  # valid Python even when not portable
		self.assertTrue(eval(expr2, {"metric": lambda k: 12.5}, {"doc": {"status": "Draft"}}))  # noqa: S307

	def test_heuristic_examples_from_spec(self):
		r1 = dsl.heuristic_parse("Flag sales orders where credit limit exceeded", SO_META)
		self.assertEqual(r1["rule_type"], "Warn on Save")
		self.assertEqual(r1["conditions"][0]["fieldname"], "@credit_utilization_pct")

		r2 = dsl.heuristic_parse("Warn if gross margin < 20%", SO_META)
		self.assertEqual(r2["conditions"], [{"fieldname": "@gross_margin_pct", "operator": "<", "value": "20", "value_to": None}])

		r3 = dsl.heuristic_parse("Auto-approve orders under $1000", SO_META)
		self.assertTrue(r3["expression_only"])
		self.assertEqual(r3["conditions"][0]["fieldname"], "base_grand_total")
		self.assertEqual(r3["conditions"][0]["operator"], "<")

		r4 = dsl.heuristic_parse("Block orders above 250k when discount exceeds 15 percent", SO_META)
		self.assertEqual(r4["rule_type"], "Block on Save")
		fields = {c["fieldname"]: c for c in r4["conditions"]}
		self.assertEqual(fields["base_grand_total"]["value"], "250000")
		self.assertEqual(fields["@max_item_discount_pct"]["value"], "15")


class TestQueryPlan(unittest.TestCase):
	META = {"Sales Invoice": {"customer": "Link", "posting_date": "Date", "base_grand_total": "Currency", "status": "Select", "outstanding_amount": "Currency"}}

	def _v(self, plan):
		return queryplan.validate_plan(plan, {"Sales Invoice"}, lambda dt: self.META[dt], date(2026, 12, 21), 500)

	def test_rejects_unknown_doctype_and_sql(self):
		with self.assertRaises(queryplan.PlanError):
			self._v({"doctype": "User", "fields": ["name"]})
		p = self._v({"doctype": "Sales Invoice", "fields": ["customer", "sum(base_grand_total)", "name; drop table x"],
			"filters": [["posting_date", "=", "this_month"], ["customer", "union select", "x"], ["status", "in", "Paid, Overdue"]]})
		self.assertEqual(p["fields"], ["name", "customer"])
		self.assertIn(["posting_date", "between", ["2026-12-01", "2026-12-21"]], p["filters"])
		self.assertIn(["status", "in", ["Paid", "Overdue"]], p["filters"])
		self.assertEqual(len(p["filters"]), 2)

	def test_aggregate(self):
		p = self._v({"doctype": "Sales Invoice", "group_by": "customer", "aggregate": {"function": "sum", "field": "outstanding_amount"}, "limit": 5})
		self.assertEqual(p["limit"], 500)
		rows = [{"customer": "A", "outstanding_amount": 10}, {"customer": "B", "outstanding_amount": 30}, {"customer": "A", "outstanding_amount": 5}]
		out = queryplan.aggregate_rows(rows, p["group_by"], p["aggregate"])
		self.assertEqual(out[0], {"value": 30.0, "count": 1, "customer": "B"})
		self.assertEqual(out[1]["value"], 15.0)
		with self.assertRaises(queryplan.PlanError):
			self._v({"doctype": "Sales Invoice", "aggregate": {"function": "sum", "field": "customer"}})

	def test_relative_dates(self):
		self.assertEqual(queryplan.resolve_relative("last_month", date(2026, 3, 15)), (date(2026, 2, 1), date(2026, 2, 28)))
		self.assertEqual(queryplan.resolve_relative("this quarter", date(2026, 8, 9)), (date(2026, 7, 1), date(2026, 8, 9)))
		self.assertIsNone(queryplan.resolve_relative("next decade", date(2026, 1, 1)))


if __name__ == "__main__":
	unittest.main()
