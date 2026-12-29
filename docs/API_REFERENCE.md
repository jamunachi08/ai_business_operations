# API reference — ai_business_operations 1.0.0

All endpoints are Frappe whitelisted methods:

```
POST /api/method/<dotted.path>
Authorization: token <api_key>:<api_secret>        (or a logged-in session cookie)
Content-Type: application/json
```

List and object arguments may be sent as JSON values or JSON strings. Every AI endpoint
checks: user logged in → app enabled → user holds an allowed role → document permission →
per-minute rate limit → daily token budget. Errors come back as standard Frappe exceptions
(`PermissionError` 403, `ValidationError` 417).

Every model-backed endpoint degrades to a rule-based answer when no provider is configured
or the provider fails; the response then carries `"source": "fallback"` (and `"error"`).

## Spec route mapping

| Spec route | Implemented method |
|---|---|
| `ai_business_operations.ai_briefing.get_briefing` | `ai_business_operations.api.briefing.get_briefing` |
| `ai_business_operations.ai_co_movement.news_co_movement` | `ai_business_operations.api.co_movement.analyze` |
| `ai_business_operations.ai_earnings_summary.generate_summary` | `ai_business_operations.api.deal_summary.generate_summary` |
| `ai_business_operations.ai_strategy.generate_rule` | `ai_business_operations.api.rule_builder.generate_rule` |
| `ai_business_operations.ai_inspector.inspect_pattern` | `ai_business_operations.api.inspector.inspect_pattern` |
| `ai_business_operations.llm_query.query_data` | `ai_business_operations.api.query.query_data` |
| `ai_business_operations.llm_complete.stream` | `ai_business_operations.api.stream.start` (+ realtime) / `stream.complete` |

---

## 1. Briefing

`ai_business_operations.api.briefing.get_briefing` — GET or POST (use POST: it stores an AI Insight)

| Arg | Type | Notes |
|---|---|---|
| company | str | default company if omitted |
| refresh | 0/1 | bypass the hourly cache |

```json
{
  "briefing": "**headline**\n### Sales (good)\n- ...",
  "structured": {"headline": "...", "sections": [{"title": "Sales", "status": "good|watch|critical", "bullets": ["..."]}],
                 "top_risks": ["..."], "recommended_actions": ["..."]},
  "data_summary": {"sales": {...}, "receivables": {...}, "payables": {...}, "cash": {...}, "crm": {...}, "hr": {...}, "manufacturing": {...}, "risk": {...}},
  "generated_at": "2026-12-21 11:00:00", "source": "llm|fallback", "status": "ok|degraded", "insight": "AII-2026-00012", "cached": false
}
```

## 2. Co-movement

`ai_business_operations.api.co_movement.analyze` · `ai_business_operations.api.co_movement.list_metrics`

| Arg | Type | Notes |
|---|---|---|
| event | str | optional business event to consider ("new credit policy from 1 Nov") |
| metrics | list[str] | subset of: sales_orders, sales_invoices, collections, purchases, quotations, new_leads, opportunities, work_orders, leave_days, new_hires |
| weeks | int | 8-104, default 26 |
| company | str | |
| min_abs_r | float | default 0.35 |

```json
{"co_movements": [{"id": "quotations|sales_orders", "metric_a": "quotations", "metric_b": "sales_orders",
   "label_a": "Quotations issued", "label_b": "Sales orders booked", "correlation": 0.81, "lag_weeks": 2,
   "direction": "same|opposite", "confidence": 0.73, "reasoning": "...", "event_related": true}],
 "summary": "...", "series": {"quotations": {"label": "...", "values": [..]}}, "week_start": "2026-06-29", "source": "llm|statistics"}
```

Statistics (Pearson r, best lag 0-4 weeks in either direction) are computed on the server; the model only explains.

## 3. Deal summary

`ai_business_operations.api.deal_summary.generate_summary`

| Arg | Type | Notes |
|---|---|---|
| doctype | str | Opportunity, Quotation or Sales Order |
| docname | str | read permission required |
| notes | str | optional call notes / transcript (first 4 000 chars) |

```json
{"bull_case": ["..."], "bear_case": ["..."], "one_line_risk": "...", "overall_sentiment": "Bullish|Neutral|Bearish",
 "win_probability": 0.62, "next_best_action": "...", "source": "llm|fallback", "insight": "AII-..."}
```
Also stamps `ai_deal_sentiment` and `ai_last_analyzed` on the document (without changing `modified`).

