"""Commits an index change on a new branch and opens a pull request on Gitea.

Runs as the bot account: the bot proposes, a maintainer approves. The Gitea
API URL, the repository and the token come from the environment
(GITEA_API_URL, GITEA_REPOSITORY, GITEA_TOKEN).
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request

from registry_tools.errors import RegistryToolError


class PullRequestError(RegistryToolError):
    pass


def _setting(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise PullRequestError(f"{name} is not set")
    return value


def _git(*args: str) -> None:
    try:
        subprocess.run(["git", *args], check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise PullRequestError(f"git {args[0]} failed: {error}") from None


def open_pull_request(index_path: str, branch: str, title: str, write_index) -> str:
    """Writes the index on `branch`, pushes it and returns the pull request URL.

    `write_index` is called after switching to the branch, so a failure before
    that leaves the current checkout untouched.
    """
    api, repository, token = (_setting(n) for n in ("GITEA_API_URL", "GITEA_REPOSITORY", "GITEA_TOKEN"))
    _git("switch", "-c", branch)
    write_index()
    _git("add", "--", index_path)
    _git("commit", "-m", title, "--", index_path)
    _git("push", "-u", "origin", branch)
    body = json.dumps({"head": branch, "base": "main", "title": title, "body": title}).encode()
    request = urllib.request.Request(
        f"{api.rstrip('/')}/repos/{repository}/pulls",
        data=body,
        headers={"Authorization": f"token {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)["html_url"]
    except (urllib.error.URLError, OSError, ValueError, KeyError) as error:
        if isinstance(error, urllib.error.HTTPError):
            error.close()
        raise PullRequestError(f"opening the pull request failed: {error}") from None
