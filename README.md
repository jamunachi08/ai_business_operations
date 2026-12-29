# AI Business Operations (`ai_business_operations`) — v1.0.0

An AlphaX product.

AI-assisted operations for ERPNext: executive briefings, cross-module co-movement, deal reviews,
natural-language business rules, pattern inspection, natural-language questions over your data,
streaming chat, and a risk middleware that gates saves, submits and workflow transitions.

Frappe / ERPNext **v15 and v16**. Python ≥ 3.10. MariaDB (Frappe Cloud default) or PostgreSQL.
No extra pip packages; works with any OpenAI-compatible endpoint (OpenAI, Google Gemini, Ollama, vLLM,
Groq, OpenRouter), Anthropic, or Azure OpenAI.

## Install

```bash
bench get-app https://github.com/<org>/ai_business_operations
bench --site <site> install-app ai_business_operations
bench --site <site> migrate
```

Frappe Cloud: add the repo to your bench group, deploy, install on the site. Assets build on deploy.

Then open **AI Operations Settings** → choose provider, base URL, API key, models → **Test Connection**.
Without a provider every feature still works in rule-based mode (except natural-language questions and chat).

## What you get

| Area | Where |
|---|---|
| Right sidebar (Overview · Risk · Insights · Ask), `Ctrl/Cmd+Shift+I` | every desk page |
| AI buttons: Deal Summary, Inspect Patterns, Risk Check | Sales Order, Quotation, Opportunity, Sales Invoice, Purchase Order |
| AI Dashboard: draggable KPI cards with attribution, briefing, co-movement, CSV/PDF export | `/app/ai-dashboard` |
| AI Rule Builder: plain language → validated rule, drag-to-reorder conditions, live expression, test on a record | `/app/ai-rule-builder` |
| AI Pipeline Board: drag Opportunities between Sales Stages (rules and limits apply) | `/app/ai-pipeline-board` |
| Risk middleware: AI Risk Limits on Save / Submit / Workflow Transition, override role, audit trail | `AI Risk Limit`, `AI Risk Event` |
| Multi-tab sync: sidebar state, shared AI results, stale-document prompts, optional linked list filters | automatic |
| Arabic UI and Arabic model output (RTL-aware sidebar) | `translations/ar.csv`, Settings → Response Language |

## The seven AI endpoints

| # | Method | Purpose |
|---|---|---|
| 1 | `ai_business_operations.api.briefing.get_briefing` | Executive briefing across Sales, AR, AP, Cash, CRM, HR, Manufacturing |
| 2 | `ai_business_operations.api.co_movement.analyze` | Which operational metrics move together (with lag), explained |
| 3 | `ai_business_operations.api.deal_summary.generate_summary` | Bull/bear case, biggest risk, sentiment, win probability |
| 4 | `ai_business_operations.api.rule_builder.generate_rule` | Natural language → validated rule + Workflow expression |
| 5 | `ai_business_operations.api.inspector.inspect_pattern` | Amount anomaly, approval latency, edit churn, discount pattern |
| 6 | `ai_business_operations.api.query.query_data` | Natural-language questions answered from permitted records |
| 7 | `ai_business_operations.api.stream.start` / `complete` | Streaming chat over Frappe realtime |

Full request/response shapes: [docs/API_REFERENCE.md](docs/API_REFERENCE.md).

## How it differs from the original specification

The specification was written partly in FastAPI terms. These parts were built the Frappe way instead:

| Spec | Built as | Why |
|---|---|---|
| FastAPI routes + `StreamingResponse` SSE | `@frappe.whitelist` methods; streaming through a background job + `frappe.publish_realtime` | Frappe web workers are synchronous; an open SSE stream holds a gunicorn worker and starves the site on Frappe Cloud |
| `async`/`await` OpenAI client | synchronous `requests` with retries/back-off | Frappe request and RQ workers are synchronous; `await` inside a sync function does not run |
| `on_update` / `on_triggers` / `on_submit` validation hooks | `validate`, `before_submit`, and a workflow gate that detects the state change in `validate` / `before_update_after_submit` | `on_triggers` is not a Frappe event and Frappe has no transition hook; `on_update`/`on_submit` run after the write, too late to block |
| YAML workflow files | Workflow DocType created on demand, **inactive** (Settings → button) | Frappe has no YAML workflows; an active workflow back-fills states on existing documents |
| Custom JWT middleware | Frappe token auth (`Authorization: token key:secret`) or OAuth bearer | Built in, audited, revocable per user |
| `frappe.hide_field`, "permission tricks" | permlevel-1 custom fields + role grants (opt-in button) | `hide_field` does not exist; permlevels are enforced server-side |
| PostgreSQL recommended | MariaDB or PostgreSQL | ERPNext and Frappe Cloud run MariaDB; SQL here is portable |
| "Auto-approve orders under $1000" | Rule Builder emits the condition for the Approve transition | The app never pushes documents through approvals by itself |
| Field reordering and Gantt dragging | Native Customize Form and Gantt view | Already in Frappe; the app adds DnD where it was missing (dashboard, rule conditions, pipeline) |
| "< 2 s for all endpoints" | Deterministic data < 2 s; model latency depends on provider, cached 15 min | A hosted model call alone often exceeds 2 s |

## Safety model

* The model never writes executable code. Rules and query plans are **data**, validated against DocType metadata.
* Questions run through `frappe.get_list` → the user's permissions and user-permission restrictions apply.
* Optional "no record-level data" mode sends only aggregates to the model (PDPL / data residency).
* Per-user rate limit and daily token budget; every call logged in **AI Request Log** (prompts only if enabled).
* Blocked risk events are recorded from a background job so the audit row survives the rollback.

## Verify

```bash
python3 verify_tree.py                                   # structure, hooks, endpoints, JS syntax, brand hygiene
python3 -m unittest ai_business_operations.tests.test_pure_core   # pure core, no bench needed
bench --site test run-tests --app ai_business_operations          # integration (rules, risk engine, LLM client)
```

Release 1.0.0 was installed, migrated and tested on Frappe 15 + ERPNext 15 (MariaDB 10.11): 19 unit tests,
10 integration tests, and a 27-step end-to-end run covering every endpoint, the risk block / override / workflow gate,
and queued audit events.

© 2026 AlphaX — Neotec Integrated Solutions · info@neotec.ai
