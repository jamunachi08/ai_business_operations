from ai_business_operations import __version__ as app_version  # noqa: F401

app_name = "ai_business_operations"
app_title = "AI Business Operations"
app_publisher = "AlphaX — Neotec Integrated Solutions"
app_description = "AI briefings, risk-gated workflows, natural-language rules and questions for ERPNext"
app_email = "info@neotec.ai"
app_license = "Proprietary"
app_icon = "octicon octicon-zap"
app_color = "#0F4C81"

required_apps = ["frappe/erpnext"]

# ------------------------------------------------------------------ assets
app_include_js = ["ai_business_operations.bundle.js"]
app_include_css = ["ai_business_operations.bundle.css"]

doctype_js = {
	"Sales Order": "public/js/form_ai.js",
	"Quotation": "public/js/form_ai.js",
	"Opportunity": "public/js/form_ai.js",
	"Sales Invoice": "public/js/form_ai.js",
	"Purchase Order": "public/js/form_ai.js",
}

# ------------------------------------------------------------------ install
after_install = "ai_business_operations.install.after_install"
after_migrate = "ai_business_operations.install.after_migrate"
before_uninstall = "ai_business_operations.install.before_uninstall"

# ------------------------------------------------------------------ risk middleware + rules
RISK_DOCTYPES = [
	"Sales Order",
	"Quotation",
	"Opportunity",
	"Sales Invoice",
	"Purchase Order",
	"Purchase Invoice",
	"Journal Entry",
	"Payment Entry",
]

_risk_events = {
	"validate": "ai_business_operations.risk.hooks.on_validate",
	"before_submit": "ai_business_operations.risk.hooks.on_before_submit",
	"before_update_after_submit": "ai_business_operations.risk.hooks.on_before_update_after_submit",
}

doc_events = {
	"*": {
		"validate": "ai_business_operations.rules.runner.on_validate",
		"before_submit": "ai_business_operations.rules.runner.on_before_submit",
		"before_update_after_submit": "ai_business_operations.rules.runner.on_before_update_after_submit",
	},
	**{dt: dict(_risk_events) for dt in RISK_DOCTYPES},
}

# ------------------------------------------------------------------ scheduler
scheduler_events = {
	"daily": ["ai_business_operations.tasks.purge_old_logs"],
}

# ------------------------------------------------------------------ translations / boot
boot_session = "ai_business_operations.boot.boot_session"

fixtures = []
