"""Pure helpers for pulling structured JSON out of model output.

No Frappe imports: unit-testable outside a bench.
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)


def estimate_tokens(text: str | None) -> int:
	"""Cheap, provider-neutral token estimate (~4 chars per token)."""
	if not text:
		return 0
	return max(1, len(text) // 4)


def _balanced_slice(text: str, start: int) -> str | None:
	opener = text[start]
	closer = "}" if opener == "{" else "]"
	depth = 0
	in_str = False
	escape = False
	for i in range(start, len(text)):
		ch = text[i]
		if in_str:
			if escape:
				escape = False
			elif ch == "\\":
				escape = True
			elif ch == '"':
				in_str = False
			continue
		if ch == '"':
			in_str = True
		elif ch == opener:
			depth += 1
		elif ch == closer:
			depth -= 1
			if depth == 0:
				return text[start : i + 1]
	return None


def extract_json(text: str | None, expect: type | None = None) -> Any:
	"""Return the first JSON object/array found in ``text`` or ``None``.

	Handles fenced blocks, leading prose and trailing commentary.
	``expect`` (dict or list) filters out the wrong shape.
	"""
	if not text:
		return None
	candidates: list[str] = []
	for m in _FENCE.finditer(text):
		candidates.append(m.group(1).strip())
	candidates.append(text.strip())

	for cand in candidates:
		try:
			val = json.loads(cand)
			if expect is None or isinstance(val, expect):
				return val
		except (ValueError, TypeError):
			pass
		for idx, ch in enumerate(cand):
			if ch not in "{[":
				continue
			if expect is dict and ch != "{":
				continue
			if expect is list and ch != "[":
				continue
			chunk = _balanced_slice(cand, idx)
			if not chunk:
				continue
			try:
				val = json.loads(chunk)
			except ValueError:
				# tolerate trailing commas, a frequent small-model slip
				try:
					val = json.loads(re.sub(r",\s*([}\]])", r"\1", chunk))
				except ValueError:
					continue
			if expect is None or isinstance(val, expect):
				return val
	return None


def clamp01(value: Any, default: float = 0.5) -> float:
	try:
		v = float(value)
	except (TypeError, ValueError):
		return default
	if v > 1.0 and v <= 100.0:
		v = v / 100.0
	return max(0.0, min(1.0, v))


def as_str_list(value: Any, limit: int = 8) -> list[str]:
	if value is None:
		return []
	if isinstance(value, str):
		parts = [p.strip(" -•*\t") for p in value.splitlines()]
		return [p for p in parts if p][:limit]
	if isinstance(value, (list, tuple)):
		return [str(v).strip() for v in value if str(v).strip()][:limit]
	return [str(value)]
