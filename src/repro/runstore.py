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

    def save(self, run_id: str, name: str, obj: BaseModel) -> Path:
        path = self.run_dir(run_id) / f"{name}.json"
        path.write_text(obj.model_dump_json(indent=2))
        return path

    def load(self, run_id: str, name: str, model_cls: Type[M]) -> M:
        path = self.run_dir(run_id) / f"{name}.json"
        return model_cls.model_validate_json(path.read_text())
