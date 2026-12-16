import contextlib
import io
import os
import unittest
from unittest import mock

from registry_tools import pins
from registry_tools.github import GitHubError
from tests import support

SHA_A = "a" * 40
ACTION = "jobworkerp-rs/jobworkerp-plugin-registry/actions/plugin-manifest"
SHA_B = "B" * 40
# A double-quoted value continued on the next line, a form the check does not read.
CONTINUED = '      - uses: "jobworkerp-rs/jobworkerp-plugin-registry/\\\n          actions/plugin-manifest@main"\n'
WORKFLOW = f"""
jobs:
  publish:
    steps:
      - uses: jobworkerp-rs/jobworkerp-plugin-registry/actions/plugin-manifest@{SHA_A}
      - name: quoted
        uses: 'jobworkerp-rs/jobworkerp-plugin-registry/actions/check-plugin-abi@{SHA_A}'
      - uses: "Jobworkerp-RS/Jobworkerp-Plugin-Registry/actions/check-plugin-exports@{SHA_B}" # v1
      - uses: actions/checkout@{"c" * 40}
      # - uses: jobworkerp-rs/jobworkerp-plugin-registry/actions/plugin-manifest@main
"""


def compare_path(sha: str) -> str:
    return f"jobworkerp-rs/jobworkerp-plugin-registry/compare/{sha}...main"


def step(ref: str) -> str:
    return f"      - uses: {ACTION}@{ref}\n"


class RegistryRefsTest(unittest.TestCase):
    def test_refs_of_the_registry_actions_are_found_once_each_ignoring_case(self):
        # GitHub resolves owner and repository names ignoring case.
        self.assertEqual(pins.registry_refs([WORKFLOW]), [SHA_A, SHA_B])

    def test_other_actions_and_commented_out_steps_are_skipped(self):
        self.assertEqual(pins.registry_refs(["uses: actions/checkout@" + "c" * 40]), [])
        self.assertEqual(pins.registry_refs(["  # " + step("main")]), [])

    def test_values_on_the_next_line_are_read(self):
        # YAML formatters fold long lines; block scalars are valid too.
        target = f"{ACTION}@main"
        for text in (f"      - uses:\n          {target}\n", f"      - uses: >-\n          {target}\n",
                     f"      - uses: |\n          {target}\n", f"      - uses:\n          '{target}'\n"):
            with self.subTest(text=text):
                self.assertEqual(pins.registry_refs([text]), ["main"])

    def test_comments_and_block_indicators_before_the_value_are_read(self):
        for head in ("uses: >- # v1", "uses: # v1", "uses: >2-", "uses: |2", "uses: >-2", "uses: |+"):
            with self.subTest(head=head):
                self.assertEqual(pins.registry_refs([f"      - {head}\n          {ACTION}@main\n"]), ["main"])

    def test_a_value_that_does_not_end_after_the_ref_fails_closed(self):
        # Git allows quotes in a branch name, so a SHA followed by one is a branch.
        for value in (
            f"{ACTION}@{SHA_A}'evil",
            f'{ACTION}@{SHA_A}"evil',
            f"'{ACTION}@{SHA_A}''evil'",
            f"'{ACTION}@{SHA_A}'evil",
            f"'{ACTION}@{SHA_A}\"",
            f'"{ACTION}@{SHA_A}\\u0041"',
        ):
            with self.subTest(value=value), self.assertRaisesRegex(pins.PinError, "cannot read"):
                pins.registry_refs([f"      - uses: {value}\n"])

    def test_a_ref_may_end_the_text_or_precede_a_comment(self):
        self.assertEqual(pins.registry_refs([f"- uses: {ACTION}@{SHA_A}"]), [SHA_A])
        self.assertEqual(pins.registry_refs([f"- uses: '{ACTION}@{SHA_A}'\t# v1\n"]), [SHA_A])

    def test_a_long_run_of_blanks_after_uses_is_read_in_linear_time(self):
        # Overlapping quantifiers would backtrack over every split of the run;
        # 20000 blanks then take hours, so a hang here means they overlap again.
        for blank in (" ", "\t"):
            with self.subTest(blank=repr(blank)):
                self.assertEqual(pins.registry_refs([f"      - uses:{blank * 20000}x\n"]), [])

    def test_a_mention_of_the_registry_that_cannot_be_read_fails_closed(self):
        # A YAML form this check does not parse must not pass as no use at all.
        for text in (
            CONTINUED,
            "      - run: echo jobworkerp-rs/jobworkerp-plugin-registry\n",
            f"      - uses: {ACTION}@{SHA_A}\n        with: {{ note: Jobworkerp-RS/jobworkerp-plugin-registry }}\n",
        ):
            with self.subTest(text=text), self.assertRaisesRegex(pins.PinError, "cannot read"):
                pins.registry_refs([text])

    def test_a_commented_out_line_between_key_and_value_is_skipped(self):
        text = f"      - uses:\n        # {ACTION}@main\n          actions/checkout@v4\n"
        self.assertEqual(pins.registry_refs([text]), [])

    def test_whole_refs_are_read(self):
        for ref in ("main", "v1", "deadbeef12", f"{SHA_A}-evil", f"{SHA_A}#x", "a" * 41):
            with self.subTest(ref=ref):
                self.assertEqual(pins.registry_refs([step(ref)]), [ref])


