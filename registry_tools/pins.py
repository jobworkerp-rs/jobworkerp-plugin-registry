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
# The whole ref is read, so that a branch named like a SHA with a suffix is not
# taken for the SHA. GitHub resolves owner and repository names ignoring case.
# The value may follow on the next line, plain or as a block scalar (`>-`, `|`).
REF_RE = re.compile(
    rf"uses['\"]?\s*:\s*(?:[|>][-+]?\s+)?['\"]?{re.escape(REGISTRY)}(?:/[^@'\"\s]*)?@([^'\"\s]+)", re.IGNORECASE
)
SHA_RE = re.compile(r"[0-9a-fA-F]{40}")
WORKFLOW_SUFFIXES = (".yml", ".yaml")


class PinError(RegistryToolError):
    pass


def registry_refs(workflows: Iterable[str]) -> list[str]:
    """The refs the workflows use the registry actions at, each once, in order of
    appearance. Commented-out lines are skipped."""
    uncommented = (
        "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#")) for text in workflows
    )
    return list(dict.fromkeys(m.group(1) for text in uncommented for m in REF_RE.finditer(text)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workflows", default=".github/workflows", help="the directory of the workflow files")
    args = parser.parse_args(argv)
    try:
        directory = Path(args.workflows)
        texts = [p.read_text(encoding="utf-8") for p in sorted(directory.iterdir()) if p.suffix in WORKFLOW_SUFFIXES]
        refs = registry_refs(texts)
        if not refs:
            raise PinError(f"no use of the {REGISTRY} actions found in {directory}")
        # A branch, a tag or a short SHA can move to a commit main never accepted.
        unpinned = [ref for ref in refs if not SHA_RE.fullmatch(ref)]
        if unpinned:
            raise PinError(f"the {REGISTRY} actions are not pinned to a commit SHA: {', '.join(unpinned)}")
        shas = list(dict.fromkeys(ref.lower() for ref in refs))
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
