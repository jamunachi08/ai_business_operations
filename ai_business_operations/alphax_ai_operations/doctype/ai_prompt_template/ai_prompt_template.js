frappe.ui.form.on("AI Prompt Template", {
	load_default_btn(frm) {
		if (!frm.doc.endpoint) return frappe.msgprint(__("Choose an endpoint first."));
		frappe.call({
			method: "ai_business_operations.alphax_ai_operations.doctype.ai_prompt_template.ai_prompt_template.get_default_prompt",
			args: { endpoint: frm.doc.endpoint },
		}).then((r) => frm.set_value("system_prompt", r.message || ""));
	},
});
