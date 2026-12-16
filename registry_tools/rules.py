"""Value rules shared by the registry index and the plugin manifest.

Patterns are matched with ``re.fullmatch`` and spell digits as ``[0-9]``:
JSON Schema ``pattern`` lets a trailing newline through, and ``\\d`` accepts
non-ASCII digits, so both would let values pass that the conductor refuses.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple

from registry_tools.errors import RegistryToolError

MAX_ARTIFACT_BYTES = 1 << 30
MAX_YANKED_REASON = 512
MAX_DESCRIPTION = 1024
MAX_VERSION_LENGTH = 64
# jobworkerp's loader accepts libraries built for this macOS version or older
# without an explicit requirement.
JOBWORKERP_MACOS_DEPLOYMENT_TARGET = (11, 0)

ORGANIZATION = "jobworkerp-rs"
REGISTRY_REPO_NAME = "jobworkerp-plugin-registry"
GITHUB = "https://github.com"

ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
RUNNER_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,127}")
VARIANT_NAME_RE = re.compile(r"[a-z0-9][a-z0-9._+-]{0,63}")
REPO_NAME_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")
SEMVER_RE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
ASSET_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.xz")
FILE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}\.(so|dylib)")
SHA256_RE = re.compile(r"[0-9a-f]{64}")
COMPUTE_CAPABILITY_RE = re.compile(r"[0-9]+\.[0-9]+")
DOTTED_VERSION_RE = re.compile(r"[0-9]+(\.[0-9]+)*")
# The major version of a CUDA Toolkit, as in the sonames of its libraries (libcudart.so.13).
CUDA_RUNTIME_RE = re.compile(r"[1-9][0-9]*")
SPDX_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+-]*")


class Target(NamedTuple):
    format: str  # "elf" or "macho"
    arch: str
    extension: str


TARGETS = {
    "x86_64-unknown-linux-gnu": Target("elf", "x86_64", ".so"),
    "aarch64-unknown-linux-gnu": Target("elf", "aarch64", ".so"),
    "aarch64-apple-darwin": Target("macho", "aarch64", ".dylib"),
}

# The runner registers a plugin under `runner_name`, so it must not shadow a
# built-in runner. Source: enum RunnerType (values and reserved names) in
# jobworkerp-rs proto/protobuf/jobworkerp/data/common.proto.
BUILTIN_RUNNER_NAMES = frozenset(
    name.casefold()
    for name in (
        "PLUGIN",
        "COMMAND",
        "HTTP_REQUEST",
        "GRPC_UNARY",
        "DOCKER",
        "PYTHON_COMMAND",
        "MCP_SERVER",
        "FUNCTION_SET_SELECTOR",
        "LLM",
        "WORKFLOW",
        "GRPC",
        "SANDBOX",
        "SLACK_POST_MESSAGE",
        "LLM_CHAT",
        "LLM_COMPLETION",
        "INLINE_WORKFLOW",
        "REUSABLE_WORKFLOW",
        "CREATE_WORKFLOW",
    )
)

ACCELERATOR_KEYS = {"type", "min_compute_capability", "min_driver_version", "cuda_runtime"}
ACCELERATOR_TYPES = {"nvidia_cuda"}
REQUIRES_KEYS = {"min_macos", "x86_64_level"}
# x86-64 psABI microarchitecture levels a variant may require; v1 is the baseline
# every x86-64 CPU meets, so it is not a requirement.
X86_64_LEVELS = ("v2", "v3", "v4")
X86_64_LEVEL_TARGET = "x86_64-unknown-linux-gnu"
COMPRESSIONS = {"xz"}

# Key order of a variant as written to the index and the manifest; the index
# entry is compared with the verified one as a dict, so both are built here.
VARIANT_KEY_ORDER = (
    "name",
    "target",
    "accelerator",
    "requires",
    "asset",
    "url",
    "compression",
    "sha256",
    "size",
    "file_name",
    "uncompressed_sha256",
    "uncompressed_size",
)
OPTIONAL_VARIANT_KEYS = {"accelerator", "requires"}


class RuleError(RegistryToolError):
    pass


def matches(pattern: re.Pattern[str], value: Any) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def is_count(value: Any) -> bool:
    # bool is a subclass of int; a JSON true must not pass as 1.
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def parse_semver(value: Any) -> tuple[int, int, int] | None:
    if not isinstance(value, str) or len(value) > MAX_VERSION_LENGTH:
        return None
    found = SEMVER_RE.fullmatch(value)
    return None if found is None else (int(found.group(1)), int(found.group(2)), int(found.group(3)))


def parse_dotted(value: Any) -> tuple[int, ...] | None:
    if not matches(DOTTED_VERSION_RE, value):
        return None
    return tuple(int(part) for part in value.split("."))


def dotted_at_least(actual: tuple[int, ...], minimum: tuple[int, ...]) -> bool:
    width = max(len(actual), len(minimum))
    return actual + (0,) * (width - len(actual)) >= minimum + (0,) * (width - len(minimum))


def is_repo_name(name: Any) -> bool:
    return matches(REPO_NAME_RE, name) and not name.endswith(".git")


def check_repo_name(name: str) -> str:
    if not is_repo_name(name):
        raise RuleError(f"invalid repository name {name!r}")
    return name


def repository_url(repo: str) -> str:
    return f"{GITHUB}/{ORGANIZATION}/{check_repo_name(repo)}"


def repo_name(repository: Any) -> str | None:
    """The repository name of `https://github.com/jobworkerp-rs/<name>`, or None."""
    prefix = f"{GITHUB}/{ORGANIZATION}/"
    if not isinstance(repository, str) or not repository.startswith(prefix):
        return None
    name = repository[len(prefix) :]
    return name if is_repo_name(name) else None


def asset_url(repository: str, version: str, asset: str) -> str:
    return f"{repository}/releases/download/v{version}/{asset}"


def tag_version(tag: Any) -> str | None:
    """The version of a release tag (`v` + MAJOR.MINOR.PATCH), or None for any other tag."""
    if not isinstance(tag, str) or not tag.startswith("v") or parse_semver(tag[1:]) is None:
        return None
    return tag[1:]


def manifest_name(plugin_id: str) -> str:
    """The release file holding the manifest of the plugin `plugin_id`."""
    return f"jobworkerp-plugin.{plugin_id}.json"


def variant_key(variant: dict) -> tuple[Any, Any]:
    return (variant.get("target"), variant.get("name"))


def variant_entry(fields: dict) -> dict:
    """Orders a variant's fields and drops empty optional requirements."""
    return {
        key: fields[key]
        for key in VARIANT_KEY_ORDER
        if key in fields and (key not in OPTIONAL_VARIANT_KEYS or fields[key])
    }


