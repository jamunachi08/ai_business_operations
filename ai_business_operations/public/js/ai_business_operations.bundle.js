// AlphaX AI Operations — desk bundle (loaded on every desk page via app_include_js)
import "./ai_client.js";
import "./multi_window_sync.js";
import "./sidebar.js";

$(document).on("app_ready", () => {
	const boot = frappe.boot.alphax_ai || {};
	if (!boot.enabled) return;
	if (boot.sync) alphax_ai.sync.start();
	alphax_ai
		.call("sidebar.get_bootstrap", {}, { type: "GET" })
		.then((b) => {
			if (!b || !b.enabled) return;
			alphax_ai.boot = b;
			alphax_ai.sidebar = new alphax_ai.Sidebar(b);
			alphax_ai.sidebar.init();
		})
		.catch(() => {
			/* AI unavailable for this user — stay silent */
		});
	frappe.realtime.on("alphax_ai_settings_changed", () => frappe.show_alert({ message: __("AI settings changed — reload to apply."), indicator: "blue" }, 6));
});
