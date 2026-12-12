import contextlib
import io
import json
import os
import unittest

from registry_tools import manifest, rules
from tests import support


class BuildManifestTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)
        self.linux = support.write(self.root / "libhello_runner.so", support.elf())
        self.darwin = support.write(self.root / "libhello_runner.dylib", support.macho(build_minos=(14, 0, 0)))

    def definition(self, **variant_overrides):
        linux = {
            "name": "cpu",
            "target": "x86_64-unknown-linux-gnu",
            "asset": "hello_runner-x86_64-linux.so.xz",
            "file_name": "libhello_runner.so",
            "path": str(self.linux),
        }
        linux.update(variant_overrides)
        return {
            "id": "hello",
            "runner_name": "HelloPlugin",
            "version": "0.1.0",
            "abi": {"major": 1, "minor": 1},
            "variants": [
                linux,
                {
                    "name": "metal",
                    "target": "aarch64-apple-darwin",
                    "requires": {"min_macos": "14.0"},
                    "asset": "hello_runner-aarch64-darwin.dylib.xz",
                    "file_name": "libhello_runner.dylib",
                    "path": str(self.darwin),
                },
            ],
        }

    def test_the_manifest_carries_the_uncompressed_values(self):
        result = manifest.build_manifest(self.definition())
        self.assertEqual(rules.manifest_errors(result), [])
        self.assertEqual(result["schema_version"], 1)
        linux, darwin = result["variants"]
        self.assertEqual(linux["uncompressed_sha256"], support.sha256(self.linux.read_bytes()))
        self.assertEqual(linux["uncompressed_size"], self.linux.stat().st_size)
        self.assertEqual(linux["compression"], "xz")
        self.assertNotIn("path", linux)
        self.assertEqual(darwin["requires"], {"min_macos": "14.0"})

    def test_libraries_that_do_not_fit_are_refused(self):
        wrong = support.write(self.root / "wrong.so", support.elf(support.EM_AARCH64))
        with self.assertRaisesRegex(manifest.ManifestError, "aarch64"):
            manifest.build_manifest(self.definition(path=str(wrong)))
        executable = support.write(self.root / "exe.so", support.elf(e_type=support.ET_EXEC))
        with self.assertRaisesRegex(manifest.ManifestError, "ET_DYN"):
            manifest.build_manifest(self.definition(path=str(executable)))

    def test_a_missing_macos_requirement_is_refused(self):
        definition = self.definition()
        definition["variants"][1]["requires"] = {}
        with self.assertRaisesRegex(manifest.ManifestError, "min_macos"):
            manifest.build_manifest(definition)
        definition = self.definition()
        definition["variants"][1]["requires"] = "14.0"
        with self.assertRaisesRegex(manifest.ManifestError, "min_macos"):
            manifest.build_manifest(definition)
        patch_darwin = support.write(self.root / "libpatch.dylib", support.macho(build_minos=(11, 0, 1)))
        definition = self.definition()
        definition["variants"][1]["path"] = str(patch_darwin)
        definition["variants"][1].pop("requires")
        with self.assertRaisesRegex(manifest.ManifestError, "11.0.1"):
            manifest.build_manifest(definition)

    def test_unhashable_target_is_refused(self):
        with self.assertRaisesRegex(manifest.ManifestError, "target"):
            manifest.build_manifest(self.definition(target=[]))

    def test_values_breaking_the_rules_are_refused(self):
        with self.assertRaisesRegex(manifest.ManifestError, "file_name"):
            manifest.build_manifest(self.definition(file_name="libhello_runner.dylib"))
        definition = self.definition()
        definition["version"] = "v0.1.0"
        with self.assertRaisesRegex(manifest.ManifestError, "version"):
            manifest.build_manifest(definition)

    def test_invalid_requirement_values_are_refused_not_dropped(self):
        for key, value in (("accelerator", {}), ("accelerator", None), ("requires", None), ("requires", []), ("accelerator", {"type": "nvidia_cuda", "x": 1})):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(manifest.ManifestError, key):
                manifest.build_manifest(self.definition(**{key: value}))

    def test_an_empty_requires_is_left_out(self):
        result = manifest.build_manifest(self.definition(requires={}))
        self.assertNotIn("requires", result["variants"][0])

    def test_unknown_definition_keys_are_refused(self):
        with self.assertRaisesRegex(manifest.ManifestError, "unknown"):
            manifest.build_manifest(self.definition(sha256="a" * 64))

    def test_the_command_line_writes_the_file(self):
        definition_path = self.root / "plugin.json"
        definition_path.write_text(json.dumps(self.definition()))
        output = self.root / "out" / "jobworkerp-plugin.hello.json"
        output.parent.mkdir()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(manifest.main(["--definition", str(definition_path), "--output", str(output)]), 0)
            self.assertEqual(json.loads(output.read_text())["id"], "hello")
            self.assertEqual(manifest.main(["--definition", os.devnull, "--output", str(output)]), 1)
            self.assertEqual(manifest.main(["--definition", str(definition_path), "--output", str(self.root / "no" / "x.json")]), 1)
        self.assertIn("error:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
