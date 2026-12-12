"""The trusted check reads a pull request only as data: the index of the PR
merged into the current main, and the paths it changes. These tests use a
real git repository."""

import contextlib
import io
import subprocess
import unittest
from pathlib import Path

from registry_tools import candidate, cli, registry
from tests import support


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class CandidateTest(unittest.TestCase):
    def setUp(self):
        self.repo = support.temp_root(self) / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "--quiet", "--initial-branch=main")
        self.write_index(support.index(support.plugin()))
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "check-registry").write_text("# trusted\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "--quiet", "-m", "base")
        self.base = git(self.repo, "rev-parse", "HEAD")

    def write_index(self, index):
        path = self.repo / registry.INDEX_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        registry.dump(index, path)

    def branch(self, name, change):
        git(self.repo, "switch", "--quiet", "-c", name, self.base)
        change()
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "--quiet", "-m", name)
        head = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "switch", "--quiet", "main")
        return head

    def other_plugin(self):
        return support.plugin(id="other", runner_name="Other")

    def test_the_candidate_is_the_pull_request_merged_into_main(self):
        head = self.branch("pr", lambda: self.write_index(support.index(support.plugin(description="Changed"))))
        result = candidate.build_candidate(self.repo, "main", head)
        self.assertEqual(result.index["plugins"][0]["description"], "Changed")
        self.assertEqual(result.changed_files, [registry.INDEX_PATH])

    def test_entries_added_to_main_after_branching_are_kept(self):
        head = self.branch("pr", lambda: (self.repo / "README.md").write_text("docs\n"))
        self.write_index(support.index(support.plugin(), self.other_plugin()))
        git(self.repo, "commit", "--quiet", "-am", "main moves on")
        result = candidate.build_candidate(self.repo, "main", head)
        self.assertEqual([p["id"] for p in result.index["plugins"]], ["hello", "other"])
        self.assertEqual(result.changed_files, ["README.md"])

    def test_a_conflict_with_main_asks_for_an_update(self):
        head = self.branch("pr", lambda: self.write_index(support.index(support.plugin(description="PR"))))
        self.write_index(support.index(support.plugin(description="main")))
        git(self.repo, "commit", "--quiet", "-am", "main moves on")
        with self.assertRaisesRegex(candidate.CandidateError, "update the branch"):
            candidate.build_candidate(self.repo, "main", head)

    def test_tooling_changes_are_reported_but_never_run(self):
        def change():
            (self.repo / "scripts" / "check-registry").write_text("raise SystemExit('pwned')\n")

        head = self.branch("pr", change)
        result = candidate.build_candidate(self.repo, "main", head)
        self.assertEqual(result.changed_files, ["scripts/check-registry"])
        self.assertEqual((self.repo / "scripts" / "check-registry").read_text(), "# trusted\n")

    def test_nothing_of_the_pull_request_is_checked_out(self):
        head = self.branch("pr", lambda: (self.repo / "README.md").write_text("docs\n"))
        candidate.build_candidate(self.repo, "main", head)
        self.assertEqual(len(git(self.repo, "worktree", "list").splitlines()), 1)
        self.assertFalse((self.repo / "README.md").exists())
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")

    def test_a_missing_or_broken_index_is_an_error(self):
        head = self.branch("pr", lambda: (self.repo / registry.INDEX_PATH).write_text("{"))
        with self.assertRaisesRegex(candidate.CandidateError, "index"):
            candidate.build_candidate(self.repo, "main", head)
        head = self.branch("pr2", lambda: (self.repo / registry.INDEX_PATH).unlink())
        with self.assertRaisesRegex(candidate.CandidateError, "index"):
            candidate.build_candidate(self.repo, "main", head)

    def test_the_candidate_carries_the_base_index(self):
        head = self.branch("pr", lambda: self.write_index(support.index(support.plugin(), self.other_plugin())))
        result = candidate.build_candidate(self.repo, "main", head)
        self.assertEqual(result.base_index, support.index(support.plugin()))

    def test_a_pushed_range_is_checked_the_same_way(self):
        # On push, main's HEAD is checked against the commit before the push;
        # merging an ancestor is a no-op.
        self.write_index(support.index(support.plugin(), self.other_plugin()))
        (self.repo / "README.md").write_text("docs\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "--quiet", "-m", "pushed")
        result = candidate.build_candidate(self.repo, self.base, "HEAD")
        self.assertEqual(result.changed_files, ["README.md", registry.INDEX_PATH])
        self.assertEqual(result.base_index, support.index(support.plugin()))
        self.assertEqual(len(result.index["plugins"]), 2)

    def test_the_base_index_is_read_from_the_ref(self):
        self.assertEqual(candidate.index_at(self.repo, "main"), support.index(support.plugin()))
        empty = support.temp_root(self) / "empty"
        empty.mkdir()
        git(empty, "init", "--quiet", "--initial-branch=main")
        (empty / "README.md").write_text("x\n")
        git(empty, "add", "-A")
        git(empty, "commit", "--quiet", "-m", "first")
        self.assertEqual(candidate.index_at(empty, "main"), registry.EMPTY_INDEX)

    def test_verify_pull_request_checks_the_candidate(self):
        head = self.branch("pr", lambda: self.write_index(support.index(support.plugin(), self.other_plugin())))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.verify_pull_request_main(
                ["--repo", str(self.repo), "--base-ref", "main", "--head-ref", head, "--skip-verify"]
            )
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("not verified", out.getvalue())

        removal = self.branch("removal", lambda: self.write_index(support.index()))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.verify_pull_request_main(["--repo", str(self.repo), "--base-ref", "main", "--head-ref", removal])
        self.assertEqual(code, 1)
        self.assertIn("removed plugin", out.getvalue())


if __name__ == "__main__":
    unittest.main()
