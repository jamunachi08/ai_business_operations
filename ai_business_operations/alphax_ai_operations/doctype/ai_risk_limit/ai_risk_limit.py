# Copyright (c) 2026, AlphaX — Neotec Integrated Solutions
# License: see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from ai_business_operations.risk.engine import CUSTOMER_LIMITS, PERCENT_LIMITS, clear_cache

CUSTOMER_DOCTYPES = {"Sales Order", "Quotation", "Opportunity", "Sales Invoice", "Payment Entry"}
MARGIN_DOCTYPES = {"Sales Order", "Quotation", "Sales Invoice"}
DISCOUNT_DOCTYPES = {"Sales Order", "Quotation", "Sales Invoice", "Purchase Order", "Purchase Invoice"}


class AIRiskLimit(Document):
	def validate(self):
		if self.limit_type in CUSTOMER_LIMITS and self.applies_to not in CUSTOMER_DOCTYPES:
			frappe.throw(_("{0} needs a customer, so it cannot apply to {1}.").format(_(self.limit_type), _(self.applies_to)))
		if self.limit_type == "Min Gross Margin %" and self.applies_to not in MARGIN_DOCTYPES:
			frappe.throw(_("Gross margin limits apply to Sales Orders, Quotations and Sales Invoices."))
		if self.limit_type == "Max Discount %" and self.applies_to not in DISCOUNT_DOCTYPES:
			frappe.throw(_("Discount limits apply to selling and buying documents with items."))
		if self.limit_type in PERCENT_LIMITS and not (0 <= (self.threshold or 0) <= 1000):
			frappe.throw(_("Percentage thresholds are entered as 0-100 (e.g. 20 for 20%)."))
		if (self.threshold or 0) < 0:
			frappe.throw(_("Threshold cannot be negative."))
		if self.enforce_on == "Submit" and not frappe.get_meta(self.applies_to).is_submittable:
			frappe.throw(_("{0} is not submittable; use Save or Workflow Transition.").format(_(self.applies_to)))
		if self.enforce_on != "Workflow Transition":
			self.workflow_state = None

	def on_update(self):
		clear_cache()

	def on_trash(self):
		clear_cache()
