"""Pure statistics used by co-movement, inspector and dashboard.

Standard library only so it runs on any Frappe version without numpy.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date, datetime, timedelta


def mean(xs: Sequence[float]) -> float:
	return sum(xs) / len(xs) if xs else 0.0


def stdev(xs: Sequence[float]) -> float:
	n = len(xs)
	if n < 2:
		return 0.0
	m = mean(xs)
	return math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))


def median(xs: Sequence[float]) -> float:
	if not xs:
		return 0.0
	s = sorted(xs)
	n = len(s)
	mid = n // 2
	return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2


def percentile(xs: Sequence[float], p: float) -> float:
	if not xs:
		return 0.0
	s = sorted(xs)
	k = (len(s) - 1) * max(0.0, min(100.0, p)) / 100.0
	f = math.floor(k)
	c = math.ceil(k)
	if f == c:
		return s[int(k)]
	return s[f] + (s[c] - s[f]) * (k - f)


def pearson(xs: Sequence[float], ys: Sequence[float]) -> float | None:
	n = min(len(xs), len(ys))
	if n < 3:
		return None
	xs, ys = list(xs[:n]), list(ys[:n])
	mx, my = mean(xs), mean(ys)
	sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
	sxx = sum((x - mx) ** 2 for x in xs)
	syy = sum((y - my) ** 2 for y in ys)
	if sxx == 0 or syy == 0:
		return None
	return sxy / math.sqrt(sxx * syy)


def lagged_correlation(
	xs: Sequence[float], ys: Sequence[float], max_lag: int = 4, min_points: int = 8
) -> tuple[float | None, int]:
	"""Best Pearson r with ``ys`` lagging ``xs`` by 0..max_lag periods.

	Returns (r, lag). A positive lag means ``xs`` leads ``ys``.
	"""
	best_r: float | None = None
	best_lag = 0
	for lag in range(0, max_lag + 1):
		a = list(xs[: len(xs) - lag]) if lag else list(xs)
		b = list(ys[lag:])
		n = min(len(a), len(b))
		if n < min_points:
			continue
		r = pearson(a[:n], b[:n])
		if r is None:
			continue
		if best_r is None or abs(r) > abs(best_r) + 1e-9:
			best_r, best_lag = r, lag
	return best_r, best_lag


def zscore(value: float, sample: Sequence[float]) -> float | None:
	sd = stdev(sample)
	if sd == 0:
		return None
	return (value - mean(sample)) / sd


def hhi(values: Sequence[float]) -> float:
	"""Herfindahl-Hirschman index (0..1) of a set of non-negative values."""
	total = sum(v for v in values if v > 0)
	if total <= 0:
		return 0.0
	return sum((v / total) ** 2 for v in values if v > 0)


def pct_change(current: float, previous: float) -> float | None:
	if not previous:
		return None
	return (current - previous) / abs(previous) * 100.0


def to_date(value) -> date | None:
	if value is None:
		return None
	if isinstance(value, datetime):
		return value.date()
	if isinstance(value, date):
		return value
	try:
		return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
	except ValueError:
		return None


def week_start(d: date) -> date:
	return d - timedelta(days=d.weekday())


def bucket_weekly(rows: Sequence[tuple], start: date, weeks: int) -> list[float]:
	"""Sum (date, value) rows into ``weeks`` Monday-based buckets from ``start``."""
	origin = week_start(start)
	out = [0.0] * weeks
	for d, v in rows:
		dd = to_date(d)
		if dd is None:
			continue
		idx = (week_start(dd) - origin).days // 7
		if 0 <= idx < weeks:
			out[idx] += float(v or 0)
	return out
