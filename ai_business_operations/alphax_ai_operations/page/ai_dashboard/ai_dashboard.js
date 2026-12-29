frappe.pages["ai-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("AI Dashboard"), single_column: true });
	new AlphaXDashboard(page, wrapper);
};

class AlphaXDashboard {
	constructor(page, wrapper) {
		this.page = page;
		this.wrapper = wrapper;
		this.data = null;
		this.company = frappe.defaults.get_user_default("Company");
		this._controls();
		this._layout();
		this.load();
		this._auto_refresh();
	}

	_controls() {
		this.company_field = this.page.add_field({
			fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", default: this.company,
			change: () => {
				this.company = this.company_field.get_value();
				this.load();
			},
		});
		this.page.set_primary_action(__("Refresh"), () => this.load(true), "refresh");
		this.page.add_menu_item(__("Export CSV"), () => this.export_csv());
		this.page.add_menu_item(__("Print / Save as PDF"), () => window.print());
		this.page.add_menu_item(__("Reset card order"), () => alphax_ai.call("dashboard.save_layout", { order: "[]" }).then(() => this.load()));
	}

	_layout() {
		this.$body = $(`
			<div class="axai-page">
				<p class="text-muted axai-noprint">${__("Drag cards to reorder (or focus a card and use Alt + Arrow keys). Order is saved for you.")}</p>
				<div class="axai-grid" role="list"></div>
				<div class="axai-section">
					<h4>${__("Executive briefing")}</h4>
					<button class="btn btn-sm btn-default axai-noprint axai-brief-btn">${__("Generate briefing")}</button>
					<div class="axai-brief" aria-live="polite"></div>
				</div>
				<div class="axai-section">
					<h4>${__("Cross-module co-movement")}</h4>
					<div class="axai-noprint" style="display:flex;gap:8px;flex-wrap:wrap;align-items:end">
						<div style="flex:2;min-width:240px"><label class="control-label">${__("Business event to consider (optional)")}</label>
							<input class="form-control axai-event" placeholder="${__("e.g. New credit policy from 1 November")}"></div>
						<div><label class="control-label">${__("Weeks")}</label>
							<select class="form-control axai-weeks"><option>13</option><option selected>26</option><option>52</option></select></div>
						<button class="btn btn-sm btn-primary axai-co-btn">${__("Analyse")}</button>
					</div>
					<div class="axai-co" aria-live="polite"></div>
				</div>
			</div>`).appendTo(this.page.main);
		this.$grid = this.$body.find(".axai-grid");
		this.$body.find(".axai-brief-btn").on("click", (e) => this.briefing(e.currentTarget));
		this.$body.find(".axai-co-btn").on("click", (e) => this.co_movement(e.currentTarget));
	}

	load(refresh) {
		this.$grid.html(`<div class="axai-loading"><span class="axai-spinner"></span> ${__("Loading…")}</div>`);
		alphax_ai.call("dashboard.get_metrics", { company: this.company }).then((d) => {
			this.data = d;
			this.render();
			alphax_ai.call("dashboard.get_commentary", { company: this.company, refresh: refresh ? 1 : 0 }).then((c) => this.render_commentary(c), () => {});
		}, (e) => this.$grid.html(`<div class="axai-error">${alphax_ai.esc(alphax_ai.err_text(e))}</div>`));
	}

