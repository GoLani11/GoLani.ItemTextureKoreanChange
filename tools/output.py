"""Keep CLI outputs local to the ignored workspace."""

import json
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[1] / "workspace"


def output_dir(relative: str) -> Path:
    directory = (WORKSPACE / relative).resolve()
    if WORKSPACE.resolve() != WORKSPACE or not directory.is_relative_to(WORKSPACE):
        raise ValueError("Output must stay within the project workspace")
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
