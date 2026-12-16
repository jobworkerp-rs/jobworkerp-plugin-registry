"""Builders for test fixtures: tiny library headers, indexes and fake releases."""

from __future__ import annotations

import copy
import hashlib
import http.server
import json
import lzma
import struct
import tempfile
import threading
import unittest
from pathlib import Path

from registry_tools import github, rules

ET_DYN = 3
ET_EXEC = 2
EM_X86_64 = 62
EM_AARCH64 = 183
CPU_ARM64 = 0x0100000C
MH_DYLIB = 6
MH_EXECUTE = 2


def elf(machine: int = EM_X86_64, e_type: int = ET_DYN, *, elf_class: int = 2) -> bytes:
    ident = b"\x7fELF" + bytes([elf_class, 1, 1, 0]) + b"\x00" * 8
    return ident + struct.pack("<HH", e_type, machine) + b"\x00" * 44


def macho(
    cputype: int = CPU_ARM64,
    filetype: int = MH_DYLIB,
    *,
    build_minos: tuple[int, int, int] | None = (11, 0, 0),
    legacy_minos: tuple[int, int, int] | None = None,
) -> bytes:
    def pack(version: tuple[int, int, int]) -> int:
        return (version[0] << 16) | (version[1] << 8) | version[2]

    commands = b""
    if build_minos is not None:
        # LC_BUILD_VERSION: cmd, cmdsize, platform (macOS), minos, sdk, ntools
        commands += struct.pack("<IIIIII", 0x32, 24, 1, pack(build_minos), pack((15, 0, 0)), 0)
    if legacy_minos is not None:
        # LC_VERSION_MIN_MACOSX: cmd, cmdsize, version, sdk
        commands += struct.pack("<IIII", 0x24, 16, pack(legacy_minos), pack((15, 0, 0)))
    ncmds = (build_minos is not None) + (legacy_minos is not None)
    header = struct.pack("<IiiIIIII", 0xFEEDFACF, cputype, 0, filetype, ncmds, len(commands), 0, 0)
    return header + commands + b"\x00" * 64


def fat_macho() -> bytes:
    return struct.pack(">II", 0xCAFEBABE, 2) + b"\x00" * 64


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


REPOSITORY = "https://github.com/jobworkerp-rs/hello-runner"


def variant(version: str = "0.1.0", **overrides) -> dict:
    asset = overrides.get("asset", "hello_runner-x86_64-linux.so.xz")
    value = {
        "name": "cpu",
        "target": "x86_64-unknown-linux-gnu",
        "asset": asset,
        "url": rules.asset_url(REPOSITORY, version, asset),
        "compression": "xz",
        "sha256": "a" * 64,
        "size": 100,
        "file_name": "libhello_runner.so",
        "uncompressed_sha256": "b" * 64,
        "uncompressed_size": 200,
    }
    value.update(overrides)
    return value


def darwin_variant(version: str = "0.1.0", **overrides) -> dict:
    asset = "hello_runner-aarch64-darwin.dylib.xz"
    return variant(
        version,
        target="aarch64-apple-darwin",
        file_name="libhello_runner.dylib",
        asset=asset,
        url=rules.asset_url(REPOSITORY, version, asset),
        **overrides,
    )


def version_entry(version: str = "0.1.0", variants: list | None = None, **overrides) -> dict:
    value = {
        "version": version,
        "abi": {"major": 1, "minor": 1},
        "yanked": None,
        "variants": variants if variants is not None else [variant(version)],
    }
    value.update(overrides)
    return value


def plugin_variants(plugin_id: str = "hello", crate: str = "hello_runner", **overrides) -> dict:
    """A definition as a plugin repository keeps it: no version, no library paths."""
    value = {
        "id": plugin_id,
        "runner_name": f"{plugin_id.capitalize()}Plugin",
        "abi": {"major": 1, "minor": 1},
        "variants": [
            {
                "name": "cpu",
                "target": "x86_64-unknown-linux-gnu",
                "asset": f"{crate}-x86_64-linux.so.xz",
                "file_name": f"lib{crate}.so",
            }
        ],
    }
    value.update(overrides)
    return value


def plugin(**overrides) -> dict:
    value = {
        "id": "hello",
        "runner_name": "HelloPlugin",
        "description": "Says hello",
        "repository": REPOSITORY,
        "license": "MIT",
        "versions": [version_entry()],
    }
    value.update(overrides)
    return value


