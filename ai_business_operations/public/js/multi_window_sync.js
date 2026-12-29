// AlphaX AI Operations — multi-tab sync over BroadcastChannel
//
// What syncs (same browser, same user, same site):
//   * sidebar open/closed and active tab
//   * AI results (briefings, deal summaries...) so other tabs reuse them instead of re-calling the model
//   * "document saved in another tab" prompts when a tab shows a stale copy
//   * optional "Link tabs": list-view filters follow the tab you are working in
frappe.provide("alphax_ai");

alphax_ai.Sync = class {
	constructor() {
		this.tab_id = frappe.utils.get_random(8);
		this.handlers = {};
		this.supported = typeof BroadcastChannel !== "undefined";
		this.enabled = false;
		this.linked = localStorage.getItem("alphax_ai_link_tabs") === "1";
	}

	start() {
		if (!this.supported || this.enabled) return;
		const name = `ai_business_operations:${frappe.boot.sitename || location.host}:${frappe.session.user}`;
		this.channel = new BroadcastChannel(name);
		this.channel.onmessage = (e) => this._receive(e.data);
		this.enabled = true;
		this._watch_saves();
		this._watch_routes();
		window.addEventListener("beforeunload", () => this.channel && this.channel.close());
	}

	on(type, fn) {
		(this.handlers[type] = this.handlers[type] || []).push(fn);
	}

	send(type, payload = {}) {
		if (!this.enabled) return;
		try {
			this.channel.postMessage({ type, payload, from: this.tab_id, at: Date.now() });
		} catch (e) {
			/* payload not cloneable — ignore */
		}
	}

	set_linked(on) {
		this.linked = !!on;
		localStorage.setItem("alphax_ai_link_tabs", on ? "1" : "0");
	}

	_receive(msg) {
		if (!msg || msg.from === this.tab_id) return;
		(this.handlers[msg.type] || []).forEach((fn) => {
			try {
				fn(msg.payload, msg);
			} catch (e) {
				console.warn("alphax_ai sync handler", e);
			}
		});
	}

	_watch_saves() {
		$(document).on("save", (_e, doc) => {
			if (doc && doc.doctype && doc.name) this.send("doc_saved", { doctype: doc.doctype, name: doc.name, modified: doc.modified });
		});
		this.on("doc_saved", (p) => {
			const frm = window.cur_frm;
			if (!frm || frm.doctype !== p.doctype || frm.docname !== p.name) return;
			if (frm.doc.modified === p.modified) return;
			if (frm.is_dirty()) {
				frappe.show_alert({ message: __("This document was saved in another tab. Reload before saving to avoid a conflict."), indicator: "orange" }, 10);
			} else {
				frm.reload_doc();
				frappe.show_alert({ message: __("Updated from another tab"), indicator: "blue" }, 4);
			}
		});
	}

	_watch_routes() {
		frappe.router.on("change", () => {
			if (!this.linked) return;
			const route = frappe.get_route();
			if (route[0] === "List" && window.cur_list && cur_list.doctype === route[1]) {
				setTimeout(() => {
					const filters = cur_list.get_filters_for_args ? cur_list.get_filters_for_args() : cur_list.filters;
					this.send("list_filters", { doctype: route[1], filters });
				}, 600);
			}
		});
		this.on("list_filters", (p) => {
			if (!this.linked || !window.cur_list || cur_list.doctype !== p.doctype) return;
			try {
				cur_list.filter_area.clear(false).then(() => cur_list.filter_area.add(p.filters));
			} catch (e) {
				/* list API differs between versions — ignore */
			}
		});
	}
};

alphax_ai.sync = new alphax_ai.Sync();
