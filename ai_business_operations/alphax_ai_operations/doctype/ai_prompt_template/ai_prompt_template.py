# Copyright (c) 2026, AlphaX — Neotec Integrated Solutions
# License: see license.txt

import frappe
from frappe.model.document import Document

from ai_business_operations.ai.prompts import DEFAULTS, clear_prompt_cache


class AIPromptTemplate(Document):
	def on_update(self):
		clear_prompt_cache(self.endpoint)

	def on_trash(self):
		clear_prompt_cache(self.endpoint)


@frappe.whitelist()
def get_default_prompt(endpoint: str) -> str:
	return DEFAULTS.get(endpoint, "")
