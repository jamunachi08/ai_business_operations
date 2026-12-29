"""Endpoint 7 — Streaming completion.

Frappe's web workers are synchronous gunicorn workers; holding one open for an
SSE stream would starve the site on Frappe Cloud. Streaming therefore runs in
a background job and tokens are pushed over Frappe's socket.io channel:

  1. POST ai_business_operations.api.stream.start {prompt, context_doctype?, context_name?, history?}
     -> {stream_id}
  2. client listens:  frappe.realtime.on("alphax_ai_stream", ({id, delta, done, text, error}) => ...)

POST ai_business_operations.api.stream.complete gives the same answer without streaming.
"""

from __future__ import annotations

import json
import time
from typing import Any

import frappe
from frappe import _

from ai_business_operations.ai import llm, prompts
from ai_business_operations.ai.guard import guard, parse_json_arg

EVENT = "alphax_ai_stream"


def _messages(prompt: str, context_doctype: str | None, context_name: str | None, history: list, send_record_data: bool) -> list[dict]:
	msgs = [{"role": "system", "content": prompts.get_prompt("stream")}]
	if context_doctype and context_name and send_record_data:
		doc = frappe.get_doc(context_doctype, context_name)
		data = {k: v for k, v in doc.as_dict(no_default_fields=True).items() if not isinstance(v, list) and v not in (None, "", 0)}
		data["items"] = [{"item": i.get("item_code"), "qty": i.get("qty"), "amount": i.get("amount")} for i in (doc.get("items") or [])[:20]]
		msgs.append({"role": "system", "content": f"Current document ({context_doctype} {context_name}):\n" + json.dumps(data, default=str, ensure_ascii=False)[:8000]})
	for m in (history or [])[-8:]:
		if isinstance(m, dict) and m.get("role") in ("user", "assistant"):
			msgs.append({"role": m["role"], "content": str(m.get("content"))[:2000]})
	msgs.append({"role": "user", "content": prompt[:6000]})
	return msgs


@frappe.whitelist()
def start(prompt: str, context_doctype: str | None = None, context_name: str | None = None, history: Any = None) -> dict[str, str]:
	s = guard("stream", context_doctype if context_name else None, context_name, cost=2)
	if not (prompt or "").strip():
		frappe.throw(_("Prompt is empty."))
	if not llm.is_configured(s):
		frappe.throw(_("AI provider is not configured."))
	stream_id = frappe.generate_hash(length=12)
	msgs = _messages(prompt, context_doctype, context_name, parse_json_arg(history, []), bool(s.send_record_data))
	frappe.enqueue(
		"ai_business_operations.api.stream.run_stream",
		queue="short",
		timeout=300,
		stream_id=stream_id,
		messages=msgs,
		user=frappe.session.user,
		reference=(context_doctype, context_name) if context_name else None,
		enqueue_after_commit=False,
	)
	return {"stream_id": stream_id, "event": EVENT}


def run_stream(stream_id: str, messages: list[dict], user: str, reference=None):
	frappe.set_user(user)
	buf: list[str] = []
	last = [time.monotonic()]

	def flush(force: bool = False):
		if buf and (force or time.monotonic() - last[0] > 0.08 or sum(len(b) for b in buf) > 60):
			frappe.publish_realtime(EVENT, {"id": stream_id, "delta": "".join(buf)}, user=user, after_commit=False)
			buf.clear()
			last[0] = time.monotonic()

	def on_delta(d: str):
		buf.append(d)
		flush()

	try:
		text = llm.stream(messages, on_delta, endpoint="stream", reference=tuple(reference) if reference else None)
		flush(force=True)
		frappe.publish_realtime(EVENT, {"id": stream_id, "done": True, "text": text}, user=user, after_commit=False)
	except Exception as e:
		flush(force=True)
		frappe.publish_realtime(EVENT, {"id": stream_id, "done": True, "error": str(e)[:300]}, user=user, after_commit=False)
	finally:
		frappe.db.commit()


@frappe.whitelist()
def complete(prompt: str, context_doctype: str | None = None, context_name: str | None = None, history: Any = None) -> dict[str, Any]:
	s = guard("complete", context_doctype if context_name else None, context_name, cost=2)
	msgs = _messages(prompt, context_doctype, context_name, parse_json_arg(history, []), bool(s.send_record_data))
	res = llm.chat(msgs, endpoint="complete", reference=(context_doctype, context_name) if context_name else None)
	return {"text": res["text"], "model": res["model"], "cached": res["cached"]}
