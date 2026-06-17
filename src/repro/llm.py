from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Protocol, Type, TypeVar, runtime_checkable

from pydantic import BaseModel, ValidationError

M = TypeVar("M", bound=BaseModel)

# A user content part is an OpenAI-style dict: {"type": "text", "text": ...}
# or {"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}.
Part = dict


def _summarize_parts(user_parts: list[Part]) -> list[dict]:
    """A compact, text-only view of user_parts for auditable cassette files.
    Image/binary parts are noted but not stored verbatim (they are multi-MB)."""
    summary: list[dict] = []
    for p in user_parts:
        if p.get("type") == "text":
            text = p.get("text", "")
            summary.append({"type": "text", "text": text[:500] + ("…" if len(text) > 500 else "")})
        else:
            summary.append({"type": p.get("type", "?"), "note": "<binary content omitted>"})
    return summary


@runtime_checkable
class LLMClient(Protocol):
    model_tag: str

    def complete_json(self, system: str, user_parts: list[Part], *,
                      temperature: float | None = None) -> str:
        """Return the model's raw response as a JSON string.

        temperature=None lets the API use its default; an explicit value pins
        sampling (0.0 for deterministic extraction/judgment)."""
        ...


class FakeClient:
    """Test double: returns queued responses in order, records calls."""

    model_tag = "fake"

    def __init__(self, responses: list[str]):
        self._responses = list(responses)
        self.calls: list[tuple[str, list[Part]]] = []
        self.temperatures: list[float | None] = []

    def complete_json(self, system: str, user_parts: list[Part], *,
                      temperature: float | None = None) -> str:
        self.calls.append((system, user_parts))
        self.temperatures.append(temperature)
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

    def _key(self, system: str, user_parts: list[Part],
             temperature: float | None = None) -> str:
        payload = {"model": self.model_tag, "system": system, "user_parts": user_parts}
        # Only add temperature to the key when set, so cassettes recorded before
        # temperature existed (and any temperature=None call) hash identically.
        if temperature is not None:
            payload["temperature"] = temperature
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]

    def complete_json(self, system: str, user_parts: list[Part], *,
                      temperature: float | None = None) -> str:
        key = self._key(system, user_parts, temperature)
        path = self.dir / f"{key}.json"
        if path.exists():
            return json.loads(path.read_text())["response"]
        if self.inner is None:
            raise KeyError(f"cassette miss: {key} (no inner client to record)")
        response = self.inner.complete_json(system, user_parts, temperature=temperature)
        record = {
            "key": key,
            "system": system,
            "user_parts_summary": _summarize_parts(user_parts),
            "response": response,
        }
        if temperature is not None:
            record["temperature"] = temperature
        usage = getattr(self.inner, "last_usage", None)
        if usage:  # persist token counts for cost accounting (real calls only)
            record["usage"] = usage
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2))
        return response


def complete_model(
    llm: LLMClient,
    system: str,
    user_parts: list[Part],
    model_cls: Type[M],
    *,
    retries: int = 1,
    temperature: float | None = None,
) -> M:
    """Call the LLM and validate its JSON into model_cls, retrying once with the
    validation error fed back. Raises the last ValidationError if all attempts fail.

    Note: the LLM client is stateless, so the retry resends the full user_parts
    (including any page images) plus the error hint. This costs tokens but is
    required for the model to re-read the source on the corrective attempt.
    """
    parts = list(user_parts)
    last_error: ValidationError | None = None
    for _ in range(retries + 1):
        raw = llm.complete_json(system, parts, temperature=temperature)
        try:
            return model_cls.model_validate_json(raw)
        except ValidationError as exc:
            last_error = exc
            # distinguish "not JSON at all" from "valid JSON, wrong shape" so the
            # retry feedback is accurate (model_validate_json raises for both).
            try:
                json.loads(raw)
                hint = "Your previous output failed schema validation"
            except (json.JSONDecodeError, TypeError):
                hint = "Your previous output was not valid JSON (return a single JSON object, no prose)"
            parts = list(user_parts) + [
                {"type": "text", "text": f"{hint}. Error: {exc}. Reply with corrected JSON only."}
            ]
    assert last_error is not None
    raise last_error


def _extract_usage(resp) -> dict | None:
    """Pull token counts off an OpenAI response, or None if absent.

    Tolerant of partial/missing fields so a usage-less response (or a test double)
    never breaks the call path — cost accounting is best-effort, not load-bearing."""
    u = getattr(resp, "usage", None)
    if u is None:
        return None
    prompt = getattr(u, "prompt_tokens", None)
    completion = getattr(u, "completion_tokens", None)
    if prompt is None and completion is None:
        return None
    prompt = prompt or 0
    completion = completion or 0
    total = getattr(u, "total_tokens", None) or (prompt + completion)
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}


class OpenAIClient:
    """Real adapter over the OpenAI Python SDK. Uses JSON mode; the caller's
    system/user parts must instruct the model to return a single JSON object.

    After each call, `last_usage` holds the response's token counts (or None), so
    a wrapping CassetteClient can persist them for cost accounting."""

    def __init__(self, api_key: str, model: str, _client=None):
        if _client is None:  # pragma: no cover - exercised only against the live API
            from openai import OpenAI

            _client = OpenAI(api_key=api_key)
        self._client = _client
        self.model = model
        self.model_tag = model
        self.last_usage: dict | None = None

    def complete_json(self, system: str, user_parts: list[Part], *,
                      temperature: float | None = None) -> str:
        kwargs = dict(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_parts},
            ],
            response_format={"type": "json_object"},
        )
        if temperature is not None:
            kwargs["temperature"] = temperature
        resp = self._client.chat.completions.create(**kwargs)
        self.last_usage = _extract_usage(resp)
        return resp.choices[0].message.content or ""
