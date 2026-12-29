// AlphaX AI Operations — desk right sidebar
//
// Collapsible, tabbed, keyboard accessible:
//   Ctrl/Cmd + Shift + I  toggle      Esc  close (focus returns to the opener)
//   Arrow Left/Right/Home/End move between tabs (WAI-ARIA tabs pattern)
// Context aware: on a form it shows that document's risk and insights; elsewhere the company overview.
frappe.provide("alphax_ai");

const TABS = [
	{ id: "overview", label: __("Overview"), icon: "◎" },
	{ id: "risk", label: __("Risk"), icon: "⚠" },
	{ id: "insights", label: __("Insights"), icon: "✦" },
	{ id: "ask", label: __("Ask"), icon: "?" },
];

alphax_ai.Sidebar = class {
	constructor(boot) {
		this.boot = boot || {};
		this.state = this._load_state();
		this.history = [];
		this.ctx = {};
		this.loaded = {};
	}

	init() {
		this._render();
		this._bind();
		this._update_context();
		if (this.state.open) this.open(false);
		alphax_ai.sync.on("sidebar_state", (p) => {
			this.state.tab = p.tab || this.state.tab;
			p.open ? this.open(false) : this.close(false, false);
		});
		alphax_ai.sync.on("ai_result", (p) => {
			if (p && p.kind === "briefing" && this.state.tab === "overview" && this.is_open()) this._show_briefing(p.data);
		});
	}

	// ------------------------------------------------------------------ dom
	_render() {
		const tabs = TABS.map(
			(t, i) => `<button role="tab" type="button" class="axai-tab" id="axai-tab-${t.id}" data-tab="${t.id}"
				aria-controls="axai-panel-${t.id}" aria-selected="${t.id === this.state.tab}" tabindex="${t.id === this.state.tab ? 0 : -1}">
				<span aria-hidden="true">${t.icon}</span> ${t.label}</button>`
		).join("");
		const panels = TABS.map(
			(t) => `<div role="tabpanel" class="axai-panel" id="axai-panel-${t.id}" aria-labelledby="axai-tab-${t.id}" tabindex="0" ${t.id === this.state.tab ? "" : "hidden"}></div>`
		).join("");
		this.$launcher = $(`<button type="button" class="axai-launcher" aria-haspopup="dialog" aria-expanded="false"
			title="${__("AlphaX AI (Ctrl+Shift+I)")}"><span aria-hidden="true">✦</span><span class="sr-only">${__("Open AI sidebar")}</span></button>`).appendTo(document.body);
		this.$el = $(`
			<aside class="axai-sidebar" role="complementary" aria-label="${__("AlphaX AI insights")}" aria-hidden="true" ${this.boot.rtl ? 'dir="rtl"' : ""}>
				<header class="axai-head">
					<div class="axai-title">✦ ${__("AlphaX AI")}<small class="axai-context"></small></div>
					<div class="axai-head-actions">
						<label class="axai-link" title="${__("Keep list filters in step across your open tabs")}">
							<input type="checkbox" class="axai-link-tabs" ${alphax_ai.sync.linked ? "checked" : ""}> ${__("Link tabs")}</label>
						<button type="button" class="btn btn-xs btn-default axai-refresh" title="${__("Refresh")}" aria-label="${__("Refresh")}">⟳</button>
						<button type="button" class="btn btn-xs btn-default axai-close" title="${__("Close (Esc)")}" aria-label="${__("Close")}">✕</button>
					</div>
				</header>
				<div class="axai-tabs" role="tablist" aria-label="${__("AI sections")}">${tabs}</div>
				<div class="axai-body">${panels}</div>
				${this.boot.llm_configured ? "" : `<div class="axai-banner">${__("No AI provider configured — results are rule-based.")}
					${frappe.user.has_role("System Manager") ? `<a href="/app/ai-operations-settings">${__("Configure")}</a>` : ""}</div>`}
			</aside>`).appendTo(document.body);
		if (!alphax_ai.sync.supported) this.$el.find(".axai-link").remove();
	}

	_bind() {
		this.$launcher.on("click", () => this.toggle());
		this.$el.find(".axai-close").on("click", () => this.close());
		this.$el.find(".axai-refresh").on("click", () => this._load(this.state.tab, true));
		this.$el.find(".axai-link-tabs").on("change", (e) => alphax_ai.sync.set_linked(e.target.checked));
		this.$el.on("click", ".axai-tab", (e) => this.switch_tab($(e.currentTarget).data("tab"), true));
		this.$el.on("keydown", ".axai-tab", (e) => this._tab_keys(e));
		$(document).on("keydown.axai", (e) => {
			if ((e.ctrlKey || e.metaKey) && e.shiftKey && (e.key === "I" || e.key === "i")) {
				e.preventDefault();
				this.toggle();
			} else if (e.key === "Escape" && this.is_open() && this.$el[0].contains(document.activeElement)) {
				e.stopPropagation();
				this.close();
			}
		});
		frappe.router.on("change", () => this._update_context());
	}

	_tab_keys(e) {
		const ids = TABS.map((t) => t.id);
		const idx = ids.indexOf(this.state.tab);
		let next = null;
		if (e.key === "ArrowRight") next = ids[(idx + (this.boot.rtl ? ids.length - 1 : 1)) % ids.length];
		else if (e.key === "ArrowLeft") next = ids[(idx + (this.boot.rtl ? 1 : ids.length - 1)) % ids.length];
		else if (e.key === "Home") next = ids[0];
		else if (e.key === "End") next = ids[ids.length - 1];
		if (next) {
			e.preventDefault();
			this.switch_tab(next, true);
			this.$el.find(`#axai-tab-${next}`).trigger("focus");
		}
	}

	// ------------------------------------------------------------------ state
	_load_state() {
		try {
			return Object.assign({ open: false, tab: "overview" }, JSON.parse(localStorage.getItem("alphax_ai_sidebar") || "{}"));
		} catch (e) {
			return { open: false, tab: "overview" };
		}
	}
	_save_state(broadcast = true) {
		localStorage.setItem("alphax_ai_sidebar", JSON.stringify(this.state));
		if (broadcast) alphax_ai.sync.send("sidebar_state", { open: this.state.open, tab: this.state.tab });
	}
	is_open() {
		return this.$el.hasClass("open");
	}
	toggle() {
		this.is_open() ? this.close() : this.open();
	}
	open(broadcast = true) {
		this.opener = document.activeElement;
		this.$el.addClass("open").attr("aria-hidden", "false");
		this.$launcher.attr("aria-expanded", "true");
		$("body").addClass("axai-open");
		this.state.open = true;
		this._save_state(broadcast);
		this.switch_tab(this.state.tab, false);
		if (broadcast) setTimeout(() => this.$el.find(`#axai-tab-${this.state.tab}`).trigger("focus"), 50);
	}
	close(broadcast = true, restore_focus = true) {
		this.$el.removeClass("open").attr("aria-hidden", "true");
		this.$launcher.attr("aria-expanded", "false");
		$("body").removeClass("axai-open");
		this.state.open = false;
		this._save_state(broadcast);
		if (restore_focus && this.opener && document.body.contains(this.opener)) this.opener.focus();
		else if (restore_focus) this.$launcher.trigger("focus");
	}
	switch_tab(tab, broadcast) {
		this.state.tab = tab;
		this.$el.find(".axai-tab").each((_i, b) => {
			const on = $(b).data("tab") === tab;
			$(b).attr({ "aria-selected": on, tabindex: on ? 0 : -1 }).toggleClass("active", on);
		});
		this.$el.find(".axai-panel").each((_i, p) => (p.hidden = p.id !== `axai-panel-${tab}`));
		this._save_state(broadcast);
		this._load(tab, false);
	}

	_update_context() {
		const r = frappe.get_route() || [];
		const ctx = r[0] === "Form" && r[2] && !String(r[2]).startsWith("new-") ? { doctype: r[1], docname: r[2] } : {};
		const changed = ctx.doctype !== this.ctx.doctype || ctx.docname !== this.ctx.docname;
		this.ctx = ctx;
		this.$el.find(".axai-context").text(ctx.docname ? ` · ${__(ctx.doctype)} ${ctx.docname}` : "");
		if (changed) {
			this.loaded = {};
			if (this.is_open()) this._load(this.state.tab, false);
		}
	}

	_panel(tab) {
		return this.$el.find(`#axai-panel-${tab}`);
	}
	_busy($p) {
		$p.html(`<div class="axai-loading" role="status"><span class="axai-spinner" aria-hidden="true"></span> ${__("Loading…")}</div>`);
	}
	_error($p, e) {
		$p.html(`<div class="axai-error" role="alert">${alphax_ai.esc(alphax_ai.err_text(e))}</div>`);
	}

	_load(tab, force) {
		if (!this.is_open()) return;
		const key = `${tab}:${this.ctx.doctype || ""}:${this.ctx.docname || ""}`;
		if (!force && this.loaded[key]) return;
		this.loaded[key] = true;
		const fn = { overview: "_overview", risk: "_risk", insights: "_insights", ask: "_ask" }[tab];
		this[fn](this._panel(tab), force);
	}

	// ------------------------------------------------------------------ overview
	_overview($p) {
		this._busy($p);
		alphax_ai.call("sidebar.get_overview", {}).then(
			(d) => {
				const kpis = d.kpis
					.map(
						(k) => `<div class="axai-kpi"><div class="axai-kpi-label">${alphax_ai.esc(k.label)}</div>
						<div class="axai-kpi-value">${alphax_ai.fmt(k.value, k.format, d.currency)}</div>
						${k.change != null ? `<div class="axai-kpi-change ${k.change >= 0 ? "up" : "down"}">${k.change >= 0 ? "▲" : "▼"} ${Math.abs(k.change)}%</div>` : ""}</div>`
					)
					.join("");
				const risk = d.risk || {};
				$p.html(`
					<div class="axai-kpis">${kpis}</div>
					<div class="axai-minirisk">${__("Risk this week")}: <b>${risk.ai_risk_blocks_7d || 0}</b> ${__("blocked")},
						<b>${risk.ai_risk_warnings_7d || 0}</b> ${__("warned")}${risk.top_customer_share_pct ? ` · ${__("Top customer share")} <b>${risk.top_customer_share_pct}%</b>` : ""}</div>
					<div class="axai-actions">
						<button type="button" class="btn btn-sm btn-primary axai-gen-briefing">${__("Generate briefing")}</button>
						<a class="btn btn-sm btn-default" href="/app/ai-dashboard">${__("Dashboard")}</a>
						<a class="btn btn-sm btn-default" href="/app/ai-rule-builder">${__("Rule builder")}</a>
					</div>
					<div class="axai-briefing" aria-live="polite">${d.latest_briefing ? this._briefing_html({ briefing: d.latest_briefing.content, generated_at: d.latest_briefing.creation }) : ""}</div>`);
				$p.find(".axai-gen-briefing").on("click", (e) => this._briefing($p, e.currentTarget));
			},
			(e) => this._error($p, e)
		);
	}
	_briefing($p, btn) {
		$(btn).prop("disabled", true).text(__("Thinking…"));
		alphax_ai.call("briefing.get_briefing", { refresh: 1 }).then(
			(r) => {
				this._show_briefing(r);
				alphax_ai.sync.send("ai_result", { kind: "briefing", data: { briefing: r.briefing, generated_at: r.generated_at, source: r.source } });
				$(btn).prop("disabled", false).text(__("Regenerate"));
			},
			(e) => {
				$(btn).prop("disabled", false).text(__("Generate briefing"));
				this._error($p.find(".axai-briefing"), e);
			}
		);
	}
	_show_briefing(r) {
		this._panel("overview").find(".axai-briefing").html(this._briefing_html(r));
	}
	_briefing_html(r) {
		return `${alphax_ai.source_note(r)}<div class="axai-md">${alphax_ai.md(r.briefing)}</div>
			<div class="axai-meta">${r.generated_at ? frappe.datetime.comment_when(r.generated_at) : ""}</div>`;
	}

	// ------------------------------------------------------------------ risk
	_risk($p) {
		this._busy($p);
		alphax_ai.call("sidebar.get_risk", { doctype: this.ctx.doctype || null, docname: this.ctx.docname || null }).then(
			(d) => {
				let html = "";
				if (d.document) {
					const rows = d.document.results
						.map(
							(r) => `<li class="${r.breached ? "breach" : r.utilisation_pct >= 80 ? "near" : "ok"}">
							<div class="axai-bar" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.min(100, r.utilisation_pct)}"
								aria-label="${alphax_ai.esc(r.limit)}"><span style="width:${Math.min(100, r.utilisation_pct)}%"></span></div>
							<b>${alphax_ai.esc(r.limit)}</b> <small>(${__(r.event)}, ${__(r.action)})</small><br>${alphax_ai.esc(r.message)}</li>`
						)
						.join("");
					html += `<h6>${__("Risk score")}: <span class="axai-score">${d.document.score}</span>/100</h6>
						<ul class="axai-risklist">${rows || `<li>${__("No limits apply to this document.")}</li>`}</ul>`;
				} else if (this.ctx.doctype) {
					html += `<p class="text-muted">${__("No AI Risk Limits are configured for {0}.", [__(this.ctx.doctype)])}
						<a href="/app/ai-risk-limit/new">${__("Add one")}</a></p>`;
				}
				const ev = (d.events || [])
					.map(
						(e) => `<li><span class="indicator-pill ${e.outcome === "Blocked" ? "red" : e.outcome === "Overridden" ? "orange" : "yellow"}">${__(e.outcome)}</span>
						${e.reference_name ? `<a href="/app/${frappe.router.slug(e.reference_doctype)}/${encodeURIComponent(e.reference_name)}">${alphax_ai.esc(e.reference_name)}</a>` : ""}
						<div>${alphax_ai.esc(e.message)}</div><small>${frappe.datetime.comment_when(e.creation)}</small></li>`
					)
					.join("");
				html += `<h6>${__("Recent risk events")}</h6><ul class="axai-events">${ev || `<li class="text-muted">${__("None")}</li>`}</ul>
					<a class="btn btn-xs btn-default" href="/app/ai-risk-event">${__("All events")}</a>`;
				$p.html(html);
			},
			(e) => this._error($p, e)
		);
	}

	// ------------------------------------------------------------------ insights
	_insights($p) {
		this._busy($p);
		alphax_ai.call("sidebar.get_insights", { doctype: this.ctx.doctype || null, docname: this.ctx.docname || null }).then(
			(d) => {
				const actions = this.ctx.docname
					? `<div class="axai-actions">
						${d.deal_capable ? `<button type="button" class="btn btn-sm btn-primary axai-deal">${__("Deal summary")}</button>` : ""}
						<button type="button" class="btn btn-sm btn-default axai-inspect">${__("Inspect patterns")}</button></div>`
					: "";
				const list = (d.insights || [])
					.map(
						(i) => `<details class="axai-insight"><summary>${alphax_ai.sentiment_badge(i.sentiment)} <b>${__(i.insight_type)}</b>
							· ${alphax_ai.esc((i.summary || "").slice(0, 120))} <small>${frappe.datetime.comment_when(i.creation)}</small></summary>
							<div class="axai-md">${alphax_ai.md(i.content)}</div></details>`
					)
					.join("");
				$p.html(`${actions}<div class="axai-result" aria-live="polite"></div><h6>${__("History")}</h6>${list || `<p class="text-muted">${__("No insights yet.")}</p>`}`);
				$p.find(".axai-deal").on("click", (e) => this._run_deal($p, e.currentTarget));
				$p.find(".axai-inspect").on("click", (e) => this._run_inspect($p, e.currentTarget));
			},
			(e) => this._error($p, e)
		);
	}
	_run_deal($p, btn) {
		const $r = $p.find(".axai-result");
		this._busy($r);
		$(btn).prop("disabled", true);
		alphax_ai.call("deal_summary.generate_summary", { doctype: this.ctx.doctype, docname: this.ctx.docname }).then(
			(r) => {
				$(btn).prop("disabled", false);
				$r.html(alphax_ai.render_deal(r));
			},
			(e) => {
				$(btn).prop("disabled", false);
				this._error($r, e);
			}
		);
	}
	_run_inspect($p, btn) {
		const $r = $p.find(".axai-result");
		this._busy($r);
		$(btn).prop("disabled", true);
		alphax_ai.call("inspector.inspect_pattern", { doctype: this.ctx.doctype, docname: this.ctx.docname, pattern_type: "auto" }).then(
			(r) => {
				$(btn).prop("disabled", false);
				$r.html(alphax_ai.render_inspection(r));
			},
			(e) => {
				$(btn).prop("disabled", false);
				this._error($r, e);
			}
		);
	}

	// ------------------------------------------------------------------ ask
	_ask($p) {
		if ($p.data("ready")) return;
		$p.data("ready", 1).html(`
			<div class="axai-chat" role="log" aria-live="polite"></div>
			<form class="axai-ask-form">
				<label class="sr-only" for="axai-q">${__("Ask a question")}</label>
				<textarea id="axai-q" class="form-control" rows="2" placeholder="${__("e.g. Which customers have the most overdue invoices?")}"></textarea>
				<div class="axai-ask-row">
					<select class="form-control input-xs axai-mode" aria-label="${__("Mode")}">
						<option value="data">${__("Query my data")}</option>
						<option value="chat">${__("Chat about this page")}</option>
					</select>
					<button type="submit" class="btn btn-sm btn-primary">${__("Ask")}</button>
				</div>
			</form>`);
		const $chat = $p.find(".axai-chat");
		$p.find("textarea").on("keydown", (e) => {
			if (e.key === "Enter" && !e.shiftKey) {
				e.preventDefault();
				$p.find("form").trigger("submit");
			}
		});
		$p.find("form").on("submit", (e) => {
			e.preventDefault();
			const q = $p.find("textarea").val().trim();
			if (!q) return;
			$p.find("textarea").val("");
			$chat.append(`<div class="axai-msg user">${alphax_ai.esc(q)}</div>`);
			const $a = $(`<div class="axai-msg bot"><span class="axai-spinner"></span></div>`).appendTo($chat);
			$chat.scrollTop($chat[0].scrollHeight);
			const mode = $p.find(".axai-mode").val();
			const history = this.history.slice(-6);
			this.history.push({ role: "user", content: q });
			if (mode === "data") {
				alphax_ai.call("query.query_data", { query: q, message_history: JSON.stringify(history) }).then(
					(r) => {
						this.history.push({ role: "assistant", content: r.response });
						const src = (r.data_sources || [])
							.map((s) => `<a href="${s.route}">${__(s.doctype)}</a> · ${s.rows} ${__("rows")}${s.truncated ? " " + __("(limit reached)") : ""}`)
							.join("<br>");
						$a.html(`<div class="axai-md">${alphax_ai.md(r.response)}</div>${src ? `<div class="axai-meta">${src}</div>` : ""}`);
						$chat.scrollTop($chat[0].scrollHeight);
					},
					(err) => this._error($a, err)
				);
			} else {
				let first = true;
				alphax_ai
					.stream(q, { doctype: this.ctx.doctype, docname: this.ctx.docname, history }, (_d, full) => {
						if (first) {
							$a.empty();
							first = false;
						}
						$a.html(`<div class="axai-md">${alphax_ai.md(full)}</div>`);
						$chat.scrollTop($chat[0].scrollHeight);
					})
					.then(
						(full) => this.history.push({ role: "assistant", content: full }),
						(err) => this._error($a, err)
					);
			}
		});
	}
};

