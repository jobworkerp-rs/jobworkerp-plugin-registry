import gc
import unittest
import warnings
from pathlib import Path

from registry_tools import github, verify
from registry_tools.errors import RegistryToolError
from tests import support

DARWIN = {
    "name": "metal",
    "target": "aarch64-apple-darwin",
    "file_name": "libhello_runner.dylib",
    "requires": {"min_macos": "14.0"},
}


class VerifyReleaseTest(unittest.TestCase):
    def setUp(self):
        self.fake, self.client = support.fake_github(self)
        self.attested: list[str] = []

    def attest(self, path, repo, tag):
        self.attested.append(Path(path).name)

    def publish(self, libraries, *, tag="v0.1.0", version="0.1.0", mutate=None, **release):
        assets = support.release_assets("hello", version, libraries)
        if mutate:
            mutate(assets)
        self.fake.add_release("hello-runner", tag, assets, **release)
        return assets

    def run_verify(self, *, tag="v0.1.0", attest=None, expected_runner_name=None):
        return verify.verify_release(
            "hello-runner",
            tag,
            "hello",
            github=self.client,
            attest=attest or self.attest,
            expected_runner_name=expected_runner_name,
        )

    def assert_refused(self, fragment, **kwargs):
        with self.assertRaises(verify.VerificationError) as caught:
            self.run_verify(**kwargs)
        self.assertIn(fragment, str(caught.exception))

    def test_a_valid_release_yields_the_index_entry(self):
        linux = support.elf()
        darwin = support.macho(build_minos=(14, 0, 0))
        assets = self.publish(
            {
                "hello_runner-x86_64-linux.so.xz": ({}, linux),
                "hello_runner-aarch64-darwin.dylib.xz": (DARWIN, darwin),
            }
        )
        result = self.run_verify(expected_runner_name="HelloPlugin")
        self.assertEqual(result.runner_name, "HelloPlugin")
        self.assertEqual(result.version, "0.1.0")
        entry = result.entry
        self.assertEqual(entry["version"], "0.1.0")
        self.assertEqual(entry["abi"], {"major": 1, "minor": 1})
        self.assertIsNone(entry["yanked"])
        linux_variant, darwin_variant = entry["variants"]
        self.assertEqual(
            linux_variant,
            {
                "name": "cpu",
                "target": "x86_64-unknown-linux-gnu",
                "asset": "hello_runner-x86_64-linux.so.xz",
                "url": "https://github.com/jobworkerp-rs/hello-runner/releases/download/v0.1.0/hello_runner-x86_64-linux.so.xz",
                "compression": "xz",
                "sha256": support.sha256(assets["hello_runner-x86_64-linux.so.xz"]),
                "size": len(assets["hello_runner-x86_64-linux.so.xz"]),
                "file_name": "libhello_runner.so",
                "uncompressed_sha256": support.sha256(linux),
                "uncompressed_size": len(linux),
            },
        )
        self.assertEqual(darwin_variant["requires"], {"min_macos": "14.0"})
        self.assertEqual(
            sorted(self.attested),
            sorted(["jobworkerp-plugin.hello.json", "hello_runner-x86_64-linux.so.xz", "hello_runner-aarch64-darwin.dylib.xz"]),
        )

    def test_a_cuda_runtime_requirement_is_carried_into_the_entry(self):
        accelerator = {"type": "nvidia_cuda", "min_compute_capability": "8.9", "min_driver_version": "580", "cuda_runtime": "13"}
        self.publish({"hello_runner-x86_64-linux.so.xz": ({"name": "cuda13.0-cc89", "accelerator": accelerator}, support.elf())})
        (variant,) = self.run_verify().entry["variants"]
        self.assertEqual(variant["accelerator"], accelerator)

    def test_drafts_prereleases_and_missing_releases_are_refused(self):
        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf())}, draft=True)
        self.assert_refused("draft")
        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf())}, prerelease=True)
        self.assert_refused("prerelease")
        self.assert_refused("release", tag="v9.9.9")

    def test_the_tag_must_be_v_and_a_plain_version(self):
        self.assert_refused("tag", tag="0.1.0")
        self.assert_refused("tag", tag="v0.1.0-rc.1")

    def test_the_manifest_must_match_the_tag_and_the_plugin(self):
        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf())}, version="0.1.1")
        self.assert_refused("version")

    def test_the_runner_name_must_stay_the_same(self):
        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf())})
        self.assert_refused("runner_name", expected_runner_name="Hello")

    def test_a_release_without_a_manifest_is_refused(self):
        def drop(assets):
            del assets["jobworkerp-plugin.hello.json"]

        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf())}, mutate=drop)
        self.assert_refused("jobworkerp-plugin.hello.json")

    def test_an_asset_that_does_not_match_sha256sums_is_refused(self):
        def tamper(assets):
            assets["hello_runner-x86_64-linux.so.xz"] += b"\x00"

        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf())}, mutate=tamper)
        self.assert_refused("SHA256SUMS")

    def test_an_asset_missing_from_sha256sums_is_refused(self):
        def forget(assets):
            assets["SHA256SUMS"] = b"".join(
                line + b"\n" for line in assets["SHA256SUMS"].splitlines() if b".so.xz" not in line
            )

        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf())}, mutate=forget)
        self.assert_refused("not listed")

    def test_uncompressed_values_must_match_the_manifest(self):
        self.publish({"hello_runner-x86_64-linux.so.xz": ({"uncompressed_size": 999}, support.elf())})
        self.assert_refused("uncompressed")

    def test_the_library_must_fit_the_target(self):
        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf(support.EM_AARCH64))})
        self.assert_refused("aarch64")
        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf(e_type=support.ET_EXEC))})
        self.assert_refused("ET_DYN")

    def test_mach_o_requirements(self):
        self.publish({"hello_runner-aarch64-darwin.dylib.xz": (DARWIN, support.fat_macho())})
        self.assert_refused("universal")
        no_requirement = dict(DARWIN, requires={})
        self.publish({"hello_runner-aarch64-darwin.dylib.xz": (no_requirement, support.macho(build_minos=(14, 0, 0)))})
        self.assert_refused("min_macos")
        self.publish({"hello_runner-aarch64-darwin.dylib.xz": (DARWIN, support.macho(build_minos=None))})
        self.assert_refused("minimum macOS")
        self.publish({"hello_runner-aarch64-darwin.dylib.xz": (DARWIN, support.macho(build_minos=(15, 1, 0)))})
        self.assert_refused("min_macos")

    def test_an_attestation_failure_is_refused(self):
        self.publish({"hello_runner-x86_64-linux.so.xz": ({}, support.elf())})

        def reject(path, repo, tag):
            raise verify.VerificationError(f"attestation failed for {Path(path).name}")

        self.assert_refused("attestation failed", attest=reject)


