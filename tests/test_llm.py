import json

import pytest
from pydantic import BaseModel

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


def test_complete_model_raises_after_exhausting_retries():
    fake = FakeClient(['{"n": "bad"}', '{"n": "still-bad"}'])
    with pytest.raises(Exception):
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
