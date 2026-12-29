frappe.pages["ai-pipeline-board"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("AI Pipeline Board"), single_column: true });
	new AlphaXPipelineBoard(page);
};

class AlphaXPipelineBoard {
	constructor(page) {
		this.page = page;
		this.company = frappe.defaults.get_user_default("Company");
		this.mine = 0;
		this.page.add_field({ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", default: this.company,
			change: (v) => { this.company = this.page.fields_dict.company.get_value(); this.load(); } });
		this.page.add_field({ fieldname: "mine", label: __("Only my opportunities"), fieldtype: "Check",
			change: () => { this.mine = this.page.fields_dict.mine.get_value(); this.load(); } });
		this.page.set_primary_action(__("Refresh"), () => this.load(), "refresh");
		this.$wrap = $(`<div class="axai-page">
			<p class="text-muted">${__("Drag a card to another stage, or focus a card and press Alt + Arrow keys. Each move saves the Opportunity, so business rules and risk limits apply.")}</p>
			<div class="axai-board" role="list"></div><div class="sr-only axai-announce" aria-live="assertive"></div></div>`).appendTo(this.page.main);
		this.$board = this.$wrap.find(".axai-board");
		this.$announce = this.$wrap.find("[aria-live=assertive]");
		this.load();
		frappe.realtime.on("list_update", (d) => {
			if (d && d.doctype === "Opportunity" && frappe.get_route_str() === "ai-pipeline-board") {
				clearTimeout(this._rt);
				this._rt = setTimeout(() => this.load(), 1500);
			}
		});
	}

	load() {
		alphax_ai.call("ai_business_operations.api.board.get_board", { company: this.company, owner_only: this.mine ? 1 : 0 }).then((d) => {
			this.data = d;
			this.render();
		});
	}

	render() {
		const d = this.data;
		this.$board.empty();
		d.stages.forEach((stage) => {
			const cards = (d.columns[stage] || [])
				.map(
					(o) => `<div class="axai-board-card" tabindex="0" role="listitem" draggable="${d.can_write}" data-name="${alphax_ai.esc(o.name)}"
						aria-label="${alphax_ai.esc((o.title || o.party_name || o.name) + ", " + (stage || __("No stage")))}">
						<div class="t">${alphax_ai.esc(o.title || o.customer_name || o.party_name || o.name)}</div>
						<div>${format_currency(o.opportunity_amount || 0, o.currency, 0)}${o.probability ? ` · ${o.probability}%` : ""}</div>
						<div class="text-muted">${alphax_ai.esc(o.name)}${o.expected_closing ? " · " + frappe.datetime.str_to_user(o.expected_closing) : ""}</div></div>`
				)
				.join("");
			$(`<div class="axai-board-col" data-stage="${alphax_ai.esc(stage)}" role="group" aria-label="${alphax_ai.esc(stage || __("No stage"))}">
				<h5><span>${alphax_ai.esc(stage ? __(stage) : __("No stage"))}</span><small>${format_currency(d.totals[stage] || 0, null, 0)}</small></h5>
				${cards}</div>`).appendTo(this.$board);
		});
		this.$board.find(".axai-board-card").on("dblclick", (e) => frappe.set_route("Form", "Opportunity", $(e.currentTarget).data("name")));
		this.$board.find(".axai-board-card").on("keydown", (e) => {
			if (e.key === "Enter") return frappe.set_route("Form", "Opportunity", $(e.currentTarget).data("name"));
			if (!e.altKey || !["ArrowLeft", "ArrowRight"].includes(e.key) || !d.can_write) return;
			e.preventDefault();
			const stages = d.stages;
			const cur = $(e.currentTarget).closest(".axai-board-col").data("stage");
			const rtl = frappe.utils.is_rtl && frappe.utils.is_rtl();
			const step = (e.key === "ArrowRight") !== !!rtl ? 1 : -1;
			const next = stages[stages.indexOf(String(cur)) + step];
			if (next !== undefined) this.move($(e.currentTarget).data("name"), next, true);
		});
		if (d.can_write) this._dnd();
	}

	_dnd() {
		let name = null;
		this.$board.find(".axai-board-card").on("dragstart", (e) => {
			name = $(e.currentTarget).data("name");
			$(e.currentTarget).addClass("dragging");
			e.originalEvent.dataTransfer.effectAllowed = "move";
			e.originalEvent.dataTransfer.setData("text/plain", name);
		}).on("dragend", (e) => {
			$(e.currentTarget).removeClass("dragging");
			this.$board.find(".axai-board-col").removeClass("drop-target");
		});
		this.$board.find(".axai-board-col").on("dragover", (e) => {
			e.preventDefault();
			$(e.currentTarget).addClass("drop-target");
		}).on("dragleave", (e) => $(e.currentTarget).removeClass("drop-target")).on("drop", (e) => {
			e.preventDefault();
			const stage = String($(e.currentTarget).data("stage") ?? "");
			$(e.currentTarget).removeClass("drop-target");
			const n = e.originalEvent.dataTransfer.getData("text/plain") || name;
			if (n) this.move(n, stage, false);
		});
	}

	move(name, stage, refocus) {
		alphax_ai.call("ai_business_operations.api.board.move", { name, sales_stage: stage }).then(
			(r) => {
				this.$announce.text(__("{0} moved to {1}", [name, stage || __("No stage")]));
				frappe.show_alert({ message: __("{0} → {1}", [name, stage || __("No stage")]), indicator: "green" }, 3);
				alphax_ai.sync.send("doc_saved", { doctype: "Opportunity", name, modified: r.modified });
				this.load();
				if (refocus) setTimeout(() => this.$board.find(`[data-name="${CSS.escape(name)}"]`).trigger("focus"), 400);
			},
			() => this.load() // server rejected (rule, risk limit, permission): snap back
		);
	}
}
