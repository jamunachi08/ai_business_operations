# Architecture decision log

**ADR-001 · Frappe-native endpoints, not FastAPI.** Whitelisted methods keep Frappe auth, permissions,
CSRF, rate limiting and logging. A parallel FastAPI process would duplicate all of it and is not
deployable on Frappe Cloud.

**ADR-002 · Synchronous provider client on `requests`.** Frappe web and RQ workers are synchronous.
`requests` is already installed, so the app adds no dependencies and installs cleanly on Frappe Cloud.
Retries with back-off on 408/409/425/429/5xx/529, honouring `Retry-After` (capped at 10 s).

**ADR-003 · Streaming over socket.io, not SSE.** An SSE response holds a gunicorn worker for the whole
generation. Streaming runs in an RQ job and pushes batched deltas (~80 ms) with `publish_realtime`
to the requesting user only. A blocking `complete` endpoint is the fallback.

**ADR-004 · Provider-agnostic.** One OpenAI-compatible path covers OpenAI, Gemini, Ollama, vLLM, Groq,
OpenRouter; plus native Anthropic and Azure. No provider-specific JSON mode is used: prompts ask for JSON,
`jsonx.extract_json` parses it, with one repair retry. This keeps every provider working the same way.

**ADR-005 · The model never produces executable artefacts.** Rules and query plans are data validated
against DocType metadata and an allow-list. Questions execute through `frappe.get_list`, which applies role
and user permissions. This removes prompt-injection paths to code execution and data exfiltration beyond
the user's own access.

**ADR-006 · Statistics first, model second.** Correlations, z-scores, latencies and attribution are
computed deterministically; the model explains them. Results stay correct and auditable when the model is
wrong or unavailable, and every endpoint has a rule-based fallback.

**ADR-007 · Risk events written out-of-transaction when blocking.** `frappe.throw` rolls back the request,
so blocked events are queued to RQ before throwing. Warnings and overrides are written in-transaction.

**ADR-008 · Inactive workflow template, opt-in field restriction.** Activating a workflow back-fills
`workflow_state` on existing documents, and adding permlevel rows copies a DocType's standard permissions
into custom ones. Both change customer sites in ways that are hard to undo, so they are explicit admin buttons.

**ADR-009 · Caching.** Responses cached by hash of (provider, base URL, model, temperature, messages) for
`cache_ttl_seconds`; briefings hourly per company+language; dashboard commentary 30 min; limits and rules
cached until their records change.

**ADR-010 · Data minimisation switch.** *Send Record-Level Data* off → only aggregates, counts and computed
metrics are sent to the model (party names masked, notes/emails reduced to counts). Supports PDPL and KSA
data-residency requirements when a hosted model is used.

**ADR-011 · v15 and v16.** No v16-only APIs; SQL uses functions common to MariaDB and PostgreSQL; aggregation
for natural-language questions happens in Python so it is independent of the query-builder changes in v16.
