"""Provider-agnostic LLM client for Frappe.

Supports
- "OpenAI Compatible": OpenAI, Google Gemini (OpenAI endpoint), Ollama, vLLM,
  Groq, OpenRouter, LM Studio, any server exposing /chat/completions.
- "Anthropic": native Messages API.
- "Azure OpenAI": deployment-based endpoint.

Synchronous by design: Frappe web and RQ workers are synchronous, so the
spec's ``async``/``await`` client is replaced with ``requests`` (already a Frappe
dependency) plus retries and back-off. No extra pip packages are required.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterator
from typing import Any

import frappe
import requests
from frappe import _

from ai_business_operations.ai.jsonx import estimate_tokens, extract_json

SETTINGS = "AI Operations Settings"
RETRYABLE = {408, 409, 425, 429, 500, 502, 503, 504, 529}


class LLMError(Exception):
	"""Raised when the provider cannot produce a completion."""


class LLMNotConfigured(LLMError):
	pass


# ------------------------------------------------------------------ helpers
def cache():
	c = frappe.cache
	return c if hasattr(c, "get_value") else c()


def get_settings():
	return frappe.get_cached_doc(SETTINGS)


def is_configured(settings=None) -> bool:
	s = settings or get_settings()
	if not s.get("enabled"):
		return False
	provider = s.get("provider") or "OpenAI Compatible"
	key = _api_key(s)
	if provider == "OpenAI Compatible":
		base = (s.get("base_url") or "").strip().lower()
		if not base:
			return False
		# a key is required for hosted endpoints; self-hosted servers (Ollama, vLLM, LM Studio) may run without one
		return bool(key) or _is_self_hosted(base)
	return bool(key)


def _is_self_hosted(base_url: str) -> bool:
	from urllib.parse import urlparse

	host = (urlparse(base_url).hostname or "").lower()
	if host in ("localhost", "127.0.0.1", "::1", "host.docker.internal") or host.endswith((".local", ".internal", ".lan")):
		return True
	if host.startswith(("10.", "192.168.")) or any(host.startswith(f"172.{i}.") for i in range(16, 32)):
		return True
	return base_url.startswith("http://")


def _api_key(s) -> str | None:
	try:
		return s.get_password("api_key", raise_exception=False)
	except Exception:
		return None


def _model(s, tier: str) -> str:
	if tier == "smart":
		return s.get("model_smart") or s.get("model_fast") or "gpt-4o"
	return s.get("model_fast") or s.get("model_smart") or "gpt-4o-mini"


def language_instruction(s=None) -> str:
	s = s or get_settings()
	mode = s.get("response_language") or "User Language"
	lang = "ar" if mode == "Arabic" else "en" if mode == "English" else (frappe.local.lang or "en")
	if str(lang).startswith("ar"):
		return (
			"Write all human-readable text in Modern Standard Arabic. "
			"Keep JSON keys, field names, numbers and document IDs exactly as given."
		)
	return "Write in clear professional English."


# ------------------------------------------------------------------ public API
def chat(
	messages: list[dict[str, str]],
	*,
	endpoint: str = "generic",
	tier: str = "fast",
	temperature: float | None = None,
	max_tokens: int | None = None,
	use_cache: bool = True,
	reference: tuple[str, str] | None = None,
) -> dict[str, Any]:
	"""Blocking completion. Returns {text, model, usage, cached, latency_ms}."""
	s = get_settings()
	if not is_configured(s):
		raise LLMNotConfigured(_("AI provider is not configured in AI Operations Settings."))

	model = _model(s, tier)
	temperature = s.temperature if temperature is None else temperature
	max_tokens = max_tokens or s.max_tokens or 1500
	messages = _with_language(messages, s)

	ttl = int(s.cache_ttl_seconds or 0)
	key = None
	if use_cache and ttl > 0:
		key = _cache_key(s, model, messages, temperature)
		hit = cache().get_value(key)
		if hit:
			_log(endpoint, "Cached", model, 0, 0, 0, reference)
			return {**hit, "cached": True}

	started = time.monotonic()
	try:
		text, usage = _dispatch(s, model, messages, float(temperature or 0), int(max_tokens))
	except LLMError as e:
		_log(endpoint, "Error", model, estimate_tokens(_flatten(messages)), 0, _ms(started), reference, str(e), messages)
		raise
	latency = _ms(started)
	pt = usage.get("prompt_tokens") or estimate_tokens(_flatten(messages))
	ct = usage.get("completion_tokens") or estimate_tokens(text)
	_log(endpoint, "Success", model, pt, ct, latency, reference, None, messages)
	_add_spend(pt + ct)

	result = {"text": text, "model": model, "usage": {"prompt_tokens": pt, "completion_tokens": ct}, "latency_ms": latency}
	if key:
		cache().set_value(key, result, expires_in_sec=ttl)
	return {**result, "cached": False}


def chat_json(messages: list[dict[str, str]], *, expect: type = dict, **kwargs) -> tuple[Any, dict[str, Any]]:
	"""Completion parsed as JSON. One repair retry if the model returns prose."""
	res = chat(messages, **kwargs)
	data = extract_json(res["text"], expect)
	if data is None:
		repair = messages + [
			{"role": "assistant", "content": res["text"][:4000]},
			{"role": "user", "content": "Return ONLY the JSON, no prose, no code fences."},
		]
		kwargs["use_cache"] = False
		res = chat(repair, **kwargs)
		data = extract_json(res["text"], expect)
	if data is None:
		raise LLMError(_("The model did not return valid JSON."))
	return data, res


def stream(
	messages: list[dict[str, str]],
	on_delta: Callable[[str], None],
	*,
	endpoint: str = "stream",
	tier: str = "fast",
	temperature: float | None = None,
	max_tokens: int | None = None,
	reference: tuple[str, str] | None = None,
) -> str:
	"""Token streaming. Calls ``on_delta`` for each text chunk; returns the full text."""
	s = get_settings()
	if not is_configured(s):
		raise LLMNotConfigured(_("AI provider is not configured in AI Operations Settings."))
	model = _model(s, tier)
	temperature = float(s.temperature if temperature is None else temperature or 0)
	max_tokens = int(max_tokens or s.max_tokens or 1500)
	messages = _with_language(messages, s)
	started = time.monotonic()
	parts: list[str] = []
	try:
		for delta in _dispatch_stream(s, model, messages, temperature, max_tokens):
			if delta:
				parts.append(delta)
				on_delta(delta)
	except LLMError as e:
		_log(endpoint, "Error", model, estimate_tokens(_flatten(messages)), 0, _ms(started), reference, str(e), messages)
		raise
	text = "".join(parts)
	pt, ct = estimate_tokens(_flatten(messages)), estimate_tokens(text)
	_log(endpoint, "Success", model, pt, ct, _ms(started), reference, None, messages)
	_add_spend(pt + ct)
	return text


def test_connection() -> dict[str, Any]:
	res = chat(
		[{"role": "system", "content": "Reply with the single word OK."}, {"role": "user", "content": "ping"}],
		endpoint="test_connection",
		max_tokens=10,
		use_cache=False,
	)
	return {"ok": True, "model": res["model"], "reply": res["text"][:50], "latency_ms": res["latency_ms"]}


# ------------------------------------------------------------------ dispatch
def _dispatch(s, model, messages, temperature, max_tokens) -> tuple[str, dict]:
	provider = s.provider or "OpenAI Compatible"
	if provider == "Anthropic":
		url, headers, payload = _anthropic_request(s, model, messages, temperature, max_tokens, stream=False)
		data = _post(url, headers, payload, s)
		text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
		u = data.get("usage") or {}
		return text, {"prompt_tokens": u.get("input_tokens"), "completion_tokens": u.get("output_tokens")}
	url, headers, payload = _openai_request(s, model, messages, temperature, max_tokens, stream=False)
	data = _post(url, headers, payload, s)
	try:
		text = data["choices"][0]["message"].get("content") or ""
	except (KeyError, IndexError, TypeError) as e:
		raise LLMError(f"Unexpected response shape: {str(data)[:300]}") from e
	u = data.get("usage") or {}
	return text, {"prompt_tokens": u.get("prompt_tokens"), "completion_tokens": u.get("completion_tokens")}


def _dispatch_stream(s, model, messages, temperature, max_tokens) -> Iterator[str]:
	provider = s.provider or "OpenAI Compatible"
	if provider == "Anthropic":
		url, headers, payload = _anthropic_request(s, model, messages, temperature, max_tokens, stream=True)
	else:
		url, headers, payload = _openai_request(s, model, messages, temperature, max_tokens, stream=True)
	resp = _post(url, headers, payload, s, stream=True)
	try:
		for raw in resp.iter_lines(decode_unicode=True):
			if not raw or not raw.startswith("data:"):
				continue
			body = raw[5:].strip()
			if body == "[DONE]":
				break
			try:
				evt = json.loads(body)
			except ValueError:
				continue
			if provider == "Anthropic":
				if evt.get("type") == "content_block_delta":
					yield (evt.get("delta") or {}).get("text", "")
				elif evt.get("type") == "error":
					raise LLMError(str(evt.get("error")))
			else:
				for ch in evt.get("choices") or []:
					yield ((ch.get("delta") or {}).get("content")) or ""
	finally:
		resp.close()


def _openai_request(s, model, messages, temperature, max_tokens, stream):
	key = _api_key(s)
	base = (s.base_url or "https://api.openai.com/v1").rstrip("/")
	headers = {"Content-Type": "application/json"}
	if (s.provider or "") == "Azure OpenAI":
		version = s.azure_api_version or "2024-10-21"
		url = f"{base}/openai/deployments/{model}/chat/completions?api-version={version}"
		headers["api-key"] = key or ""
		payload = {"messages": messages, "temperature": temperature, "max_tokens": max_tokens}
	else:
		url = f"{base}/chat/completions"
		if key:
			headers["Authorization"] = f"Bearer {key}"
		payload = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
	if stream:
		payload["stream"] = True
	return url, headers, payload


def _anthropic_request(s, model, messages, temperature, max_tokens, stream):
	base = (s.base_url or "https://api.anthropic.com").rstrip("/")
	if base.endswith("/v1"):
		base = base[:-3]
	system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
	convo = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] in ("user", "assistant")]
	if not convo or convo[0]["role"] != "user":
		convo.insert(0, {"role": "user", "content": "(context above)"})
	payload = {"model": model, "max_tokens": max_tokens, "temperature": temperature, "messages": convo}
	if system:
		payload["system"] = system
	if stream:
		payload["stream"] = True
	headers = {"Content-Type": "application/json", "x-api-key": _api_key(s) or "", "anthropic-version": "2023-06-01"}
	return f"{base}/v1/messages", headers, payload


def _post(url, headers, payload, s, stream=False):
	retries = max(0, int(s.max_retries if s.max_retries is not None else 2))
	timeout = (10, max(5, int(s.timeout_seconds or 60)))
	last = ""
	for attempt in range(retries + 1):
		try:
			resp = requests.post(url, headers=headers, json=payload, timeout=timeout, stream=stream)
		except requests.RequestException as e:
			last = f"{type(e).__name__}: {e}"
			if attempt < retries:
				time.sleep(min(8.0, 1.5 ** (attempt + 1)))
				continue
			raise LLMError(last) from e
		if resp.status_code < 300:
			if stream:
				return resp
			try:
				return resp.json()
			except ValueError as e:
				raise LLMError(f"Non-JSON response: {resp.text[:300]}") from e
		last = f"HTTP {resp.status_code}: {resp.text[:400]}"
		if resp.status_code in RETRYABLE and attempt < retries:
			wait = min(10.0, float(resp.headers.get("retry-after") or 1.5 ** (attempt + 1)))
			time.sleep(wait)
			continue
		raise LLMError(last)
	raise LLMError(last or "LLM request failed")


# ------------------------------------------------------------------ bookkeeping
def _with_language(messages, s):
	instr = language_instruction(s)
	out = [dict(m) for m in messages]
	if out and out[0]["role"] == "system":
		out[0]["content"] = out[0]["content"] + "\n\n" + instr
	else:
		out.insert(0, {"role": "system", "content": instr})
	return out


def _flatten(messages) -> str:
	return "\n".join(m.get("content", "") for m in messages)


def _cache_key(s, model, messages, temperature) -> str:
	h = hashlib.sha256(json.dumps([s.provider, s.base_url, model, temperature, messages], sort_keys=True, default=str).encode()).hexdigest()
	return f"ai_business_operations:llm:{h}"


def _ms(started: float) -> int:
	return int((time.monotonic() - started) * 1000)


def spend_key(user: str | None = None) -> str:
	return f"ai_business_operations:spend:{frappe.local.site}:{user or frappe.session.user}:{frappe.utils.today()}"


def tokens_spent_today(user: str | None = None) -> int:
	try:
		return int(cache().get(spend_key(user)) or 0)
	except Exception:
		return 0


def _add_spend(tokens: int):
	try:
		k = spend_key()
		c = cache()
		c.incrby(k, int(tokens))
		c.expire(k, 60 * 60 * 26)
	except Exception:
		pass


def _log(endpoint, status, model, pt, ct, latency, reference=None, error=None, messages=None):
	try:
		s = get_settings()
		doc = frappe.get_doc(
			{
				"doctype": "AI Request Log",
				"user": frappe.session.user,
				"endpoint": endpoint,
				"provider": s.provider,
				"model": model,
				"status": status,
				"prompt_tokens": int(pt or 0),
				"completion_tokens": int(ct or 0),
				"latency_ms": int(latency or 0),
				"reference_doctype": reference[0] if reference else None,
				"reference_name": reference[1] if reference else None,
				"error": (error or "")[:1000] or None,
				"prompt": _flatten(messages)[:20000] if (messages and s.log_prompts) else None,
			}
		)
		doc.insert(ignore_permissions=True)
	except Exception:
		frappe.log_error(title="AlphaX AI: request log failed")
