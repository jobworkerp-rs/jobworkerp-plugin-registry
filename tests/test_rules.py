import copy
import unittest

from registry_tools import rules
from tests import support


class IndexRulesTest(unittest.TestCase):
    def assert_refused(self, index, fragment):
        errors = rules.index_errors(index)
        self.assertTrue(any(fragment in e for e in errors), f"{fragment!r} not in {errors}")

    def test_the_empty_index_and_a_valid_plugin_pass(self):
        self.assertEqual(rules.index_errors(support.index()), [])
        self.assertEqual(rules.index_errors(support.index(support.plugin())), [])

    def test_schema_version_must_be_1(self):
        for bad in (2, True, 1.0, "1", None):
            with self.subTest(bad=bad):
                self.assert_refused({"schema_version": bad, "plugins": []}, "schema_version")

    def test_ids_are_lowercase_and_bounded(self):
        for bad in ("Hello", "..", ".", "a" * 65, "hel lo", "hello\n"):
            with self.subTest(bad=bad):
                self.assert_refused(support.index(support.plugin(id=bad)), "id does not match")

    def test_runner_names_are_checked(self):
        for bad in ("Hello___World", "1st", "has space", "x" * 129, "Name\n"):
            with self.subTest(bad=bad):
                self.assert_refused(support.index(support.plugin(runner_name=bad)), "runner_name")
        self.assert_refused(support.index(support.plugin(runner_name="command")), "built-in")
        self.assert_refused(support.index(support.plugin(runner_name="Llm_Chat")), "built-in")

    def test_runner_names_and_ids_are_unique_ignoring_case(self):
        second = support.plugin(id="hello2", runner_name="helloplugin")
        self.assert_refused(support.index(support.plugin(), second), "runner_name 'helloplugin' duplicates")
        third = support.plugin(runner_name="Other")
        self.assert_refused(support.index(support.plugin(), third), "id 'hello' duplicates")

    def test_repository_must_be_in_the_organization(self):
        for bad in (
            "https://github.com/someone/hello-runner",
            "https://github.com/jobworkerp-rs/hello-runner/",
            "https://github.com/jobworkerp-rs/hello-runner.git",
            "https://github.com/jobworkerp-rs/..",
            "http://github.com/jobworkerp-rs/hello-runner",
        ):
            with self.subTest(bad=bad):
                self.assert_refused(support.index(support.plugin(repository=bad)), "repository")

    def test_license_is_an_spdx_expression(self):
        for good in ("MIT", "Apache-2.0 OR MIT", "(MIT AND BSD-3-Clause) OR Apache-2.0", "GPL-2.0 WITH Classpath-exception-2.0"):
            with self.subTest(good=good):
                self.assertTrue(rules.is_spdx_expression(good))
        for bad in ("", "MIT OR", "(MIT", "MIT AND AND MIT", "MIT WITH", "MIT )"):
            with self.subTest(bad=bad):
                self.assertFalse(rules.is_spdx_expression(bad))

    def test_versions_are_plain_semver_in_descending_order(self):
        for bad in ("v0.1.0", "0.1", "0.1.0-rc.1", "0.1.0+build", "01.0.0", "1." + "9" * 70 + ".0"):
            with self.subTest(bad=bad):
                entry = support.version_entry(bad, [support.variant(bad)])
                self.assert_refused(support.index(support.plugin(versions=[entry])), "MAJOR.MINOR.PATCH")
        older = support.version_entry("0.1.0")
        newer = support.version_entry("0.2.0")
        self.assertEqual(rules.index_errors(support.index(support.plugin(versions=[newer, older]))), [])
        self.assert_refused(support.index(support.plugin(versions=[older, newer])), "descending")
        self.assert_refused(support.index(support.plugin(versions=[older, copy.deepcopy(older)])), "descending")

    def test_the_url_must_equal_the_one_built_from_the_parts(self):
        for bad in (
            f"{support.REPOSITORY}/releases/download/v0.1.1/hello_runner-x86_64-linux.so.xz",
            f"{support.REPOSITORY}/releases/download/v0.1.0/../../evil/x.so.xz",
            f"{support.REPOSITORY.upper()}/releases/download/v0.1.0/hello_runner-x86_64-linux.so.xz",
            "http://github.com/jobworkerp-rs/hello-runner/releases/download/v0.1.0/hello_runner-x86_64-linux.so.xz",
        ):
            with self.subTest(bad=bad):
                plugin = support.plugin(versions=[support.version_entry(variants=[support.variant(url=bad)])])
                self.assert_refused(support.index(plugin), "url must be")

    def test_variant_values(self):
        cases = {
            "target must be one of": {"target": "x86_64-pc-windows-msvc"},
            "compression must be xz": {"compression": "none"},
            "file_name must end with .so": {"file_name": "libhello.dylib"},
            "asset does not match": {"asset": "hello.tar.gz"},
            "sha256 must be": {"sha256": "A" * 64},
            "size must be between": {"size": (1 << 30) + 1},
            "uncompressed_size must be between": {"uncompressed_size": 0},
            "name does not match": {"name": "CPU"},
            "accelerator.type": {"accelerator": {"type": "amd_rocm"}},
            "unknown keys": {"requires": {"min_glibc": "2.35"}},
            "min_macos must be dotted": {"requires": {"min_macos": "fourteen"}},
            "min_compute_capability must look like": {"accelerator": {"type": "nvidia_cuda", "min_compute_capability": "89"}},
            "cuda_runtime must be": {"accelerator": {"type": "nvidia_cuda", "cuda_runtime": "13.0"}},
        }
        for fragment, fields in cases.items():
            with self.subTest(fragment=fragment):
                plugin = support.plugin(versions=[support.version_entry(variants=[support.variant(**fields)])])
                self.assert_refused(support.index(plugin), fragment)

    def test_cuda_runtime_is_a_major_version_in_a_string(self):
        def accelerator(value):
            return {"type": "nvidia_cuda", "min_driver_version": "580", "cuda_runtime": value}

        for good in ("12", "13", "100"):
            with self.subTest(good=good):
                plugin = support.plugin(versions=[support.version_entry(variants=[support.variant(accelerator=accelerator(good))])])
                self.assertEqual(rules.index_errors(support.index(plugin)), [])
        for bad in ("13.0", 13, "0", "013", "", None, True):
            with self.subTest(bad=bad):
                plugin = support.plugin(versions=[support.version_entry(variants=[support.variant(accelerator=accelerator(bad))])])
                self.assert_refused(support.index(plugin), "cuda_runtime must be")

    def test_x86_64_level_is_v2_to_v4_on_x86_64_linux(self):
        for good in ("v2", "v3", "v4"):
            with self.subTest(good=good):
                plugin = support.plugin(versions=[support.version_entry(variants=[support.variant(requires={"x86_64_level": good})])])
                self.assertEqual(rules.index_errors(support.index(plugin)), [])
        # v1 is the baseline every x86-64 CPU meets, so declaring it is refused rather than ignored.
        for bad in ("v1", "v5", "V3", "3", 3, "", None, True):
            with self.subTest(bad=bad):
                plugin = support.plugin(versions=[support.version_entry(variants=[support.variant(requires={"x86_64_level": bad})])])
                self.assert_refused(support.index(plugin), "x86_64_level must be one of")

    def test_x86_64_level_is_refused_on_other_targets(self):
        aarch64 = support.variant(
            target="aarch64-unknown-linux-gnu",
            asset="hello_runner-aarch64-linux.so.xz",
            url=f"{support.REPOSITORY}/releases/download/v0.1.0/hello_runner-aarch64-linux.so.xz",
            requires={"x86_64_level": "v3"},
        )
        darwin = support.darwin_variant(requires={"min_macos": "14.0", "x86_64_level": "v3"})
        for variant in (aarch64, darwin):
            with self.subTest(target=variant["target"]):
                plugin = support.plugin(versions=[support.version_entry(variants=[variant])])
                self.assert_refused(support.index(plugin), "x86_64_level is only for x86_64-unknown-linux-gnu")

    def test_a_size_given_as_true_is_refused(self):
        plugin = support.plugin(versions=[support.version_entry(variants=[support.variant(size=True)])])
        self.assert_refused(support.index(plugin), "size must be between")

    def test_variant_names_are_unique_per_target(self):
        darwin = support.darwin_variant()
        same_name_other_target = support.version_entry(variants=[support.variant(), darwin])
        self.assertEqual(rules.index_errors(support.index(support.plugin(versions=[same_name_other_target]))), [])
        duplicate = support.version_entry(variants=[support.variant(), support.variant()])
        self.assert_refused(support.index(support.plugin(versions=[duplicate])), "duplicate name")

    def test_unhashable_variant_fields_are_refused_without_crashing(self):
        cases = (
            {"target": []},
            {"target": {}},
            {"compression": []},
            {"name": []},
            {"name": {}},
            {"accelerator": {"type": []}},
        )
        for fields in cases:
            with self.subTest(fields=fields):
                plugin = support.plugin(versions=[support.version_entry(variants=[support.variant(**fields)])])
                self.assertTrue(rules.index_errors(support.index(plugin)))

    def test_yanked_is_null_or_a_bounded_reason(self):
        self.assertEqual(rules.yanked_errors(None), [])
        self.assertEqual(rules.yanked_errors("broken build"), [])
        for bad in (True, "", "x" * 513, 1):
            with self.subTest(bad=bad):
                self.assertTrue(rules.yanked_errors(bad))


