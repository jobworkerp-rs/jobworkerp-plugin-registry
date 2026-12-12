"""Builds what a pull request would put on main, reading it only as data.

The trusted check runs main's tools (pull_request_target) and must never run
code from the pull request: a pull request could otherwise rewrite the checks
or read the CI secret. The pull request is merged into the current main inside
the object database (git merge-tree), so none of its files are checked out;
only the merged index and the changed paths are read. Checking the merge
result also keeps a pull request that branched from an older main from
failing on entries added to main since.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from registry_tools.errors import RegistryToolError
from registry_tools.gitutil import run_git
from registry_tools.registry import EMPTY_INDEX, INDEX_PATH


class CandidateError(RegistryToolError):
    pass


@dataclass(frozen=True)
class Candidate:
    base_index: Any
    index: Any
    changed_files: list[str]


def _git(repo: Path, *args: str, check: bool = True):
    return run_git(repo, *args, error=CandidateError, check=check)


def _commit(repo: Path, ref: str) -> str:
    return _git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").stdout.strip()


def _index_in(repo: Path, treeish: str, label: str) -> Any | None:
    """The index stored in `treeish`, or None when it has none."""
    shown = _git(repo, "cat-file", "blob", f"{treeish}:{INDEX_PATH}", check=False)
    if shown.returncode != 0:
        return None
    try:
        return json.loads(shown.stdout)
    except ValueError as error:
        raise CandidateError(f"the index of {label} is not JSON: {error}") from None


def index_at(repo: Path, ref: str) -> Any:
    """The index of `ref`; a ref without one (the first commit) has the empty index."""
    index = _index_in(repo, _commit(repo, ref), ref)
    return EMPTY_INDEX if index is None else index


def build_candidate(repo: Path, base_ref: str, head_ref: str) -> Candidate:
    base = _commit(repo, base_ref)
    head = _commit(repo, head_ref)
    merged = _git(repo, "merge-tree", "--write-tree", "--no-messages", base, head, check=False)
    if merged.returncode == 1:
        raise CandidateError("the pull request conflicts with main; update the branch")
    if merged.returncode != 0:
        raise CandidateError(f"git merge-tree failed: {merged.stderr.strip()[-500:]}")
    tree = merged.stdout.split()[0]
    listed = _git(repo, "diff", "--name-only", "-z", base, tree).stdout
    index = _index_in(repo, tree, "the pull request")
    if index is None:
        raise CandidateError(f"the pull request removes {INDEX_PATH}; the index is required")
    base_index = _index_in(repo, base, "main")
    return Candidate(
        base_index=EMPTY_INDEX if base_index is None else base_index,
        index=index,
        changed_files=sorted(name for name in listed.split("\0") if name),
    )
