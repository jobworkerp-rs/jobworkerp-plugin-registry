import json
import os
import unittest

from registry_tools import release_definition
from registry_tools.release_definition import DefinitionError
from tests import support


def plugin_variants(**overrides) -> dict:
    value = {
        "id": "hello",
        "runner_name": "HelloPlugin",
        "abi": {"major": 1, "minor": 1},
        "variants": [
            {
                "name": "cpu",
                "target": "x86_64-unknown-linux-gnu",
                "asset": "hello_runner-x86_64-linux.so.xz",
                "file_name": "libhello_runner.so",
            }
        ],
    }
    value.update(overrides)
    return value


class ReleaseVersionTest(unittest.TestCase):
    def test_valid_tags_give_the_version(self):
        for tag, version in (("v0.0.0", "0.0.0"), ("v0.1.2", "0.1.2"), ("v10.20.30", "10.20.30")):
            with self.subTest(tag=tag):
                self.assertEqual(release_definition.release_version(tag), version)

    def test_other_tags_are_refused(self):
        for tag in ("", "1.2.3", "v", "v1.2", "v1.2.3.4", "v01.2.3", "v1.02.3", "v1.2.03",
                    "v1.2.3-rc.1", "v1.2.3+build.1", "v1.2.3\n", "V1.2.3"):
            with self.subTest(tag=tag), self.assertRaises(DefinitionError):
                release_definition.release_version(tag)


class FillTest(unittest.TestCase):
    def test_the_version_and_the_library_paths_are_filled_in(self):
        definition = plugin_variants()
        definition["variants"].append(
            {
                "name": "metal",
                "target": "aarch64-apple-darwin",
                "asset": "hello_runner-aarch64-darwin.dylib.xz",
                "file_name": "libhello_runner.dylib",
            }
        )
        result = release_definition.fill(definition, "0.2.0", "dist")
        self.assertEqual(result["version"], "0.2.0")
        self.assertEqual(
            [v["path"] for v in result["variants"]],
            ["dist/hello_runner-x86_64-linux.so", "dist/hello_runner-aarch64-darwin.dylib"],
        )
        # The input stays as it was.
        self.assertNotIn("version", definition)
        self.assertNotIn("path", definition["variants"][0])

    def test_a_trailing_slash_of_dist_is_dropped(self):
        result = release_definition.fill(plugin_variants(), "0.2.0", "dist/")
        self.assertEqual(result["variants"][0]["path"], "dist/hello_runner-x86_64-linux.so")

    def test_values_filled_in_at_release_time_are_refused(self):
        with self.assertRaisesRegex(DefinitionError, "version"):
            release_definition.fill(plugin_variants(version="0.1.0"), "0.2.0", "dist")
        definition = plugin_variants()
        definition["variants"][0]["path"] = "elsewhere.so"
        with self.assertRaisesRegex(DefinitionError, r"variants\[0\]\.path"):
            release_definition.fill(definition, "0.2.0", "dist")

    def test_assets_must_be_xz_files(self):
        for asset in ("hello.so", ".xz", None, 3):
            definition = plugin_variants()
            definition["variants"][0]["asset"] = asset
            with self.subTest(asset=asset), self.assertRaisesRegex(DefinitionError, "asset"):
                release_definition.fill(definition, "0.2.0", "dist")

    def test_malformed_definitions_are_refused(self):
        for definition in ([], plugin_variants(variants=[]), plugin_variants(variants={}), plugin_variants(variants=["x"])):
            with self.subTest(definition=definition), self.assertRaises(DefinitionError):
                release_definition.fill(definition, "0.2.0", "dist")


class ExpandTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)
        (self.root / "plugin-variants").mkdir()
        for name in ("b.json", "a.json"):
            (self.root / "plugin-variants" / name).write_text("{}")

    def test_patterns_are_expanded_sorted_and_without_duplicates(self):
        paths = release_definition.expand([f"{self.root}/plugin-variants/*.json", f"{self.root}/plugin-variants/a.json"])
        self.assertEqual([p.name for p in paths], ["a.json", "b.json"])

    def test_patterns_are_relative_to_the_working_directory(self):
        cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, cwd)
        self.assertEqual([str(p) for p in release_definition.expand(["plugin-variants/*.json"])],
                         ["plugin-variants/a.json", "plugin-variants/b.json"])

    def test_a_pattern_matching_nothing_is_refused(self):
        with self.assertRaisesRegex(DefinitionError, "nothing"):
            release_definition.expand([f"{self.root}/plugin-variants/*.json", f"{self.root}/missing/*.json"])

    def test_no_pattern_is_refused(self):
        with self.assertRaisesRegex(DefinitionError, "no definition"):
            release_definition.expand([])

    def test_load_all_reads_whitespace_and_newline_separated_values(self):
        for name in ("a.json", "b.json"):
            (self.root / "plugin-variants" / name).write_text(json.dumps({"id": name[0]}))
        value = f" {self.root}/plugin-variants/a.json\n  {self.root}/plugin-variants/*.json \n\n"
        loaded = release_definition.load_all([value])
        self.assertEqual([(p.name, d["id"]) for p, d in loaded], [("a.json", "a"), ("b.json", "b")])


class LoadTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)

    def test_a_definition_file_must_hold_an_object(self):
        path = self.root / "x.json"
        path.write_text("[]")
        with self.assertRaisesRegex(DefinitionError, "not a JSON object"):
            release_definition.load(path)
        path.write_text(json.dumps(plugin_variants()))
        self.assertEqual(release_definition.load(path)["id"], "hello")

    def test_unreadable_json_is_a_definition_error(self):
        path = self.root / "x.json"
        path.write_text("{")
        with self.assertRaisesRegex(DefinitionError, "x.json"):
            release_definition.load(path)


if __name__ == "__main__":
    unittest.main()
