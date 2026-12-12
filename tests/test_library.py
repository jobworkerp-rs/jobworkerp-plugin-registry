import lzma
import os
import shutil
import subprocess
import unittest

from registry_tools import library
from tests import support


class DecompressTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)

    def decompress(self, data: bytes, max_bytes: int = 1 << 20):
        digest, size, head = library.decompress_xz(support.write(self.root / "in.xz", data), max_bytes)
        self.assertLessEqual(len(head), library.HEADER_BYTES)
        return digest, size

    def test_a_single_stream(self):
        raw = b"plugin" * 1000
        self.assertEqual(self.decompress(lzma.compress(raw)), (support.sha256(raw), len(raw)))

    def test_concatenated_streams_and_padding(self):
        first, second = b"a" * 5000, b"b" * 7000
        data = lzma.compress(first) + b"\x00" * 4 + lzma.compress(second) + b"\x00" * 4
        self.assertEqual(self.decompress(data), (support.sha256(first + second), len(first + second)))
        spanning = lzma.compress(first) + b"\x00" * (library.CHUNK + 4) + lzma.compress(second)
        self.assertEqual(self.decompress(spanning), (support.sha256(first + second), len(first + second)))

    def test_leading_zeros_and_unaligned_padding_are_refused(self):
        stream = lzma.compress(b"payload")
        for bad in (
            b"\x00" + stream,
            b"\x00" * 4 + stream,
            b"\x00",
            b"\x00" * 4,
            stream + b"\x00",
            stream + b"\x00" * 2,
            stream + b"\x00" * 3,
            stream + b"\x00" + stream,
            stream + b"\x00" * 2 + stream,
            stream + b"\x00" * 3 + stream,
            stream + b"\x00" * (library.CHUNK + 1),
            stream + b"\x00" * (library.CHUNK + 2) + stream,
        ):
            with self.subTest(size=len(bad)), self.assertRaises(library.LibraryError):
                self.decompress(bad)

    def test_many_small_streams(self):
        raw = bytes(range(256)) * 2000
        filters = [{"id": lzma.FILTER_LZMA2, "preset": 6, "dict_size": 1 << 16}]
        # Python's encoder writes one block; a block-split file is built by
        # concatenating streams, which the reader handles the same way.
        data = b"".join(lzma.compress(raw[i : i + 65536], filters=filters) for i in range(0, len(raw), 65536))
        self.assertEqual(self.decompress(data), (support.sha256(raw), len(raw)))

    @unittest.skipUnless(shutil.which("xz") or os.environ.get("REGISTRY_REQUIRE_TOOLS"), "xz is not installed")
    def test_blocks_written_by_the_xz_command(self):
        raw = os.urandom(1 << 18)
        data = subprocess.run(
            ["xz", "-9", "--block-size=64KiB", "-T1", "-c"], input=raw, capture_output=True, check=True
        ).stdout
        self.assertEqual(self.decompress(data), (support.sha256(raw), len(raw)))

    def test_only_the_header_is_kept(self):
        raw = support.elf() + b"\x00" * (library.HEADER_BYTES + 10)
        _, size, head = library.decompress_xz(support.write(self.root / "big.xz", lzma.compress(raw)), 1 << 30)
        self.assertEqual(size, len(raw))
        self.assertEqual(head, raw[: library.HEADER_BYTES])

    def test_output_over_the_limit_is_refused(self):
        with self.assertRaisesRegex(library.LibraryError, "more than"):
            self.decompress(lzma.compress(b"\x00" * 100_000), max_bytes=10_000)

    def test_truncated_corrupt_and_empty_files_are_refused(self):
        data = lzma.compress(b"x" * 10_000)
        with self.assertRaisesRegex(library.LibraryError, "truncated"):
            self.decompress(data[:-10])
        with self.assertRaisesRegex(library.LibraryError, "not a valid xz"):
            self.decompress(b"not xz at all")
        with self.assertRaisesRegex(library.LibraryError, "empty"):
            self.decompress(b"")


class LibraryRequirementsTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)

    def errors(self, data, target, requires=None):
        return library.file_library_errors(support.write(self.root / "lib", data), target, requires)

    def test_matching_libraries_pass(self):
        self.assertEqual(self.errors(support.elf(), "x86_64-unknown-linux-gnu"), [])
        self.assertEqual(self.errors(support.elf(support.EM_AARCH64), "aarch64-unknown-linux-gnu"), [])
        self.assertEqual(self.errors(support.macho(build_minos=(11, 0, 0)), "aarch64-apple-darwin"), [])
        self.assertEqual(
            self.errors(support.macho(build_minos=(14, 0, 0)), "aarch64-apple-darwin", {"min_macos": "14.0"}), []
        )

    def test_a_newer_macos_needs_a_declared_requirement(self):
        self.assertTrue(self.errors(support.macho(build_minos=(11, 0, 1)), "aarch64-apple-darwin"))
        self.assertTrue(self.errors(support.macho(build_minos=(11, 0, 1)), "aarch64-apple-darwin", {"min_macos": "11.0"}))
        self.assertEqual(self.errors(support.macho(build_minos=(11, 0, 1)), "aarch64-apple-darwin", {"min_macos": "11.0.1"}), [])
        self.assertTrue(self.errors(support.macho(build_minos=(14, 0, 0)), "aarch64-apple-darwin"))
        self.assertTrue(self.errors(support.macho(build_minos=(14, 2, 0)), "aarch64-apple-darwin", {"min_macos": "14.1"}))
        self.assertTrue(self.errors(support.macho(build_minos=(14, 0, 0)), "aarch64-apple-darwin", "14.0"))

    def test_wrong_format_or_architecture(self):
        self.assertTrue(self.errors(support.macho(), "x86_64-unknown-linux-gnu"))
        self.assertTrue(self.errors(support.elf(), "aarch64-unknown-linux-gnu"))


if __name__ == "__main__":
    unittest.main()
