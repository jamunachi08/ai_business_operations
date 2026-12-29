# Copyright (c) 2026, AlphaX — Neotec Integrated Solutions
# License: see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class AIOperationsSettings(Document):
	def validate(self):
		if self.provider == "OpenAI Compatible" and not self.base_url:
			self.base_url = "https://api.openai.com/v1"
		if self.provider == "Azure OpenAI" and not self.base_url:
			frappe.throw(_("Azure OpenAI needs the resource endpoint as Base URL."))
		for f in ("requests_per_minute", "daily_token_budget", "cache_ttl_seconds", "log_retention_days", "query_row_limit"):
			if (self.get(f) or 0) < 0:
				self.set(f, 0)
		self.query_row_limit = min(max(int(self.query_row_limit or 500), 10), 2000)
		self.temperature = min(max(float(self.temperature or 0), 0.0), 1.5)

	def on_update(self):
		frappe.clear_document_cache(self.doctype, self.name)
		frappe.publish_realtime("alphax_ai_settings_changed", {}, after_commit=True)


@frappe.whitelist()
def test_connection():
	frappe.only_for("System Manager")
	from ai_business_operations.ai import llm

	try:
		return llm.test_connection()
	except llm.LLMError as e:
		return {"ok": False, "error": str(e)[:500]}


@frappe.whitelist()
def install_workflow_template():
	frappe.only_for("System Manager")
	from ai_business_operations.install import install_quotation_workflow

	return install_quotation_workflow()


@frappe.whitelist()
def restrict_ai_fields():
	frappe.only_for("System Manager")
	from ai_business_operations.install import restrict_ai_fields as _restrict

	return _restrict()
