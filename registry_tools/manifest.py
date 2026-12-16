"""Builds the plugin manifest (jobworkerp-plugin.<id>.json) in a plugin release job.

It runs before compression, on the libraries the build jobs produced, and
records the uncompressed SHA-256 and size that the registry and the conductor
verify after downloading. The command line entry point lives here rather than
in cli so that the action, which runs with signing permissions, imports no
network code.

Two ways to call it:

- `--definition FILE --output FILE`: one complete definition, version and
  library paths included.
- `--definitions PATTERN... --tag vX.Y.Z --dist DIR --output-dir DIR`: the
  definitions a plugin repository keeps (see registry_tools.release_definition),
  one manifest per plugin of the release.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from registry_tools import jsonio, library, release_definition, rules
from registry_tools.errors import RegistryToolError, fail

DEFINITION_KEYS = {"id", "runner_name", "version", "abi", "variants"}
VARIANT_KEYS = {"name", "target", "accelerator", "requires", "asset", "file_name", "path"}


class ManifestError(RegistryToolError):
    pass


def _build_variant(index: int, variant: object) -> dict:
    if not isinstance(variant, dict):
        raise ManifestError(f"variants[{index}] must be an object")
    unknown = set(variant) - VARIANT_KEYS
    if unknown:
        raise ManifestError(f"variants[{index}] has unknown keys: {sorted(unknown)}")
    path = Path(str(variant.get("path", "")))
    if not path.is_file():
        raise ManifestError(f"variants[{index}]: library {path} does not exist")
    target = variant.get("target")
    if isinstance(target, str) and target in rules.TARGETS:
        problems = library.file_library_errors(path, target, variant.get("requires"))
        if problems:
            raise ManifestError(f"variants[{index}] ({path.name}): {'; '.join(problems)}")
    # variant_entry drops empty requirements, so malformed ones must be refused first.
    problems = rules.requirement_errors(variant)
    if problems:
        raise ManifestError(f"variants[{index}]: {'; '.join(problems)}")
    digest, size = library.hash_file(path)
    return rules.variant_entry(
        {**variant, "compression": "xz", "uncompressed_sha256": digest, "uncompressed_size": size}
    )


def build_manifest(definition: object) -> dict:
    if not isinstance(definition, dict):
        raise ManifestError("the definition must be a JSON object")
    unknown = set(definition) - DEFINITION_KEYS
    if unknown:
        raise ManifestError(f"the definition has unknown keys: {sorted(unknown)}")
    variants = definition.get("variants")
    if not isinstance(variants, list) or not variants:
        raise ManifestError("the definition needs a non-empty variants list")
    result = {
        "schema_version": 1,
        "id": definition.get("id"),
        "runner_name": definition.get("runner_name"),
        "version": definition.get("version"),
        "abi": definition.get("abi"),
        "variants": [_build_variant(i, v) for i, v in enumerate(variants)],
    }
    errors = rules.manifest_errors(result)
    if errors:
        raise ManifestError(f"the manifest breaks the rules: {errors}")
    return result


def build_release_manifests(patterns: list[str], tag: str, dist: str) -> list[dict]:
    """The manifests of all definitions, built before anything is written."""
    version = release_definition.release_version(tag)
    definitions = release_definition.load_all(patterns)
    manifests = []
    for path, definition in definitions:
        try:
            manifests.append(build_manifest(release_definition.fill(definition, version, dist)))
        except RegistryToolError as error:
            raise ManifestError(f"{path}: {error}") from None
    # The index refuses these too, but only after the release is published under its tag.
    duplicates = rules.uniqueness_errors(manifests, [str(path) for path, _ in definitions])
    if duplicates:
        raise ManifestError("; ".join(duplicates))
    return manifests


def _non_empty(value: str) -> str:
    # An action passes an input left out as an empty string, which as a path
    # would mean the working directory.
    if not value:
        raise argparse.ArgumentTypeError("must not be empty")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--definition", type=_non_empty, help="one complete variant definition JSON")
    mode.add_argument(
        "--definitions",
        nargs="+",
        help="definition files or glob patterns without version and paths; each value may hold several, separated by whitespace",
    )
    parser.add_argument("--output", type=_non_empty, help="with --definition: where to write jobworkerp-plugin.<id>.json")
    parser.add_argument("--tag", type=_non_empty, help="with --definitions: the release tag, vMAJOR.MINOR.PATCH")
    parser.add_argument("--dist", type=_non_empty, help="with --definitions: the directory of the uncompressed libraries")
    parser.add_argument(
        "--output-dir", type=_non_empty, help="with --definitions: where to write the manifests; created when missing"
    )
    args = parser.parse_args(argv)
    release_options = {"--tag": args.tag, "--dist": args.dist, "--output-dir": args.output_dir}
    if args.definition is not None:
        if args.output is None:
            parser.error("--definition needs --output")
        if any(v is not None for v in release_options.values()):
            parser.error(f"{', '.join(release_options)} go with --definitions")
    else:
        missing = [name for name, value in release_options.items() if value is None]
        if missing:
            parser.error(f"--definitions needs {', '.join(missing)}")
        if args.output is not None:
            parser.error("--output goes with --definition; use --output-dir")
    try:
        if args.definition is not None:
            jsonio.dump(build_manifest(jsonio.load(args.definition)), args.output)
            written = [args.output]
        else:
            manifests = build_release_manifests(args.definitions, args.tag, args.dist)
            # Created only once every manifest is built, so a failure leaves nothing behind.
            output_dir = Path(args.output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            written = []
            for result in manifests:
                output = output_dir / rules.manifest_name(result["id"])
                jsonio.dump(result, output)
                written.append(str(output))
    except (OSError, json.JSONDecodeError, RegistryToolError) as error:
        return fail(error)
    for output in written:
        print(f"wrote {output}")
    return 0
