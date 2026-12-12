"""Hashing, xz decompression and checks of plugin libraries."""

from __future__ import annotations

import hashlib
import io
import lzma
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, BinaryIO

from registry_tools import binfmt, rules
from registry_tools.errors import RegistryToolError

CHUNK = 1 << 16
# xz -9 needs about 65 MiB to decompress; anything far beyond is not a plugin.
XZ_MEMORY_LIMIT = 256 << 20
# Enough of a library's start for binfmt: the header and its load commands.
HEADER_BYTES = 4096 + binfmt.MAX_LOAD_COMMANDS_BYTES


class LibraryError(RegistryToolError):
    pass


def read_chunks(stream: BinaryIO) -> Iterator[bytes]:
    while chunk := stream.read(CHUNK):
        yield chunk


def copy_hashed(
    chunks: Iterable[bytes],
    *,
    max_bytes: int,
    too_large: str,
    out: BinaryIO | None = None,
    keep_head: int = 0,
) -> tuple[str, int, bytes]:
    """Hashes and counts `chunks`, optionally writing them to `out`.

    Returns the SHA-256, the size and the first `keep_head` bytes; raises
    LibraryError with `too_large` as soon as the size exceeds `max_bytes`.
    """
    digest = hashlib.sha256()
    size = 0
    head = bytearray()
    for chunk in chunks:
        size += len(chunk)
        if size > max_bytes:
            raise LibraryError(too_large)
        digest.update(chunk)
        if len(head) < keep_head:
            head += chunk[: keep_head - len(head)]
        if out is not None:
            out.write(chunk)
    return digest.hexdigest(), size, bytes(head)


def hash_file(path: Path) -> tuple[str, int]:
    with open(path, "rb") as stream:
        digest, size, _ = copy_hashed(read_chunks(stream), max_bytes=rules.MAX_ARTIFACT_BYTES, too_large=f"{path.name} is too large")
    return digest, size


def _xz_chunks(stream: BinaryIO, name: str) -> Iterator[bytes]:
    """Decompresses every xz stream; 4-byte-aligned zero padding may separate or trail streams."""
    pending = b""
    streams = 0
    while True:
        if streams == 0:
            pending = stream.read(CHUNK)
            if not pending:
                raise LibraryError(f"{name} is empty")
            # The xz format forbids zero padding before the first stream.
            if pending.startswith(b"\x00"):
                raise LibraryError(f"{name} is not a valid xz file")
        else:
            padding = 0
            while True:
                stripped = pending.lstrip(b"\x00")
                padding += len(pending) - len(stripped)
                pending = stripped
                if pending:
                    break
                chunk = stream.read(CHUNK)
                if not chunk:
                    if padding % 4 != 0:
                        raise LibraryError(f"{name} has invalid xz stream padding")
                    return
                pending = chunk
            if padding % 4 != 0:
                raise LibraryError(f"{name} has invalid xz stream padding")
        decompressor = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=XZ_MEMORY_LIMIT)
        streams += 1
        while not decompressor.eof:
            if not pending and decompressor.needs_input:
                pending = stream.read(CHUNK)
                if not pending:
                    raise LibraryError(f"{name} is a truncated xz file")
            yield decompressor.decompress(pending, max_length=CHUNK)
            pending = b""
        pending = decompressor.unused_data


def decompress_xz(source: Path, max_bytes: int) -> tuple[str, int, bytes]:
    """Returns the SHA-256, size and header bytes of the decompressed `source`.

    Only the header is kept: the checks need nothing else, and a library may
    be up to 1 GiB.
    """
    try:
        with open(source, "rb") as stream:
            return copy_hashed(
                _xz_chunks(stream, source.name),
                max_bytes=max_bytes,
                too_large=f"{source.name} decompresses to more than {max_bytes} bytes",
                keep_head=HEADER_BYTES,
            )
    except lzma.LZMAError as error:
        raise LibraryError(f"{source.name} is not a valid xz file: {error}") from None


def library_errors(head: BinaryIO, target: str, requires: Any) -> list[str]:
    """Checks the library whose start is readable from `head` against its variant."""
    expected = rules.TARGETS[target]
    try:
        info = binfmt.inspect_stream(head)
    except binfmt.BinaryFormatError as error:
        return [str(error)]
    errors = []
    if (info.format, info.arch) != (expected.format, expected.arch):
        errors.append(f"the library is {info.format} {info.arch}, but {target} needs {expected.format} {expected.arch}")
    if info.format == "macho":
        if info.min_macos is None:
            errors.append("the Mach-O library records no minimum macOS version")
        elif not rules.dotted_at_least(rules.JOBWORKERP_MACOS_DEPLOYMENT_TARGET, info.min_macos):
            declared = rules.parse_dotted(requires.get("min_macos") if isinstance(requires, dict) else None)
            if declared is None or not rules.dotted_at_least(declared, info.min_macos):
                needed = ".".join(str(part) for part in info.min_macos)
                errors.append(f"the library needs macOS {needed}; requires.min_macos must be at least that")
    return errors


def file_library_errors(path: Path, target: str, requires: Any) -> list[str]:
    with open(path, "rb") as stream:
        return library_errors(io.BytesIO(stream.read(HEADER_BYTES)), target, requires)
