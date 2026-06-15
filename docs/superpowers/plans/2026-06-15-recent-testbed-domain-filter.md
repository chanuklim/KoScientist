# Recent-Testbed LLM Domain Filter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an LLM domain filter to the testbed builder so the recent (2024–2025) corpus contains only statistical-physics / network-science papers (percolation, epidemic spreading, network robustness/cascades), then rebuild `seed_recent` cleanly and re-run the memorization-bias comparison.

**Architecture:** Split the existing `select_candidates` into a pure `filter_candidates` (relevance+exclude+year) and a `_rank_and_cap`; insert a batched, cassette-cached `domain_filter(candidates, llm)` between them when `collect` is called with a domain LLM (via a new `--domain-filter` flag). Then operationally regenerate `seed_recent` and run bench into `runs/bench_recent_clean`.

**Tech Stack:** Python 3.11, pydantic v2, pytest, `repro.llm.complete_model` + `CassetteClient`/`OpenAIClient`. Tests cover the pure filter + batched domain_filter (FakeClient); the corpus build/run is live (not CI).

**Spec:** `docs/superpowers/specs/2026-06-15-recent-testbed-domain-filter-design.md`

---

## File structure

| File | Responsibility |
|---|---|
| `scripts/build_seed_testbed.py` (modify) | split `select_candidates`→`filter_candidates`+`_rank_and_cap`; add `domain_filter` (+ `_DomainResponse` schema, prompts); thread `domain_llm` into `collect`; `--domain-filter` flag in `main` |
| `tests/test_build_seed_testbed.py` (modify) | tests for `domain_filter` (single batch, multi-batch split, missing-index keep) and `filter_candidates` |
| `seed_recent/` (regenerate, operational) | cleaned manifest.json + split.json + PDFs |
| `runs/bench_recent_clean/` (generated, operational) | cleaned-corpus bench run |

---

### Task 1: Domain filter + refactor + collect integration

**Files:**
- Modify: `scripts/build_seed_testbed.py`
- Test: `tests/test_build_seed_testbed.py`

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_build_seed_testbed.py` (the file already loads the script as `bst` via importlib and has `_cand`):

```python
from repro.llm import FakeClient
import json as _json


def _domain_resp(verdicts):
    return _json.dumps({"verdicts": verdicts})


def test_filter_candidates_pure_relevance_exclude_year():
    cands = {
        "a/1": _cand("a/1", "Percolation on complex networks", 2024, 5),
        "a/2": _cand("a/2", "Quantum error correction with qubits", 2025, 9),  # off-topic regex
        "a/3": _cand("a/3", "Epidemic spreading thresholds", 2023, 3),          # too old
    }
    out = bst.filter_candidates(cands, exclude_ids=set(), min_year=2024, max_year=2025)
    assert [c["arxiv_id"] for c in out] == ["a/1"]
    assert all("filename" not in c for c in out)  # filter does not rank/cap/name


def test_domain_filter_keeps_only_in_domain():
    cands = [_cand("a/1", "Percolation transition", 2024, 1),
             _cand("a/2", "Resilient Training of Large DNNs", 2024, 1),
             _cand("a/3", "Epidemic spreading on networks", 2024, 1)]
    llm = FakeClient([_domain_resp([
        {"index": 0, "in_domain": True},
        {"index": 1, "in_domain": False},
        {"index": 2, "in_domain": True},
    ])])
    out = bst.domain_filter(cands, llm, batch_size=40)
    assert [c["arxiv_id"] for c in out] == ["a/1", "a/3"]


def test_domain_filter_splits_into_batches():
    cands = [_cand(f"a/{i}", "percolation", 2024, 1) for i in range(3)]
    # batch_size=2 -> two calls; indices are batch-local (0,1 then 0)
    llm = FakeClient([
        _domain_resp([{"index": 0, "in_domain": True}, {"index": 1, "in_domain": False}]),
        _domain_resp([{"index": 0, "in_domain": True}]),
    ])
    out = bst.domain_filter(cands, llm, batch_size=2)
    assert [c["arxiv_id"] for c in out] == ["a/0", "a/2"]
    assert len(llm.calls) == 2