	render() {
		const d = this.data;
		this.$grid.empty();
		d.kpis.forEach((k) => {
			const max = Math.max(...k.attribution.map((a) => Math.abs(a.share_pct || 0)), 1);
			const attr = k.attribution
				.map((a) => {
					const label = a.route ? `<a href="/app/${frappe.router.slug(a.route[0])}/${encodeURIComponent(a.route[1])}">${alphax_ai.esc(a.label)}</a>` : alphax_ai.esc(a.label);
					const val = a.unit === "%" ? `${a.value == null ? "—" : a.value + "%"}` : alphax_ai.fmt(a.value, k.format === "int" ? "int" : "currency", d.currency);
					return `<li><span style="min-width:40%">${label}</span>${a.share_pct != null ? `<span class="bar"><span style="width:${(Math.abs(a.share_pct) / max) * 100}%"></span></span>` : ""}
						<span>${val}${a.share_pct != null ? ` · ${a.share_pct}%` : ""}</span></li>`;
				})
				.join("");
			const good = k.change == null ? "" : (k.change >= 0) === (k.good_when !== "down") ? "text-success" : "text-danger";
			$(`<div class="axai-card" role="listitem" tabindex="0" draggable="true" data-id="${k.id}" aria-label="${alphax_ai.esc(k.label)}">
				<button class="axai-handle axai-noprint" aria-hidden="true" tabindex="-1">⋮⋮</button>
				<div class="text-muted">${alphax_ai.esc(k.label)}</div>
				<div class="axai-card-value">${alphax_ai.fmt(k.value, k.format, d.currency)}</div>
				${k.change != null ? `<div class="${good}">${k.change >= 0 ? "▲" : "▼"} ${Math.abs(k.change)}% ${__("vs last month")}</div>` : ""}
				<div class="axai-card-insight" data-insight="${k.id}"></div>
				<div class="text-muted" style="font-size:11px;margin-top:8px">${__("Attribution")}: ${alphax_ai.esc(k.attribution_title || "")}</div>
				<ul class="axai-attr">${attr || `<li class="text-muted">${__("No data")}</li>`}</ul>
			</div>`).appendTo(this.$grid);
		});
		this._dnd();
	}

	render_commentary(c) {
		Object.entries((c && c.insights) || {}).forEach(([id, text]) => this.$grid.find(`[data-insight="${id}"]`).text("✦ " + text));
	}

