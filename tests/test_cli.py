import contextlib
import copy
import io
import json
import unittest
from unittest import mock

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


class VerifyMainTest(unittest.TestCase):
    def run_verify_main(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.verify_main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_prints_verified_release_as_json(self):
        verified = verify.VerifiedRelease("HelloPlugin", support.version_entry())
        with mock.patch.object(verify, "verify_release", return_value=verified) as mocked:
            code, stdout, stderr = self.run_verify_main(
                ["hello-runner", "v0.1.0", "hello", "--runner-name", "HelloPlugin"]
            )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertEqual(json.loads(stdout), {"runner_name": "HelloPlugin", "entry": support.version_entry()})
        mocked.assert_called_once_with("hello-runner", "v0.1.0", "hello", expected_runner_name="HelloPlugin")

    def test_verification_error_returns_1(self):
        with mock.patch.object(verify, "verify_release", side_effect=verify.VerificationError("bad release")):
            code, stdout, stderr = self.run_verify_main(["hello-runner", "v0.1.0", "hello"])
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("error: bad release", stderr)


class AddMainTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)
        self.index_path = self.root / "index.json"
        registry.dump(support.index(), self.index_path)

    def run_add_main(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.add_main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_adds_new_plugin_and_subsequent_version(self):
        v1 = verify.VerifiedRelease("HelloPlugin", support.version_entry("0.1.0"))
        with mock.patch.object(verify, "verify_release", return_value=v1) as mocked:
            code, stdout, stderr = self.run_add_main(
                [
                    "hello-runner",
                    "v0.1.0",
                    "hello",
                    "--description",
                    "Says hello",
                    "--license",
                    "MIT",
                    "--index",
                    str(self.index_path),
                ]
            )
        self.assertEqual(code, 0, stderr)
        self.assertIn("added hello 0.1.0", stdout)
        mocked.assert_called_once_with("hello-runner", "v0.1.0", "hello", expected_runner_name=None)
        loaded = registry.load(self.index_path)
        self.assertEqual(loaded["plugins"][0]["id"], "hello")

        v2 = verify.VerifiedRelease("HelloPlugin", support.version_entry("0.2.0"))
        with mock.patch.object(verify, "verify_release", return_value=v2) as mocked:
            code, stdout, stderr = self.run_add_main(
                ["hello-runner", "v0.2.0", "hello", "--index", str(self.index_path)]
            )
        self.assertEqual(code, 0, stderr)
        self.assertIn("added hello 0.2.0", stdout)
        mocked.assert_called_once_with("hello-runner", "v0.2.0", "hello", expected_runner_name="HelloPlugin")
        loaded = registry.load(self.index_path)
        self.assertEqual([v["version"] for v in loaded["plugins"][0]["versions"]], ["0.2.0", "0.1.0"])

    def test_open_pr_delegates_to_pull_request_module(self):
        v1 = verify.VerifiedRelease("HelloPlugin", support.version_entry("0.1.0"))

        def fake_open_pr(index_path, branch, title, write_index):
            self.assertEqual(index_path, str(self.index_path))
            self.assertEqual(branch, "add/hello-0.1.0")
            self.assertEqual(title, "feat(registry): add hello 0.1.0")
            write_index()
            return "https://gitea.example/org/reg/pulls/42"

        with mock.patch.object(verify, "verify_release", return_value=v1):
            with mock.patch.object(cli.pull_request, "open_pull_request", side_effect=fake_open_pr):
                code, stdout, stderr = self.run_add_main(
                    [
                        "hello-runner",
                        "v0.1.0",
                        "hello",
                        "--description",
                        "Says hello",
                        "--license",
                        "MIT",
                        "--index",
                        str(self.index_path),
                        "--open-pr",
                    ]
                )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stdout.strip(), "https://gitea.example/org/reg/pulls/42")
        self.assertEqual(registry.load(self.index_path)["plugins"][0]["id"], "hello")

    def test_errors_return_1(self):
        v1 = verify.VerifiedRelease("HelloPlugin", support.version_entry("0.1.0"))
        with mock.patch.object(verify, "verify_release", return_value=v1):
            code, stdout, stderr = self.run_add_main(
                ["hello-runner", "v0.1.0", "hello", "--index", str(self.index_path)]
            )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("error:", stderr)


