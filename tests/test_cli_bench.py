import json

import pymupdf

from repro.cli import build_parser, main
from repro.llm import FakeClient
from repro.splits import make_split, manifest_sha256

from test_bench import IMPL, PAPERDOC, PLAN, RECIPE, VERIFY


def test_bench_run_parser_budget_defaults():
    args = build_parser().parse_args(["bench", "run", "--split", "dev"])
    assert args.timeout == 300.0
    assert args.max_iterations == 7
    assert args.max_wall_time == 2400.0


def _make_pdf(path):
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "The threshold is 0.5 for the model.")
    doc.save(str(path))
    doc.close()


def _testbed(tmp_path, n=3, dev_size=2):
    """Mini seed dir: manifest + pdfs + committed split."""
    seed_dir = tmp_path / "seed"
    seed_dir.mkdir()
    ids = [f"id/{i}" for i in range(n)]
    entries = []
    for i in ids:
        fname = f"{i.replace('/', '_')}.pdf"
        _make_pdf(seed_dir / fname)
        entries.append({"arxiv_id": i, "title": f"paper {i}", "filename": fname})
    manifest = seed_dir / "manifest.json"
    manifest.write_text(json.dumps(entries))
    split = make_split(ids, seed=1, dev_size=dev_size, manifest_sha=manifest_sha256(manifest))
    split_file = seed_dir / "split.json"
    split_file.write_text(split.model_dump_json())
    return seed_dir, manifest, split_file


def _run_args(tmp_path, seed_dir, manifest, split_file, *extra):
    return [
        "bench", "run", "--split", "dev",
        "--seed-dir", str(seed_dir), "--manifest", str(manifest),
        "--split-file", str(split_file), "--bench-dir", str(tmp_path / "bench"),
        *extra,
    ]


def test_bench_run_dev_end_to_end(tmp_path, capsys):
    seed_dir, manifest, split_file = _testbed(tmp_path)
    llm = FakeClient([PAPERDOC, RECIPE, VERIFY, PLAN, IMPL] * 2)  # 2 dev papers
    rc = main(_run_args(tmp_path, seed_dir, manifest, split_file), llm=llm)
    assert rc == 0
    out = capsys.readouterr().out
    assert "reproduced=2" in out
    assert (tmp_path / "bench" / "bench_meta.json").exists()
    statuses = list((tmp_path / "bench").glob("*/status.json"))
    assert len(statuses) == 2


def test_bench_run_limit(tmp_path, capsys):
    seed_dir, manifest, split_file = _testbed(tmp_path)
    llm = FakeClient([PAPERDOC, RECIPE, VERIFY, PLAN, IMPL])
    rc = main(_run_args(tmp_path, seed_dir, manifest, split_file, "--limit", "1"), llm=llm)
    assert rc == 0
    assert "1 papers" in capsys.readouterr().out


def test_bench_run_test_split_requires_flag(tmp_path, capsys):
    seed_dir, manifest, split_file = _testbed(tmp_path)
    args = _run_args(tmp_path, seed_dir, manifest, split_file)
    args[args.index("dev")] = "test"
    rc = main(args, llm=FakeClient([]))
    assert rc == 2
    assert "--test" in capsys.readouterr().err


def test_bench_run_rejects_split_mismatch_in_bench_dir(tmp_path, capsys):
    seed_dir, manifest, split_file = _testbed(tmp_path)
    rc = main(_run_args(tmp_path, seed_dir, manifest, split_file, "--limit", "0"), llm=FakeClient([]))
    assert rc == 0
    args = _run_args(tmp_path, seed_dir, manifest, split_file, "--limit", "0")
    args[args.index("dev")] = "test"
    args.append("--test")
    rc = main(args, llm=FakeClient([]))
    assert rc == 2
    assert "split" in capsys.readouterr().err


def test_bench_run_unknown_paper_filter_errors(tmp_path, capsys):
    seed_dir, manifest, split_file = _testbed(tmp_path)
    rc = main(
        _run_args(tmp_path, seed_dir, manifest, split_file, "--paper", "nope/123"),
        llm=FakeClient([]),
    )
    assert rc == 2
    assert "not in the dev split" in capsys.readouterr().err


def test_bench_run_missing_split_file_errors(tmp_path, capsys):
    seed_dir, manifest, _ = _testbed(tmp_path)
    rc = main(
        _run_args(tmp_path, seed_dir, manifest, tmp_path / "absent.json"),
        llm=FakeClient([]),
    )
    assert rc == 2
    assert "make_split" in capsys.readouterr().err


def test_bench_report_after_run(tmp_path, capsys):
    seed_dir, manifest, split_file = _testbed(tmp_path)
    main(_run_args(tmp_path, seed_dir, manifest, split_file), llm=FakeClient([PAPERDOC, RECIPE, VERIFY, PLAN, IMPL] * 2))
    capsys.readouterr()

    rc = main(["bench", "report", "--bench-dir", str(tmp_path / "bench")])
    assert rc == 0
    out = capsys.readouterr().out
    assert "reached_reproduce: 2" in out and "reproduced: 2" in out

    rc = main(["bench", "report", "--bench-dir", str(tmp_path / "bench"), "--format", "json"])
    assert rc == 0
    from repro.bench import BenchReport
    report = BenchReport.model_validate_json(capsys.readouterr().out)
    assert report.n_papers == 2

    out_file = tmp_path / "report.md"
    rc = main(["bench", "report", "--bench-dir", str(tmp_path / "bench"), "--format", "md",
               "--out", str(out_file)])
    assert rc == 0
    assert out_file.read_text().startswith("# bench report")


def test_bench_report_rejects_non_bench_dir(tmp_path, capsys):
    rc = main(["bench", "report", "--bench-dir", str(tmp_path)])
    assert rc == 2
    assert "bench_meta" in capsys.readouterr().err


def test_verify_claims_cli_filters_and_writes(tmp_path, capsys):
    paper = tmp_path / "paper.json"
    paper.write_text(json.dumps({
        "paper_id": "p", "sections": {}, "source_text": "the threshold is 0.5 here",
        "equations": [], "tables": [], "figures": [],
    }))
    recipe = tmp_path / "recipe.json"
    recipe.write_text(json.dumps({
        "governing_model": "m", "numerical_method": "n", "parameters": [], "inputs": [],
        "target_claims": [
            {"key": "kept", "value": 0.5, "tolerance": {"type": "abs", "value": 0.01},
             "source_quote": "threshold is 0.5"},
            {"key": "dropped", "value": 9.0, "tolerance": {"type": "abs", "value": 0.01},
             "source_quote": ""},
        ],
        "assumptions": [], "confidence": {},
    }))
    out = tmp_path / "filtered.json"
    verify_resp = json.dumps({"verdicts": [{"key": "kept", "keep": True, "reason": ""}]})
    rc = main(["verify-claims", "--paper", str(paper), "--recipe", str(recipe), "--out", str(out)],
              llm=FakeClient([verify_resp]))
    assert rc == 0
    text = capsys.readouterr().out
    assert "kept 1/2 claims" in text
    assert "dropped dropped: no_source_quote" in text
    from repro.schemas import ReproductionRecipe
    filtered = ReproductionRecipe.model_validate_json(out.read_text())
    assert [c.key for c in filtered.target_claims] == ["kept"]