def _is_spdx_identifier(token: str | None) -> bool:
    return token is not None and token not in ("AND", "OR", "WITH") and matches(SPDX_ID_RE, token)


def is_spdx_expression(value: Any) -> bool:
    """Checks the SPDX license expression syntax (identifiers with AND, OR, WITH and parentheses)."""
    if not isinstance(value, str):
        return False
    tokens = re.findall(r"\(|\)|[^\s()]+", value)
    position = 0

    def take() -> str | None:
        nonlocal position
        token = tokens[position] if position < len(tokens) else None
        position += 1
        return token

    def peek() -> str | None:
        return tokens[position] if position < len(tokens) else None

    def simple() -> bool:
        token = take()
        if token == "(":
            return expression() and take() == ")"
        if not _is_spdx_identifier(token):
            return False
        if peek() == "WITH":
            take()
            return _is_spdx_identifier(take())
        return True

    def expression() -> bool:
        if not simple():
            return False
        while peek() in ("AND", "OR"):
            take()
            if not simple():
                return False
        return True

    return expression() and position == len(tokens)


def accelerator_errors(accelerator: Any) -> list[str]:
    if not isinstance(accelerator, dict):
        return ["accelerator must be an object"]
    errors = []
    unknown = set(accelerator) - ACCELERATOR_KEYS
    if unknown:
        errors.append(f"accelerator has unknown keys: {sorted(unknown)}")
    accelerator_type = accelerator.get("type")
    if not isinstance(accelerator_type, str) or accelerator_type not in ACCELERATOR_TYPES:
        errors.append(f"accelerator.type must be one of {sorted(ACCELERATOR_TYPES)}")
    if "min_compute_capability" in accelerator and not matches(
        COMPUTE_CAPABILITY_RE, accelerator["min_compute_capability"]
    ):
        errors.append("accelerator.min_compute_capability must look like 8.9")
    if "min_driver_version" in accelerator and not matches(DOTTED_VERSION_RE, accelerator["min_driver_version"]):
        errors.append("accelerator.min_driver_version must be dotted numbers")
    if "cuda_runtime" in accelerator and not matches(CUDA_RUNTIME_RE, accelerator["cuda_runtime"]):
        errors.append("accelerator.cuda_runtime must be a CUDA major version such as 13")
    return errors


