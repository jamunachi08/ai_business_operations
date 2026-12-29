frappe.pages["ai-rule-builder"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("AI Rule Builder"), single_column: true });
	wrapper.rule_builder = new AlphaXRuleBuilder(page);
};

frappe.pages["ai-rule-builder"].on_page_show = function (wrapper) {
	const rule = frappe.route_options && frappe.route_options.rule;
	if (rule && wrapper.rule_builder) {
		frappe.route_options = null;
		wrapper.rule_builder.load_rule(rule);
	}
};

class AlphaXRuleBuilder {
	constructor(page) {
		this.page = page;
		this.catalog = null;
		this.rule = this._blank();
		this._ui();
	}

	_blank(doctype) {
		return { name: null, reference_doctype: doctype || "Sales Order", title: "", rule_type: "Warn on Save", match: "All", workflow_state: "",
			conditions: [], message: "", natural_language: "", confidence: 0, source: "manual", expression_only: false, is_active: 1 };
	}

	_ui() {
		this.page.set_primary_action(__("Save Rule"), () => this.save(), "save");
		this.page.add_menu_item(__("New rule"), () => this.reset());
		this.page.add_menu_item(__("All rules"), () => frappe.set_route("List", "AI Business Rule"));

		this.$b = $(`
			<div class="axai-page">
				<div class="row">
					<div class="col-md-4 axai-doctype"></div>
					<div class="col-md-8">
						<label class="control-label" for="axai-nl">${__("Describe the rule in plain language")}</label>
						<textarea id="axai-nl" class="form-control" rows="3"
							placeholder="${__("e.g. Block sales orders above 250,000 when the discount exceeds 15%  ·  Warn if gross margin < 20%  ·  Flag orders where the credit limit is exceeded")}"></textarea>
						<div style="margin-top:8px;display:flex;gap:8px"><button class="btn btn-primary btn-sm axai-gen">✦ ${__("Generate rule")}</button>
							<span class="axai-gen-status text-muted" aria-live="polite"></span></div>
					</div>
				</div>
				<hr>
				<div class="row">
					<div class="col-md-8">
						<div class="row">
							<div class="col-sm-6"><label class="control-label">${__("Title")}</label><input class="form-control axai-title-in"></div>
							<div class="col-sm-3"><label class="control-label">${__("Rule type")}</label><select class="form-control axai-type"></select></div>
							<div class="col-sm-3"><label class="control-label">${__("Trigger when")}</label>
								<select class="form-control axai-match"><option value="All">${__("All conditions")}</option><option value="Any">${__("Any condition")}</option></select></div>
						</div>
						<div class="row axai-wf-row" style="margin-top:8px"><div class="col-sm-6"><label class="control-label">${__("Target workflow state")}</label>
							<input class="form-control axai-wf" list="axai-wf-list"><datalist id="axai-wf-list"></datalist></div></div>
						<h5 style="margin-top:16px">${__("Conditions")} <small class="text-muted">${__("(the situation that triggers the rule — drag ⋮⋮ to reorder)")}</small></h5>
						<div class="axai-conds" role="list"></div>
						<button class="btn btn-xs btn-default axai-add">+ ${__("Add condition")}</button>
						<datalist id="axai-fields"></datalist>
						<div style="margin-top:12px"><label class="control-label">${__("Message shown to the user")}</label>
							<input class="form-control axai-msg-in" placeholder="${__("e.g. Order {name} breaches the discount policy")}"></div>
					</div>
					<div class="col-md-4">
						<h5>${__("Generated expression")}</h5>
						<pre class="axai-pre axai-expr">—</pre>
						<div class="axai-portable text-muted" style="font-size:12px"></div>
						<button class="btn btn-xs btn-default axai-copy" style="margin-top:4px">${__("Copy")}</button>
						<div class="axai-warnings" style="margin-top:8px"></div>
						<h5 style="margin-top:16px">${__("Test against a record")}</h5>
						<div class="axai-test-field"></div>
						<button class="btn btn-xs btn-default axai-test">${__("Run test")}</button>
						<div class="axai-test-out" aria-live="polite" style="margin-top:6px"></div>
					</div>
				</div>
			</div>`).appendTo(this.page.main);

		this.doctype_field = frappe.ui.form.make_control({
			parent: this.$b.find(".axai-doctype"),
			df: { fieldname: "reference_doctype", label: __("DocType"), fieldtype: "Link", options: "DocType", reqd: 1,
				get_query: () => ({ filters: { istable: 0, issingle: 0 } }), change: () => this._doctype_changed() },
			render_input: true,
		});
		this.doctype_field.set_value(this.rule.reference_doctype);
		this.test_field = frappe.ui.form.make_control({
			parent: this.$b.find(".axai-test-field"),
			df: { fieldname: "test_doc", label: __("Document"), fieldtype: "Dynamic Link", options: "reference_doctype" },
			render_input: true,
		});
		this.test_field.get_options = () => this.rule.reference_doctype;

		this.$b.find(".axai-gen").on("click", () => this.generate());
		this.$b.find(".axai-add").on("click", () => {
			this._sync_from_ui();
			this.rule.conditions.push({ fieldname: "", operator: "=", value: "", value_to: "" });
			this.render_conditions();
		});
		this.$b.find(".axai-copy").on("click", () => frappe.utils.copy_to_clipboard(this.$b.find(".axai-expr").text()));
		this.$b.find(".axai-test").on("click", () => this.test());
		this.$b.on("change", ".axai-type, .axai-match, .axai-title-in, .axai-msg-in, .axai-wf", () => {
			this._sync_from_ui();
			this._toggle_wf();
			this.preview();
		});
		this._doctype_changed();
	}

