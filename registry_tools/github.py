"""Reads releases of plugin repositories on GitHub.

The API and download bases can be replaced through the environment so that
tests can serve a fake release from a local server.
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from registry_tools import library
from registry_tools.errors import RegistryToolError
from registry_tools.rules import GITHUB, ORGANIZATION, check_repo_name

TIMEOUT_SECONDS = 60


class GitHubError(RegistryToolError):
    pass


@dataclass
class GitHub:
    api_base: str = field(default_factory=lambda: os.environ.get("REGISTRY_GITHUB_API", "https://api.github.com"))
    download_base: str = field(default_factory=lambda: os.environ.get("REGISTRY_GITHUB_DOWNLOAD", GITHUB))
    token: str | None = field(default_factory=lambda: os.environ.get("GH_TOKEN") or None)

    def _api(self, path: str, what: str) -> dict:
        request = urllib.request.Request(f"{self.api_base}{path}", headers={"Accept": "application/vnd.github+json"})
        # The token only goes to the API, never to download hosts.
        if self.token:
            request.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            error.close()
            raise GitHubError(f"cannot read {what}: HTTP {error.code}") from None
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise GitHubError(f"cannot read {what}: {error}") from None

    def release(self, repo: str, tag: str) -> dict:
        return self._api(f"/repos/{ORGANIZATION}/{check_repo_name(repo)}/releases/tags/{tag}", f"release {tag} of {repo}")

    def compare_status(self, repo: str, base: str, head: str) -> str:
        """How `head` relates to `base` in the repository `repo`: ahead, identical, behind or diverged."""
        # Only the status is read; one commit per page keeps the response small.
        path = f"/repos/{ORGANIZATION}/{check_repo_name(repo)}/compare/{base}...{head}?per_page=1"
        body = self._api(path, f"the comparison of {base} with {head}")
        status = body.get("status") if isinstance(body, dict) else None
        if not isinstance(status, str):
            raise GitHubError(f"the comparison of {base} with {head} has no status")
        return status

    def download(self, url: str, destination: Path, max_bytes: int) -> tuple[str, int]:
        """Downloads `url` (an https://github.com/... URL) and returns its SHA-256 and size."""
        if not url.startswith(GITHUB + "/"):
            raise GitHubError("only github.com release assets are downloaded")
        actual = self.download_base + url[len(GITHUB) :]
        try:
            with urllib.request.urlopen(actual, timeout=TIMEOUT_SECONDS) as response, open(destination, "xb") as out:
                digest, size, _ = library.copy_hashed(
                    library.read_chunks(response),
                    max_bytes=max_bytes,
                    too_large=f"{destination.name} is larger than {max_bytes} bytes",
                    out=out,
                )
        except urllib.error.HTTPError as error:
            error.close()
            raise GitHubError(f"cannot download {destination.name}: HTTP {error.code}") from None
        except (urllib.error.URLError, OSError) as error:
            raise GitHubError(f"cannot download {destination.name}: {error}") from None
        return digest, size


def attestation_command(path: str, repo: str, tag: str) -> list[str]:
    repo = check_repo_name(repo)
    return [
        "gh",
        "attestation",
        "verify",
        path,
        "--repo",
        f"{ORGANIZATION}/{repo}",
        # Pinning the signer workflow and the tag refuses attestations made by
        # any other workflow of the same repository.
        "--signer-workflow",
        f"{ORGANIZATION}/{repo}/.github/workflows/release.yml",
        "--source-ref",
        f"refs/tags/{tag}",
        "--deny-self-hosted-runners",
    ]


def verify_attestation(path: str, repo: str, tag: str) -> None:
    command = attestation_command(path, repo, tag)
    try:
        completed = subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        raise GitHubError("gh is not installed; it is needed to verify build provenance") from None
    if completed.returncode != 0:
        raise GitHubError(f"attestation of {Path(path).name} failed: {completed.stderr.strip()[-500:]}")
