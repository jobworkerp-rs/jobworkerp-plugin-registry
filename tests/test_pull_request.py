import http.server
import json
import os
import subprocess
import threading
import unittest
from pathlib import Path
from unittest import mock

from registry_tools import pull_request, registry
from tests import support


class _FakeGitea:
    def __init__(self, *, status: int = 201, html_url: str = "https://gitea.example/org/reg/pulls/1") -> None:
        self.status = status
        self.html_url = html_url
        self.requests: list[dict] = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length)) if length else None
                fake.requests.append(
                    {
                        "path": self.path,
                        "auth": self.headers.get("Authorization"),
                        "body": body,
                    }
                )
                if fake.status >= 400:
                    self.send_error(fake.status)
                    return
                payload = json.dumps({"html_url": fake.html_url}).encode()
                self.send_response(fake.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/api/v1"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class OpenPullRequestTest(unittest.TestCase):
    def setUp(self):
        self.root = support.temp_root(self)
        self.remote = self.root / "origin.git"
        self.repo = self.root / "work"
        self._git(self.root, "init", "--bare", "-b", "main", str(self.remote))
        self._git(self.root, "clone", str(self.remote), str(self.repo))
        self._git(self.repo, "config", "user.name", "Test Bot")
        self._git(self.repo, "config", "user.email", "bot@example.invalid")
        self._git(self.repo, "config", "commit.gpgsign", "false")
        index_file = self.repo / registry.INDEX_PATH
        index_file.parent.mkdir(parents=True, exist_ok=True)
        registry.dump(support.index(), index_file)
        self._git(self.repo, "add", registry.INDEX_PATH)
        self._git(self.repo, "commit", "-m", "initial")
        self._git(self.repo, "push", "-u", "origin", "main")
        prev_cwd = os.getcwd()
        self.addCleanup(os.chdir, prev_cwd)
        os.chdir(self.repo)

    def _git(self, cwd: Path, *args: str) -> str:
        result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
        return result.stdout.strip()

    def _fake_gitea(self, **kwargs) -> _FakeGitea:
        fake = _FakeGitea(**kwargs)
        self.addCleanup(fake.close)
        return fake

    def test_commits_only_index_path_and_strips_trailing_slash_from_api_url(self):
        fake = self._fake_gitea()
        # Stage an unrelated file before calling open_pull_request; it must not be committed.
        (self.repo / "unrelated.txt").write_text("do not commit\n")
        self._git(self.repo, "add", "unrelated.txt")

        env = {
            "GITEA_API_URL": fake.base + "/",
            "GITEA_REPOSITORY": "jobworkerp-rs/jobworkerp-plugin-registry",
            "GITEA_TOKEN": "secret-token",
        }
        updated = support.index(support.plugin())
        with mock.patch.dict(os.environ, env, clear=False):
            url = pull_request.open_pull_request(
                registry.INDEX_PATH,
                "add/hello-0.1.0",
                "feat(registry): add hello 0.1.0",
                lambda: registry.dump(updated, registry.INDEX_PATH),
            )

        self.assertEqual(url, fake.html_url)
        self.assertEqual(len(fake.requests), 1)
        self.assertEqual(fake.requests[0]["path"], "/api/v1/repos/jobworkerp-rs/jobworkerp-plugin-registry/pulls")
        self.assertEqual(fake.requests[0]["auth"], "token secret-token")
        self.assertEqual(
            fake.requests[0]["body"],
            {
                "head": "add/hello-0.1.0",
                "base": "main",
                "title": "feat(registry): add hello 0.1.0",
                "body": "feat(registry): add hello 0.1.0",
            },
        )
        committed_files = self._git(self.remote, "diff-tree", "--no-commit-id", "--name-only", "-r", "add/hello-0.1.0")
        self.assertEqual(committed_files.splitlines(), [registry.INDEX_PATH])
        staged_after = self._git(self.repo, "diff", "--cached", "--name-only")
        self.assertEqual(staged_after.splitlines(), ["unrelated.txt"])

    def test_missing_env_var_raises_before_touching_git(self):
        called = []
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(pull_request.PullRequestError, "GITEA_API_URL"):
                pull_request.open_pull_request(
                    registry.INDEX_PATH, "add/hello-0.1.0", "title", lambda: called.append(True)
                )
        self.assertEqual(called, [])
        self.assertEqual(self._git(self.repo, "branch", "--show-current"), "main")

    def test_git_failure_raises_before_calling_write_index(self):
        fake = self._fake_gitea()
        called = []
        env = {
            "GITEA_API_URL": fake.base,
            "GITEA_REPOSITORY": "jobworkerp-rs/jobworkerp-plugin-registry",
            "GITEA_TOKEN": "secret-token",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaisesRegex(pull_request.PullRequestError, "git switch failed"):
                pull_request.open_pull_request(
                    registry.INDEX_PATH, "main", "title", lambda: called.append(True)
                )
        self.assertEqual(called, [])
        self.assertEqual(fake.requests, [])

    def test_gitea_http_error_raises_pull_request_error(self):
        fake = self._fake_gitea(status=500)
        env = {
            "GITEA_API_URL": fake.base,
            "GITEA_REPOSITORY": "jobworkerp-rs/jobworkerp-plugin-registry",
            "GITEA_TOKEN": "secret-token",
        }
        updated = support.index(support.plugin())
        with mock.patch.dict(os.environ, env, clear=False):
            with self.assertRaisesRegex(pull_request.PullRequestError, "opening the pull request failed"):
                pull_request.open_pull_request(
                    registry.INDEX_PATH,
                    "add/hello-0.1.0",
                    "feat(registry): add hello 0.1.0",
                    lambda: registry.dump(updated, registry.INDEX_PATH),
                )


if __name__ == "__main__":
    unittest.main()