class ComparisonTest(unittest.TestCase):
    def test_dotted_versions_compare_numerically_with_padding(self):
        self.assertTrue(rules.dotted_at_least(rules.parse_dotted("570.86.15"), rules.parse_dotted("570")))
        self.assertTrue(rules.dotted_at_least(rules.parse_dotted("14.0"), rules.parse_dotted("14")))
        self.assertFalse(rules.dotted_at_least(rules.parse_dotted("13.6"), rules.parse_dotted("14.0")))
        self.assertTrue(rules.dotted_at_least(rules.parse_dotted("12.0"), rules.parse_dotted("8.9")))

    def test_non_ascii_digits_are_refused(self):
        self.assertIsNone(rules.parse_dotted("١٢"))
        self.assertIsNone(rules.parse_semver("１.0.0"))


class ManifestRulesTest(unittest.TestCase):
    def test_a_manifest_from_the_builder_is_valid(self):
        self.assertEqual(rules.manifest_errors(support.manifest()), [])

    def test_a_manifest_runner_name_must_not_shadow_a_built_in_runner(self):
        manifest = dict(support.manifest(), runner_name="Command")
        self.assertTrue(any("built-in" in e for e in rules.manifest_errors(manifest)))

    def test_schema_version_must_be_1(self):
        for bad in (2, True, 1.0, "1", None):
            with self.subTest(bad=bad):
                manifest = dict(support.manifest(), schema_version=bad)
                self.assertTrue(any("schema_version" in e for e in rules.manifest_errors(manifest)))

    def test_a_manifest_needs_variants(self):
        manifest = {
            "schema_version": 1,
            "id": "hello",
            "runner_name": "HelloPlugin",
            "version": "0.1.0",
            "abi": {"major": 1, "minor": 1},
            "variants": [],
        }
        self.assertIn("variants must be a non-empty list", rules.manifest_errors(manifest))


if __name__ == "__main__":
    unittest.main()
