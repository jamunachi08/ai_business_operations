frappe.ui.form.on("AI Business Rule", {
	refresh(frm) {
		frm.add_custom_button(__("Open Rule Builder"), () => frappe.set_route("ai-rule-builder", { rule: frm.doc.name }));
		if (frm.doc.portable_expression && frm.doc.generated_expression) {
			frm.add_custom_button(__("Copy Expression"), () => frappe.utils.copy_to_clipboard(frm.doc.generated_expression));
		}
	},
});
