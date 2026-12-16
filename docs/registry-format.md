# Registry format

This document defines the registry index (`registry/v1/index.json`) and the plugin manifest (`jobworkerp-plugin.<id>.json`). The checks in `registry_tools/rules.py` are authoritative; `schema/` describes the same shape as JSON Schema.

## Index (registry v1)

```json
{
  "schema_version": 1,
  "plugins": [
    {
      "id": "whisper",
      "runner_name": "Whisper",
      "description": "Speech recognition using OpenAI Whisper model",
      "repository": "https://github.com/jobworkerp-rs/whisper-runner",
      "license": "MIT",
      "versions": [
        {
          "version": "0.3.0",
          "abi": { "major": 1, "minor": 1 },
          "yanked": null,
          "variants": [
            {
              "name": "cuda12.8-cc89",
              "target": "x86_64-unknown-linux-gnu",
              "accelerator": { "type": "nvidia_cuda", "min_compute_capability": "8.9", "min_driver_version": "570" },
              "asset": "whisper_runner_cuda-x86_64-linux-cuda12.8-cc89.so.xz",
              "url": "https://github.com/jobworkerp-rs/whisper-runner/releases/download/v0.3.0/whisper_runner_cuda-x86_64-linux-cuda12.8-cc89.so.xz",
              "compression": "xz",
              "sha256": "<SHA-256 of the compressed asset>",
              "size": 123456789,
              "file_name": "libwhisper_runner.so",
              "uncompressed_sha256": "<SHA-256 of the library>",
              "uncompressed_size": 456789012
            }
          ]
        }
      ]
    }
  ]
}
```

### Value rules

The "conductor" column tells whether jobworkerp-conductor also enforces the rule when it reads the index (official index / mirror). Rules marked "CI only" are checked only by this repository's CI.

| Value | Rule | conductor |
|---|---|---|
| `id` | `[a-z0-9][a-z0-9._-]{0,63}`, not `.` or `..` (it becomes a directory name, and macOS file systems ignore case) | official, mirror |
| `runner_name` | `[A-Za-z][A-Za-z0-9_-]{0,127}` without `___` (the conductor names methods `name___method`) | official, mirror |
| 〃 | unique among plugins ignoring case; not a built-in runner name ignoring case (enum `RunnerType` of jobworkerp, reserved names included); never changes | CI only |
| `description` | 1 to 1024 characters | CI only (the conductor empties a longer value, with a warning) |
| `repository` | `https://github.com/jobworkerp-rs/<name>`, no trailing `/` or `.git` | official |
| `license` | SPDX license expression | CI only (the conductor empties a value over 256 characters, with a warning) |
| `version` | `MAJOR.MINOR.PATCH` without leading `v`, prerelease or build metadata; at most 64 characters. The release tag is `v` + `version` | official, mirror |
| `versions` | at least one, in descending SemVer order. The conductor treats the array order as newest first | CI only |
| `abi` | required; `major` and `minor` are non-negative integers | official, mirror |
| `yanked` | `null` (or absent) or the reason the version was withdrawn, 1 to 512 characters | official, mirror (any other value counts as yanked, with a warning) |
| variant `name` | `[a-z0-9][a-z0-9._+-]{0,63}`, unique within a version and target; the same name means the same line across versions (`cpu`, `cuda12.8-cc89`, `metal`) | official, mirror |
| `target` | `x86_64-unknown-linux-gnu`, `aarch64-unknown-linux-gnu` or `aarch64-apple-darwin` | official, mirror (an unknown target simply matches no server) |
| `accelerator` | optional; without it the variant has no GPU requirement (CPU builds, Metal builds for Apple Silicon). `type` is `nvidia_cuda` | see Reading rules |
| `accelerator.min_compute_capability` | optional, `[0-9]+.[0-9]+`, compared as an integer pair | official, mirror |
| `accelerator.min_driver_version` | optional, dotted numbers compared number by number, missing parts are 0 (`570` ≤ `570.86.15`) | official, mirror |
| `accelerator.cuda_runtime` | optional, `[1-9][0-9]*`: the major version of the CUDA Toolkit whose runtime libraries the library links dynamically (`13` for `libcudart.so.13`, `libcublas.so.13`, `libnvrtc.so.13` and the like). The host must have those libraries where its dynamic loader finds them. Omit it for a library that links CUDA statically or loads it at run time | official, mirror (a reader that does not know it lists the variant as unsupported) |
| `requires` | optional; the keys are `min_macos` and `x86_64_level` | see Reading rules |
| `requires.min_macos` | optional, dotted numbers. Required when the library's minimum macOS version is above 11.0, and must be at least that version | official, mirror |
| `requires.x86_64_level` | optional, `v2`, `v3` or `v4`: the x86-64 psABI microarchitecture level the library is built for (`-Ctarget-cpu=x86-64-v3` needs `v3`; AVX2, FMA, BMI2 and the like). Only for `x86_64-unknown-linux-gnu`. A declaration of the build settings; the binary is not inspected | official, mirror (a reader that does not know it lists the variant as unsupported) |
| `asset` | `[A-Za-z0-9][A-Za-z0-9._+-]*\.xz` | official (usable variants only) |
| `url` | exactly `repository` + `/releases/download/v` + `version` + `/` + `asset` | official (usable variants only) |
| `compression` | `xz` | see Reading rules |
| `sha256`, `uncompressed_sha256` | 64 lowercase hex digits | official, mirror (usable variants only) |
| `size`, `uncompressed_size` | at least 1; CI also requires at most 1 GiB (jobworkerp's default limit) | official, mirror (usable variants only; the upper limit is the conductor's own setting) |
| `file_name` | `[A-Za-z0-9][A-Za-z0-9._+-]{0,127}\.(so\|dylib)`, extension matching the target OS | official, mirror (usable variants only; the extension check is CI only) |

