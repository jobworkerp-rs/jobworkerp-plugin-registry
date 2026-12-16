# jobworkerp-plugin-registry

[jobworkerp](https://github.com/jobworkerp-rs/jobworkerp-rs) の公式プラグインの一覧です。[jobworkerp-conductor](https://github.com/jobworkerp-rs/jobworkerp-conductor) は、ここから一覧を読み、管理している jobworkerp サーバーにプラグインをインストールします。

[English](README.md)

## 内容

| パス | 内容 |
|---|---|
| `registry/v1/index.json` | 載せたプラグインの一覧。リリースの版と SHA-256 を固定して書く |
| `schema/` | 一覧とプラグインの manifest の JSON Schema |
| `docs/registry-format.md` | 一覧と manifest の形と規則、リリースの確かめ方（英語） |
| `docs/plugin-release.md` | 一覧に載せるためにプラグインのリリースが満たすこと（英語） |
| `actions/` | プラグインのリリースの job で使う composite action（manifest の作成、入口・ABI の版・pin した action の確認） |
| `scripts/` | `verify-pull-request` と `check-registry`（CI）、`verify-release`、`add-release` |

conductor は、既定で `https://raw.githubusercontent.com/jobworkerp-rs/jobworkerp-plugin-registry/main/registry/v1/index.json` を読みます。

## 信頼

載せた版は、圧縮した asset と、その中のライブラリの SHA-256 で固定します。版を足すと、CI がリリースを取得し、次を確かめ、一覧の項目の全体を確かめた値と比べます。

- ハッシュ
- バイナリの形
- build provenance の attestation（そのタグで、プラグインのリポジトリのリリースの workflow が署名したもの）

項目は消さず、変えません。版を取り下げるときは `yanked` に理由を書きます。

確かめは、`main` の workflow と道具で、PR を `main` に merge した結果に対して行います。PR はデータとしてだけ読むので、PR が自分を判定する検査を変えることはできません。`verify` の job を `main` の必須の status check にしてください。

このリポジトリは社内の Gitea で管理し、push mirror で GitHub に写しています。PR は bot が出し、管理者が承認します。

CI の secret `REGISTRY_GITHUB_TOKEN` は、`verify.yml` がリリースと attestation を読むのに使います。ただし、このリポジトリの枝からの PR は、自分の `test.yml` を書き換えて secret を読むことができます。そのため、公開のリポジトリの読み取りだけを許す fine-grained token にし、ほかの権限は与えないでください。

## 開発

```sh
python3 -m unittest discover -s tests -t .
python3 scripts/check-registry --base registry/v1/index.json --skip-verify
```

道具は Python の標準ライブラリだけを使います。schema のテストには `fastjsonschema` が要ります（`requirements-ci.txt`、CI で入れます）。

## ライセンス

Apache-2.0
