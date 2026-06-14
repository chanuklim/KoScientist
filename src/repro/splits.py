from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, model_validator

DEFAULT_SEED = 20260612
DEFAULT_DEV_SIZE = 70


class SplitFile(BaseModel):
    """Committed dev/test partition of the seed-paper manifest.

    The split is generated once (scripts/make_split.py) and then frozen:
    regenerating it mid-project would leak held-out papers into development.
    """

    version: int = 1
    seed: int
    manifest_sha256: str = ""
    dev: list[str]
    test: list[str]

    @model_validator(mode="after")
    def _check_partition(self) -> "SplitFile":
        dev, test = set(self.dev), set(self.test)
        if len(dev) != len(self.dev) or len(test) != len(self.test):
            raise ValueError("split contains duplicate ids")
        overlap = dev & test
        if overlap:
            raise ValueError(f"dev and test overlap: {sorted(overlap)[:5]}")
        return self


class PaperEntry(BaseModel):
    """Joined view of one split member with its manifest metadata."""

    arxiv_id: str
    paper_key: str  # filesystem-safe id ("/" -> "_"), used as the per-paper dir name
    pdf_path: Path
    title: str = ""


def paper_key(arxiv_id: str) -> str:
    return arxiv_id.replace("/", "_")


def manifest_sha256(manifest_path: Path) -> str:
    return hashlib.sha256(Path(manifest_path).read_bytes()).hexdigest()


def make_split(
    arxiv_ids: list[str],
    *,
    seed: int = DEFAULT_SEED,
    dev_size: int = DEFAULT_DEV_SIZE,
    manifest_sha: str = "",
) -> SplitFile:
    """Deterministically partition ids into dev/test.

    Ids are sorted before shuffling so the split depends only on (id set, seed),
    not on manifest ordering. Output lists are re-sorted for readable diffs.
    """
    ids = sorted(arxiv_ids)
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate arxiv_ids in input")
    if not 0 < dev_size < len(ids):
        raise ValueError(f"dev_size {dev_size} must split {len(ids)} ids into two non-empty sets")
    random.Random(seed).shuffle(ids)
    return SplitFile(
        seed=seed,
        manifest_sha256=manifest_sha,
        dev=sorted(ids[:dev_size]),
        test=sorted(ids[dev_size:]),
    )


def make_eval_split(arxiv_ids: list[str], *, manifest_sha: str = "") -> SplitFile:
    """A held-out evaluation split: every id in dev, test empty. Used for a
    standalone comparison corpus (e.g. the recent-paper testbed) that needs no
    dev/test partition."""
    ids = sorted(arxiv_ids)
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate arxiv_ids in input")
    return SplitFile(seed=0, manifest_sha256=manifest_sha, dev=ids, test=[])


def load_split(split_path: Path) -> SplitFile:
    return SplitFile.model_validate_json(Path(split_path).read_text())


def select_papers(
    split: SplitFile,
    manifest_path: Path,
    seed_dir: Path,
    name: Literal["dev", "test"],
    *,
    allow_test: bool = False,
) -> list[PaperEntry]:
    """Resolve one side of the split against the manifest.

    This is the single chokepoint for held-out access: every tool that wants the
    test set must pass allow_test=True (wired to an explicit --test flag).
    """
    if name == "test" and not allow_test:
        raise PermissionError(
            "held-out test split requires explicit opt-in (--test); "
            "run it only after dev iteration is frozen"
        )
    manifest_path = Path(manifest_path)
    if split.manifest_sha256 and manifest_sha256(manifest_path) != split.manifest_sha256:
        print(
            "warning: manifest has changed since the split was generated "
            f"({manifest_path}); split membership may no longer match",
            file=sys.stderr,
        )
    entries = json.loads(manifest_path.read_text())
    by_id = {e["arxiv_id"]: e for e in entries}
    ids = split.dev if name == "dev" else split.test
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise ValueError(f"split ids missing from manifest: {missing[:5]} (+{max(0, len(missing) - 5)} more)")
    seed_dir = Path(seed_dir)
    return [
        PaperEntry(
            arxiv_id=i,
            paper_key=paper_key(i),
            pdf_path=seed_dir / by_id[i]["filename"],
            title=by_id[i].get("title", ""),
        )
        for i in ids
    ]
