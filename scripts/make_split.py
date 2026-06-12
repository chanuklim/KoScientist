"""Generate the committed dev/test split of the seed-paper manifest.

    python scripts/make_split.py [--seed 20260612] [--dev-size 70] [--force]

Writes seed/split.json. Refuses to overwrite an existing split without --force:
regenerating the split after development has started is itself a form of
test-set leakage, so the file is meant to be created once and committed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from repro.splits import DEFAULT_DEV_SIZE, DEFAULT_SEED, make_split, manifest_sha256  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=str(REPO_ROOT / "seed" / "manifest.json"))
    parser.add_argument("--out", default=str(REPO_ROOT / "seed" / "split.json"))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--dev-size", type=int, default=DEFAULT_DEV_SIZE)
    parser.add_argument("--force", action="store_true", help="overwrite an existing split file")
    args = parser.parse_args(argv)

    out = Path(args.out)
    if out.exists() and not args.force:
        print(
            f"error: {out} already exists; regenerating the split risks test-set "
            "leakage. Pass --force only if you really mean it.",
            file=sys.stderr,
        )
        return 2

    manifest_path = Path(args.manifest)
    entries = json.loads(manifest_path.read_text())
    ids = [e["arxiv_id"] for e in entries]
    split = make_split(
        ids,
        seed=args.seed,
        dev_size=args.dev_size,
        manifest_sha=manifest_sha256(manifest_path),
    )
    out.write_text(split.model_dump_json(indent=2) + "\n")
    print(f"split written to {out}: {len(split.dev)} dev / {len(split.test)} test (seed={args.seed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
