"""Builds the plugin manifest (jobworkerp-plugin.<id>.json) in a plugin release job.

It runs before compression, on the libraries the build jobs produced, and
records the uncompressed SHA-256 and size that the registry and the conductor
verify after downloading. The command line entry point lives here rather than
in cli so that the action, which runs with signing permissions, imports no
network code.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from registry_tools import jsonio, library, rules
from registry_tools.errors import RegistryToolError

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--definition", required=True, help="variant definition JSON")
    parser.add_argument("--output", required=True, help="where to write jobworkerp-plugin.<id>.json")
    args = parser.parse_args(argv)
    try:
        jsonio.dump(build_manifest(jsonio.load(args.definition)), args.output)
    except (OSError, json.JSONDecodeError, RegistryToolError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"wrote {args.output}")
    return 0