class CompareStatusTest(unittest.TestCase):
    def test_the_status_is_read_and_the_token_is_sent(self):
        fake, github = support.fake_github(self)
        github.token = "secret"
        fake.comparisons[compare_path(SHA_A)] = "ahead"
        self.assertEqual(github.compare_status("jobworkerp-plugin-registry", SHA_A, "main"), "ahead")
        self.assertEqual(fake.requests[-1], (f"/repos/{compare_path(SHA_A)}?per_page=1", "Bearer secret"))

    def test_an_unknown_commit_is_an_error(self):
        _, github = support.fake_github(self)
        with self.assertRaisesRegex(GitHubError, "HTTP 404"):
            github.compare_status("jobworkerp-plugin-registry", SHA_A, "main")


class MainTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)
        self.workflows = self.root / ".github" / "workflows"
        self.workflows.mkdir(parents=True)
        self.fake, _ = support.fake_github(self)
        patched = mock.patch.dict(os.environ, {"REGISTRY_GITHUB_API": self.fake.base, "GH_TOKEN": ""})
        patched.start()
        self.addCleanup(patched.stop)

    def run_main(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pins.main(["--workflows", str(self.workflows)])
        return code, out.getvalue() + err.getvalue()

    def test_pins_reachable_from_main_pass(self):
        (self.workflows / "release.yml").write_text(WORKFLOW)
        self.fake.comparisons[compare_path(SHA_A)] = "ahead"
        self.fake.comparisons[compare_path(SHA_B.lower())] = "identical"
        code, output = self.run_main()
        self.assertEqual(code, 0, output)

    def test_a_pin_off_main_fails(self):
        (self.workflows / "release.yaml").write_text(WORKFLOW)
        self.fake.comparisons[compare_path(SHA_A)] = "ahead"
        self.fake.comparisons[compare_path(SHA_B.lower())] = "diverged"
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn(SHA_B.lower(), output)

    def test_an_unknown_pin_fails(self):
        (self.workflows / "release.yml").write_text(WORKFLOW)
        self.fake.comparisons[compare_path(SHA_A)] = "ahead"
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("HTTP 404", output)

    def test_a_folded_unpinned_ref_beside_a_pinned_one_fails(self):
        folded = f"      - uses: >-\n          {ACTION}@main\n"
        (self.workflows / "release.yml").write_text(WORKFLOW + folded)
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("not pinned to a commit SHA: main", output)

    def test_an_unreadable_mention_fails_before_asking_github(self):
        (self.workflows / "release.yml").write_text(WORKFLOW + CONTINUED)
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("cannot read", output)
        self.assertEqual(self.fake.requests, [])

    def test_a_ref_that_is_not_a_commit_sha_fails_before_asking_github(self):
        for ref in ("main", "deadbeef12", f"{SHA_A}-evil"):
            with self.subTest(ref=ref):
                (self.workflows / "release.yml").write_text(WORKFLOW + step(ref))
                self.fake.requests.clear()
                code, output = self.run_main()
                self.assertEqual(code, 1)
                self.assertIn(f"not pinned to a commit SHA: {ref}", output)
                self.assertEqual(self.fake.requests, [])

    def test_no_pin_at_all_fails(self):
        (self.workflows / "release.yml").write_text("jobs: {}\n")
        code, output = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("no use of the", output)


if __name__ == "__main__":
    unittest.main()
