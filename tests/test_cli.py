import contextlib
import copy
import io
import unittest

from registry_tools import cli, registry, verify
from tests import support


class CheckRegistryTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)

    def run_check(self, head, base, changed=None, extra=()):
        head_path = self.root / "head.json"
        base_path = self.root / "base.json"
        registry.dump(head, head_path)
        if base is not None:
            registry.dump(base, base_path)
        argv = ["--index", str(head_path), "--base", str(base_path), *extra]
        if changed is not None:
            changed_path = self.root / "changed.txt"
            changed_path.write_text("\n".join(changed) + "\n")
            argv += ["--changed-files", str(changed_path)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.check_main(argv)
        return code, out.getvalue()

    def test_the_empty_index_passes_even_without_a_base(self):
        self.assertEqual(self.run_check(support.index(), support.index())[0], 0)
        self.assertEqual(self.run_check(support.index(), None)[0], 0)

    def test_rule_and_change_errors_fail_the_check(self):
        code, output = self.run_check(support.index(support.plugin(id="Bad")), support.index())
        self.assertEqual(code, 1)
        self.assertIn("id does not match", output)
        code, output = self.run_check(support.index(), support.index(support.plugin()))
        self.assertEqual(code, 1)
        self.assertIn("removed plugin", output)

    def test_mixing_entry_and_tooling_changes_fails(self):
        base = support.index(support.plugin())
        head = support.index(support.plugin(description="Says hello politely"))
        code, output = self.run_check(head, base, changed=["registry/v1/index.json", "scripts/check-registry"])
        self.assertEqual(code, 1)
        self.assertIn("separate pull requests", output)

    def test_tooling_changes_without_entry_changes_pass(self):
        code, _ = self.run_check(support.index(), None, changed=["registry/v1/index.json", "scripts/check-registry"])
        self.assertEqual(code, 0)

    def test_added_versions_can_be_left_unverified_only_on_request(self):
        code, output = self.run_check(support.index(support.plugin()), support.index(), extra=["--skip-verify"])
        self.assertEqual(code, 0)
        self.assertIn("not verified", output)

    def test_yank_only_changes_pass_without_verification(self):
        base = support.index(support.plugin())
        head = copy.deepcopy(base)
        head["plugins"][0]["versions"][0]["yanked"] = "crashes"
        self.assertEqual(self.run_check(head, base)[0], 0)


class VerifyAddedVersionsTest(unittest.TestCase):
    """Added entries are compared with a real (locally served) release."""

    def setUp(self):
        self.fake, self.client = support.fake_github(self)
        raw = support.elf()
        assets = support.release_assets("hello", "0.1.0", {"hello_runner-x86_64-linux.so.xz": ({}, raw)})
        self.fake.add_release("hello-runner", "v0.1.0", assets)
        asset = assets["hello_runner-x86_64-linux.so.xz"]
        self.entry = support.version_entry(
            variants=[
                support.variant(
                    sha256=support.sha256(asset),
                    size=len(asset),
                    uncompressed_sha256=support.sha256(raw),
                    uncompressed_size=len(raw),
                )
            ]
        )

    def verify(self, head):
        added = registry.changes(support.index(), head).added_versions
        return verify.verify_added_versions(head, added, github=self.client, attest=lambda *args: None)

    def test_an_entry_equal_to_the_release_passes(self):
        self.assertEqual(self.verify(support.index(support.plugin(versions=[self.entry]))), [])

    def test_a_hand_edited_entry_fails(self):
        for change in (
            lambda e: e.update(abi={"major": 1, "minor": 0}),
            lambda e: e["variants"][0].update(file_name="libother.so"),
            lambda e: e["variants"][0].update(requires={"min_macos": "14.0"}),
        ):
            entry = copy.deepcopy(self.entry)
            change(entry)
            with self.subTest(change=change):
                self.assertTrue(self.verify(support.index(support.plugin(versions=[entry]))))

    def test_a_runner_name_differing_from_the_manifest_fails(self):
        errors = self.verify(support.index(support.plugin(runner_name="Other", versions=[self.entry])))
        self.assertTrue(any("runner_name" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
