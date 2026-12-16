"""The check-plugin-exports action, run on real shared libraries built with cc.

The action is a shell script so that it also runs on build runners without
Python (the self-hosted CUDA runners). Only the Linux path can be built here;
the macOS path differs in the nm options and the leading underscore.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "actions/check-plugin-exports/check-plugin-exports.sh"
TOOLS_PRESENT = bool(shutil.which("cc") and shutil.which("nm"))


V2 = ("load_multi_method_plugin_v2", "free_multi_method_plugin_v2")
# Library name -> the symbols it exports; built once for the whole class.
LIBRARIES = {
    "good": V2,
    "also_good": (*V2, "helper"),
    "legacy_load_plugin": (*V2, "load_plugin"),
    "legacy_load_multi_method_plugin": (*V2, "load_multi_method_plugin"),
    "none": ("helper",),
    "half": ("load_multi_method_plugin_v2",),
}


@unittest.skipUnless(TOOLS_PRESENT or os.environ.get("REGISTRY_REQUIRE_TOOLS"), "cc and nm are not installed")
class CheckPluginExportsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.libraries = {}
        for name, symbols in LIBRARIES.items():
            source = cls.root / f"{name}.c"
            source.write_text("".join(f"void {symbol}(void) {{}}\n" for symbol in symbols))
            output = cls.root / f"lib{name}.so"
            subprocess.run(["cc", "-shared", "-fPIC", "-o", str(output), str(source)], check=True)
            cls.libraries[name] = str(output)

    def run_script(self, *names: str) -> subprocess.CompletedProcess:
        files = [self.libraries.get(name, name) for name in names]
        return subprocess.run(["bash", str(SCRIPT), *files], capture_output=True, text=True, check=False)

    def test_a_v2_only_library_passes(self):
        result = self.run_script("good", "also_good")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_legacy_entry_points_fail(self):
        for symbol in ("load_plugin", "load_multi_method_plugin"):
            with self.subTest(symbol=symbol):
                result = self.run_script(f"legacy_{symbol}")
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"legacy entry point {symbol}", result.stdout + result.stderr)

    def test_a_library_without_the_v2_entry_points_fails(self):
        for name in ("none", "half"):
            with self.subTest(name=name):
                result = self.run_script(name)
                self.assertEqual(result.returncode, 1)
                self.assertIn("does not export", result.stdout + result.stderr)

    def test_one_bad_library_among_several_fails(self):
        result = self.run_script("good", "legacy_load_plugin")
        self.assertEqual(result.returncode, 1)
        self.assertIn("liblegacy_load_plugin.so", result.stdout + result.stderr)
        self.assertNotIn("libgood.so does not", result.stdout + result.stderr)

    def test_unreadable_or_missing_files_fail(self):
        text = self.root / "not-a-library.so"
        text.write_text("hello")
        for files in ((str(text),), (str(self.root / "missing.so"),), ()):
            with self.subTest(files=files):
                self.assertEqual(self.run_script(*files).returncode, 1)


if __name__ == "__main__":
    unittest.main()