	reset() {
		this.rule = this._blank(this.rule.reference_doctype);
		this.$b.find("#axai-nl").val("");
		this._to_ui();
	}

	_doctype_changed() {
		const dt = this.doctype_field.get_value();
		if (!dt) return;
		this.rule.reference_doctype = dt;
		alphax_ai.call("rule_builder.get_field_catalog", { reference_doctype: dt }).then((c) => {
			this.catalog = c;
			this.$b.find(".axai-type").html(c.rule_types.map((t) => `<option value="${t}">${__(t)}</option>`).join(""));
			this.$b.find("#axai-wf-list").html(c.workflow_states.map((s) => `<option value="${alphax_ai.esc(s)}">`).join(""));
			const opts = c.virtual.map((v) => `<option value="${v.fieldname}">${alphax_ai.esc(v.label)} ✦</option>`)
				.concat(c.fields.map((f) => `<option value="${f.fieldname}">${alphax_ai.esc(__(f.label))}</option>`));
			this.$b.find("#axai-fields").html(opts.join(""));
			this._to_ui();
		});
	}

	_field_label(fn) {
		if (!this.catalog) return fn;
		const f = this.catalog.fields.find((x) => x.fieldname === fn) || this.catalog.virtual.find((x) => x.fieldname === fn);
		return f ? __(f.label) : "";
	}

	render_conditions() {
		const ops = (this.catalog ? this.catalog.operators : ["="]).map((o) => `<option value="${alphax_ai.esc(o)}">${alphax_ai.esc(__(o))}</option>`).join("");
		const $c = this.$b.find(".axai-conds").empty();
		this.rule.conditions.forEach((c, i) => {
			const $row = $(`<div class="axai-cond" role="listitem" draggable="true" data-idx="${i}">
				<button class="grip" tabindex="0" aria-label="${__("Move condition (Alt + Arrow keys)")}">⋮⋮</button>
				<div><input class="form-control input-sm c-field" list="axai-fields" value="${alphax_ai.esc(c.fieldname)}" aria-label="${__("Field")}">
					<small class="text-muted c-label">${alphax_ai.esc(this._field_label(c.fieldname))}</small></div>
				<select class="form-control input-sm c-op" aria-label="${__("Operator")}">${ops}</select>
				<input class="form-control input-sm c-val" value="${alphax_ai.esc(c.value ?? "")}" aria-label="${__("Value")}">
				<input class="form-control input-sm c-to" value="${alphax_ai.esc(c.value_to ?? "")}" placeholder="${__("to")}" aria-label="${__("Upper bound")}">
				<button class="btn btn-xs btn-default c-del" aria-label="${__("Remove condition")}">✕</button></div>`).appendTo($c);
			$row.find(".c-op").val(c.operator);
		});
		$c.find("input, select").on("change", () => {
			this._sync_from_ui();
			$c.find(".axai-cond").each((_i, el) => $(el).find(".c-label").text(this._field_label($(el).find(".c-field").val())));
			this.preview();
		});
		$c.find(".c-del").on("click", (e) => {
			this._sync_from_ui();
			this.rule.conditions.splice($(e.currentTarget).closest(".axai-cond").data("idx"), 1);
			this.render_conditions();
			this.preview();
		});
		this._cond_dnd($c);
	}

