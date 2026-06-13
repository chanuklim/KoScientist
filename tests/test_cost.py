import json

import pytest

from repro.cost import UsageTotals, aggregate_usage, estimate_cost


def _cassette(path, response="{}", usage=None):
    rec = {"key": path.stem, "system": "s", "user_parts_summary": [], "response": response}
    if usage is not None:
        rec["usage"] = usage
    path.write_text(json.dumps(rec))


def test_aggregate_usage_sums_tokens_and_counts(tmp_path):
    _cassette(tmp_path / "a.json", usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120})
    _cassette(tmp_path / "b.json", usage={"prompt_tokens": 50, "completion_tokens": 5, "total_tokens": 55})
    _cassette(tmp_path / "c.json")  # no usage (recorded before usage logging)
    totals = aggregate_usage(tmp_path)
    assert totals.prompt_tokens == 150
    assert totals.completion_tokens == 25
    assert totals.calls_total == 3
    assert totals.calls_with_usage == 2


def test_aggregate_usage_missing_dir_is_empty(tmp_path):
    totals = aggregate_usage(tmp_path / "nope")
    assert totals == UsageTotals()


def test_aggregate_usage_skips_unparseable(tmp_path):
    (tmp_path / "bad.json").write_text("{not json")
    _cassette(tmp_path / "ok.json", usage={"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11})
    totals = aggregate_usage(tmp_path)
    assert totals.calls_total == 1 and totals.prompt_tokens == 10


def test_estimate_cost_math():
    totals = UsageTotals(prompt_tokens=2_000_000, completion_tokens=1_000_000)
    # 2M * 0.15 + 1M * 0.60 = 0.30 + 0.60 = 0.90
    assert estimate_cost(totals, 0.15, 0.60) == pytest.approx(0.90)


def test_cli_cost_reports_tokens_and_cost(tmp_path, capsys, monkeypatch):
    import json as _json
    from repro.cli import main

    cdir = tmp_path / "cassettes"
    cdir.mkdir()
    _cassette(cdir / "a.json", usage={"prompt_tokens": 1_000_000, "completion_tokens": 500_000, "total_tokens": 1_500_000})
    monkeypatch.delenv("REPRO_PRICE_INPUT_PER_1M", raising=False)
    monkeypatch.delenv("REPRO_PRICE_OUTPUT_PER_1M", raising=False)

    rc = main(["cost", "--cassette-dir", str(cdir), "--input-price", "0.15", "--output-price", "0.60"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "prompt_tokens: 1000000" in out
    # 1M*0.15 + 0.5M*0.60 = 0.15 + 0.30 = 0.45
    assert "$0.4500" in out


def test_cli_cost_without_prices_prints_hint(tmp_path, capsys, monkeypatch):
    from repro.cli import main
    cdir = tmp_path / "cassettes"
    cdir.mkdir()
    _cassette(cdir / "a.json", usage={"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11})
    monkeypatch.delenv("REPRO_PRICE_INPUT_PER_1M", raising=False)
    monkeypatch.delenv("REPRO_PRICE_OUTPUT_PER_1M", raising=False)
    rc = main(["cost", "--cassette-dir", str(cdir)])
    assert rc == 0
    assert "for a cost estimate" in capsys.readouterr().out