	// ------------------------------------------------------------------ drag and drop (mouse + keyboard)
	_dnd() {
		let dragged = null;
		const cards = this.$grid.find(".axai-card");
		cards.on("dragstart", (e) => {
			dragged = e.currentTarget;
			$(dragged).addClass("dragging");
			e.originalEvent.dataTransfer.effectAllowed = "move";
			e.originalEvent.dataTransfer.setData("text/plain", $(dragged).data("id"));
		});
		cards.on("dragend", () => {
			$(dragged).removeClass("dragging");
			cards.removeClass("drop-target");
			dragged = null;
			this._save_order();
		});
		cards.on("dragover", (e) => {
			e.preventDefault();
			const target = e.currentTarget;
			if (!dragged || target === dragged) return;
			cards.removeClass("drop-target");
			$(target).addClass("drop-target");
			const rect = target.getBoundingClientRect();
			const after = e.originalEvent.clientX > rect.left + rect.width / 2;
			target.parentNode.insertBefore(dragged, after ? target.nextSibling : target);
		});
		cards.on("drop", (e) => e.preventDefault());
		cards.on("keydown", (e) => {
			if (!e.altKey) return;
			const el = e.currentTarget;
			if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
				if (el.previousElementSibling) el.parentNode.insertBefore(el, el.previousElementSibling);
			} else if (e.key === "ArrowRight" || e.key === "ArrowDown") {
				if (el.nextElementSibling) el.parentNode.insertBefore(el.nextElementSibling, el);
			} else return;
			e.preventDefault();
			el.focus();
			this._save_order();
		});
	}

	_save_order() {
		const order = this.$grid.find(".axai-card").map((_i, el) => $(el).data("id")).get();
		clearTimeout(this._t);
		this._t = setTimeout(() => alphax_ai.call("dashboard.save_layout", { order: JSON.stringify(order) }), 400);
	}

	// ------------------------------------------------------------------ briefing + co-movement
	briefing(btn) {
		const $b = this.$body.find(".axai-brief");
		$(btn).prop("disabled", true);
		$b.html(`<div class="axai-loading"><span class="axai-spinner"></span> ${__("Generating…")}</div>`);
		alphax_ai.call("briefing.get_briefing", { company: this.company, refresh: 1 }).then(
			(r) => {
				$(btn).prop("disabled", false).text(__("Regenerate"));
				$b.html(`${alphax_ai.source_note(r)}<div class="axai-md">${alphax_ai.md(r.briefing)}</div>`);
				alphax_ai.sync.send("ai_result", { kind: "briefing", data: { briefing: r.briefing, generated_at: r.generated_at, source: r.source } });
			},
			(e) => {
				$(btn).prop("disabled", false);
				$b.html(`<div class="axai-error">${alphax_ai.esc(alphax_ai.err_text(e))}</div>`);
			}
		);
	}

	co_movement(btn) {
		const $c = this.$body.find(".axai-co");
		$(btn).prop("disabled", true);
		$c.html(`<div class="axai-loading"><span class="axai-spinner"></span> ${__("Computing correlations…")}</div>`);
		alphax_ai
			.call("co_movement.analyze", { event: this.$body.find(".axai-event").val() || null, weeks: this.$body.find(".axai-weeks").val(), company: this.company })
			.then(
				(r) => {
					$(btn).prop("disabled", false);
					this.co_data = r;
					const rows = r.co_movements
						.map(
							(p) => `<tr><td>${alphax_ai.esc(p.label_a)}</td><td>${p.direction === "same" ? "⇅" : "⇵"}</td><td>${alphax_ai.esc(p.label_b)}</td>
							<td class="text-right">${p.correlation}</td><td class="text-right">${p.lag_weeks}</td><td class="text-right">${Math.round(p.confidence * 100)}%</td>
							<td>${alphax_ai.esc(p.reasoning)}${p.event_related ? ` <span class="indicator-pill blue">${__("event")}</span>` : ""}</td></tr>`
						)
						.join("");
					$c.html(`<p>${alphax_ai.esc(r.summary)}</p>
						<table class="table table-sm"><thead><tr><th>${__("Leads")}</th><th></th><th>${__("Follows")}</th><th class="text-right">r</th>
						<th class="text-right">${__("Lag (wk)")}</th><th class="text-right">${__("Confidence")}</th><th>${__("Why")}</th></tr></thead>
						<tbody>${rows || `<tr><td colspan="7" class="text-muted">${__("No pairs above the threshold.")}</td></tr>`}</tbody></table>
						<div class="axai-co-chart"></div><p class="axai-meta">${alphax_ai.esc(r.note)}</p>`);
					this._co_chart(r);
				},
				(e) => {
					$(btn).prop("disabled", false);
					$c.html(`<div class="axai-error">${alphax_ai.esc(alphax_ai.err_text(e))}</div>`);
				}
			);
	}

	_co_chart(r) {
		const top = r.co_movements[0];
		if (!top || !frappe.Chart) return;
		const a = r.series[top.metric_a].values, b = r.series[top.metric_b].values;
		const norm = (xs) => {
			const m = Math.max(...xs.map(Math.abs), 1);
			return xs.map((x) => Math.round((x / m) * 100));
		};
		const start = frappe.datetime.str_to_obj(r.week_start);
		const labels = a.map((_x, i) => frappe.datetime.obj_to_user(frappe.datetime.add_days(start, i * 7)));
		new frappe.Chart(this.$body.find(".axai-co-chart")[0], {
			title: __("Strongest pair (each scaled to its own peak = 100)"),
			type: "line", height: 220, colors: ["#0F4C81", "#E07A1F"], lineOptions: { regionFill: 0, hideDots: 1 },
			data: { labels, datasets: [{ name: top.label_a, values: norm(a) }, { name: top.label_b, values: norm(b) }] },
		});
	}

	export_csv() {
		if (!this.data) return;
		const rows = [[__("KPI"), __("Value"), __("Change %"), __("Attribution"), __("Contributor"), __("Contributor value"), __("Share %")]];
		this.data.kpis.forEach((k) => {
			if (!k.attribution.length) rows.push([k.label, k.value, k.change ?? "", k.attribution_title, "", "", ""]);
			k.attribution.forEach((a) => rows.push([k.label, k.value, k.change ?? "", k.attribution_title, a.label, a.value, a.share_pct ?? ""]));
		});
		(this.co_data?.co_movements || []).forEach((p) => rows.push([__("Co-movement"), p.correlation, "", `${p.label_a} → ${p.label_b}`, p.reasoning, p.lag_weeks, Math.round(p.confidence * 100)]));
		alphax_ai.download_csv(`ai-dashboard-${frappe.datetime.now_date()}.csv`, rows);
	}

	_auto_refresh() {
		const mins = (alphax_ai.boot && alphax_ai.boot.dashboard_refresh_minutes) || 5;
		this.timer = setInterval(() => {
			if (document.visibilityState === "visible" && frappe.get_route_str() === "ai-dashboard") this.load();
		}, Math.max(1, mins) * 60 * 1000);
	}
}