def test_domain_filter_missing_verdict_is_kept():
    cands = [_cand("a/1", "percolation", 2024, 1), _cand("a/2", "epidemic", 2024, 1)]
    llm = FakeClient([_domain_resp([{"index": 0, "in_domain": True}])])  # index 1 omitted
    out = bst.domain_filter(cands, llm, batch_size=40)
    assert {c["arxiv_id"] for c in out} == {"a/1", "a/2"}  # missing -> kept (conservative)
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/test_build_seed_testbed.py -k "filter_candidates or domain_filter" -v`
Expected: FAIL (`filter_candidates`/`domain_filter` undefined).

- [ ] **Step 3: Implement in `scripts/build_seed_testbed.py`**

(a) Add imports near the top (after the existing `from pathlib import Path`):

```python
from pydantic import BaseModel
```

(b) Add prompt constants and the response schema (place above `select_candidates`):

```python
DOMAIN_SYSTEM = (
    "You classify whether a paper, by its title, belongs to statistical-physics / "
    "network-science: percolation, epidemic/disease spreading on networks, network "
    "robustness, cascading failures, interdependent networks, random graphs, "
    "critical phenomena on networks. NOT in-domain: deep learning / neural networks, "
    "infrastructure / urban / civil engineering, clinical or biomedical studies, "
    "generic ML systems or software. Reply with a single JSON object."
)
DOMAIN_INSTRUCTIONS = (
    "For each numbered title, return {index, in_domain:boolean}. Return a JSON object "
    "{\"verdicts\": [...]} with one verdict per title. Output JSON only."
)


class _DomainVerdict(BaseModel):
    index: int
    in_domain: bool


class _DomainResponse(BaseModel):
    verdicts: list[_DomainVerdict]


def domain_filter(candidates: list, llm, batch_size: int = 40) -> list:
    """Keep only candidates the LLM judges in-domain (statistical-physics / network
    science), title-only, in batches. A candidate with no returned verdict is kept
    (conservative — do not drop on model omission)."""
    from repro.llm import complete_model

    cands = list(candidates)
    kept = []
    for start in range(0, len(cands), batch_size):
        batch = cands[start:start + batch_size]
        listing = "\n".join(f"{i}. {c['title']}" for i, c in enumerate(batch))
        user = [{"type": "text", "text": DOMAIN_INSTRUCTIONS + "\n\nTITLES:\n" + listing}]
        resp = complete_model(llm, DOMAIN_SYSTEM, user, _DomainResponse)
        in_domain = {v.index: v.in_domain for v in resp.verdicts}
        for i, c in enumerate(batch):
            if in_domain.get(i, True):
                kept.append(c)
    return kept
```

(c) Split `select_candidates` into `filter_candidates` + `_rank_and_cap`, keeping `select_candidates` behavior identical. Replace the current `select_candidates` (the def + body ending at the `return [{**c, "filename": _filename(c)} for c in out[:target]]` line) with:

```python
def filter_candidates(candidates: dict, exclude_ids: set,
                      min_year=None, max_year=None) -> list:
    """On-topic title, not excluded, within year range. No ranking/cap/filename."""
    out = []
    for c in candidates.values():
        if c["arxiv_id"] in exclude_ids:
            continue
        if not _is_relevant(c["title"]):
            continue
        y = c.get("year")
        if min_year is not None and (y is None or y < min_year):
            continue
        if max_year is not None and (y is None or y > max_year):
            continue
        out.append(c)
    return out


def _rank_and_cap(cands: list, target: int) -> list:
    ranked = sorted(cands, key=lambda c: -c["citations"])[:target]
    return [{**c, "filename": _filename(c)} for c in ranked]


def select_candidates(candidates: dict, exclude_ids: set, target: int,
                      min_year=None, max_year=None) -> list:
    """Select candidates: on-topic, not excluded, within year range, ranked by
    citations desc, capped at target; assigns each kept entry a filename."""
    return _rank_and_cap(filter_candidates(candidates, exclude_ids, min_year, max_year), target)
```

(NOTE: `_filename` is defined later in the file; since these are called at runtime, not import time, the forward reference is fine — matches the existing code which already calls `_filename` from `select_candidates` before `_filename`'s definition.)

(d) Thread `domain_llm` into `collect`. Change the signature and the selection block:

```python
def collect(out_dir: Path, manifest_path: Path, target: int = 100,
            exclude_ids: set | None = None, min_year=None, max_year=None,
            domain_llm=None) -> None:
```

Replace the line `ranked = select_candidates(candidates, exclude_ids, target, min_year, max_year)` with:

```python
    pool = filter_candidates(candidates, exclude_ids, min_year, max_year)
    if domain_llm is not None:
        before = len(pool)
        pool = domain_filter(pool, domain_llm)
        print(f"domain filter: {before} -> {len(pool)} in-domain")
    ranked = _rank_and_cap(pool, target)
```

(e) Add the `--domain-filter` flag and wiring in `main`. On the `collect` subparser add:

```python
    collect_sp.add_argument("--domain-filter", action="store_true",
                            help="LLM-filter candidates to the statistical-physics/network-science domain")
