# Releasing a plugin for the registry

A plugin can be listed when its releases follow this document. The format of the index and the manifest is in [registry-format.md](registry-format.md).

## Build

- Build a V2 plugin (`register_plugin_v2!` of `jobworkerp-plugin-abi`). The library exports `load_multi_method_plugin_v2` and `free_multi_method_plugin_v2`, and must not export `load_multi_method_plugin` or `load_plugin`: jobworkerp falls back to those V1 and legacy entry points, which are undefined behaviour across separately built binaries.
- Build for jobworkerp's release targets: `x86_64-unknown-linux-gnu`, `aarch64-unknown-linux-gnu`, `aarch64-apple-darwin`.
  - Linux: glibc 2.39 or older, glibcxx 3.4.33 or older.
  - macOS: when the deployment target is above 11.0, declare it in `requires.min_macos`.
  - The library is a 64-bit ELF `ET_DYN`, or a single-architecture Mach-O `MH_DYLIB` (not universal).
- Check the symbols (present and absent), glibc, glibcxx and the macOS deployment target in the build job, for example with `sutr-app/portable-binary-release/verify-binary` and an `nm` step for the absent symbols.

## Assets

- One library per asset, compressed with xz (`<crate>[_variant]-<arch>-<os>[-extra].{so,dylib}.xz`). Do not bundle shared libraries; libraries loaded at run time (such as CUDA) are expected on the host.
- Publish the manifest `jobworkerp-plugin.<id>.json`, `SHA256SUMS` covering the assets and the manifest, and build provenance attestations for each asset and the manifest. Attest in `.github/workflows/release.yml`, in a job on a GitHub-hosted runner.
- Never move a tag or replace an asset; rebuild as a new version. GitHub immutable releases or a ruleset that forbids updating and deleting `v*` tags is recommended.

## The manifest action

The `actions/plugin-manifest` action writes the manifest from the uncompressed libraries, after checking their architecture, file type and macOS requirement. It uses only the Python standard library (Python 3.9 or later, as on GitHub-hosted runners), so it can run in the publish job that holds write and signing permissions. Pin it to a commit SHA of the GitHub mirror:

```yaml
- name: Write the plugin manifest
  uses: jobworkerp-rs/jobworkerp-plugin-registry/actions/plugin-manifest@<commit sha>
  with:
    definition: plugin-variants.json
    output: ${{ runner.temp }}/jobworkerp-plugin.whisper.json
```

Run it before compressing, and write the manifest outside the directory that gets compressed; copy it next to the assets afterwards and add it to `SHA256SUMS`, the attestation subjects and the release files.

The definition file lists the plugin and its variants. Keeping it in the plugin repository and reading it from the build matrix as well avoids writing the variants twice.

```json
{
  "id": "whisper",
  "runner_name": "Whisper",
  "version": "0.3.0",
  "abi": { "major": 1, "minor": 1 },
  "variants": [
    {
      "name": "cpu",
      "target": "x86_64-unknown-linux-gnu",
      "asset": "whisper_runner-x86_64-linux.so.xz",
      "file_name": "libwhisper_runner.so",
      "path": "dist/whisper_runner-x86_64-linux.so"
    },
    {
      "name": "metal",
      "target": "aarch64-apple-darwin",
      "requires": { "min_macos": "14.0" },
      "asset": "whisper_runner_metal-aarch64-darwin.dylib.xz",
      "file_name": "libwhisper_runner.dylib",
      "path": "dist/whisper_runner_metal-aarch64-darwin.dylib"
    }
  ]
}
```

`path` is the uncompressed library, relative to the working directory. `version` must equal the tag without its leading `v`. `abi` is the ABI version of the `jobworkerp-plugin-abi` the plugin is built with; a wrong value is caught when jobworkerp loads the plugin.

## Getting listed

The registry is managed on the internal Gitea and mirrored to GitHub. A maintainer runs:

```sh
scripts/add-release <repo> <tag> <id> [--description "..." --license MIT] --open-pr
```

It verifies the release (see "Release verification" in [registry-format.md](registry-format.md)), adds the entry and opens a pull request from the bot account. CI verifies the release again, and a maintainer reviews whether the plugin should be listed.

`--open-pr` reads `GITEA_API_URL`, `GITEA_REPOSITORY` and `GITEA_TOKEN` (the bot's token) from the environment. Verification needs `gh` and a GitHub token in `GH_TOKEN`.