def requires_errors(requires: Any) -> list[str]:
    if not isinstance(requires, dict):
        return ["requires must be an object"]
    errors = []
    unknown = set(requires) - REQUIRES_KEYS
    if unknown:
        errors.append(f"requires has unknown keys: {sorted(unknown)}")
    if "min_macos" in requires and not matches(DOTTED_VERSION_RE, requires["min_macos"]):
        errors.append("requires.min_macos must be dotted numbers")
    if "x86_64_level" in requires and requires["x86_64_level"] not in X86_64_LEVELS:
        errors.append(f"requires.x86_64_level must be one of {list(X86_64_LEVELS)}")
    return errors


def abi_errors(abi: Any) -> list[str]:
    if not isinstance(abi, dict) or not is_count(abi.get("major")) or not is_count(abi.get("minor")):
        return ["abi must have non-negative integers major and minor"]
    return []


def yanked_errors(yanked: Any) -> list[str]:
    if yanked is None:
        return []
    if not isinstance(yanked, str) or not 1 <= len(yanked) <= MAX_YANKED_REASON:
        return [f"yanked must be null or a reason of 1 to {MAX_YANKED_REASON} characters"]
    return []


def requirement_errors(variant: dict) -> list[str]:
    """Checks `accelerator` and `requires` where present (an empty or null value is malformed too)."""
    errors = []
    if "accelerator" in variant:
        errors += accelerator_errors(variant["accelerator"])
    if "requires" in variant:
        requires = variant["requires"]
        errors += requires_errors(requires)
        # The level names an x86-64 instruction set; on another target it means nothing.
        if isinstance(requires, dict) and "x86_64_level" in requires and variant.get("target") != X86_64_LEVEL_TARGET:
            errors.append(f"requires.x86_64_level is only for {X86_64_LEVEL_TARGET}")
    return errors


def variant_errors(variant: Any, *, in_manifest: bool) -> list[str]:
    """Rules for one variant; the manifest lacks url, sha256 and size."""
    if not isinstance(variant, dict):
        return ["variant must be an object"]
    errors = []
    if not matches(VARIANT_NAME_RE, variant.get("name")):
        errors.append("name does not match the variant name rule")
    target = variant.get("target")
    target_ok = isinstance(target, str) and target in TARGETS
    if not target_ok:
        errors.append(f"target must be one of {sorted(TARGETS)}")
    errors += requirement_errors(variant)
    if not matches(ASSET_RE, variant.get("asset")):
        errors.append("asset does not match the asset rule")
    compression = variant.get("compression")
    if not isinstance(compression, str) or compression not in COMPRESSIONS:
        errors.append("compression must be xz")
    file_name = variant.get("file_name")
    if not matches(FILE_NAME_RE, file_name):
        errors.append("file_name does not match the file name rule")
    elif target_ok and not file_name.endswith(TARGETS[target].extension):
        errors.append(f"file_name must end with {TARGETS[target].extension} for {target}")
    sizes = ("uncompressed_size",) if in_manifest else ("size", "uncompressed_size")
    for key in sizes:
        value = variant.get(key)
        if not is_count(value) or not 1 <= value <= MAX_ARTIFACT_BYTES:
            errors.append(f"{key} must be between 1 and {MAX_ARTIFACT_BYTES}")
    hashes = ("uncompressed_sha256",) if in_manifest else ("sha256", "uncompressed_sha256")
    for key in hashes:
        if not matches(SHA256_RE, variant.get(key)):
            errors.append(f"{key} must be 64 lowercase hex digits")
    return errors


def identity_errors(entry: dict) -> list[str]:
    """Rules for `id` and `runner_name`, shared by the index and the manifest."""
    errors = []
    if not matches(ID_RE, entry.get("id")):
        errors.append("id does not match the id rule")
    runner_name = entry.get("runner_name")
    if not matches(RUNNER_NAME_RE, runner_name) or "___" in runner_name:
        errors.append("runner_name does not match the runner name rule")
    elif runner_name.casefold() in BUILTIN_RUNNER_NAMES:
        errors.append(f"runner_name {runner_name!r} collides with a built-in runner")
    return errors


