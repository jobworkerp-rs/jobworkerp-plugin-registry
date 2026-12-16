"""Checks that the registry actions a plugin repository pins are commits of main.

A plugin release workflow pins the registry actions to commit SHAs. A SHA
that only exists on a branch, or on a fork of the registry, could carry
actions that main never accepted; they run with the release job's signing
permissions. GitHub resolves such SHAs all the same, so this checks that each
pinned commit is main or an ancestor of main.
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Iterable
from pathlib import Path

from registry_tools import github
from registry_tools.errors import RegistryToolError, fail
from registry_tools.rules import ORGANIZATION, REGISTRY_REPO_NAME

REGISTRY = f"{ORGANIZATION}/{REGISTRY_REPO_NAME}"
REACHABLE = {"ahead", "identical"}
PIN_RE = re.compile(rf"uses['\"]?:\s*['\"]?{re.escape(REGISTRY)}/[^@'\"\s]+@([0-9a-fA-F]{{40}})(?![0-9a-fA-F])")
WORKFLOW_SUFFIXES = (".yml", ".yaml")


class PinError(RegistryToolError):
    pass


def pinned_shas(workflows: Iterable[str]) -> list[str]:
    """The commit SHAs the registry actions are pinned to, lowercased, in order of appearance."""
    return list(dict.fromkeys(m.group(1).lower() for text in workflows for m in PIN_RE.finditer(text)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workflows", default=".github/workflows", help="the directory of the workflow files")
    args = parser.parse_args(argv)
    try:
        directory = Path(args.workflows)
        texts = [p.read_text(encoding="utf-8") for p in sorted(directory.iterdir()) if p.suffix in WORKFLOW_SUFFIXES]
        shas = pinned_shas(texts)
        if not shas:
            raise PinError(f"no pinned use of the {REGISTRY} actions found in {directory}")
        client = github.GitHub()
        off_main = []
        for sha in shas:
            status = client.compare_status(REGISTRY_REPO_NAME, sha, "main")
            print(f"{sha}: {status}")
            if status not in REACHABLE:
                off_main.append(sha)
        if off_main:
            raise PinError(f"not reachable from main of {REGISTRY}: {', '.join(off_main)}")
    except (OSError, RegistryToolError) as error:
        return fail(error)
    return 0
