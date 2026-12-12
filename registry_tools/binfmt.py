"""Reads the headers of plugin libraries without loading them.

Only what the jobworkerp loader also insists on is checked: a 64-bit
little-endian shared object (ELF ET_DYN) or a single-architecture Mach-O
dylib, for the architecture of the target. Universal Mach-O files are refused
because jobworkerp refuses them too.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import BinaryIO

from registry_tools.errors import RegistryToolError

ELF_MAGIC = b"\x7fELF"
ELF_CLASS_64 = 2
ELF_DATA_LSB = 1
ET_DYN = 3
ELF_MACHINES = {62: "x86_64", 183: "aarch64"}

MH_MAGIC_64 = 0xFEEDFACF
FAT_MAGICS = {0xCAFEBABE, 0xCAFEBABF}
MH_DYLIB = 6
MACHO_CPUS = {0x01000007: "x86_64", 0x0100000C: "aarch64"}
LC_VERSION_MIN_MACOSX = 0x24
LC_BUILD_VERSION = 0x32
PLATFORM_MACOS = 1
# Load commands of real dylibs are a few KiB; refuse absurd sizes instead of
# reading an attacker-chosen amount.
MAX_LOAD_COMMANDS_BYTES = 1 << 20


class BinaryFormatError(RegistryToolError):
    pass


@dataclass(frozen=True)
class BinaryInfo:
    format: str  # "elf" or "macho"
    arch: str
    # macOS minimum version from the load commands (Mach-O only).
    min_macos: tuple[int, int, int] | None = None


def _unpack_version(packed: int) -> tuple[int, int, int]:
    # Mach-O packs X.Y.Z as xxxx.yy.zz nibbles.
    return (packed >> 16, (packed >> 8) & 0xFF, packed & 0xFF)


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise BinaryFormatError("the file is truncated")
    return data


def _inspect_elf(head: bytes) -> BinaryInfo:
    if len(head) < 20:
        raise BinaryFormatError("the ELF header is truncated")
    if head[4] != ELF_CLASS_64 or head[5] != ELF_DATA_LSB:
        raise BinaryFormatError("only 64-bit little-endian ELF files are accepted")
    e_type, e_machine = struct.unpack_from("<HH", head, 16)
    if e_type != ET_DYN:
        raise BinaryFormatError("the ELF file is not a shared object (ET_DYN)")
    arch = ELF_MACHINES.get(e_machine)
    if arch is None:
        raise BinaryFormatError(f"unsupported ELF machine {e_machine}")
    return BinaryInfo("elf", arch)


def _inspect_macho(stream: BinaryIO, head: bytes) -> BinaryInfo:
    if len(head) < 32:
        raise BinaryFormatError("the Mach-O header is truncated")
    _, cputype, _, filetype, ncmds, sizeofcmds = struct.unpack_from("<IIIIII", head, 0)
    arch = MACHO_CPUS.get(cputype)
    if arch is None:
        raise BinaryFormatError(f"unsupported Mach-O CPU type {cputype:#x}")
    if filetype != MH_DYLIB:
        raise BinaryFormatError("the Mach-O file is not a dylib (MH_DYLIB)")
    if sizeofcmds > MAX_LOAD_COMMANDS_BYTES:
        raise BinaryFormatError("the Mach-O load commands are too large")
    available = head[32 : 32 + sizeofcmds]
    commands = available + _read_exact(stream, sizeofcmds - len(available))
    offset = 0
    min_macos = None
    for _ in range(ncmds):
        if offset + 8 > len(commands):
            raise BinaryFormatError("the Mach-O load commands are truncated")
        cmd, cmdsize = struct.unpack_from("<II", commands, offset)
        if cmdsize < 8 or offset + cmdsize > len(commands):
            raise BinaryFormatError("a Mach-O load command has an invalid size")
        if cmd == LC_BUILD_VERSION and cmdsize >= 16:
            platform, minos = struct.unpack_from("<II", commands, offset + 8)
            if platform == PLATFORM_MACOS:
                min_macos = _unpack_version(minos)
        elif cmd == LC_VERSION_MIN_MACOSX and cmdsize >= 12 and min_macos is None:
            (version,) = struct.unpack_from("<I", commands, offset + 8)
            min_macos = _unpack_version(version)
        offset += cmdsize
    return BinaryInfo("macho", arch, min_macos)


def inspect_stream(stream: BinaryIO) -> BinaryInfo:
    head = stream.read(4096)
    if head.startswith(ELF_MAGIC):
        return _inspect_elf(head)
    if len(head) >= 4:
        (big,) = struct.unpack_from(">I", head, 0)
        if big in FAT_MAGICS:
            raise BinaryFormatError("universal (fat) Mach-O files are not accepted")
        (little,) = struct.unpack_from("<I", head, 0)
        if little == MH_MAGIC_64:
            return _inspect_macho(stream, head)
    raise BinaryFormatError("the file is neither a 64-bit ELF nor a 64-bit Mach-O library")


def inspect_file(path: str) -> BinaryInfo:
    with open(path, "rb") as stream:
        return inspect_stream(stream)