	_cond_dnd($c) {
		let dragged = null;
		const rows = $c.find(".axai-cond");
		rows.on("dragstart", (e) => {
			dragged = e.currentTarget;
			$(dragged).addClass("dragging");
			e.originalEvent.dataTransfer.effectAllowed = "move";
			e.originalEvent.dataTransfer.setData("text/plain", "cond");
		});
		rows.on("dragover", (e) => {
			e.preventDefault();
			const t = e.currentTarget;
			if (!dragged || t === dragged) return;
			const r = t.getBoundingClientRect();
			t.parentNode.insertBefore(dragged, e.originalEvent.clientY > r.top + r.height / 2 ? t.nextSibling : t);
		});
		rows.on("dragend", () => {
			$(dragged).removeClass("dragging");
			dragged = null;
			this._reorder_from_dom();
		});
		rows.find(".grip").on("keydown", (e) => {
			if (!e.altKey) return;
			const el = $(e.currentTarget).closest(".axai-cond")[0];
			if (e.key === "ArrowUp" && el.previousElementSibling) el.parentNode.insertBefore(el, el.previousElementSibling);
			else if (e.key === "ArrowDown" && el.nextElementSibling) el.parentNode.insertBefore(el.nextElementSibling, el);
			else return;
			e.preventDefault();
			this._reorder_from_dom();
		});
	}

	_reorder_from_dom() {
		this._sync_from_ui(true);
		this.render_conditions();
		this.preview();
	}

	_sync_from_ui(from_dom_order) {
		const b = this.$b;
		this.rule.title = b.find(".axai-title-in").val();
		this.rule.rule_type = b.find(".axai-type").val() || this.rule.rule_type;
		this.rule.match = b.find(".axai-match").val();
		this.rule.message = b.find(".axai-msg-in").val();
		this.rule.workflow_state = b.find(".axai-wf").val();
		this.rule.conditions = b.find(".axai-cond").map((_i, el) => ({
			fieldname: $(el).find(".c-field").val().trim(), operator: $(el).find(".c-op").val(),
			value: $(el).find(".c-val").val(), value_to: $(el).find(".c-to").val(),
		})).get();
	}

	_toggle_wf() {
		this.$b.find(".axai-wf-row").toggle(this.rule.rule_type === "Workflow Gate");
	}

	_to_ui() {
		const b = this.$b;
		b.find(".axai-title-in").val(this.rule.title);
		b.find(".axai-type").val(this.rule.rule_type);
		b.find(".axai-match").val(this.rule.match);
		b.find(".axai-msg-in").val(this.rule.message);
		b.find(".axai-wf").val(this.rule.workflow_state || "");
		this._toggle_wf();
		this.render_conditions();
		this.preview();
	}

	generate() {
		const text = this.$b.find("#axai-nl").val().trim();
		if (!text) return frappe.msgprint(__("Describe the rule first."));
		const $s = this.$b.find(".axai-gen-status").html(`<span class="axai-spinner"></span> ${__("Generating…")}`);
		alphax_ai.call("rule_builder.generate_rule", { description: text, reference_doctype: this.rule.reference_doctype }).then(
			(r) => {
				Object.assign(this.rule, {
					title: r.title, rule_type: r.rule_type, match: r.match, workflow_state: r.workflow_state || "", conditions: r.conditions,
					message: r.message, natural_language: text, confidence: r.confidence, source: r.source, expression_only: !!r.expression_only,
				});
				$s.text(__("Source: {0} · confidence {1}%", [r.source === "llm" ? __("AI model") : __("offline parser"), Math.round((r.confidence || 0) * 100)]));
				this._to_ui();
				this._warnings((r.warnings || []).concat((r.assumptions || []).map((a) => __("Assumption") + ": " + a)));
				if (r.expression_only) frappe.show_alert({ message: __("This is an approval condition: copy the expression into the Approve transition of your Workflow."), indicator: "blue" }, 10);
			},
			(e) => $s.html(`<span class="axai-error">${alphax_ai.esc(alphax_ai.err_text(e))}</span>`)
		);
	}

