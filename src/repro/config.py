from __future__ import annotations

import os

from dotenv import load_dotenv

# Load .env once on import; real env vars (e.g. set in tests via monkeypatch) win.
load_dotenv(override=False)

DEFAULT_MODEL = "gpt-5.4-mini"


def get_model() -> str:
    return os.environ.get("REPRO_LLM_MODEL", DEFAULT_MODEL)


def get_openai_api_key() -> str:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set (put it in .env or the environment)")
    return key
