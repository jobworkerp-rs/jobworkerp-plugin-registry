"""The manifest action runs in plugin release jobs with write and signing
permissions and may import any part of registry_tools, so the whole package
stays within the standard library."""

import ast
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from tests import support

ROOT = Path(__file__).resolve().parent.parent
SOURCES = [*sorted((ROOT / "registry_tools").glob("*.py")), *sorted((ROOT / "scripts").iterdir()), ROOT / "actions/plugin-manifest/plugin_manifest.py"]


class StdlibOnlyTest(unittest.TestCase):
    def test_only_the_standard_library_and_registry_tools_are_imported(self):
        allowed = set(sys.stdlib_module_names) | {"registry_tools", "__future__"}
        for source in SOURCES:
            tree = ast.parse(source.read_text(), filename=str(source))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                for name in names:
                    with self.subTest(source=source.name, module=name):
                        self.assertIn(name.split(".")[0], allowed)

    def test_the_action_entry_point_runs_isolated(self):
        result = subprocess.run(
            [sys.executable, "-I", str(ROOT / "actions/plugin-manifest/plugin_manifest.py"), "--help"],
            capture_output=True,
            text=True,
            cwd="/",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--definition", result.stdout)

    def test_the_scripts_run_isolated(self):
        for script in ("check-registry", "verify-release", "add-release", "verify-pull-request"):
            with self.subTest(script=script):
                result = subprocess.run(
                    [sys.executable, "-I", str(ROOT / "scripts" / script), "--help"], capture_output=True, text=True, cwd="/"
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_root_files_cannot_shadow_the_standard_library(self):
        temp = support.temp_root(self)
        (temp / "registry_tools").symlink_to(ROOT / "registry_tools")
        (temp / "scripts").mkdir()
        (temp / "actions" / "plugin-manifest").mkdir(parents=True)
        (temp / "argparse.py").write_text('raise RuntimeError("shadowed stdlib")\n')

        entry_points = [
            "scripts/check-registry",
            "scripts/verify-release",
            "scripts/add-release",
            "actions/plugin-manifest/plugin_manifest.py",
        ]
        for rel in entry_points:
            copied = temp / rel
            shutil.copy2(ROOT / rel, copied)
            with self.subTest(entry_point=rel):
                result = subprocess.run(
                    [sys.executable, "-I", str(copied), "--help"],
                    capture_output=True,
                    text=True,
                    cwd=str(temp),
                )
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