	preview() {
		if (!this.rule.conditions.length) {
			this.$b.find(".axai-expr").text("—");
			this.$b.find(".axai-portable").text("");
			return;
		}
		clearTimeout(this._pt);
		this._pt = setTimeout(() => {
			alphax_ai.call("rule_builder.preview", { reference_doctype: this.rule.reference_doctype, conditions: JSON.stringify(this.rule.conditions), match: this.rule.match }).then((r) => {
				this.$b.find(".axai-expr").text(r.workflow_expression || "—");
				this.$b.find(".axai-portable").text(r.portable ? __("Portable: can be pasted into a Workflow Transition condition.") : __("Uses ✦ computed metrics: enforced by AlphaX, not portable to Workflow conditions."));
				this._warnings(r.warnings);
			});
		}, 250);
	}

	_warnings(list) {
		this.$b.find(".axai-warnings").html((list || []).map((w) => `<div class="axai-warn">⚠ ${alphax_ai.esc(w)}</div>`).join(""));
	}

	test() {
		this._sync_from_ui();
		const docname = this.test_field.get_value();
		if (!docname) return frappe.msgprint(__("Pick a document to test against."));
		alphax_ai.call("rule_builder.test_rule", { reference_doctype: this.rule.reference_doctype, conditions: JSON.stringify(this.rule.conditions), match: this.rule.match, docname }).then((r) => {
			const rows = r.details.map((d) => `<li>${d.result ? "✔" : "✘"} <code>${alphax_ai.esc(d.fieldname)}</code> ${alphax_ai.esc(d.operator)} ${alphax_ai.esc(d.value ?? "")}
				<small class="text-muted">(${__("actual")}: ${alphax_ai.esc(d.actual ?? "—")})</small></li>`).join("");
			this.$b.find(".axai-test-out").html(`<b class="${r.triggered ? "text-danger" : "text-success"}">${r.triggered ? __("Rule WOULD trigger") : __("Rule would not trigger")}</b><ul style="padding-inline-start:16px">${rows}</ul>`);
		}, (e) => this.$b.find(".axai-test-out").html(`<span class="axai-error">${alphax_ai.esc(alphax_ai.err_text(e))}</span>`));
	}

	save() {
		this._sync_from_ui();
		if (!this.rule.conditions.length) return frappe.msgprint(__("Add at least one condition."));
		if (!this.rule.title) this.rule.title = (this.rule.natural_language || __("Rule")).slice(0, 120);
		if (!this.rule.message) this.rule.message = this.rule.title;
		alphax_ai.call("rule_builder.save_rule", { rule: JSON.stringify(this.rule) }, { freeze: true }).then((r) => {
			this.rule.name = r.name;
			frappe.show_alert({ message: __("Saved {0}", [r.name]), indicator: "green" });
			this._warnings(r.warnings);
		});
	}

	load_rule(name) {
		frappe.db.get_doc("AI Business Rule", name).then((d) => {
			this.rule = Object.assign(this._blank(d.reference_doctype), {
				name: d.name, title: d.title, rule_type: d.rule_type, match: d.match, workflow_state: d.workflow_state, message: d.message,
				natural_language: d.natural_language, expression_only: !!d.expression_only, is_active: d.is_active,
				conditions: (d.conditions || []).map((c) => ({ fieldname: c.fieldname, operator: c.operator, value: c.value, value_to: c.value_to })),
			});
			this.$b.find("#axai-nl").val(d.natural_language || "");
			this.doctype_field.set_value(d.reference_doctype);
			this._doctype_changed();
		});
	}
}
