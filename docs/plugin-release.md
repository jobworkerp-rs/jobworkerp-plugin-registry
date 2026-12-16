# Releasing a plugin for the registry

A plugin can be listed when its releases follow this document. The format of the index and the manifest is in [registry-format.md](registry-format.md).

## Build

- Build a V2 plugin (`register_plugin_v2!` of `jobworkerp-plugin-abi`). The library exports `load_multi_method_plugin_v2` and `free_multi_method_plugin_v2`, and must not export `load_multi_method_plugin` or `load_plugin`: jobworkerp falls back to those V1 and legacy entry points, which are undefined behaviour across separately built binaries.
- Build for jobworkerp's release targets: `x86_64-unknown-linux-gnu`, `aarch64-unknown-linux-gnu`, `aarch64-apple-darwin`.
  - Linux: glibc 2.39 or older, glibcxx 3.4.33 or older.
  - macOS: when the deployment target is above 11.0, declare it in `requires.min_macos`.
  - x86_64 Linux: when built for a higher microarchitecture level (`-Ctarget-cpu=x86-64-v3` and the like), declare it in `requires.x86_64_level`. The conductor installs the variant only on hosts whose CPU reaches that level; without the declaration a host without the instructions crashes the worker process with SIGILL.
  - The library is a 64-bit ELF `ET_DYN`, or a single-architecture Mach-O `MH_DYLIB` (not universal).
- Check the entry points, glibc, glibcxx and the macOS deployment target in the build job, for example with `sutr-app/portable-binary-release/verify-binary` and the `check-plugin-exports` action below.

## Assets

- One library per asset, compressed with xz (`<crate>[_variant]-<arch>-<os>[-extra].{so,dylib}.xz`). Do not bundle shared libraries; libraries loaded at run time (such as CUDA) are expected on the host.
- Publish the manifest `jobworkerp-plugin.<id>.json`, `SHA256SUMS` covering the assets and the manifest, and build provenance attestations for each asset and the manifest. Attest in `.github/workflows/release.yml`, in a job on a GitHub-hosted runner.
- Never move a tag or replace an asset; rebuild as a new version. GitHub immutable releases or a ruleset that forbids updating and deleting `v*` tags is recommended.

## Plugin definitions

Keep one definition file per plugin in the plugin repository, for example `plugin-variants/<id>.json`. It lists the plugin and its variants; the release version and the library paths are filled in at release time and must not be written in it.

```json
{
  "id": "whisper",
  "runner_name": "Whisper",
  "abi": { "major": 1, "minor": 1 },
  "variants": [
    {
      "name": "cpu",
      "target": "x86_64-unknown-linux-gnu",
      "asset": "whisper_runner-x86_64-linux.so.xz",
      "file_name": "libwhisper_runner.so"
    },
    {
      "name": "metal",
      "target": "aarch64-apple-darwin",
      "requires": { "min_macos": "14.0" },
      "asset": "whisper_runner_metal-aarch64-darwin.dylib.xz",
      "file_name": "libwhisper_runner.dylib"
    }
  ]
}
```

- `abi` is the ABI version of the `jobworkerp-plugin-abi` the plugin is built with.
- `runner_name` is the name jobworkerp gives the runner when the conductor installs the plugin, whatever the library's own `name()` returns (that one is used only when the library is loaded from `PLUGINS_RUNNER_DIR`). It never changes once listed, so choose one that is unlikely to clash with other plugins.
- Reading the asset names from the definitions in the build matrix as well avoids writing the variants twice.

## The actions

The actions in `actions/` use only the Python standard library (Python 3.9 or later, as on GitHub-hosted runners) or the shell, so they can run in the jobs that hold write and signing permissions. Pin them to a commit SHA of the GitHub mirror's `main`.

The registry cannot vouch for the workflows of a plugin repository, so keeping these pins on commits of `main` is up to the review of that repository, Renovate pull requests included. `check-pinned-actions` runs at the commit it is pinned to, so it catches mistakes, not a workflow that pins every registry action to a tampered commit.

| Action | Job | What it does |
|---|---|---|
| `check-plugin-exports` | each build job | Checks that the libraries export both V2 entry points and neither `load_multi_method_plugin` nor `load_plugin`. A shell script using `nm`, so it also runs on runners without Python |
| `check-plugin-abi` | one build job with cargo and Python, after the dependencies are fetched | Checks the `abi` of every definition against the `jobworkerp-plugin-abi` crate that `Cargo.lock` pins |
| `check-pinned-actions` | a job the publish job needs | Catches mistaken pins: checks that every use of the registry actions in the workflows is pinned to a full commit SHA, and that the commit is on the registry's `main`. A branch, a tag or a short SHA fails, and so does any other mention of the registry on a line that is not a comment (it may be a use this check cannot read) |
| `plugin-manifest` | the publish job, before compressing | Writes `jobworkerp-plugin.<id>.json` for every definition from the uncompressed libraries, after checking their architecture, file type and macOS requirement |

```yaml
# build job, after staging the library under its asset name without .xz
- uses: jobworkerp-rs/jobworkerp-plugin-registry/actions/check-plugin-exports@<commit sha>
  with:
    files: dist/whisper_runner-x86_64-linux.so

- if: runner.environment == 'github-hosted'
  uses: jobworkerp-rs/jobworkerp-plugin-registry/actions/check-plugin-abi@<commit sha>
  with:
    definitions: plugin-variants/*.json

# check-pinned-actions job (needs no permissions beyond reading)
- uses: jobworkerp-rs/jobworkerp-plugin-registry/actions/check-pinned-actions@<commit sha>

# publish job, with the uncompressed libraries in dist/
- uses: jobworkerp-rs/jobworkerp-plugin-registry/actions/plugin-manifest@<commit sha>
  with:
    definitions: plugin-variants/*.json
    tag: ${{ github.ref_name }}
    dist: dist
    output-dir: ${{ runner.temp }}/manifests
```

The libraries in `dist` are named as their assets without `.xz`. `output-dir` is created when missing, once every manifest is built; keep it outside the directory that gets compressed. Copy the manifests next to the assets afterwards and add them to `SHA256SUMS`, the attestation subjects and the release files.

`plugin-manifest` still takes one complete definition, version and library paths included, with `definition` and `output` instead.

## Getting listed

The registry is managed on the internal Gitea and mirrored to GitHub. A maintainer runs:

```sh
scripts/add-release <repo> <tag> <id> [--description "..." --license MIT] --open-pr
# a release carrying several plugins, in one pull request
scripts/add-release <repo> <tag> <id> <id>... [--details details.json] --open-pr
```

`details.json` maps each plugin listed for the first time to `{"description": "...", "license": "..."}`. The command verifies the release for every plugin before changing the index (see "Release verification" in [registry-format.md](registry-format.md)), adds the entries and opens a pull request from the bot account. CI verifies the release again, and a maintainer reviews whether the plugins should be listed.

`--open-pr` reads `GITEA_API_URL`, `GITEA_REPOSITORY` and `GITEA_TOKEN` (the bot's token) from the environment. Verification needs `gh` and a GitHub token in `GH_TOKEN`.
