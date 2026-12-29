// AlphaX AI Operations — shared client helpers (window.alphax_ai)
frappe.provide("alphax_ai");

const API = "ai_business_operations.api.";

alphax_ai.call = function (method, args = {}, opts = {}) {
	const path = method.startsWith("ai_business_operations.") ? method : API + method;
	return new Promise((resolve, reject) => {
		frappe.call({
			method: path,
			args,
			freeze: !!opts.freeze,
			freeze_message: opts.freeze_message,
			type: opts.type || "POST",
			callback: (r) => resolve(r.message),
			error: (r) => reject(r),
		});
	});
};

alphax_ai.esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));

alphax_ai.err_text = function (e) {
	try {
		if (e && e._server_messages) {
			const msgs = JSON.parse(e._server_messages).map((m) => {
				try {
					return JSON.parse(m).message;
				} catch (x) {
					return m;
				}
			});
			return msgs.join(" ").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim().slice(0, 400);
		}
		if (e && e.message) return String(e.message).slice(0, 400);
		if (e && e.exc_type) return e.exc_type;
	} catch (x) {
		/* fall through */
	}
	return __("Something went wrong");
};

alphax_ai.md = function (text) {
	if (!text) return "";
	try {
		return frappe.markdown(text);
	} catch (e) {
		return "<p>" + alphax_ai.esc(text).replace(/\n/g, "<br>") + "</p>";
	}
};

alphax_ai.fmt = function (value, format, currency) {
	if (value === null || value === undefined || value === "") return "—";
	switch (format) {
		case "currency":
			return format_currency(value, currency, 0);
		case "percent":
			return `${flt(value, 1)}%`;
		case "days":
			return __("{0} days", [flt(value, 1)]);
		case "int":
			return format_number(value, null, 0);
		default:
			return alphax_ai.esc(value);
	}
};

alphax_ai.sentiment_badge = function (s) {
	const map = { Bullish: "green", Neutral: "gray", Bearish: "red" };
	return s ? `<span class="indicator-pill ${map[s] || "gray"}">${__(s)}</span>` : "";
};

alphax_ai.source_note = function (r) {
	if (!r) return "";
	if (r.source === "fallback" || r.status === "degraded")
		return `<div class="axai-note">${__("Model unavailable — showing rule-based result.")}</div>`;
	if (r.cached) return `<div class="axai-note">${__("Cached result")}</div>`;
	return "";
};

// ----------------------------------------------------------- streaming over socket.io
alphax_ai._streams = {};
alphax_ai._stream_bound = false;

alphax_ai.stream = function (prompt, opts = {}, on_delta = () => {}) {
	if (!alphax_ai._stream_bound) {
		frappe.realtime.on("alphax_ai_stream", (m) => {
			const s = alphax_ai._streams[m.id];
			if (!s) return;
			if (m.delta) {
				s.text += m.delta;
				s.on_delta(m.delta, s.text);
			}
			if (m.done) {
				clearTimeout(s.timer);
				delete alphax_ai._streams[m.id];
				m.error ? s.reject(new Error(m.error)) : s.resolve(m.text || s.text);
			}
		});
		alphax_ai._stream_bound = true;
	}
	return alphax_ai
		.call("stream.start", {
			prompt,
			context_doctype: opts.doctype || null,
			context_name: opts.docname || null,
			history: JSON.stringify(opts.history || []),
		})
		.then(
			(r) =>
				new Promise((resolve, reject) => {
					const entry = { text: "", on_delta, resolve, reject };
					// realtime down or no worker: fall back to a blocking call
					entry.timer = setTimeout(() => {
						if (!entry.text && alphax_ai._streams[r.stream_id]) {
							delete alphax_ai._streams[r.stream_id];
							alphax_ai
								.call("stream.complete", { prompt, context_doctype: opts.doctype || null, context_name: opts.docname || null, history: JSON.stringify(opts.history || []) })
								.then((c) => {
									on_delta(c.text, c.text);
									resolve(c.text);
								}, reject);
						}
					}, 20000);
					alphax_ai._streams[r.stream_id] = entry;
				})
		);
};

alphax_ai.download_csv = function (filename, rows) {
	const csv = rows
		.map((r) => r.map((c) => `"${String(c == null ? "" : c).replace(/"/g, '""')}"`).join(","))
		.join("\n");
	const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8" });
	const a = document.createElement("a");
	a.href = URL.createObjectURL(blob);
	a.download = filename;
	document.body.appendChild(a);
	a.click();
	setTimeout(() => {
		URL.revokeObjectURL(a.href);
		a.remove();
	}, 500);
};
