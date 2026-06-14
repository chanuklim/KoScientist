"""Build the seed-paper testbed: find ~100 representative papers similar to the
seed (percolation / robustness on networks), then download their arXiv PDFs.

Two phases so the curated list can be inspected before the slow download:
  python scripts/build_seed_testbed.py collect   -> writes seed/manifest.json
  python scripts/build_seed_testbed.py download  -> fetches PDFs into seed/

Parametrized usage (recent corpus example):
  python scripts/build_seed_testbed.py collect \
      --out-dir recent --manifest recent/manifest.json \
      --min-year 2024 --max-year 2025 \
      --exclude-manifest seed/manifest.json
  python scripts/build_seed_testbed.py download \
      --out-dir recent --manifest recent/manifest.json

Selection: OpenAlex relevance search over field-defining queries, keep only
papers with an arXiv id (so a PDF is legally fetchable), rank by citation
count. arXiv asks for ~1 request / 3 s on the export mirror, which the
download phase respects.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = REPO_ROOT / "seed"
MANIFEST = SEED_DIR / "manifest.json"

OPENALEX_SEARCH = "https://api.openalex.org/works"
ARXIV_PDF = "https://arxiv.org/pdf/{arxiv_id}"
_ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([a-z-]+(?:\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?", re.I)

# The paper already in seed/ — excluded from the new 100.
SEED_ARXIV_ID = "cond-mat/0007300"

QUERIES = [
    "percolation on complex networks",
    "network robustness random failures intentional attack",
    "resilience of the internet to random breakdowns",
    "epidemic spreading in scale-free networks",
    "epidemic threshold on networks",
    "giant component random graphs arbitrary degree distribution",
    "cascading failures in complex networks",
    "k-core percolation on networks",
    "explosive percolation random graphs",
    "percolation in interdependent networks",
    "small-world networks percolation model",
    "error and attack tolerance of complex networks",
    "bond percolation epidemic SIR networks",
    "percolation critical exponents scale-free networks",
    "bootstrap percolation random graphs",
    "site percolation transition random network",
]

UA = {"User-Agent": "AIScientist-testbed-builder (mailto:chanuklim@gmail.com)"}

# Citation-ranking alone surfaces famous papers from adjacent fields that the
# full-text search merely brushed against (NISQ, Grad-CAM, blockchain surveys,
# quantum error correction, ...). The seed is percolation / robustness /
# epidemic spreading on networks; require the TITLE to be on-topic.
_ON_TOPIC = re.compile(
    r"percolat|giant component|epidemic|spread(?:ing)?|contagion|"
    r"robustness|resilien|breakdown|attack toleran|fragilit|"
    r"cascad|interdependent|network of networks|immuniz|"
    r"degree distribution|random graph|scale-free|small-world|"
    r"\bk-core\b|bootstrap percolation|outbreak|infect|disease|virus|"
    r"threshold|failure",
    re.I,
)
# Even with an on-topic word, drop titles dominated by an off-field anchor.
_OFF_TOPIC = re.compile(
    r"blockchain|quantum|qubit|nisq|neutron star|holograph|"
    r"grad-cam|calogan|wireless|rate-splitting|mobile-edge|"
    r"unitary circuit|entanglement|measurement-induced|"
    r"\bIoT\b|\bIoMT\b|cryptograph|federated|garbled|synchroniz",
    re.I,
)


def _is_relevant(title: str) -> bool:
    return bool(_ON_TOPIC.search(title)) and not _OFF_TOPIC.search(title)


def _date_filter(min_year, max_year):
    """OpenAlex date-range filter fragment, or None when no range requested."""
    if min_year is None and max_year is None:
        return None
    lo = min_year or 1900
    hi = max_year or 2999
    return f"from_publication_date:{lo}-01-01,to_publication_date:{hi}-12-31"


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


_DomainResponse.model_rebuild()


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


def _get_json(url: str, retries: int = 5) -> dict:
    delay = 2.0
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # 429/5xx/network — back off and retry
            if attempt == retries - 1:
                raise
            print(f"  retry in {delay:.0f}s ({exc})", file=sys.stderr)
            time.sleep(delay)
            delay *= 2
    raise RuntimeError("unreachable")


def _arxiv_id_of(work: dict) -> str | None:
    for loc in work.get("locations") or []:
        for field in ("landing_page_url", "pdf_url"):
            url = loc.get(field) or ""
            m = _ARXIV_URL_RE.search(url)
            if m:
                return m.group(1)
    return None


def collect(out_dir: Path, manifest_path: Path, target: int = 100,
            exclude_ids: set | None = None, min_year=None, max_year=None,
            domain_llm=None) -> None:
    exclude_ids = (exclude_ids or set()) | {SEED_ARXIV_ID}
    date_filter = _date_filter(min_year, max_year)
    candidates: dict[str, dict] = {}
    for q in QUERIES:
        filt = "locations.source.id:s4306400194"
        if date_filter:
            filt += "," + date_filter
        params = urllib.parse.urlencode({
            "search": q,
            "filter": filt,
            "select": "title,publication_year,cited_by_count,authorships,locations",
            "per-page": "100",
            "mailto": "chanuklim@gmail.com",
        })
        print(f"query: {q}")
        data = _get_json(f"{OPENALEX_SEARCH}?{params}")
        for w in data.get("results") or []:
            arxiv_id = _arxiv_id_of(w)
            if not arxiv_id or arxiv_id in exclude_ids:
                continue
            if arxiv_id not in candidates:
                candidates[arxiv_id] = {
                    "arxiv_id": arxiv_id,
                    "title": w.get("title") or "",
                    "year": w.get("publication_year"),
                    "citations": w.get("cited_by_count") or 0,
                    "authors": [
                        (a.get("author") or {}).get("display_name", "")
                        for a in (w.get("authorships") or [])
                    ][:6],
                    "matched_queries": [],
                }
            candidates[arxiv_id]["matched_queries"].append(q)
        time.sleep(0.5)

    pool = filter_candidates(candidates, exclude_ids, min_year, max_year)
    if domain_llm is not None:
        before = len(pool)
        pool = domain_filter(pool, domain_llm)
        print(f"domain filter: {before} -> {len(pool)} in-domain")
    ranked = _rank_and_cap(pool, target)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(ranked, indent=2, ensure_ascii=False))
    print(f"\n{len(candidates)} candidates -> kept {len(ranked)} "
          f"(year range: {min_year or 'any'}-{max_year or 'any'})")
    print(f"manifest: {manifest_path}")


def _filename(c: dict) -> str:
    safe_id = c["arxiv_id"].replace("/", "_")
    slug = re.sub(r"[^a-z0-9]+", "-", c["title"].lower()).strip("-")[:60]
    return f"{safe_id}__{slug}.pdf"


def _fetch_pdf(url: str, retries: int = 6) -> bytes:
    delay = 5.0
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            # read in chunks so a truncated stream raises IncompleteRead and we retry
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = resp.read()
            if not data.startswith(b"%PDF"):
                raise ValueError("response is not a PDF")
            return data
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < retries - 1:
                print(f"    429, backing off {delay:.0f}s", file=sys.stderr)
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            raise
        except Exception as exc:  # IncompleteRead, connection reset, timeout
            if attempt < retries - 1:
                print(f"    {type(exc).__name__}, retry in {delay:.0f}s", file=sys.stderr)
                time.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            raise
    raise RuntimeError("unreachable")


def download(out_dir: Path, manifest_path: Path) -> None:
    papers = json.loads(manifest_path.read_text())
    ok, failed = 0, []
    for i, c in enumerate(papers):
        dest = out_dir / c["filename"]
        if dest.exists() and dest.stat().st_size > 10_000:
            ok += 1
            continue
        url = ARXIV_PDF.format(arxiv_id=c["arxiv_id"])
        try:
            data = _fetch_pdf(url)
            dest.write_bytes(data)
            ok += 1
            print(f"[{i + 1}/{len(papers)}] ok {c['arxiv_id']} ({len(data) // 1024} KB)")
        except Exception as exc:
            failed.append(c["arxiv_id"])
            print(f"[{i + 1}/{len(papers)}] FAIL {c['arxiv_id']}: {exc}", file=sys.stderr)
        time.sleep(7)  # arXiv rate-limit etiquette (export mirror is strict)

    print(f"\ndone: {ok} downloaded, {len(failed)} failed")
    if failed:
        print("failed ids:", ", ".join(failed))


def _load_exclude_ids(path) -> set:
    if not path or not Path(path).exists():
        return set()
    return {e["arxiv_id"] for e in json.loads(Path(path).read_text())}


def main(argv=None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="build_seed_testbed")
    sub = p.add_subparsers(dest="mode", required=True)
    collect_sp = sub.add_parser("collect")
    download_sp = sub.add_parser("download")
    for sp in (collect_sp, download_sp):
        sp.add_argument("--out-dir", default=str(SEED_DIR))
        sp.add_argument("--manifest", default=None)
    collect_sp.add_argument("--target", type=int, default=100)
    collect_sp.add_argument("--min-year", type=int, default=None)
    collect_sp.add_argument("--max-year", type=int, default=None)
    collect_sp.add_argument("--exclude-manifest", default=None,
                            help="manifest whose arxiv_ids to exclude (e.g. seed/manifest.json)")
    collect_sp.add_argument("--domain-filter", action="store_true",
                            help="LLM-filter candidates to the statistical-physics/network-science domain")
    args = p.parse_args(argv)
    out_dir = Path(args.out_dir)
    manifest_path = Path(args.manifest) if args.manifest else out_dir / "manifest.json"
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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
