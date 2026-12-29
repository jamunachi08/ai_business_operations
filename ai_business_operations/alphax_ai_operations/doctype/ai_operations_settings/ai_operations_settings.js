frappe.ui.form.on("AI Operations Settings", {
	test_connection_btn(frm) {
		const path = "ai_business_operations.alphax_ai_operations.doctype.ai_operations_settings.ai_operations_settings.";
		frappe.call({ method: path + "test_connection", freeze: true, freeze_message: __("Calling the model...") }).then((r) => {
			const m = r.message || {};
			if (m.ok) frappe.msgprint({ title: __("Connected"), indicator: "green", message: __("Model {0} replied in {1} ms.", [m.model, m.latency_ms]) });
			else frappe.msgprint({ title: __("Connection failed"), indicator: "red", message: frappe.utils.escape_html(m.error || "") });
		});
	},
	install_workflow_btn(frm) {
		const path = "ai_business_operations.alphax_ai_operations.doctype.ai_operations_settings.ai_operations_settings.";
		frappe.confirm(__("Create an inactive 'AlphaX Quotation Approval' workflow you can review and activate?"), () =>
			frappe.call({ method: path + "install_workflow_template", freeze: true }).then((r) => frappe.msgprint(r.message.message)));
	},
	restrict_fields_btn(frm) {
		const path = "ai_business_operations.alphax_ai_operations.doctype.ai_operations_settings.ai_operations_settings.";
		frappe.confirm(__("Move the AI Insights fields to permission level 1 and grant read access to AI roles, System Manager, Sales Manager and Accounts Manager? This copies the standard permissions of those DocTypes into custom permissions."), () =>
			frappe.call({ method: path + "restrict_ai_fields", freeze: true }).then((r) => frappe.msgprint(r.message.message)));
	},
});
