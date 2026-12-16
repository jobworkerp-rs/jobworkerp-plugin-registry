import contextlib
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from registry_tools import abi
from registry_tools.abi import AbiError
from tests import support

VTABLE = "pub const PLUGIN_V2_ABI_MAJOR: u16 = 1;\npub const PLUGIN_V2_ABI_MINOR: u16 = 1;\n"


class ReadAbiTest(unittest.TestCase):
    def test_the_constants_are_read(self):
        self.assertEqual(abi.read_abi(VTABLE), {"major": 1, "minor": 1})
        self.assertEqual(
            abi.read_abi("pub const PLUGIN_V2_ABI_MAJOR: u16 = 0;\npub const PLUGIN_V2_ABI_MINOR: u16 = 65535;\n"),
            {"major": 0, "minor": 65535},
        )

    def test_missing_or_repeated_constants_are_refused(self):
        for text in ("", "pub const PLUGIN_V2_ABI_MAJOR: u16 = 1;\n", VTABLE + "pub const PLUGIN_V2_ABI_MINOR: u16 = 2;\n",
                     "pub const PLUGIN_V2_ABI_MAJOR: u32 = 1;\npub const PLUGIN_V2_ABI_MINOR: u16 = 1;\n"):
            with self.subTest(text=text), self.assertRaises(AbiError):
                abi.read_abi(text)


class DeclaredAbiTest(unittest.TestCase):
    def test_a_valid_abi_is_returned(self):
        self.assertEqual(abi.declared_abi({"abi": {"major": 1, "minor": 2}}), {"major": 1, "minor": 2})

    def test_malformed_values_are_refused(self):
        for value in (None, [], {"major": 1}, {"major": 1, "minor": 1, "patch": 0}, {"major": -1, "minor": 0},
                      {"major": True, "minor": 0}, {"major": "1", "minor": 0}):
            with self.subTest(value=value), self.assertRaisesRegex(AbiError, "abi"):
                abi.declared_abi({"abi": value})


class AbiSourceTest(unittest.TestCase):
    def test_the_unique_abi_package_is_selected(self):
        metadata = {"packages": [
            {"name": "other", "manifest_path": "/crates/other/Cargo.toml"},
            {"name": "jobworkerp-plugin-abi", "manifest_path": "/crates/abi/Cargo.toml"},
        ]}
        self.assertEqual(abi.abi_source(metadata), Path("/crates/abi/src/vtable.rs"))

    def test_zero_or_several_abi_packages_are_refused(self):
        one = {"name": "jobworkerp-plugin-abi", "manifest_path": "/a/Cargo.toml"}
        for packages in ([], [one, {**one, "manifest_path": "/b/Cargo.toml"}]):
            with self.subTest(count=len(packages)), self.assertRaisesRegex(AbiError, "found"):
                abi.abi_source({"packages": packages})


class MainTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)
        crate = self.root / "abi"
        (crate / "src").mkdir(parents=True)
        (crate / "src" / "vtable.rs").write_text(VTABLE)
        self.metadata = {"packages": [{"name": "jobworkerp-plugin-abi", "manifest_path": str(crate / "Cargo.toml")}]}

    def definition(self, name: str, minor: int) -> str:
        path = self.root / f"{name}.json"
        path.write_text(json.dumps({"id": name, "abi": {"major": 1, "minor": minor}}))
        return str(path)

    def run_main(self, *patterns):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(abi, "locked_metadata", return_value=self.metadata) as locked:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = abi.main(["--definitions", *patterns, "--manifest-dir", str(self.root)])
        self.locked = locked
        return code, out.getvalue(), err.getvalue()

    def test_matching_definitions_pass(self):
        code, out, err = self.run_main(self.definition("hello", 1), self.definition("bye", 1))
        self.assertEqual(code, 0, err)
        self.assertIn("1.1", out)
        self.locked.assert_called_once_with(str(self.root))

    def test_any_mismatch_fails_and_names_the_definition(self):
        code, _, err = self.run_main(self.definition("hello", 1), self.definition("bye", 2))
        self.assertEqual(code, 1)
        self.assertIn("bye.json", err)
        self.assertNotIn("hello.json", err)

    def test_a_definition_that_is_not_an_object_fails(self):
        path = self.root / "array.json"
        path.write_text("[]")
        code, _, err = self.run_main(str(path))
        self.assertEqual(code, 1)
        self.assertIn("not a JSON object", err)
        # A broken definition fails before cargo resolves the workspace.
        self.locked.assert_not_called()

    def test_locked_metadata_runs_cargo_locked(self):
        completed = mock.Mock(returncode=0, stdout=json.dumps(self.metadata), stderr="")
        with mock.patch.object(abi.subprocess, "run", return_value=completed) as run:
            self.assertEqual(abi.locked_metadata("/work"), self.metadata)
        command = run.call_args.args[0]
        self.assertEqual(command[:2], ["cargo", "metadata"])
        self.assertIn("--locked", command)
        self.assertEqual(run.call_args.kwargs["cwd"], "/work")

    def test_a_failing_cargo_is_an_abi_error(self):
        completed = mock.Mock(returncode=101, stdout="", stderr="error: the lock file needs to be updated")
        with mock.patch.object(abi.subprocess, "run", return_value=completed):
            with self.assertRaisesRegex(AbiError, "lock file"):
                abi.locked_metadata("/work")


if __name__ == "__main__":
    unittest.main()
