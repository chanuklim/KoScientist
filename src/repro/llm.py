from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Protocol, Type, TypeVar

from pydantic import BaseModel, ValidationError

M = TypeVar("M", bound=BaseModel)

# A user content part is an OpenAI-style dict: {"type": "text", "text": ...}
# or {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}.
Part = dict


class LLMClient(Protocol):
    model_tag: str

    def complete_json(self, system: str, user_parts: list[Part]) -> str:
        """Return the model's raw response as a JSON string."""
        ...


class FakeClient:
    """Test double: returns queued responses in order, records calls."""

    model_tag = "fake"

    def __init__(self, responses: list[str]):
        self._responses = list(responses)
        self.calls: list[tuple[str, list[Part]]] = []

    def complete_json(self, system: str, user_parts: list[Part]) -> str:
        self.calls.append((system, user_parts))
        if not self._responses:
            raise AssertionError("FakeClient ran out of queued responses")
        return self._responses.pop(0)


class CassetteClient:
    """Record/replay wrapper. On a cache hit, returns the recorded response;
    on a miss, calls `inner` (record mode) or raises KeyError (replay-only)."""

    def __init__(self, cassette_dir, inner: LLMClient | None = None, model_tag: str | None = None):
        self.dir = Path(cassette_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.inner = inner
        self.model_tag = model_tag or (inner.model_tag if inner else "cassette")

    def _key(self, system: str, user_parts: list[Part]) -> str:
        blob = json.dumps(
            {"model": self.model_tag, "system": system, "user_parts": user_parts},
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]

    def complete_json(self, system: str, user_parts: list[Part]) -> str:
        key = self._key(system, user_parts)
        path = self.dir / f"{key}.json"
        if path.exists():
            return json.loads(path.read_text())["response"]
        if self.inner is None:
            raise KeyError(f"cassette miss: {key} (no inner client to record)")
        response = self.inner.complete_json(system, user_parts)
        path.write_text(json.dumps({"system": system, "response": response}, ensure_ascii=False, indent=2))
        return response


def complete_model(
    llm: LLMClient,
    system: str,
    user_parts: list[Part],
    model_cls: Type[M],
    *,
    retries: int = 1,
) -> M:
    """Call the LLM and validate its JSON into model_cls, retrying once with the
    validation error fed back. Raises the last ValidationError if all attempts fail."""
    parts = list(user_parts)
    last_error: ValidationError | None = None
    for _ in range(retries + 1):
        raw = llm.complete_json(system, parts)
        try:
            return model_cls.model_validate_json(raw)
        except ValidationError as exc:
            last_error = exc
            parts = list(user_parts) + [
                {"type": "text", "text": f"Your previous output failed schema validation: {exc}. Reply with corrected JSON only."}
            ]
    assert last_error is not None
    raise last_error


class OpenAIClient:
    """Real adapter over the OpenAI Python SDK. Uses JSON mode; the caller's
    system/user parts must instruct the model to return a single JSON object."""

    def __init__(self, api_key: str, model: str, _client=None):
        if _client is None:  # pragma: no cover - exercised only against the live API
            from openai import OpenAI

            _client = OpenAI(api_key=api_key)
        self._client = _client
        self.model = model
        self.model_tag = model

    def complete_json(self, system: str, user_parts: list[Part]) -> str:
        resp = self._client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_parts},
            ],
            response_format={"type": "json_object"},
        )
        return resp.choices[0].message.content or ""
