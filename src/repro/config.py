from __future__ import annotations

import os

from dotenv import load_dotenv

# Load .env once on import; real env vars (e.g. set in tests via monkeypatch) win.
load_dotenv(override=False)

DEFAULT_MODEL = "gpt-5.4-mini"


def get_model() -> str:
    return os.environ.get("REPRO_LLM_MODEL", DEFAULT_MODEL)


def get_implementer_temperature() -> float | None:
    """Sampling temperature for the code-generation (implementer) call. Default
    None lets the API choose; set REPRO_IMPLEMENTER_TEMP to pin it (e.g. for an
    exploration-vs-determinism A/B). Extraction/judgment/planning are fixed at 0."""
    v = os.environ.get("REPRO_IMPLEMENTER_TEMP")
    return float(v) if v not in (None, "") else None


def get_openai_api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set (put it in .env or the environment)")
    return key


def _get_float_env(name: str) -> float | None:
    raw = os.environ.get(name)
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def get_price_input_per_1m() -> float | None:
    """USD per 1M input (prompt) tokens, from REPRO_PRICE_INPUT_PER_1M (else None)."""
    return _get_float_env("REPRO_PRICE_INPUT_PER_1M")


def get_price_output_per_1m() -> float | None:
    """USD per 1M output (completion) tokens, from REPRO_PRICE_OUTPUT_PER_1M (else None)."""
    return _get_float_env("REPRO_PRICE_OUTPUT_PER_1M")