class ParseSumsTest(unittest.TestCase):
    def test_text_and_binary_modes_are_both_accepted(self):
        digest_a = "a" * 64
        digest_b = "b" * 64
        text = f"{digest_a}  hello_runner-x86_64-linux.so.xz\n\n{digest_b} *jobworkerp-plugin.hello.json\n"
        self.assertEqual(
            verify.parse_sums(text),
            {
                "hello_runner-x86_64-linux.so.xz": digest_a,
                "jobworkerp-plugin.hello.json": digest_b,
            },
        )

    def test_malformed_lines_are_refused(self):
        digest = "a" * 64
        for bad in (
            f"{digest} single-space.so.xz",
            f"{digest}  ",
            f"{digest} *",
            f"{'A' * 64}  uppercase.so.xz",
            "short  file.so.xz",
        ):
            with self.subTest(bad=bad), self.assertRaisesRegex(verify.VerificationError, "malformed"):
                verify.parse_sums(bad)


class AttestationCommandTest(unittest.TestCase):
    def test_the_signer_and_the_source_are_pinned(self):
        command = github.attestation_command("/tmp/x.so.xz", "hello-runner", "v0.1.0")
        self.assertEqual(
            command,
            [
                "gh",
                "attestation",
                "verify",
                "/tmp/x.so.xz",
                "--repo",
                "jobworkerp-rs/hello-runner",
                "--signer-workflow",
                "jobworkerp-rs/hello-runner/.github/workflows/release.yml",
                "--source-ref",
                "refs/tags/v0.1.0",
                "--deny-self-hosted-runners",
            ],
        )

    def test_repository_names_are_checked_before_use(self):
        for bad in ("../evil", "evil.git", "a/b"):
            with self.subTest(bad=bad), self.assertRaises(RegistryToolError):
                github.attestation_command("/tmp/x", bad, "v0.1.0")


class GitHubClientTest(unittest.TestCase):
    def setUp(self):
        self.fake, self.client = support.fake_github(self)
        self.root = support.temp_root(self)

    def test_http_errors_close_responses_without_resource_warnings(self):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            with self.assertRaisesRegex(github.GitHubError, "HTTP 404"):
                self.client.release("hello-runner", "v9.9.9")
            with self.assertRaisesRegex(github.GitHubError, "HTTP 404"):
                self.client.download(
                    "https://github.com/jobworkerp-rs/hello-runner/releases/download/v0.1.0/missing.so.xz",
                    self.root / "missing.so.xz",
                    1024,
                )
            gc.collect()
        resource_warnings = [w for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(resource_warnings, [])


if __name__ == "__main__":
    unittest.main()
