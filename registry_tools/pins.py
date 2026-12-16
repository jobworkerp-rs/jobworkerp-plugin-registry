"""Checks that the registry actions a plugin repository pins are commits of main.

A plugin release workflow pins the registry actions to commit SHAs. A SHA
that only exists on a branch, or on a fork of the registry, could carry
actions that main never accepted; they run with the release job's signing
permissions. GitHub resolves such SHAs all the same, so this checks that each
pinned commit is main or an ancestor of main.

It catches mistakes only. The action runs at the commit it is pinned to, so
a workflow that pins every registry action to a tampered commit runs a
tampered check as well. Keeping the pins on reviewed commits is up to the
review of the plugin repository; the registry cannot vouch for it.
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
# The value is read up to its end, closed by the quote it opened with, so a
# branch named like a SHA with a suffix (Git allows quotes in branch names) is
# not taken for the SHA; it fails as an unread mention. A backslash is not read
# as part of a ref, since YAML escapes in a quoted value change the decoded ref.
# GitHub resolves owner and repository names ignoring case.
# The value may follow on the next line, plain or as a block scalar (`>-`, `|2`,
# `>-2`), after a comment.
# No two quantifiers before the value match the same blanks: a failed match
# would otherwise retry every split of a run of blanks.
REF_RE = re.compile(
    rf"uses['\"]?\s*:(?:[ \t]*[|>][-+1-9]*)?(?:[ \t]+#[^\n]*)?\s*"
    rf"(?P<quote>['\"]?)(?P<registry>{re.escape(REGISTRY)})(?:/[^@'\"\s]*)?"
    rf"@(?P<ref>[^'\"\s\\]+)(?P=quote)(?=\s|$)",
    re.IGNORECASE,
)
MENTION_RE = re.compile(re.escape(REGISTRY), re.IGNORECASE)
SHA_RE = re.compile(r"[0-9a-fA-F]{40}")
WORKFLOW_SUFFIXES = (".yml", ".yaml")


class PinError(RegistryToolError):
    pass


def registry_refs(workflows: Iterable[str]) -> list[str]:
    """The refs the workflows use the registry actions at, each once, in order of
    appearance. Commented-out lines are skipped.

    Any other mention of the registry fails: it may be a use written in a YAML
    form this does not read, which would otherwise pass unchecked."""
    refs = []
    for text in workflows:
        lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
        uncommented = "\n".join(lines)
        matches = list(REF_RE.finditer(uncommented))
        read = {m.start("registry") for m in matches}
        for mention in MENTION_RE.finditer(uncommented):
            if mention.start() not in read:
                line = lines[uncommented.count("\n", 0, mention.start())]
                raise PinError(f"cannot read the use of {REGISTRY} in: {line.strip()}")
        refs.extend(m.group("ref") for m in matches)
    return list(dict.fromkeys(refs))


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
