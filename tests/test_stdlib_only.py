"""The actions run in plugin release jobs, the manifest action with write and
signing permissions, and may import any part of registry_tools, so the whole
package stays within the standard library."""

import ast
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from tests import support

ROOT = Path(__file__).resolve().parent.parent
ACTION_ENTRY_POINTS = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "actions").glob("*/*.py"))
SOURCES = [*sorted((ROOT / "registry_tools").glob("*.py")), *sorted((ROOT / "scripts").iterdir()), *(ROOT / p for p in ACTION_ENTRY_POINTS)]


def imports_of(module: str) -> set[str]:
    """The modules `module` of registry_tools imports, directly or through other registry_tools modules."""
    seen: set[str] = set()
    pending = [module]
    while pending:
        current = pending.pop()
        source = ROOT / (current.replace(".", "/") + ".py")
        for node in ast.walk(ast.parse(source.read_text(), filename=str(source))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                # `from registry_tools import x` imports the module registry_tools.x.
                names = [f"{node.module}.{a.name}" for a in node.names] if node.module == "registry_tools" else [node.module]
            else:
                continue
            for name in names:
                if name not in seen:
                    seen.add(name)
                    if name.startswith("registry_tools.") and (ROOT / (name.replace(".", "/") + ".py")).is_file():
                        pending.append(name)
    return seen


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

    def test_the_manifest_action_imports_no_network_code(self):
        """The manifest action runs with write and signing permissions."""
        network = {"urllib", "http", "socket", "ssl", "registry_tools.github", "registry_tools.pull_request"}
        imported = imports_of("registry_tools.manifest")
        self.assertEqual(sorted(m for m in imported if m in network or m.split(".")[0] in network), [])
        self.assertIn("registry_tools.release_definition", imported)

    def test_every_python_action_has_its_entry_point_checked(self):
        self.assertEqual(
            ACTION_ENTRY_POINTS,
            [
                "actions/check-pinned-actions/check_pinned_actions.py",
                "actions/check-plugin-abi/check_plugin_abi.py",
                "actions/plugin-manifest/plugin_manifest.py",
            ],
        )

    def test_the_action_entry_points_run_isolated(self):
        for entry_point in ACTION_ENTRY_POINTS:
            with self.subTest(entry_point=entry_point):
                result = subprocess.run(
                    [sys.executable, "-I", str(ROOT / entry_point), "--help"],
                    capture_output=True,
                    text=True,
                    cwd="/",
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage:", result.stdout)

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
        for entry_point in ACTION_ENTRY_POINTS:
            (temp / entry_point).parent.mkdir(parents=True, exist_ok=True)
        (temp / "argparse.py").write_text('raise RuntimeError("shadowed stdlib")\n')

        entry_points = ["scripts/check-registry", "scripts/verify-release", "scripts/add-release", *ACTION_ENTRY_POINTS]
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
