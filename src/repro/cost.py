from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel


class UsageTotals(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls_total: int = 0
    calls_with_usage: int = 0  # < calls_total means some cassettes predate usage logging


def aggregate_usage(cassette_dir) -> UsageTotals:
    """Sum token usage across every cassette JSON in a directory.

    Cassettes recorded before usage logging (no "usage" field) still count toward
    calls_total but not calls_with_usage, so the caller can flag incomplete data."""
    totals = UsageTotals()
    for path in sorted(Path(cassette_dir).glob("*.json")):
        try:
            rec = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        totals.calls_total += 1
        usage = rec.get("usage")
        if usage:
            totals.prompt_tokens += int(usage.get("prompt_tokens", 0))
            totals.completion_tokens += int(usage.get("completion_tokens", 0))
            totals.calls_with_usage += 1
    return totals


def estimate_cost(totals: UsageTotals, input_price_per_1m: float, output_price_per_1m: float) -> float:
    """USD estimate from token totals and per-1M-token prices."""
    return (
        totals.prompt_tokens / 1_000_000 * input_price_per_1m
        + totals.completion_tokens / 1_000_000 * output_price_per_1m
    )