```

In `main`, in the `if args.mode == "collect":` branch, build the LLM when requested and pass it:

```python
    if args.mode == "collect":
        domain_llm = None
        if args.domain_filter:
            from repro import config
            from repro.llm import CassetteClient, OpenAIClient
            inner = OpenAIClient(api_key=config.get_openai_api_key(), model=config.get_model())
            domain_llm = CassetteClient(out_dir / "cassettes", inner=inner)
        collect(out_dir, manifest_path, target=args.target,
                exclude_ids=_load_exclude_ids(args.exclude_manifest),
                min_year=args.min_year, max_year=args.max_year, domain_llm=domain_llm)
    else:
        download(out_dir, manifest_path)
```

- [ ] **Step 4: Run tests**

Run: `.venv/bin/pytest tests/test_build_seed_testbed.py -v`
Expected: PASS (existing 3 + 4 new). Then `.venv/bin/pytest -q` (full suite green — `select_candidates` behavior unchanged).

- [ ] **Step 5: Commit**

```bash
git add scripts/build_seed_testbed.py tests/test_build_seed_testbed.py
git commit -m "feat: LLM domain filter for testbed builder (--domain-filter)"
```

---

### Task 2 (operational): Rebuild cleaned recent corpus, run, compare

Live (network + LLM); no unit tests. Run the commands and record results.

- [ ] **Step 1: Collect cleaned manifest (regenerate seed_recent)**

```bash
.venv/bin/python scripts/build_seed_testbed.py collect \
  --out-dir seed_recent --target 100 --min-year 2024 --max-year 2025 \
  --exclude-manifest seed/manifest.json --domain-filter
```
Expected: console shows `domain filter: N -> M in-domain`; `seed_recent/manifest.json` overwritten with the cleaned set. **Inspect the titles** (`.venv/bin/python -c "import json;[print(e['arxiv_id'],e['title'][:60]) for e in json.load(open('seed_recent/manifest.json'))]"`) and confirm DNN/infrastructure/clinical titles are gone. If obvious noise remains, note it.

- [ ] **Step 2: Regenerate the all-dev split**

```bash
.venv/bin/python -c "
import json, sys; sys.path.insert(0,'src')
from pathlib import Path
from repro.splits import make_eval_split, manifest_sha256
m = Path('seed_recent/manifest.json')
ids = [e['arxiv_id'] for e in json.loads(m.read_text())]
s = make_eval_split(ids, manifest_sha=manifest_sha256(m))
Path('seed_recent/split.json').write_text(s.model_dump_json(indent=2))
print(f'split: {len(s.dev)} dev / {len(s.test)} test')
"
```

- [ ] **Step 3: Download PDFs (new ids only)**

```bash
.venv/bin/python scripts/build_seed_testbed.py download --out-dir seed_recent
```

- [ ] **Step 4: Run bench into a fresh dir (keep the noisy run for comparison)**

```bash
.venv/bin/repro bench run --split dev --seed-dir seed_recent \
  --manifest seed_recent/manifest.json --split-file seed_recent/split.json \
  --bench-dir runs/bench_recent_clean
```

- [ ] **Step 5: Three-way compare + cost**

```bash
.venv/bin/repro bench report --bench-dir runs/bench_recent_clean --format json --out runs/bench_recent_clean/report.json
.venv/bin/repro bench report --bench-dir runs/bench_recent_clean
.venv/bin/repro cost --cassette-dir runs/bench_recent_clean/cassettes --input-price 0.15 --output-price 0.60
```
Compare classic `runs/bench_dev/report_iter7.json` vs noisy `runs/bench_recent/report.json` vs cleaned `runs/bench_recent_clean/report.json`. **Primary signal:** suspected_hardcode per reached paper. If the cleaned set still hardcodes ≥ classic, the "no memorization inflation" conclusion holds; if it drops toward/below classic, the earlier signal was domain-noise driven.

- [ ] **Step 6: Commit the cleaned manifest/split**

```bash
git add seed_recent/manifest.json seed_recent/split.json
git commit -m "data: domain-filtered recent testbed (cleaned manifest + split)"
```

---

## Notes for the implementer
- `domain_filter` indices are **batch-local** (reset to 0 each batch) — the prompt lists `0..len(batch)-1`, and verdict indices map back within the same batch.
- `_filename` forward reference from `_rank_and_cap`/`select_candidates` is fine (runtime call, same as the pre-existing code).
- The `--domain-filter` path needs `OPENAI_API_KEY`; it is live-only. The cassette dir is `seed_recent/cassettes` (gitignored under `runs/`? No — it's under seed_recent; add `seed_recent/cassettes/` to `.gitignore` if you want to avoid committing it).
- Keep `runs/bench_recent` (noisy) intact; the cleaned run goes to `runs/bench_recent_clean`.
