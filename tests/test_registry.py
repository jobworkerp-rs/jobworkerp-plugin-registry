import copy
import unittest

from registry_tools import registry, verify
from tests import support


def newer_version(version="0.2.0"):
    return support.version_entry(version)


class ChangesTest(unittest.TestCase):
    def setUp(self):
        self.base = support.index(support.plugin())

    def changes(self, head):
        return registry.changes(self.base, head)

    def test_no_change_needs_nothing(self):
        result = self.changes(copy.deepcopy(self.base))
        self.assertEqual(result.errors, [])
        self.assertEqual(result.added_versions, [])

    def test_a_new_version_is_listed_for_verification(self):
        head = copy.deepcopy(self.base)
        head["plugins"][0]["versions"].insert(0, newer_version())
        result = self.changes(head)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.added_versions, [("hello", "0.2.0")])

    def test_every_version_of_a_new_plugin_is_listed(self):
        other = support.plugin(id="other", runner_name="Other", versions=[newer_version(), support.version_entry()])
        head = copy.deepcopy(self.base)
        head["plugins"].append(other)
        self.assertEqual(self.changes(head).added_versions, [("other", "0.2.0"), ("other", "0.1.0")])

    def test_removing_a_version_or_a_plugin_is_refused(self):
        head = copy.deepcopy(self.base)
        head["plugins"][0]["versions"] = [newer_version()]
        self.assertTrue(any("removed version 0.1.0" in e for e in self.changes(head).errors))
        self.assertTrue(any("removed plugin" in e for e in self.changes(support.index()).errors))

    def test_only_yanked_may_change_in_an_existing_version(self):
        head = copy.deepcopy(self.base)
        head["plugins"][0]["versions"][0]["yanked"] = "crashes on load"
        result = self.changes(head)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.added_versions, [])
        for change in (
            lambda v: v["variants"][0].update(sha256="c" * 64),
            lambda v: v.update(abi={"major": 1, "minor": 2}),
            lambda v: v["variants"].append(support.variant(name="cpu2")),
        ):
            head = copy.deepcopy(self.base)
            change(head["plugins"][0]["versions"][0])
            with self.subTest(change=change):
                self.assertTrue(any("changed version 0.1.0" in e for e in self.changes(head).errors))

    def test_plugin_identity_is_fixed_but_description_and_license_may_change(self):
        head = copy.deepcopy(self.base)
        head["plugins"][0].update(description="Says hello politely", license="Apache-2.0")
        self.assertEqual(self.changes(head).errors, [])
        for key, value in (("runner_name", "Hello2"), ("repository", "https://github.com/jobworkerp-rs/other")):
            head = copy.deepcopy(self.base)
            head["plugins"][0][key] = value
            with self.subTest(key=key):
                self.assertTrue(any(f"changed {key}" in e for e in self.changes(head).errors))


class PathRulesTest(unittest.TestCase):
    def test_entry_and_tooling_changes_are_kept_apart(self):
        index_only = ["registry/v1/index.json", "README.md"]
        self.assertEqual(registry.path_errors(index_only, entries_changed=True), [])
        for tooling in (
            "scripts/check-registry",
            "registry_tools/rules.py",
            "schema/registry.v1.schema.json",
            "actions/plugin-manifest/action.yml",
            ".gitea/workflows/check.yml",
            "tests/test_schema.py",
            "requirements-ci.txt",
        ):
            with self.subTest(tooling=tooling):
                self.assertTrue(registry.path_errors(["registry/v1/index.json", tooling], entries_changed=True))
                self.assertEqual(registry.path_errors(["registry/v1/index.json", tooling], entries_changed=False), [])


class EntryComparisonTest(unittest.TestCase):
    def test_the_whole_entry_must_equal_the_verified_one(self):
        verified = support.version_entry()
        self.assertEqual(registry.entry_errors(copy.deepcopy(verified), verified), [])
        yanked = copy.deepcopy(verified)
        yanked["yanked"] = "reason"
        self.assertEqual(registry.entry_errors(yanked, verified), [])
        for change in (
            lambda v: v.update(abi={"major": 1, "minor": 0}),
            lambda v: v["variants"][0].pop("requires", None) or v["variants"][0].update(requires={"min_macos": "14.0"}),
            lambda v: v["variants"][0].update(file_name="libother.so"),
            lambda v: v["variants"][0].update(extra=None),
            lambda v: v["variants"].append(support.variant(name="extra")),
            lambda v: v["variants"].clear(),
        ):
            entry = copy.deepcopy(verified)
            change(entry)
            with self.subTest(change=change):
                self.assertTrue(registry.entry_errors(entry, verified))

    def test_missing_key_against_null_verified_value_is_detected(self):
        verified = support.version_entry()
        verified["variants"][0]["extra"] = None
        entry = support.version_entry()
        errors = registry.entry_errors(entry, verified)
        self.assertTrue(any("'extra'" in e for e in errors), errors)


class AddEntryTest(unittest.TestCase):
    def verified(self, version="0.1.0"):
        return verify.VerifiedRelease("HelloPlugin", support.version_entry(version))

    def test_a_new_plugin_needs_description_and_license(self):
        with self.assertRaisesRegex(registry.RegistryError, "description"):
            registry.add_entry(support.index(), "hello-runner", "hello", self.verified())
        index = registry.add_entry(
            support.index(), "hello-runner", "hello", self.verified(), description="Says hello", license="MIT"
        )
        self.assertEqual(index["plugins"][0]["repository"], support.REPOSITORY)
        self.assertEqual(index["plugins"][0]["versions"], [support.version_entry()])

    def test_a_new_version_goes_first_and_must_be_newer(self):
        updated = registry.add_entry(support.index(support.plugin()), "hello-runner", "hello", self.verified("0.2.0"))
        self.assertEqual([v["version"] for v in updated["plugins"][0]["versions"]], ["0.2.0", "0.1.0"])
        with self.assertRaisesRegex(registry.RegistryError, "newer"):
            registry.add_entry(updated, "hello-runner", "hello", self.verified())

    def test_the_repository_must_match_the_listed_one(self):
        with self.assertRaisesRegex(registry.RegistryError, "listed from"):
            registry.add_entry(support.index(support.plugin()), "other-runner", "hello", self.verified("0.2.0"))


if __name__ == "__main__":
    unittest.main()
