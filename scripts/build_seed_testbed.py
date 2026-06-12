"""Build the seed-paper testbed: find ~100 representative papers similar to the
seed (percolation / robustness on networks), then download their arXiv PDFs.

Two phases so the curated list can be inspected before the slow download:
  python scripts/build_seed_testbed.py collect   -> writes seed/manifest.json
  python scripts/build_seed_testbed.py download  -> fetches PDFs into seed/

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


def collect(target: int = 100) -> None:
    candidates: dict[str, dict] = {}
    for q in QUERIES:
        params = urllib.parse.urlencode({
            "search": q,
            "filter": "locations.source.id:s4306400194",  # hosted on arXiv
            "select": "title,publication_year,cited_by_count,authorships,locations",
            "per-page": "100",
            "mailto": "chanuklim@gmail.com",
        })
        print(f"query: {q}")
        data = _get_json(f"{OPENALEX_SEARCH}?{params}")
        for w in data.get("results") or []:
            arxiv_id = _arxiv_id_of(w)
            if not arxiv_id or arxiv_id == SEED_ARXIV_ID:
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

    relevant = [c for c in candidates.values() if _is_relevant(c["title"])]
    ranked = sorted(relevant, key=lambda c: -c["citations"])[:target]
    for c in ranked:
        c["filename"] = _filename(c)
    SEED_DIR.mkdir(exist_ok=True)
    MANIFEST.write_text(json.dumps(ranked, indent=2, ensure_ascii=False))
    print(f"\n{len(candidates)} candidates -> {len(relevant)} on-topic -> kept top {len(ranked)} by citations")
    print(f"manifest: {MANIFEST}")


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


def download() -> None:
    papers = json.loads(MANIFEST.read_text())
    ok, failed = 0, []
    for i, c in enumerate(papers):
        dest = SEED_DIR / c["filename"]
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


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "collect"
    if mode == "collect":
        collect()
    elif mode == "download":
        download()
    else:
        sys.exit(f"unknown mode: {mode}")
