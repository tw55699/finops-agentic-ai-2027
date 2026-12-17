from __future__ import annotations

from pathlib import Path
from typing import Any
import yaml


def load_routing_config(config_path: str | Path = "config/model_routing.yaml") -> dict[str, Any]:
    path = Path(config_path)

    if not path.is_absolute():
        project_root = Path(__file__).resolve().parent.parent
        path = project_root / path

    if not path.exists():
        raise FileNotFoundError(f"Model routing config not found: {path}")

    with path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file)

    if not isinstance(data, dict):
        raise ValueError(f"Expected a YAML mapping at root of {path}, got {type(data).__name__}")

    return data