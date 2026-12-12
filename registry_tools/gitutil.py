"""Runs git, turning failures into RegistryToolError subclasses."""

from __future__ import annotations

import subprocess
from pathlib import Path

from registry_tools.errors import RegistryToolError


def run_git(
    cwd: Path | str,
    *args: str,
    error: type[RegistryToolError] = RegistryToolError,
    check: bool = True,
    capture: bool = True,
) -> subprocess.CompletedProcess:
    try:
        completed = subprocess.run(["git", *args], cwd=cwd, capture_output=capture, text=True, check=False)
    except OSError as failure:
        raise error(f"git {args[0]} failed: {failure}") from None
    if check and completed.returncode != 0:
        detail = (completed.stderr or "").strip()[-500:] if capture else f"exit {completed.returncode}"
        raise error(f"git {args[0]} failed: {detail}")
    return completed