## 4. Rule builder

| Method | Args | Returns |
|---|---|---|
| `rule_builder.get_field_catalog` | reference_doctype | fields, virtual metrics, operators, rule types, workflow states |
| `rule_builder.generate_rule` | description, reference_doctype, target_docname? | proposal (below) |
| `rule_builder.preview` | reference_doctype, conditions, match | cleaned conditions, warnings, expression |
| `rule_builder.test_rule` | reference_doctype, conditions, docname, match | triggered + per-condition details |
| `rule_builder.save_rule` | rule (object) | name, warnings, generated_expression |

Proposal:
```json
{"title": "...", "rule_type": "Block on Save|Warn on Save|Block on Submit|Workflow Gate", "match": "All|Any",
 "workflow_state": "", "conditions": [{"fieldname": "@gross_margin_pct", "operator": "<", "value": "20", "value_to": null}],
 "message": "...", "confidence": 0.8, "expression_only": false, "warnings": [], "assumptions": [],
 "workflow_expression": "(doc.get(\"base_grand_total\") or 0) > 1000", "validation_formula": "...", "portable": true, "source": "llm|heuristic"}
```

Virtual metrics: `@document_amount`, `@gross_margin_pct`, `@max_item_discount_pct`, `@customer_outstanding`,
`@credit_limit`, `@credit_utilization_pct`, `@customer_concentration_pct`, `@days_open`, `@item_count`.
Rules using them are enforced by the app but are not portable to Workflow Transition conditions.

## 5. Pattern inspector

`ai_business_operations.api.inspector.inspect_pattern`

| Arg | Type | Notes |
|---|---|---|
| doctype, docname | str | any DocType the user can read |
| pattern_type | str | auto, amount_anomaly, approval_latency, edit_churn, discount_pattern |
| field_changes | list[str] | optional extra changed fields to weigh |

```json
{"analysis": "...", "historical_analogs": "...", "implications": ["..."], "confidence": 0.7, "confidence_reason": "...",
 "statistics": {"amount_anomaly": {"party_z": 2.4, "overall_p95": 125000, "analogs": [...]}, "approval_latency": {...}},
 "analog_documents": [{"name": "SO-0042", "amount": 98000, "status": "Completed"}], "source": "llm|fallback"}
```

## 6. Natural-language questions

`ai_business_operations.api.query.query_data`

| Arg | Type | Notes |
|---|---|---|
| query | str | the question |
| context_doctypes | list[str] | optional scope (must be in Settings allow-list) |
| message_history | list[{role, content}] | last 6 used |

```json
{"response": "...", "context_used": ["Sales Invoice"],
 "data_sources": [{"doctype": "Sales Invoice", "filters": [...], "rows": 37, "truncated": false, "route": "/app/sales-invoice"}],
 "plan": {"doctype": "...", "fields": [...], "filters": [...], "group_by": "customer", "aggregate": {"function": "sum", "field": "outstanding_amount"}},
 "table": [{"customer": "...", "value": 1200.0, "count": 3}], "status": "ok|unsupported|error"}
```

## 7. Streaming

`ai_business_operations.api.stream.start` → `{"stream_id": "a1b2c3", "event": "alphax_ai_stream"}`

Args: prompt, context_doctype?, context_name?, history?. Listen in the browser:

```js
frappe.realtime.on("alphax_ai_stream", (m) => { /* {id, delta} … then {id, done: true, text | error} */ });
```

`ai_business_operations.api.stream.complete` returns `{"text", "model", "cached"}` without streaming.
The desk client falls back to `complete` automatically if no token arrives within 20 s.

## Supporting endpoints

| Method | Purpose |
|---|---|
| `ai_business_operations.risk.engine.dry_run(doctype, name)` | evaluate all AI Risk Limits for a saved document |
| `ai_business_operations.api.sidebar.get_bootstrap / get_overview / get_risk / get_insights` | sidebar data |
| `ai_business_operations.api.dashboard.get_metrics / get_attribution / get_commentary / get_layout / save_layout` | dashboard |
| `ai_business_operations.api.board.get_board / move` | pipeline board (no AI role needed, Opportunity permissions apply) |
