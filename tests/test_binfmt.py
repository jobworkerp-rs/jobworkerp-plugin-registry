import io
import unittest

from registry_tools import binfmt
from tests import support


def inspect(data: bytes) -> binfmt.BinaryInfo:
    return binfmt.inspect_stream(io.BytesIO(data))


class BinaryFormatTest(unittest.TestCase):
    def test_elf_shared_objects_report_their_architecture(self):
        self.assertEqual(inspect(support.elf(support.EM_X86_64)), binfmt.BinaryInfo("elf", "x86_64"))
        self.assertEqual(inspect(support.elf(support.EM_AARCH64)), binfmt.BinaryInfo("elf", "aarch64"))

    def test_elf_executables_and_32_bit_files_are_refused(self):
        with self.assertRaisesRegex(binfmt.BinaryFormatError, "ET_DYN"):
            inspect(support.elf(e_type=support.ET_EXEC))
        with self.assertRaisesRegex(binfmt.BinaryFormatError, "64-bit"):
            inspect(support.elf(elf_class=1))
        with self.assertRaisesRegex(binfmt.BinaryFormatError, "machine"):
            inspect(support.elf(machine=3))

    def test_mach_o_dylibs_report_the_minimum_macos(self):
        info = inspect(support.macho(build_minos=(14, 0, 0)))
        self.assertEqual(info, binfmt.BinaryInfo("macho", "aarch64", (14, 0, 0)))
        legacy = inspect(support.macho(build_minos=None, legacy_minos=(11, 2, 0)))
        self.assertEqual(legacy.min_macos, (11, 2, 0))
        self.assertIsNone(inspect(support.macho(build_minos=None)).min_macos)

    def test_universal_and_non_dylib_mach_o_files_are_refused(self):
        with self.assertRaisesRegex(binfmt.BinaryFormatError, "universal"):
            inspect(support.fat_macho())
        with self.assertRaisesRegex(binfmt.BinaryFormatError, "MH_DYLIB"):
            inspect(support.macho(filetype=support.MH_EXECUTE))

    def test_other_files_and_truncated_headers_are_refused(self):
        for data in (b"", b"#!/bin/sh\n", b"\x7fELF", support.macho()[:40]):
            with self.subTest(data=data[:8]):
                with self.assertRaises(binfmt.BinaryFormatError):
                    inspect(data[:40] if data else data)


if __name__ == "__main__":
    unittest.main()
