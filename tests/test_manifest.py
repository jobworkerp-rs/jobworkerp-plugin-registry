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

    def test_an_x86_64_level_is_copied_and_checked(self):
        result = manifest.build_manifest(self.definition(requires={"x86_64_level": "v3"}))
        self.assertEqual(result["variants"][0]["requires"], {"x86_64_level": "v3"})
        with self.assertRaisesRegex(manifest.ManifestError, "x86_64_level"):
            manifest.build_manifest(self.definition(requires={"x86_64_level": "v1"}))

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


class ReleaseDefinitionsTest(unittest.TestCase):
    """--definitions: plugin-variants files without version and paths, as kept in a plugin repository."""

    def setUp(self):
        self.root = support.temp_root(self)
        self.dist = self.root / "dist"
        self.dist.mkdir()
        self.out = self.root / "out"
        self.out.mkdir()
        self.definitions = self.root / "plugin-variants"
        self.definitions.mkdir()
        for plugin_id, crate in (("hello", "hello_runner"), ("bye", "bye_runner")):
            support.write(self.dist / f"{crate}-x86_64-linux.so", support.elf())
            (self.definitions / f"{plugin_id}.json").write_text(json.dumps(support.plugin_variants(plugin_id, crate)))

    def run_main(self, *patterns, tag="v0.2.0", output_dir=None):
        output_dir = self.out if output_dir is None else output_dir
        argv = ["--definitions", *patterns, "--tag", tag, "--dist", str(self.dist), "--output-dir", str(output_dir)]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = manifest.main(argv)
        return code, err.getvalue()

    def test_one_manifest_is_written_per_definition(self):
        code, err = self.run_main(f"{self.definitions}/*.json")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["jobworkerp-plugin.bye.json", "jobworkerp-plugin.hello.json"])
        hello = json.loads((self.out / "jobworkerp-plugin.hello.json").read_text())
        self.assertEqual(rules.manifest_errors(hello), [])
        self.assertEqual(hello["version"], "0.2.0")
        library = self.dist / "hello_runner-x86_64-linux.so"
        self.assertEqual(hello["variants"][0]["uncompressed_sha256"], support.sha256(library.read_bytes()))

    def test_duplicate_ids_write_nothing(self):
        (self.definitions / "again.json").write_text((self.definitions / "hello.json").read_text())
        code, err = self.run_main(f"{self.definitions}/*.json")
        self.assertEqual(code, 1)
        self.assertIn("hello", err)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_runner_names_differing_only_in_case_write_nothing(self):
        # The index refuses them too, but only after the release is published.
        (self.definitions / "bye.json").write_text(
            json.dumps(support.plugin_variants("bye", "bye_runner", runner_name="HELLOPLUGIN"))
        )
        code, err = self.run_main(f"{self.definitions}/*.json")
        self.assertEqual(code, 1)
        self.assertRegex(err, r"runner_name '(HelloPlugin|HELLOPLUGIN)' duplicates")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_one_broken_definition_writes_nothing(self):
        (self.dist / "bye_runner-x86_64-linux.so").unlink()
        code, err = self.run_main(f"{self.definitions}/*.json")
        self.assertEqual(code, 1)
        self.assertIn("does not exist", err)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_a_bad_tag_is_refused(self):
        code, err = self.run_main(f"{self.definitions}/*.json", tag="0.2.0")
        self.assertEqual(code, 1)
        self.assertIn("vMAJOR.MINOR.PATCH", err)

    def test_a_missing_output_directory_is_created_after_the_checks(self):
        nested = self.out / "nested" / "manifests"
        code, err = self.run_main(f"{self.definitions}/*.json", output_dir=nested)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(list(nested.iterdir())), 2)
        (self.dist / "bye_runner-x86_64-linux.so").unlink()
        other = self.out / "other"
        code, _ = self.run_main(f"{self.definitions}/*.json", output_dir=other)
        self.assertEqual(code, 1)
        self.assertFalse(other.exists())

    def assert_usage_error(self, argv, name=""):
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as raised:
            manifest.main(argv)
        self.assertEqual(raised.exception.code, 2)
        self.assertIn(name, err.getvalue())

    def test_empty_values_count_as_missing(self):
        # An action passes an input left out as an empty string; it must not
        # turn into the working directory or the file system root.
        full = {"--definitions": f"{self.definitions}/*.json", "--tag": "v0.2.0", "--dist": str(self.dist), "--output-dir": str(self.out)}

        def argv(options: dict) -> list[str]:
            return [part for option in options.items() for part in option]

        for emptied in ("--tag", "--dist", "--output-dir"):
            with self.subTest(emptied=emptied):
                self.assert_usage_error(argv({**full, emptied: ""}), emptied)
        for options in ({"--definition": str(self.definitions / "hello.json"), "--output": ""}, {**full, "--output": ""}):
            with self.subTest(options=options):
                self.assert_usage_error(argv(options), "--output")
        self.assertEqual(list(self.out.iterdir()), [])

    def test_the_two_modes_do_not_mix(self):
        for argv in (
            ["--definitions", "x.json", "--definition", "y.json", "--output", "o.json"],
            ["--definitions", "x.json"],
            ["--definition", "y.json"],
            [],
        ):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:
                    manifest.main(argv)
                self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
