"""Reads, compares and edits the registry index.

Entries are pinned once published: removing them, or changing anything but
the yank reason and the plugin's description and license, would let a
reviewed release be swapped for another one in two quiet steps.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from registry_tools import rules
from registry_tools.errors import RegistryToolError
from registry_tools.jsonio import dump, load  # noqa: F401  (re-exported for callers)

if TYPE_CHECKING:
    from registry_tools.verify import VerifiedRelease

INDEX_PATH = "registry/v1/index.json"
EMPTY_INDEX = {"schema_version": 1, "plugins": []}
FIXED_PLUGIN_KEYS = ("runner_name", "repository")
MUTABLE_VERSION_KEYS = ("yanked",)
# A pull request runs its own checks, so one that changes entries must not
# also change the tooling that checks them.
TOOLING_PREFIXES = ("scripts/", "registry_tools/", "schema/", "actions/", ".gitea/", "tests/", "requirements-ci.txt")
_MISSING = object()


class RegistryError(RegistryToolError):
    pass


@dataclass
class Changes:
    errors: list[str] = field(default_factory=list)
    added_versions: list[tuple[str, str]] = field(default_factory=list)


def by_key(items: Any, key: str) -> dict[str, dict]:
    """Maps the string `key` of each dict in `items` to the dict (the last one wins)."""
    if not isinstance(items, list):
        return {}
    return {item[key]: item for item in items if isinstance(item, dict) and isinstance(item.get(key), str)}


def plugins_of(index: Any) -> dict[str, dict]:
    return by_key(index.get("plugins") if isinstance(index, dict) else None, "id")


def _without(entry: dict, keys: tuple[str, ...]) -> dict:
    return {k: v for k, v in entry.items() if k not in keys}


def changes(base: Any, head: Any) -> Changes:
    result = Changes()
    base_plugins = plugins_of(base)
    for plugin_id in base_plugins.keys() - plugins_of(head).keys():
        result.errors.append(f"removed plugin {plugin_id!r}; plugins are never removed")
    for plugin_id, plugin in plugins_of(head).items():
        new_versions = by_key(plugin.get("versions"), "version")
        old = base_plugins.get(plugin_id)
        if old is None:
            result.added_versions += [(plugin_id, version) for version in new_versions]
            continue
        for key in FIXED_PLUGIN_KEYS:
            if plugin.get(key) != old.get(key):
                result.errors.append(f"{plugin_id}: changed {key}; it is fixed once published")
        old_versions = by_key(old.get("versions"), "version")
        for version in old_versions.keys() - new_versions.keys():
            result.errors.append(f"{plugin_id}: removed version {version}; yank it instead")
        for version, entry in new_versions.items():
            previous = old_versions.get(version)
            if previous is None:
                result.added_versions.append((plugin_id, version))
            elif _without(entry, MUTABLE_VERSION_KEYS) != _without(previous, MUTABLE_VERSION_KEYS):
                result.errors.append(f"{plugin_id}: changed version {version}; only yanked may change")
    return result


def path_errors(changed_files: list[str], *, entries_changed: bool) -> list[str]:
    """Refuses entry changes together with tooling changes.

    A pull request that leaves the entries alone may touch both, such as the
    one that adds the empty index together with the tools.
    """
    tooling = [f for f in changed_files if f.startswith(TOOLING_PREFIXES)]
    if entries_changed and tooling:
        return [f"registry entries and the tooling that checks them must change in separate pull requests (tooling: {tooling})"]
    return []


def entry_errors(entry: dict, verified: dict) -> list[str]:
    """Compares a rule-checked index version entry with the values verified from its release."""
    excluded = ("variants", *MUTABLE_VERSION_KEYS)
    errors = []
    if _without(entry, excluded) != _without(verified, excluded):
        errors.append("version fields (abi) differ from the release")
    listed = {rules.variant_key(v): v for v in entry["variants"]}
    released = {rules.variant_key(v): v for v in verified["variants"]}
    for key in listed.keys() - released.keys():
        errors.append(f"variant {key} is not in the release manifest")
    for key in released.keys() - listed.keys():
        errors.append(f"variant {key} of the release manifest is missing from the index")
    for key in listed.keys() & released.keys():
        ours, theirs = listed[key], released[key]
        different = sorted(k for k in ours.keys() | theirs.keys() if ours.get(k, _MISSING) != theirs.get(k, _MISSING))
        if different:
            errors.append(f"variant {key} differs from the release in {different}")
    return errors


def add_entry(
    index: dict, repo: str, plugin_id: str, verified: VerifiedRelease, *, description: str | None = None, license: str | None = None
) -> dict:
    """Returns a copy of `index` with the verified version added first."""
    index = copy.deepcopy(index)
    plugin = plugins_of(index).get(plugin_id)
    if plugin is None:
        if not description or not license:
            raise RegistryError("a new plugin needs --description and --license")
        index["plugins"].append(
            {
                "id": plugin_id,
                "runner_name": verified.runner_name,
                "description": description,
                "repository": rules.repository_url(repo),
                "license": license,
                "versions": [verified.entry],
            }
        )
    else:
        if plugin.get("repository") != rules.repository_url(repo):
            raise RegistryError(f"{plugin_id} is listed from {plugin.get('repository')}")
        newest = plugin["versions"][0]["version"]
        if rules.parse_semver(verified.version) <= rules.parse_semver(newest):
            raise RegistryError(f"{verified.version} is not newer than {newest}")
        plugin["versions"].insert(0, verified.entry)
    errors = rules.index_errors(index)
    if errors:
        raise RegistryError(f"the updated index breaks the rules: {errors}")
    return index
