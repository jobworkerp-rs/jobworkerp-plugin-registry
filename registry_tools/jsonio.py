"""Reads and writes the JSON files of the registry in one format."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load(path: str | Path) -> Any:
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def dump(value: Any, path: str | Path) -> None:
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