def index(*plugins) -> dict:
    return {"schema_version": 1, "plugins": [copy.deepcopy(p) for p in plugins]}


class FakeRelease:
    """Serves a GitHub-like release API, commit comparisons and download URLs from memory."""

    def __init__(self) -> None:
        self.releases: dict[tuple[str, str], dict] = {}
        self.files: dict[str, bytes] = {}
        # "<owner>/<repo>/compare/<base>...<head>" -> the comparison status
        self.comparisons: dict[str, str] = {}
        # (path, Authorization header) of each API request
        self.requests: list[tuple[str, str | None]] = []
        handler = self._handler()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        # A short poll keeps shutdown() from waiting half a second per test.
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def add_release(self, repo: str, tag: str, assets: dict[str, bytes], *, draft=False, prerelease=False) -> None:
        self.releases[(repo, tag)] = {
            "tag_name": tag,
            "draft": draft,
            "prerelease": prerelease,
            "assets": [{"name": name, "size": len(data)} for name, data in assets.items()],
        }
        for name, data in assets.items():
            self.files[f"/jobworkerp-rs/{repo}/releases/download/{tag}/{name}"] = data

    def _handler(self):
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                prefix = "/repos/jobworkerp-rs/"
                if self.path.startswith("/repos/"):
                    fake.requests.append((self.path, self.headers.get("Authorization")))
                if self.path.startswith("/repos/") and "/compare/" in self.path:
                    status = fake.comparisons.get(self.path[len("/repos/") :].split("?")[0])
                    if status is None:
                        self.send_error(404)
                        return
                    self._send(json.dumps({"status": status}).encode())
                    return
                if self.path.startswith(prefix) and "/releases/tags/" in self.path:
                    repo, tag = self.path[len(prefix) :].split("/releases/tags/")
                    body = fake.releases.get((repo, tag))
                    if body is None:
                        self.send_error(404)
                        return
                    self._send(json.dumps(body).encode())
                    return
                data = fake.files.get(self.path)
                if data is None:
                    self.send_error(404)
                    return
                self._send(data)

            def _send(self, data: bytes) -> None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


def release_assets(plugin_id: str, version: str, libraries: dict[str, tuple[dict, bytes]]) -> dict[str, bytes]:
    """Builds manifest, SHA256SUMS and xz assets for a fake release.

    `libraries` maps an asset name to (manifest variant fields, raw library bytes).
    """
    variants = []
    assets: dict[str, bytes] = {}
    for asset, (fields, raw) in libraries.items():
        compressed = lzma.compress(raw, format=lzma.FORMAT_XZ)
        assets[asset] = compressed
        entry = {
            "name": "cpu",
            "target": "x86_64-unknown-linux-gnu",
            "asset": asset,
            "compression": "xz",
            "file_name": "libhello_runner.so",
            "uncompressed_sha256": sha256(raw),
            "uncompressed_size": len(raw),
        }
        entry.update(fields)
        variants.append(entry)
    manifest = {
        "schema_version": 1,
        "id": plugin_id,
        "runner_name": "HelloPlugin",
        "version": version,
        "abi": {"major": 1, "minor": 1},
        "variants": variants,
    }
    manifest_name = rules.manifest_name(plugin_id)
    assets[manifest_name] = json.dumps(manifest).encode()
    sums = "".join(f"{sha256(data)}  {name}\n" for name, data in assets.items())
    assets["SHA256SUMS"] = sums.encode()
    return assets


def write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def manifest(plugin_id: str = "hello", version: str = "0.1.0") -> dict:
    assets = release_assets(plugin_id, version, {"hello_runner-x86_64-linux.so.xz": ({}, elf())})
    return json.loads(assets[rules.manifest_name(plugin_id)])


def temp_root(case: unittest.TestCase) -> Path:
    directory = tempfile.TemporaryDirectory()
    case.addCleanup(directory.cleanup)
    return Path(directory.name)


def fake_github(case: unittest.TestCase) -> tuple[FakeRelease, github.GitHub]:
    fake = FakeRelease()
    case.addCleanup(fake.close)
    return fake, github.GitHub(api_base=fake.base, download_base=fake.base, token=None)
