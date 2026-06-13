import json

import pytest
from pydantic import BaseModel, ValidationError

from repro.llm import CassetteClient, FakeClient, complete_model


class _Toy(BaseModel):
    n: int


def test_fakeclient_returns_queued_responses_in_order():
    fake = FakeClient(['{"n": 1}', '{"n": 2}'])
    assert fake.complete_json("sys", [{"type": "text", "text": "a"}]) == '{"n": 1}'
    assert fake.complete_json("sys", [{"type": "text", "text": "b"}]) == '{"n": 2}'
    assert len(fake.calls) == 2


def test_complete_model_validates_first_response():
    fake = FakeClient(['{"n": 7}'])
    out = complete_model(fake, "sys", [{"type": "text", "text": "x"}], _Toy)
    assert out == _Toy(n=7)


def test_complete_model_retries_once_on_invalid_then_succeeds():
    fake = FakeClient(['{"n": "not-an-int"}', '{"n": 7}'])
    out = complete_model(fake, "sys", [{"type": "text", "text": "x"}], _Toy)
    assert out == _Toy(n=7)
    assert len(fake.calls) == 2
    retry_parts = fake.calls[1][1]
    assert any("failed schema validation" in p.get("text", "") for p in retry_parts)


def test_complete_model_non_json_gives_json_feedback():
    fake = FakeClient(["this is not json", '{"n": 5}'])
    out = complete_model(fake, "sys", [{"type": "text", "text": "x"}], _Toy)
    assert out == _Toy(n=5)
    retry_parts = fake.calls[1][1]
    assert any("not valid JSON" in p.get("text", "") for p in retry_parts)


def test_cassette_record_file_includes_auditable_summary(tmp_path):
    inner = FakeClient(['{"n": 1}'])
    rec = CassetteClient(tmp_path, inner=inner, model_tag="toy")
    rec.complete_json(
        "sys",
        [{"type": "text", "text": "hello"}, {"type": "image_url", "image_url": {"url": "data:..."}}],
    )
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    data = json.loads(files[0].read_text())
    assert data["response"] == '{"n": 1}'
    summary = data["user_parts_summary"]
    assert summary[0] == {"type": "text", "text": "hello"}
    assert summary[1]["note"] == "<binary content omitted>"  # image not stored verbatim


def test_complete_model_raises_after_exhausting_retries():
    fake = FakeClient(['{"n": "bad"}', '{"n": "still-bad"}'])
    with pytest.raises(ValidationError):
        complete_model(fake, "sys", [{"type": "text", "text": "x"}], _Toy)


def test_cassette_records_via_inner_then_replays(tmp_path):
    inner = FakeClient(['{"n": 1}'])
    rec = CassetteClient(tmp_path, inner=inner, model_tag="toy")
    first = rec.complete_json("sys", [{"type": "text", "text": "x"}])
    assert first == '{"n": 1}'
    replay = CassetteClient(tmp_path, inner=None, model_tag="toy")
    assert replay.complete_json("sys", [{"type": "text", "text": "x"}]) == '{"n": 1}'


def test_cassette_miss_without_inner_raises(tmp_path):
    replay = CassetteClient(tmp_path, inner=None, model_tag="toy")
    with pytest.raises(KeyError):
        replay.complete_json("sys", [{"type": "text", "text": "never recorded"}])


class _UsageClient:
    """Inner client double exposing last_usage like OpenAIClient does."""
    model_tag = "u-model"

    def __init__(self, response, usage):
        self._response = response
        self.last_usage = None
        self._usage = usage

    def complete_json(self, system, user_parts):
        self.last_usage = self._usage
        return self._response


def test_cassette_records_usage_from_inner(tmp_path):
    inner = _UsageClient('{"n": 1}', {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120})
    cas = CassetteClient(tmp_path, inner=inner)
    cas.complete_json("sys", [{"type": "text", "text": "a"}])
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    rec = json.loads(files[0].read_text())
    assert rec["usage"] == {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}


def test_cassette_omits_usage_when_inner_has_none(tmp_path):
    inner = _UsageClient('{"n": 1}', None)
    cas = CassetteClient(tmp_path, inner=inner)
    cas.complete_json("sys", [{"type": "text", "text": "a"}])
    rec = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert "usage" not in rec
