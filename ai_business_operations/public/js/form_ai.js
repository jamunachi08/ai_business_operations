// AlphaX AI Operations — form actions for Sales Order, Quotation, Opportunity, Sales Invoice, Purchase Order
(function () {
	// Frappe evaluates doctype_js once per DocType; register all handlers only on the first evaluation.
	if (window.__alphax_ai_form_registered) return;
	window.__alphax_ai_form_registered = true;
	const DEAL = ["Opportunity", "Quotation", "Sales Order"];

	function ai_allowed() {
		return frappe.boot.alphax_ai && frappe.boot.alphax_ai.enabled && window.alphax_ai && alphax_ai.call;
	}

	function show_dialog(title, html) {
		const d = new frappe.ui.Dialog({ title, size: "large" });
		d.$body.html(`<div class="axai-dialog">${html}</div>`);
		d.show();
		return d;
	}

	function busy_dialog(title) {
		return show_dialog(title, `<div class="axai-loading" role="status"><span class="axai-spinner"></span> ${__("Analysing…")}</div>`);
	}

	function add_buttons(frm) {
		if (!ai_allowed() || frm.is_new()) return;
		const group = __("AI");
		if (DEAL.includes(frm.doctype)) {
			frm.add_custom_button(__("Deal Summary"), () => {
				frappe.prompt(
					[{ fieldname: "notes", fieldtype: "Small Text", label: __("Extra notes or call transcript (optional)") }],
					(v) => {
						const d = busy_dialog(__("Deal summary — {0}", [frm.docname]));
						alphax_ai.call("deal_summary.generate_summary", { doctype: frm.doctype, docname: frm.docname, notes: v.notes || "" }).then(
							(r) => {
								d.$body.html(`<div class="axai-dialog">${alphax_ai.render_deal(r)}</div>`);
								frm.reload_doc();
								alphax_ai.sync.send("ai_result", { kind: "deal", doctype: frm.doctype, name: frm.docname });
							},
							(e) => d.$body.html(`<div class="axai-error">${alphax_ai.esc(alphax_ai.err_text(e))}</div>`)
						);
					},
					__("Deal summary"),
					__("Analyse")
				);
			}, group);
		}
		frm.add_custom_button(__("Inspect Patterns"), () => {
			const d = busy_dialog(__("Pattern inspection — {0}", [frm.docname]));
			alphax_ai.call("inspector.inspect_pattern", { doctype: frm.doctype, docname: frm.docname, pattern_type: "auto" }).then(
				(r) => d.$body.html(`<div class="axai-dialog">${alphax_ai.render_inspection(r)}</div>`),
				(e) => d.$body.html(`<div class="axai-error">${alphax_ai.esc(alphax_ai.err_text(e))}</div>`)
			);
		}, group);
		frm.add_custom_button(__("Risk Check"), () => {
			const d = busy_dialog(__("Risk check — {0}", [frm.docname]));
			alphax_ai.call("ai_business_operations.risk.engine.dry_run", { doctype: frm.doctype, name: frm.docname }).then(
				(r) => {
					const rows = (r.results || [])
						.map(
							(x) => `<tr class="${x.breached ? "text-danger" : ""}"><td>${alphax_ai.esc(x.limit)}</td><td>${__(x.event)}</td><td>${__(x.action)}</td>
							<td class="text-right">${x.utilisation_pct}%</td><td>${alphax_ai.esc(x.message)}</td></tr>`
						)
						.join("");
					d.$body.html(`<div class="axai-dialog"><h5>${__("Risk score")}: ${r.score}/100</h5>
						<table class="table table-sm"><thead><tr><th>${__("Limit")}</th><th>${__("When")}</th><th>${__("Action")}</th><th class="text-right">${__("Utilisation")}</th><th>${__("Detail")}</th></tr></thead>
						<tbody>${rows || `<tr><td colspan="5" class="text-muted">${__("No AI Risk Limits apply to this document.")}</td></tr>`}</tbody></table></div>`);
				},
				(e) => d.$body.html(`<div class="axai-error">${alphax_ai.esc(alphax_ai.err_text(e))}</div>`)
			);
		}, group);
	}

	function indicator(frm) {
		const score = frm.doc.ai_risk_score;
		if (score == null || !frm.fields_dict.ai_risk_score) return;
		const color = score >= 100 ? "red" : score >= 80 ? "orange" : "green";
		frm.dashboard.add_indicator(__("AI Risk {0}", [Math.round(score)]), color);
	}

	const handlers = {
		refresh(frm) {
			add_buttons(frm);
			indicator(frm);
		},
	};
	["Sales Order", "Quotation", "Opportunity", "Sales Invoice", "Purchase Order"].forEach((dt) => frappe.ui.form.on(dt, handlers));
})();
