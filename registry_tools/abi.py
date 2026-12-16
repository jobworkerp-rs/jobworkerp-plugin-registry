"""Checks that the ABI version in a plugin's definitions is the one it is built with.

The declared version goes into the manifest of every release, where jobworkerp
and the conductor read it before loading the library; a stale value would only
surface as a load failure on the user's machine. The built version is read from
the jobworkerp-plugin-abi crate that Cargo.lock pins.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from registry_tools import release_definition, rules
from registry_tools.errors import RegistryToolError, fail

ABI_PACKAGE = "jobworkerp-plugin-abi"
# Relative to the crate's manifest directory.
ABI_SOURCE = Path("src") / "vtable.rs"
ABI_CONSTANTS = {"major": "PLUGIN_V2_ABI_MAJOR", "minor": "PLUGIN_V2_ABI_MINOR"}


class AbiError(RegistryToolError):
    pass


def locked_metadata(manifest_dir: str) -> dict:
    """`cargo metadata` of the workspace in `manifest_dir`, with Cargo.lock as it is."""
    try:
        completed = subprocess.run(
            ["cargo", "metadata", "--format-version", "1", "--locked"],
            cwd=manifest_dir,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as error:
        raise AbiError(f"cargo metadata failed: {error}") from None
    if completed.returncode != 0:
        raise AbiError(f"cargo metadata failed: {completed.stderr.strip()[-500:]}")
    try:
        return json.loads(completed.stdout)
    except ValueError as error:
        raise AbiError(f"cargo metadata printed no JSON: {error}") from None


def abi_source(metadata: dict) -> Path:
    """vtable.rs of the jobworkerp-plugin-abi package in the locked graph."""
    packages = [p for p in metadata.get("packages", []) if p.get("name") == ABI_PACKAGE]
    # Two versions in one graph would leave it open which one the plugin
    # exports its entry points with.
    if len(packages) != 1:
        raise AbiError(f"expected one {ABI_PACKAGE} package in the locked graph, found {len(packages)}")
    return Path(packages[0]["manifest_path"]).parent / ABI_SOURCE


def read_abi(text: str) -> dict:
    abi = {}
    for key, constant in ABI_CONSTANTS.items():
        values = re.findall(rf"^pub const {constant}: u16 = (\d+);", text, re.MULTILINE)
        if len(values) != 1:
            raise AbiError(f"expected one `pub const {constant}: u16 = N;`, found {len(values)}")
        abi[key] = int(values[0])
    return abi


def declared_abi(definition: dict) -> dict:
    abi = definition.get("abi")
    # Beyond the index rule, extra keys are refused: they would hint at a
    # version part the manifest cannot carry.
    if rules.abi_errors(abi) or set(abi) != set(ABI_CONSTANTS):
        raise AbiError(f'abi must be {{"major": N, "minor": N}}, got {abi!r}')
    return abi


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--definitions",
        nargs="+",
        required=True,
        help="definition files or glob patterns; each value may hold several, separated by whitespace",
    )
    parser.add_argument("--manifest-dir", default=".", help="the Cargo workspace of the plugin")
    args = parser.parse_args(argv)
    try:
        declared = {}
        for path, definition in release_definition.load_all(args.definitions):
            try:
                declared[path] = declared_abi(definition)
            except AbiError as error:
                raise AbiError(f"{path}: {error}") from None
        source = abi_source(locked_metadata(args.manifest_dir))
        try:
            built = read_abi(source.read_text(encoding="utf-8"))
        except OSError as error:
            raise AbiError(f"cannot read {source}: {error}") from None
    except RegistryToolError as error:
        return fail(error)
    mismatched = {path: abi for path, abi in declared.items() if abi != built}
    for path, abi in mismatched.items():
        print(f"error: {path} declares abi {abi}, but the locked {ABI_PACKAGE} ({source}) is {built}", file=sys.stderr)
    if mismatched:
        return 1
    print(f"plugin ABI {built['major']}.{built['minor']} matches {len(declared)} definitions ({source})")
    return 0