def release_errors(entry: dict, *, in_manifest: bool, repository: str | None = None) -> list[str]:
    """Rules for version, abi and variants, shared by an index version and a manifest.

    With `repository`, each variant's url must equal the one built from it.
    """
    errors = []
    version = entry.get("version")
    if parse_semver(version) is None:
        errors.append("version must be MAJOR.MINOR.PATCH (64 characters at most)")
    errors += abi_errors(entry.get("abi"))
    variants = entry.get("variants")
    if not isinstance(variants, list) or not variants:
        return errors + ["variants must be a non-empty list"]
    seen = set()
    for index, variant in enumerate(variants):
        errors += [f"variants[{index}]: {e}" for e in variant_errors(variant, in_manifest=in_manifest)]
        if not isinstance(variant, dict):
            continue
        key = variant_key(variant)
        if isinstance(key[0], str) and isinstance(key[1], str):
            if key in seen:
                errors.append(f"variants[{index}]: duplicate name {key[1]!r} for target {key[0]!r}")
            seen.add(key)
        if repository is not None and isinstance(version, str) and isinstance(variant.get("asset"), str):
            expected = asset_url(repository, version, variant["asset"])
            if variant.get("url") != expected:
                errors.append(f"variants[{index}]: url must be {expected}")
    return errors


def version_errors(entry: Any, repository: str | None) -> list[str]:
    if not isinstance(entry, dict):
        return ["version entry must be an object"]
    return release_errors(entry, in_manifest=False, repository=repository) + yanked_errors(entry.get("yanked"))


def plugin_errors(plugin: Any) -> list[str]:
    """Rules for one plugin entry and its versions (CI rules)."""
    if not isinstance(plugin, dict):
        return ["plugin entry must be an object"]
    errors = identity_errors(plugin)
    description = plugin.get("description")
    if not isinstance(description, str) or not 1 <= len(description) <= MAX_DESCRIPTION:
        errors.append(f"description must be 1 to {MAX_DESCRIPTION} characters")
    repository = plugin.get("repository")
    repository_ok = repo_name(repository) is not None
    if not repository_ok:
        errors.append(f"repository must be {GITHUB}/{ORGANIZATION}/<name>")
    if not is_spdx_expression(plugin.get("license")):
        errors.append("license must be an SPDX license expression")
    versions = plugin.get("versions")
    if not isinstance(versions, list) or not versions:
        return errors + ["versions must be a non-empty list"]
    parsed = []
    for index, entry in enumerate(versions):
        errors += [f"versions[{index}]: {e}" for e in version_errors(entry, repository if repository_ok else None)]
        if isinstance(entry, dict):
            parsed.append(parse_semver(entry.get("version")))
    if all(parsed) and any(older >= newer for newer, older in zip(parsed, parsed[1:])):
        errors.append("versions must be in descending SemVer order without duplicates")
    return errors


def _is_schema_v1(document: Any) -> bool:
    if not isinstance(document, dict):
        return False
    version = document.get("schema_version")
    # Reject bool (True == 1) and float (1.0 == 1) as well as other values.
    return type(version) is int and version == 1


def index_errors(index: Any) -> list[str]:
    """All CI rules over the whole index, including uniqueness across plugins."""
    if not _is_schema_v1(index):
        return ["schema_version must be 1"]
    plugins = index.get("plugins")
    if not isinstance(plugins, list):
        return ["plugins must be a list"]
    errors = []
    for position, plugin in enumerate(plugins):
        errors += [f"plugins[{position}]: {e}" for e in plugin_errors(plugin)]
    return errors + uniqueness_errors(plugins, [f"plugins[{position}]" for position in range(len(plugins))])


def uniqueness_errors(entries: list, labels: list[str]) -> list[str]:
    """`id` and `runner_name` unique among the entries, ignoring case; shared by
    the index (its plugins) and the manifests of one release. `labels` names
    each entry in the errors."""
    errors = []
    seen: dict[str, dict[str, int]] = {"id": {}, "runner_name": {}}
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        for key, values in seen.items():
            value = entry.get(key)
            if isinstance(value, str):
                folded = value.casefold()
                if folded in values:
                    errors.append(f"{labels[position]}: {key} {value!r} duplicates {labels[values[folded]]}")
                values.setdefault(folded, position)
    return errors


def manifest_errors(manifest: Any) -> list[str]:
    """Rules for a plugin manifest (jobworkerp-plugin.<id>.json)."""
    if not _is_schema_v1(manifest):
        return ["schema_version must be 1"]
    return identity_errors(manifest) + release_errors(manifest, in_manifest=True)