### Changes

- Plugins and versions are never removed. To withdraw a version, set `yanked` to the reason.
- `id`, `runner_name` and `repository` of a plugin never change. `description` and `license` may change.
- In an existing version only `yanked` may change. Adding a variant to an existing version is refused.
- A pull request that changes entries must not also change the tooling (`scripts/`, `registry_tools/`, `schema/`, `actions/`, `.gitea/`, `tests/`, `requirements-ci.txt`), because a pull request runs its own checks.
- CI re-verifies every added version (see "Release verification") and compares the whole entry with the verified values. Changes that only set `yanked` are not re-verified, so that broken or deleted releases can still be withdrawn.
- A pull request is judged by its index merged into the current main, read as data by main's tools (see "Trust" in the [README](../README.md)). A pull request that conflicts with main must be updated first.

### Which index is official (conductor)

- Only `https://raw.githubusercontent.com/jobworkerp-rs/jobworkerp-plugin-registry/<ref>/registry/v1/index.json`, where `<ref>` is one path segment (a branch, tag or commit) and the URL has no userinfo, port, query or fragment, is the official index. Pinning a commit keeps it official.
- Any other URL is a mirror. A mirror URL may carry a port or a query (local test servers, signed URLs) but no userinfo or fragment. The conductor never shows the index URL in errors or warnings.

### Reading rules (forward compatibility, enforced by the conductor)

A variant is read in this order:

1. If `compression`, `accelerator` or `requires` contains an unknown key or value (including `type`), the variant is listed as unsupported. Only its `name` and `target` must be well-formed; no other value rule applies, because a future format may not fit today's rules.
2. Otherwise the value rules apply. A known key with a malformed value (for example a non-numeric `requires.min_macos`) skips the variant.

| Case | Handling |
|---|---|
| Unknown `schema_version` | the whole index is not read |
| Unknown key or value in `compression`, `accelerator`, `requires` | the variant is unsupported |
| Unknown field anywhere else | ignored |
| A variant value breaks a rule | the variant is skipped with a warning |
| A required version value (`version`, `abi`, `variants`) breaks a rule | the version is skipped with a warning |
| A required plugin value (`id`, `runner_name`, `versions`; also `repository` for the official index) breaks a rule | the plugin is skipped with a warning |
| Duplicate `id`, duplicate `version` within a plugin, duplicate variant `name` within a version and target | the later ones are skipped with a warning |

New fields are added without changing `schema_version`; a change of meaning gets a new `registry/v2/` beside v1. New requirements go into `accelerator` or `requires`, so that older readers skip a variant instead of installing one that cannot work.

## Plugin manifest (plugin-manifest v1)

Each release carries one `jobworkerp-plugin.<id>.json` per plugin, listed in `SHA256SUMS` and covered by a build provenance attestation. A release (one tag) may carry several plugins.

```json
{
  "schema_version": 1,
  "id": "whisper",
  "runner_name": "Whisper",
  "version": "0.3.0",
  "abi": { "major": 1, "minor": 1 },
  "variants": [
    {
      "name": "cuda12.8-cc89",
      "target": "x86_64-unknown-linux-gnu",
      "accelerator": { "type": "nvidia_cuda", "min_compute_capability": "8.9", "min_driver_version": "570" },
      "asset": "whisper_runner_cuda-x86_64-linux-cuda12.8-cc89.so.xz",
      "compression": "xz",
      "file_name": "libwhisper_runner.so",
      "uncompressed_sha256": "<SHA-256 of the library>",
      "uncompressed_size": 456789012
    }
  ]
}
```

The value rules are those of the index. The compressed SHA-256 and size come from `SHA256SUMS` and the downloaded asset, not from the manifest. `description`, `license` and `repository` are entered when a plugin is first listed.

## Release verification

`scripts/verify-release <repo> <tag> <id>` (and CI, for added versions) checks:

1. Release `v<version>` exists and is neither a draft nor a prerelease.
2. The manifest and `SHA256SUMS` exist; the manifest follows the rules, its `id` matches and its `version` equals the tag. For a listed plugin, `runner_name` is unchanged.
3. Each asset is downloaded from the URL built from repository, tag and asset name, and matches `SHA256SUMS`.
4. The manifest and each asset have an attestation that `gh attestation verify` accepts with `--repo jobworkerp-rs/<repo>`, `--signer-workflow jobworkerp-rs/<repo>/.github/workflows/release.yml`, `--source-ref refs/tags/v<version>` and `--deny-self-hosted-runners`.
5. Each asset decompresses to the manifest's `uncompressed_sha256` and `uncompressed_size`, and the library fits its target: a 64-bit ELF `ET_DYN` or a single-architecture Mach-O `MH_DYLIB` (universal files are refused) for the target's architecture. A Mach-O library must record its minimum macOS version, and `requires.min_macos` must cover it when it is above 11.0.
6. CI compares the whole index entry with these verified values.
