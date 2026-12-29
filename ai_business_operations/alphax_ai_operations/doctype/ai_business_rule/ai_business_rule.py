# Copyright (c) 2026, AlphaX — Neotec Integrated Solutions
# License: see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from ai_business_operations.rules import dsl
from ai_business_operations.rules.runner import clear_cache


class AIBusinessRule(Document):
	def validate(self):
		from ai_business_operations.api.rule_builder import fields_meta

		meta = frappe.get_meta(self.reference_doctype)
		if meta.istable or meta.issingle:
			frappe.throw(_("Rules apply to regular DocTypes, not child tables or single settings."))
		if self.rule_type == "Block on Submit" and not meta.is_submittable:
			frappe.throw(_("{0} is not submittable.").format(_(self.reference_doctype)))
		fm = fields_meta(self.reference_doctype)
		raw = [{"fieldname": c.fieldname, "operator": c.operator, "value": c.value, "value_to": c.value_to} for c in self.conditions]
		clean, warnings = dsl.validate_conditions(raw, fm)
		if len(clean) != len(raw):
			frappe.throw(_("Some conditions are invalid:") + "<br>" + "<br>".join(frappe.utils.escape_html(w) for w in warnings))
		for row, c in zip(self.conditions, clean):
			row.fieldname, row.operator, row.value, row.value_to = c["fieldname"], c["operator"], c["value"], c["value_to"]
		expr, portable = dsl.render_expression(clean, {k: v["fieldtype"] for k, v in fm.items()}, self.match or "All")
		self.generated_expression = expr
		self.portable_expression = 1 if portable else 0
		if self.rule_type != "Workflow Gate":
			self.workflow_state = None
		if self.expression_only and not portable:
			frappe.throw(_("Expression-only rules must use real fields (no @ metrics) so the expression works in a Workflow condition."))

	def on_update(self):
		clear_cache()

	def on_trash(self):
		clear_cache()
