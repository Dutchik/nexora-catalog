# NEXORA カタログ

NEXORAのStore画面に表示するアプリの配布元です。

iPhoneのSafariで https://dutchik.github.io/nexora-catalog/ を開くと、NEXORAをインストールできます(プロファイルに登録済みの端末のみ)。

## アプリを追加する

1. GitHubの **Releases → Draft a new release** を開く
2. IPAを添付して **Publish release** を押す

Actionsが`catalog.json`を更新し、次にNEXORAがカタログを取得したときに表示されます。
同じBundle IDのIPAが複数あるときは、最もバージョンが新しいものだけを載せます。

公開済みのReleaseへ後からIPAを足したときは、**Actions → Update catalog → Run workflow** を実行してください。

## 構成

| 場所 | 内容 |
|---|---|
| Releases | IPA本体(標準の置き場所。1ファイル2 GiB未満) |
| `apps/` | 小さいIPAも置けます(gitの上限は1ファイル100 MiB) |
| `apps/<Bundle ID>/app.json` | 名前と説明の上書き: `{"name": "...", "description": "..."}` |
| `icons/<Bundle ID>.png` | アイコンの差し替え(なければIPAから自動抽出) |
| `manifests/` | OTAインストール用(自動生成) |
| `catalog.json` | アプリカタログ(自動生成。手で編集しない) |
| `index.html` | Safari用ページ(自動生成。使うにはGitHub Pagesを有効にする) |

## 注意

- 公開リポジトリに置いたIPAは誰でも取得できます。Ad Hocや開発用のIPAには、登録端末のUDIDが含まれます。
- 配布する権利のあるアプリだけを置いてください。
- 最初の実行でpushに失敗したら、**Settings → Actions → General → Workflow permissions** を **Read and write** にしてください。
