from __future__ import annotations

from pathlib import Path
from typing import Type, TypeVar

from pydantic import BaseModel

M = TypeVar("M", bound=BaseModel)


class RunStore:
    """Run directory layout: <base>/<run_id>/<name>.json per serialized artifact."""

    def __init__(self, base: Path):
        self.base = Path(base)

    def run_dir(self, run_id: str) -> Path:
        d = self.base / run_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _artifact_path(self, run_id: str, name: str) -> Path:
        return self.base / run_id / f"{name}.json"

    def save(self, run_id: str, name: str, obj: BaseModel) -> Path:
        path = self._artifact_path(run_id, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(obj.model_dump_json(indent=2))
        return path

    def load(self, run_id: str, name: str, model_cls: Type[M]) -> M:
        # pure read: does not create the run dir, so loading a missing run fails loudly
        return model_cls.model_validate_json(self._artifact_path(run_id, name).read_text())
