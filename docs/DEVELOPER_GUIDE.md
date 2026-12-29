# Developer guide — ai_business_operations

## Layout

```
ai_business_operations/
├── hooks.py                 assets, doc_events (risk + rules), scheduler, boot
├── install.py               roles, settings defaults, custom fields, workflow template, field restriction
├── tasks.py  boot.py
├── ai/
│   ├── llm.py               provider-agnostic client: chat, chat_json, stream, retries, cache, spend, logging
│   ├── guard.py             role / permission / rate-limit / budget guard for every endpoint
│   ├── prompts.py           default system prompts; per-site override via AI Prompt Template
│   ├── context.py           business snapshot + weekly metric series (portable SQL)
│   ├── insights.py          AI Insight persistence
│   └── jsonx.py             (pure) JSON extraction from model output
├── analytics/
│   ├── stats.py             (pure) pearson, lagged correlation, z-score, HHI, weekly bucketing
│   └── queryplan.py         (pure) query-plan validation, relative dates, aggregation
├── rules/
│   ├── dsl.py               (pure) rule data model: evaluate, validate, render expression, offline NL parser
│   └── runner.py            executes AI Business Rules on any DocType ("*" doc_events, cached)
├── risk/
│   ├── metrics.py           computed metrics (@virtual fields) shared by rules and limits
│   ├── engine.py            AI Risk Limit evaluation, enforcement, override, audit, dry_run
│   └── hooks.py             validate / before_submit / before_update_after_submit entry points
├── api/                     briefing, co_movement, deal_summary, rule_builder, inspector, query, stream,
│                            sidebar, dashboard, board
├── alphax_ai_operations/    module: 10 DocTypes, 3 Pages, Workspace
├── public/js                bundle: ai_client, multi_window_sync, sidebar; form_ai (doctype_js)
├── public/css               bundle CSS (logical properties → RTL safe)
├── translations/ar.csv
└── tests/                   test_pure_core (no bench), test_integration (bench)
```

## Request pipeline (every AI endpoint)

```
guard(endpoint, doctype, name)          role ∩ allowed_roles, has_permission, rate limit, token budget
  → gather context (deterministic)      SQL / get_list, permission-aware
  → llm.chat_json(system + context)     prompt from AI Prompt Template or default; language instruction appended
  → validate / normalise output         never trusted as code
  → fallback on LLMError                rule-based answer, "source": "fallback"
  → save AI Insight, return
```

## Risk middleware

`hooks.py` wires `validate`, `before_submit`, `before_update_after_submit` for 8 transactional DocTypes.
`engine.enforce(doc, event, target_state)`:
1. loads active limits for the DocType (Redis hash, cleared on AI Risk Limit save/delete)
2. filters by company, `applies_to_role`, `enforce_on`, target workflow state
3. computes the metric (`risk.metrics`, memoised on `doc.flags` for one save)
4. writes `ai_risk_score` / `ai_risk_notes` onto the document
5. Warn → `msgprint`; Block → `throw` unless user holds the override role (→ Overridden)
6. Blocked events are queued to RQ (`enqueue_after_commit=False`) so the audit row survives the rollback

Frappe has no transition hook. `apply_workflow` sets the state field and then calls `save()` or `submit()`,
so the gate compares `workflow_state` with `get_doc_before_save()` inside `validate` (draft documents, also
API and Data Import changes) and inside `before_update_after_submit` (transitions between submitted states).
A flag on `doc.flags` prevents double evaluation within one save.

## Business rules

Rules are stored as rows (`fieldname`, `operator`, `value`, `value_to`) — never as code.
`runner._all_rules()` caches `{doctype: [rules]}`; the `"*"` hook returns after one cache lookup for
DocTypes without rules. `dsl.render_expression` produces a Python expression compatible with Workflow
Transition `condition` (`doc.get("field")`), flagged non-portable when `@metrics` are used.

### Adding a computed metric
1. Add a function in `risk/metrics.py` and register it in `_REGISTRY` as `@your_metric`.
2. Add `"@your_metric": (label, fieldtype, description)` to `dsl.VIRTUAL_FIELDS`.
3. Optional: add a limit type in `engine.LIMIT_METRIC` and the Select options of AI Risk Limit.

### Adding an endpoint
```python
@frappe.whitelist()
def my_feature(doctype, docname):
    s = guard("my_feature", doctype, docname)
    ctx = ...                                   # deterministic data
    try:
        data, res = llm.chat_json([{"role": "system", "content": prompts.get_prompt("my_feature")},
                                   {"role": "user", "content": json.dumps(ctx)}], endpoint="my_feature")
    except llm.LLMError:
        data = fallback(ctx)
    insights.save_insight("Query", ...)
    return data
```
Add a default prompt to `prompts.DEFAULTS` and the key to AI Prompt Template's `endpoint` options.

## Frontend

* `alphax_ai.call(method, args)` — promise wrapper; short names resolve under `ai_business_operations.api.`.
* `alphax_ai.stream(prompt, {doctype, docname, history}, onDelta)` — realtime streaming with a 20 s fallback to `stream.complete`.
* `alphax_ai.sync` — BroadcastChannel per site+user. `sync.send(type, payload)`, `sync.on(type, fn)`.
  Built-in message types: `sidebar_state`, `ai_result`, `doc_saved`, `list_filters`.
* Sidebar is created on `app_ready` only when `frappe.boot.alphax_ai.enabled` and the bootstrap call agrees.

## Testing

```bash
python3 verify_tree.py
python3 -m unittest ai_business_operations.tests.test_pure_core
bench --site test run-tests --app ai_business_operations
```
`verify_tree.py` checks file structure, DocType JSON consistency, controller classes, that every hooks target
and every JS-called method exists and is whitelisted, JS syntax, and that no third-party product names ship.

## Versioning
`ai_business_operations/__init__.py::__version__`. Schema changes go in `patches.txt`; seeders stay idempotent (`after_migrate`).
