"""Reads the plugin variant definitions a plugin repository keeps for its releases.

A plugin repository keeps one definition per plugin (id, runner_name, abi and
variants). The release version comes from the tag and the library paths from
where the release job puts the build artifacts, so neither is written in the
definition; `fill` adds them to make the input of the manifest builder.
"""

from __future__ import annotations

import glob
import json
from pathlib import Path

from registry_tools import jsonio, rules
from registry_tools.errors import RegistryToolError

RELEASE_TIME_KEYS = ("version", "path")
COMPRESSED_SUFFIX = ".xz"


class DefinitionError(RegistryToolError):
    pass


def release_version(tag: str) -> str:
    """The version of a release tag: `v` + MAJOR.MINOR.PATCH, nothing else."""
    version = rules.tag_version(tag)
    if version is None:
        raise DefinitionError(f"release tag {tag!r} is not vMAJOR.MINOR.PATCH")
    return version


def expand(patterns: list[str]) -> list[Path]:
    """The files the patterns name, sorted and each once.

    A pattern that names nothing is refused: a renamed directory would
    otherwise silently drop the plugins it held from the release.
    """
    if not patterns:
        raise DefinitionError("no definition file was given")
    # Path drops `./` and repeated slashes, so one file written two ways is listed once.
    found: set[Path] = set()
    for pattern in patterns:
        matches = [Path(m) for m in glob.glob(pattern) if Path(m).is_file()]
        if not matches:
            raise DefinitionError(f"{pattern} matches nothing")
        found.update(matches)
    return sorted(found)


def load(path: Path) -> dict:
    try:
        definition = jsonio.load(path)
    except (OSError, json.JSONDecodeError) as error:
        raise DefinitionError(f"{path}: {error}") from None
    if not isinstance(definition, dict):
        raise DefinitionError(f"{path}: not a JSON object")
    return definition


def load_all(values: list[str]) -> list[tuple[Path, dict]]:
    """The definitions the values name, each value holding paths or glob patterns
    separated by whitespace (an action passes them as one input)."""
    return [(path, load(path)) for path in expand([p for value in values for p in value.split()])]


def fill(definition: object, version: str, dist: str) -> dict:
    """A copy of `definition` with the release version and each variant's library path."""
    if not isinstance(definition, dict):
        raise DefinitionError("the definition must be a JSON object")
    variants = definition.get("variants")
    if not isinstance(variants, list) or not variants:
        raise DefinitionError("variants must be a non-empty list")
    # A value written in the definition would be silently replaced, so it is refused instead.
    present = [key for key in RELEASE_TIME_KEYS if key in definition]
    present += [
        f"variants[{i}].{key}"
        for i, v in enumerate(variants)
        if isinstance(v, dict)
        for key in RELEASE_TIME_KEYS
        if key in v
    ]
    if present:
        raise DefinitionError(f"filled in at release time, remove from the definition: {present}")
    dist = dist.rstrip("/")
    filled = []
    for i, variant in enumerate(variants):
        if not isinstance(variant, dict):
            raise DefinitionError(f"variants[{i}] must be an object")
        asset = variant.get("asset")
        library = asset.removesuffix(COMPRESSED_SUFFIX) if isinstance(asset, str) else ""
        if not library or library == asset:
            raise DefinitionError(f"variants[{i}].asset must end with {COMPRESSED_SUFFIX}, got {asset!r}")
        filled.append({**variant, "path": f"{dist}/{library}"})
    return {**definition, "version": version, "variants": filled}
