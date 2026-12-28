# qiita-kamo

Qiita / Qiita Team の記事を**ターミナルから全文検索・読み書き**するための、依存パッケージゼロの小さな CLI です。
記事をローカルにダウンロード・同期せず、API を直接叩きます。Qiita Team では**チーム全員の記事**を本文ごと横断検索できるので、蓄積された知見を（AI エージェントからも）すぐに引けます。Node.js 標準モジュールと `fetch` のみで動きます。

## 必要環境

- Node.js 18 以上

## セットアップ

1. このリポジトリで `npm install -g .` を実行し、`qiita-kamo` コマンドを使えるようにする。

2. アクセストークンを発行する。`read_qiita`（書き込みも使うなら `write_qiita` も。Qiita Team では `read_qiita_team` / `write_qiita_team`）を付ける。
   - 公開版 Qiita: <https://qiita.com/settings/tokens/new>
   - Qiita Team: `https://<your-team>.qiita.com/settings/developer_settings`

3. `qiita-kamo login` を実行する。接続先ドメイン（Qiita Team は `<your-team>.qiita.com`、公開版は `qiita.com`）とトークンを入力すると `~/.config/qiita-kamo/credentials.json` に保存され、**以降はどのディレクトリでも使える**。

一時的に上書きしたい場合は環境変数 `QIITA_TOKEN` / `QIITA_DOMAIN`（またはカレントの `.env` の `QIITA_DOMAIN`）も使えます。

## 使い方

```bash
# ログイン（初回のみ）
qiita-kamo login                       # アクセストークンを保存

# 読む
qiita-kamo list [--page N] [--per N]   # 記事一覧（番号・タイトル・ID・更新日）
qiita-kamo read <ID|番号>              # 記事を表示（長い記事は | less 推奨）
qiita-kamo search <キーワード>          # タイトル検索
qiita-kamo grep <キーワード>            # 本文を全文検索（著者・抜粋付き）
qiita-kamo tag <タグ名>                 # タグで検索
qiita-kamo group <グループ名>           # グループ（Qiita Team のカテゴリ相当）で検索

# 書く
qiita-kamo post <file.md>             # 新規投稿
qiita-kamo update <ID> <file.md>      # 既存記事を更新
```

### 投稿ファイルの形式

frontmatter で `title` / `tags` / `private` を指定します。

```markdown
---
title: 記事のタイトル
tags: Node.js, JavaScript
private: false
---

本文（Markdown）
```

## 仕組み

- 接続先 `QIITA_DOMAIN` から `https://<domain>/api/v2/...` を Bearer 認証で呼び出します。
- 一覧/検索/閲覧: `GET /api/v2/items`（Qiita Team では**全メンバーの記事**を返す）, `GET /api/v2/items/:id`
- 投稿/更新: `POST /api/v2/items`, `PATCH /api/v2/items/:id`
- `grep`（本文全文検索）・タグ/グループ検索は、一覧レスポンスに含まれる本文をクライアント側で横断します。

## ChatGPT からの利用（Qiita Team）

社員ごとにOAuthで認可するリモートMCPサーバーを `mcp/` に用意しています。CLIとは独立して動作します。導入方法と制約は [MCP server README](mcp/README.md) を参照してください。

## ライセンス

MIT