// ------------------------------------------------------------------ shared renderers
alphax_ai.render_deal = function (r) {
	const li = (a) => (a || []).map((x) => `<li>${alphax_ai.esc(x)}</li>`).join("");
	return `${alphax_ai.source_note(r)}
		<div class="axai-deal-head">${alphax_ai.sentiment_badge(r.overall_sentiment)}
			${r.win_probability != null ? `<span class="axai-meta">${__("Win probability")} ${Math.round(r.win_probability * 100)}%</span>` : ""}</div>
		<div class="axai-cols"><div><h6 class="text-success">${__("Bull case")}</h6><ul>${li(r.bull_case)}</ul></div>
		<div><h6 class="text-danger">${__("Bear case")}</h6><ul>${li(r.bear_case)}</ul></div></div>
		<p><b>${__("Biggest risk")}:</b> ${alphax_ai.esc(r.one_line_risk || "—")}</p>
		${r.next_best_action ? `<p><b>${__("Next best action")}:</b> ${alphax_ai.esc(r.next_best_action)}</p>` : ""}`;
};

alphax_ai.render_inspection = function (r) {
	const li = (r.implications || []).map((x) => `<li>${alphax_ai.esc(x)}</li>`).join("");
	const analogs = (r.analog_documents || [])
		.map((a) => `<a href="/app/${frappe.router.slug(r.doctype)}/${encodeURIComponent(a.name)}">${alphax_ai.esc(a.name)}</a> (${alphax_ai.esc(a.status || "—")})`)
		.join(", ");
	return `${alphax_ai.source_note(r)}
		<p>${alphax_ai.esc(r.analysis)}</p>
		<p><b>${__("Historical analogs")}:</b> ${alphax_ai.esc(r.historical_analogs || "")}${analogs ? `<br><small>${analogs}</small>` : ""}</p>
		${li ? `<h6>${__("Implications")}</h6><ul>${li}</ul>` : ""}
		<div class="axai-meta">${__("Confidence")} ${Math.round((r.confidence || 0) * 100)}% — ${alphax_ai.esc(r.confidence_reason || "")}</div>`;
};
