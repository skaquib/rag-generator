"""Holt's linear-trend exponential smoothing with a small grid search, and robust anomaly detection.

Holt's method is a strong, cheap baseline for demand data with trend. Fit it, measure it on a
holdout window, and only move to heavier models when this baseline fails on your data.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence


def _holt(series: Sequence[float], alpha: float, beta: float) -> tuple[float, float, float]:
    level, trend = series[0], (series[1] - series[0]) if len(series) > 1 else 0.0
    sse_err = 0.0
    for y in series[1:]:
        pred = level + trend
        sse_err += abs(y - pred)
        new_level = alpha * y + (1 - alpha) * (level + trend)
        trend = beta * (new_level - level) + (1 - beta) * trend
        level = new_level
    return level, trend, sse_err / max(len(series) - 1, 1)


def holt_forecast(series: Sequence[float], horizon: int = 7, holdout: int = 7) -> dict:
    """Return the forecast plus the chosen smoothing parameters and their holdout MAE."""
    if len(series) < holdout + 3:
        raise ValueError(f"need at least {holdout + 3} points to forecast")
    train, test = list(series[:-holdout]), list(series[-holdout:])
    grid = [0.1, 0.3, 0.5, 0.7, 0.9]
    best = None
    for a in grid:
        for b in grid:
            level, trend, _ = _holt(train, a, b)
            errs = [abs(t - (level + (i + 1) * trend)) for i, t in enumerate(test)]
            mae = sum(errs) / len(errs)
            if best is None or mae < best[0]:
                best = (mae, a, b)
    mae, alpha, beta = best
    level, trend, _ = _holt(list(series), alpha, beta)
    forecast = [max(0.0, round(level + (h + 1) * trend, 2)) for h in range(horizon)]
    return {"forecast": forecast, "alpha": alpha, "beta": beta, "holdout_mae": round(mae, 3)}


def anomalies(series: Sequence[float], threshold: float = 3.5) -> list[int]:
    """Indexes of points more than `threshold` robust z-scores from the median (Iglewicz-Hoaglin).

    Median and MAD are used instead of mean and standard deviation, so one large spike does not
    hide itself by inflating the spread.
    """
    if len(series) < 5:
        return []
    med = statistics.median(series)
    mad = statistics.median(abs(x - med) for x in series)
    if mad == 0:
        return [i for i, x in enumerate(series) if x != med]
    return [i for i, x in enumerate(series) if abs(0.6745 * (x - med) / mad) > threshold]
