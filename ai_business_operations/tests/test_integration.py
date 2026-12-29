"""Bench integration tests.

bench --site <test-site> set-config allow_tests true
bench --site <test-site> run-tests --app ai_business_operations
"""

from unittest.mock import MagicMock, patch

import frappe

try:  # v16
	from frappe.tests import IntegrationTestCase as BaseTestCase
except ImportError:  # v15
	from frappe.tests.utils import FrappeTestCase as BaseTestCase

from ai_business_operations.ai import llm
from ai_business_operations.risk import engine
from ai_business_operations.rules import runner


def _settings(**kw):
	s = frappe.get_single("AI Operations Settings")
	s.update({"enabled": 1, "provider": "OpenAI Compatible", "base_url": "https://llm.test/v1", "model_fast": "m-fast",
		"model_smart": "m-smart", "cache_ttl_seconds": 0, "requests_per_minute": 0, "daily_token_budget": 0,
		"risk_enforcement": "Enforce", **kw})
	if "api_key" not in kw:
		s.api_key = "test-key"
	s.flags.ignore_mandatory = True
	s.save(ignore_permissions=True)
	frappe.clear_document_cache("AI Operations Settings", "AI Operations Settings")
	return s


class TestBusinessRules(BaseTestCase):
	def setUp(self):
		_settings()
		frappe.db.delete("AI Business Rule")
		runner.clear_cache()

	def tearDown(self):
		frappe.db.delete("AI Business Rule")
		runner.clear_cache()
		frappe.db.rollback()

	def _rule(self, rule_type, conditions, **kw):
		doc = frappe.get_doc({"doctype": "AI Business Rule", "title": "t", "reference_doctype": "ToDo", "rule_type": rule_type,
			"message": "Rule hit for {name}", "conditions": conditions, **kw})
		doc.insert(ignore_permissions=True)
		return doc

	def test_block_on_save(self):
		r = self._rule("Block on Save", [{"fieldname": "priority", "operator": "=", "value": "high"}])
		self.assertEqual(r.conditions[0].value, "High")  # normalised to Select option
		self.assertIn('doc.get("priority")', r.generated_expression)
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc({"doctype": "ToDo", "description": "x", "priority": "High"}).insert()
		frappe.get_doc({"doctype": "ToDo", "description": "x", "priority": "Low"}).insert()

	def test_warn_does_not_block(self):
		self._rule("Warn on Save", [{"fieldname": "description", "operator": "contains", "value": "urgent"}])
		frappe.get_doc({"doctype": "ToDo", "description": "very URGENT thing"}).insert()

	def test_invalid_condition_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			self._rule("Warn on Save", [{"fieldname": "no_such_field_zz", "operator": "=", "value": "1"}])


class TestRiskEngine(BaseTestCase):
	def setUp(self):
		_settings()
		frappe.db.delete("AI Risk Limit")
		engine.clear_cache()
		frappe.get_doc({"doctype": "AI Risk Limit", "limit_name": "JE cap", "applies_to": "Journal Entry",
			"limit_type": "Max Document Amount", "threshold": 1000, "action": "Block", "enforce_on": "Save"}).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.db.delete("AI Risk Limit")
		engine.clear_cache()
		frappe.db.rollback()

	def test_evaluate_and_block(self):
		je = frappe.new_doc("Journal Entry")
		je.total_debit = 5000
		res = engine.evaluate(je, "Save")
		self.assertEqual(len(res), 1)
		self.assertTrue(res[0].breached)
		self.assertEqual(engine.risk_score(res), 100.0)
		self.assertEqual(engine.evaluate(je, "Submit"), [])  # limit only on Save
		with patch("frappe.get_roles", return_value=["Accounts User"]):
			with self.assertRaises(frappe.ValidationError):
				engine.enforce(je, "Save")

	def test_override_role(self):
		je = frappe.new_doc("Journal Entry")
		je.total_debit = 5000
		with patch("frappe.get_roles", return_value=["AI Risk Approver"]):
			engine.enforce(je, "Save")  # does not raise

	def test_warn_only_mode(self):
		_settings(risk_enforcement="Warn Only")
		je = frappe.new_doc("Journal Entry")
		je.total_debit = 5000
		with patch("frappe.get_roles", return_value=["Accounts User"]):
			engine.enforce(je, "Save")

	def test_under_limit(self):
		je = frappe.new_doc("Journal Entry")
		je.total_debit = 500
		res = engine.evaluate(je, "Save")
		self.assertFalse(res[0].breached)
		self.assertEqual(engine.risk_score(res), 50.0)


class TestLLM(BaseTestCase):
	def setUp(self):
		_settings()

	def test_chat_json_with_repair(self):
		replies = iter([
			{"choices": [{"message": {"content": "Here you go: not json"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}},
			{"choices": [{"message": {"content": '```json\n{"ok": true}\n```'}}], "usage": {}},
		])

		def fake_post(url, headers=None, json=None, timeout=None, stream=False):
			self.assertTrue(url.endswith("/chat/completions"))
			resp = MagicMock(status_code=200)
			resp.json.return_value = next(replies)
			return resp

		with patch("ai_business_operations.ai.llm.requests.post", side_effect=fake_post):
			data, res = llm.chat_json([{"role": "user", "content": "hi"}], endpoint="test")
		self.assertEqual(data, {"ok": True})
		self.assertTrue(frappe.db.exists("AI Request Log", {"endpoint": "test", "status": "Success"}))

	def test_retry_then_error(self):
		resp = MagicMock(status_code=503, text="busy", headers={"retry-after": "0"})
		_settings(max_retries=1)
		with patch("ai_business_operations.ai.llm.requests.post", return_value=resp) as p, patch("ai_business_operations.ai.llm.time.sleep"):
			with self.assertRaises(llm.LLMError):
				llm.chat([{"role": "user", "content": "x"}], endpoint="test", use_cache=False)
			self.assertEqual(p.call_count, 2)

	def test_briefing_fallback_without_provider(self):
		_settings(provider="Anthropic", api_key="")
		from ai_business_operations.api.briefing import get_briefing

		if not frappe.db.get_value("Company", {}, "name"):
			self.skipTest("needs a Company")
		r = get_briefing(refresh=1)
		self.assertEqual(r["source"], "fallback")
		self.assertTrue(r["structured"]["sections"])