class AddMainSeveralPluginsTest(unittest.TestCase):
    """One release (one tag) carrying several plugins goes into one change."""

    def setUp(self):
        self.root = support.temp_root(self)
        self.index_path = self.root / "index.json"
        registry.dump(support.index(), self.index_path)
        self.details = self.root / "details.json"
        self.details.write_text(
            json.dumps(
                {
                    "hello": {"description": "Says hello", "license": "MIT"},
                    "bye": {"description": "Says bye", "license": "Apache-2.0"},
                }
            )
        )

    @staticmethod
    def verified(repo, tag, plugin_id, expected_runner_name=None):
        runner = {"hello": "HelloPlugin", "bye": "ByePlugin"}[plugin_id]
        return verify.VerifiedRelease(runner, support.version_entry("0.1.0"))

    def run_add_main(self, argv, verified=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(verify, "verify_release", side_effect=verified or self.verified) as mocked:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.add_main(argv)
        return code, out.getvalue(), err.getvalue(), mocked

    def test_all_plugins_are_added_with_their_details(self):
        code, stdout, stderr, mocked = self.run_add_main(
            ["hello-runner", "v0.1.0", "hello", "bye", "--details", str(self.details), "--index", str(self.index_path)]
        )
        self.assertEqual(code, 0, stderr)
        self.assertIn("added hello, bye 0.1.0", stdout)
        self.assertEqual([c.args[2] for c in mocked.call_args_list], ["hello", "bye"])
        plugins = {p["id"]: p for p in registry.load(self.index_path)["plugins"]}
        self.assertEqual(plugins["bye"]["runner_name"], "ByePlugin")
        self.assertEqual(plugins["bye"]["license"], "Apache-2.0")
        self.assertEqual(plugins["hello"]["description"], "Says hello")

    def test_one_failed_verification_adds_nothing(self):
        def verified(repo, tag, plugin_id, expected_runner_name=None):
            if plugin_id == "bye":
                raise verify.VerificationError("bye: attestation failed")
            return self.verified(repo, tag, plugin_id, expected_runner_name)

        before = self.index_path.read_text()
        code, _, stderr, _ = self.run_add_main(
            ["hello-runner", "v0.1.0", "hello", "bye", "--details", str(self.details), "--index", str(self.index_path)],
            verified=verified,
        )
        self.assertEqual(code, 1)
        self.assertIn("attestation failed", stderr)
        self.assertEqual(self.index_path.read_text(), before)

    def test_single_plugin_flags_are_refused_for_several_plugins(self):
        code, _, stderr, mocked = self.run_add_main(
            ["hello-runner", "v0.1.0", "hello", "bye", "--description", "x", "--license", "MIT", "--index", str(self.index_path)]
        )
        self.assertEqual(code, 1)
        self.assertIn("--details", stderr)
        mocked.assert_not_called()

    def test_details_and_single_plugin_flags_do_not_mix(self):
        code, _, stderr, _ = self.run_add_main(
            ["hello-runner", "v0.1.0", "hello", "--details", str(self.details), "--license", "MIT", "--index", str(self.index_path)]
        )
        self.assertEqual(code, 1)
        self.assertIn("--details", stderr)

    def test_malformed_details_are_refused(self):
        for content in ("[]", '{"hello": "MIT"}', '{"hello": {"license": 1}}', "{"):
            self.details.write_text(content)
            with self.subTest(content=content):
                code, _, stderr, mocked = self.run_add_main(
                    ["hello-runner", "v0.1.0", "hello", "bye", "--details", str(self.details), "--index", str(self.index_path)]
                )
                self.assertEqual(code, 1)
                self.assertIn("details", stderr)
                mocked.assert_not_called()

    def test_duplicate_ids_are_refused(self):
        code, _, stderr, mocked = self.run_add_main(
            ["hello-runner", "v0.1.0", "hello", "hello", "--details", str(self.details), "--index", str(self.index_path)]
        )
        self.assertEqual(code, 1)
        self.assertIn("more than once", stderr)
        mocked.assert_not_called()

    def test_one_pull_request_carries_all_plugins(self):
        def fake_open_pr(index_path, branch, title, write_index):
            self.assertEqual(branch, "add/hello-runner-0.1.0")
            self.assertEqual(title, "feat(registry): add hello, bye 0.1.0")
            write_index()
            return "https://gitea.example/org/reg/pulls/43"

        with mock.patch.object(cli.pull_request, "open_pull_request", side_effect=fake_open_pr):
            code, stdout, stderr, _ = self.run_add_main(
                ["hello-runner", "v0.1.0", "hello", "bye", "--details", str(self.details),
                 "--index", str(self.index_path), "--open-pr"]
            )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stdout.strip(), "https://gitea.example/org/reg/pulls/43")
        self.assertEqual(sorted(p["id"] for p in registry.load(self.index_path)["plugins"]), ["bye", "hello"])


if __name__ == "__main__":
    unittest.main()
