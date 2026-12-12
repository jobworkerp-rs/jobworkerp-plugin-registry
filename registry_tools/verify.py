"""Verifies a plugin release and builds the index entry for one version.

The index entry is derived from what was verified, never from what a pull
request claims, so CI can compare the two and refuse hand-written values.
"""

from __future__ import annotations

import io
import json
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from registry_tools import github as github_module
from registry_tools import jsonio, library, registry, rules
from registry_tools.errors import RegistryToolError

Attest = Callable[[str, str, str], None]
SMALL_FILE_BYTES = 1 << 20
SHA256SUM_LINE_RE = re.compile(r"([0-9a-f]{64}) [ *](.+)")


class VerificationError(RegistryToolError):
    pass


@dataclass(frozen=True)
class VerifiedRelease:
    runner_name: str
    entry: dict

    @property
    def version(self) -> str:
        return self.entry["version"]


def manifest_name(plugin_id: str) -> str:
    return f"jobworkerp-plugin.{plugin_id}.json"


def parse_sums(text: str) -> dict[str, str]:
    sums = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        found = SHA256SUM_LINE_RE.fullmatch(line)
        if found is None:
            raise VerificationError(f"SHA256SUMS has a malformed line: {line[:80]!r}")
        sums[found.group(2)] = found.group(1)
    return sums


@dataclass
class _Release:
    repo: str
    tag: str
    version: str
    repository: str
    github: github_module.GitHub
    attest: Attest
    workdir: Path
    names: set[str]

    def fetch(self, name: str, max_bytes: int) -> tuple[Path, str, int]:
        path = self.workdir / name
        digest, size = self.github.download(rules.asset_url(self.repository, self.version, name), path, max_bytes)
        return path, digest, size


def verify_release(
    repo: str,
    tag: str,
    plugin_id: str,
    *,
    github: github_module.GitHub | None = None,
    attest: Attest | None = None,
    expected_runner_name: str | None = None,
) -> VerifiedRelease:
    """Verifies the release and returns the index entry of its version, or raises VerificationError."""
    if not tag.startswith("v") or rules.parse_semver(tag[1:]) is None:
        raise VerificationError(f"tag {tag!r} must be v followed by MAJOR.MINOR.PATCH")
    try:
        # Downloads are removed on return; a library may be up to 1 GiB.
        with tempfile.TemporaryDirectory(prefix="verify-") as workdir:
            release = _Release(
                repo=repo,
                tag=tag,
                version=tag[1:],
                repository=rules.repository_url(repo),
                github=github or github_module.GitHub(),
                attest=attest or github_module.verify_attestation,
                workdir=Path(workdir),
                names=set(),
            )
            return _verify(release, plugin_id, expected_runner_name)
    except VerificationError:
        raise
    except RegistryToolError as error:
        raise VerificationError(str(error)) from None


def _verify(release: _Release, plugin_id: str, expected_runner_name: str | None) -> VerifiedRelease:
    info = release.github.release(release.repo, release.tag)
    if info.get("draft"):
        raise VerificationError(f"release {release.tag} is a draft")
    if info.get("prerelease"):
        raise VerificationError(f"release {release.tag} is a prerelease")
    release.names = {asset.get("name") for asset in info.get("assets", []) if isinstance(asset, dict)}

    manifest, sums = _load_manifest(release, plugin_id, expected_runner_name)
    # Refuse before downloading anything large.
    for variant in manifest["variants"]:
        if variant["asset"] not in release.names:
            raise VerificationError(f"release {release.tag} has no asset {variant['asset']}")
        if variant["asset"] not in sums:
            raise VerificationError(f"{variant['asset']} does not match SHA256SUMS (not listed)")
    variants = [_verify_variant(release, sums, variant) for variant in manifest["variants"]]
    return VerifiedRelease(
        manifest["runner_name"],
        {"version": release.version, "abi": manifest["abi"], "yanked": None, "variants": variants},
    )


def _load_manifest(release: _Release, plugin_id: str, expected_runner_name: str | None) -> tuple[dict, dict[str, str]]:
    manifest_file = manifest_name(plugin_id)
    for required in (manifest_file, "SHA256SUMS"):
        if required not in release.names:
            raise VerificationError(f"release {release.tag} has no {required}")
    sums_path, _, _ = release.fetch("SHA256SUMS", SMALL_FILE_BYTES)
    sums = parse_sums(sums_path.read_text(encoding="utf-8"))
    manifest_path, manifest_digest, _ = release.fetch(manifest_file, SMALL_FILE_BYTES)
    if sums.get(manifest_file) != manifest_digest:
        raise VerificationError(f"{manifest_file} does not match SHA256SUMS")
    try:
        manifest = jsonio.load(manifest_path)
    except json.JSONDecodeError as error:
        raise VerificationError(f"{manifest_file} is not JSON: {error}") from None
    errors = rules.manifest_errors(manifest)
    if errors:
        raise VerificationError(f"{manifest_file} breaks the rules: {errors}")
    if manifest["id"] != plugin_id:
        raise VerificationError(f"{manifest_file} is for {manifest['id']!r}")
    if manifest["version"] != release.version:
        raise VerificationError(f"{manifest_file} has version {manifest['version']}, but the tag is {release.tag}")
    if expected_runner_name is not None and manifest["runner_name"] != expected_runner_name:
        raise VerificationError(
            f"runner_name changed from {expected_runner_name!r} to {manifest['runner_name']!r}; it is fixed once published"
        )
    release.attest(str(manifest_path), release.repo, release.tag)
    return manifest, sums


def _verify_variant(release: _Release, sums: dict[str, str], variant: dict) -> dict:
    asset = variant["asset"]
    path, digest, size = release.fetch(asset, rules.MAX_ARTIFACT_BYTES)
    if sums[asset] != digest:
        raise VerificationError(f"{asset} does not match SHA256SUMS")
    release.attest(str(path), release.repo, release.tag)
    uncompressed_sha256, uncompressed_size, head = library.decompress_xz(path, rules.MAX_ARTIFACT_BYTES)
    path.unlink()
    if (uncompressed_sha256, uncompressed_size) != (variant["uncompressed_sha256"], variant["uncompressed_size"]):
        raise VerificationError(f"{asset}: the uncompressed SHA-256 or size differs from the manifest")
    problems = library.library_errors(io.BytesIO(head), variant["target"], variant.get("requires"))
    if problems:
        raise VerificationError(f"{asset}: {'; '.join(problems)}")
    return rules.variant_entry(
        {
            **variant,
            "url": rules.asset_url(release.repository, release.version, asset),
            "sha256": digest,
            "size": size,
            "uncompressed_sha256": uncompressed_sha256,
            "uncompressed_size": uncompressed_size,
        }
    )


def verify_added_versions(
    head: dict,
    added_versions: list[tuple[str, str]],
    *,
    github: github_module.GitHub | None = None,
    attest: Attest | None = None,
) -> list[str]:
    """Verifies each added version of `head` (already rule-checked) and compares it with its entry."""
    errors = []
    plugins = registry.by_key(head.get("plugins"), "id")
    for plugin_id, version in added_versions:
        plugin = plugins[plugin_id]
        entry = registry.by_key(plugin["versions"], "version")[version]
        try:
            verified = verify_release(
                rules.repo_name(plugin["repository"]),
                f"v{version}",
                plugin_id,
                github=github,
                attest=attest,
                expected_runner_name=plugin["runner_name"],
            )
        except VerificationError as error:
            errors.append(f"{plugin_id} {version}: {error}")
            continue
        errors += [f"{plugin_id} {version}: {e}" for e in registry.entry_errors(entry, verified.entry)]
    return errors
