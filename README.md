# jobworkerp-plugin-registry

The official registry of [jobworkerp](https://github.com/jobworkerp-rs/jobworkerp-rs) plugins. [jobworkerp-conductor](https://github.com/jobworkerp-rs/jobworkerp-conductor) reads the index from here to install plugins on the jobworkerp servers it manages.

[日本語](README_ja.md)

## Contents

| Path | Purpose |
|---|---|
| `registry/v1/index.json` | The index of listed plugins, pinned to released versions and SHA-256 digests |
| `schema/` | JSON Schemas of the index and the plugin manifest |
| `docs/registry-format.md` | Format and rules of the index and the manifest, and how releases are verified |
| `docs/plugin-release.md` | What a plugin release needs in order to be listed |
| `actions/plugin-manifest/` | A composite action that writes the plugin manifest in a release job |
| `scripts/` | `check-registry` (CI), `verify-release` and `add-release` |

The conductor reads `https://raw.githubusercontent.com/jobworkerp-rs/jobworkerp-plugin-registry/main/registry/v1/index.json` by default.

## Trust

Every listed version is pinned by the SHA-256 of its compressed asset and of the library inside. When a version is added, CI downloads the release, checks the digests, the binaries and the build provenance attestation (signed by the plugin repository's release workflow for that tag), and compares the whole entry with what it verified. Entries are never removed or changed, except that a version can be withdrawn by setting `yanked`.

The repository is managed on an internal Gitea and push-mirrored to GitHub; pull requests are opened by a bot and approved by a maintainer.

## Development

```sh
python3 -m unittest discover -s tests -t .
python3 scripts/check-registry --base registry/v1/index.json --skip-verify
```

The tools use only the Python standard library. The schema tests need `fastjsonschema` (`requirements-ci.txt`, installed in CI).

## License

Apache-2.0
