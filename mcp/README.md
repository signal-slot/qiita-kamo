# Qiita Team Remote MCP server (experimental)

既存の `qiita-kamo` CLI のリモートMCP版です。CLIには変更を加えず、別プロセスとして実行します。対象は **ひとつの非公開Qiita Team** のみです。

## 認証方式

```
社員のChatGPT
     │ OAuth 2.1 / S256 PKCE
     ▼
本サーバー（HTTPS） ── チーム固有のOAuth ── Qiita Team
     │                         ↑
     └── ユーザーごとに独立したトークン
```

各社員が自分のQiita Teamアカウントで認可します。すべてのAPI操作にその社員のチーム別トークンを使用し、投稿者を代理指定するAPIや共用トークンは使用しません。CLIのローカルcredentials.jsonにも依存しません。

ChatGPT向けOAuthはSDKの認可サーバー機能を利用し、Qiita側の認可フローとの間を仲介します。既定の公開Qiitaに接続しないよう、指定したチームのHTTPSホストに固定します。

## 機能

| MCP tool | 操作 |
|---|---|
| whoami | 現在の接続アカウント確認 |
| search | Qiita検索API |
| fetch | 本文（Markdown）、URL、著者・更新時刻・タグ・グループ |
| list_articles | 閲覧可能な記事のページ単位の一覧 |
| post_article | 新規記事作成（本人名義） |
| update_article | 本人の記事を更新（グループを維持、更新日時チェック） |

新規投稿時はグループURL名を明示します。nullはチーム全体公開を意味します（インターネット全体への公開ではありません）。記事削除・他人名義の投稿・グループ変更は提供しません。書き込み時には `whoami` で確認した本人のIDを指定し、ChatGPT側で書き込みの承認を得てください。ツール説明と注釈は確認を促しますが、サーバー自体がUIでの人間の承認を証明する仕組みではありません。

## 導入

### 1. HTTPSホストを用意する

会社管理下のホストを使います。外部のChatGPTから到達できるHTTPSが必要です。リバースプロキシからループバック `127.0.0.1:8765` に転送し、元のHostとパスを維持してください。

共有MCPホストの場合、`MCP_PUBLIC_URL=https://mcp.example.com/qiita` とすると **MCPエンドポイント自体が /qiita** となります。以下はCaddy 2.10以降の例です。DNS A/AAAAをサーバーに向け、80/443を開き、CaddyにTLSを管理させます。

```caddyfile
mcp.example.com {
    @qiita path /qiita /qiita/* /.well-known/oauth-protected-resource/qiita /.well-known/oauth-authorization-server/qiita
    handle @qiita {
        request_body {
            max_size 2MB
        }
        reverse_proxy 127.0.0.1:8765
    }
    # 追加サービスは同様の handle ブロックを追加する。
    handle {
        respond 404
    }
}
```

OAuthの発見用メタデータはサービスパス外の `/.well-known/...` に置かれるので、両方のパスを必ず転送してください。`handle_path` などでパスを取り除かないでください。アクセスログは有効にしないでください。一つのオリジンを共有するため、同じホスト上のサービスは同一の信頼境界に置いてください。

| 用途 | パス（/qiitaの場合） |
|---|---|
| MCP | /qiita |
| OAuth Authorization | /qiita/authorize |
| OAuth Token | /qiita/token |
| OAuth Revocation | /qiita/revoke |
| Qiita OAuth callback | /qiita/oauth/callback |
| Protected resource metadata | /.well-known/oauth-protected-resource/qiita |
| Authorization server metadata | /.well-known/oauth-authorization-server/qiita |

オリジンのみを指定する旧来の構成も使用可能です。その場合、MCP URLは /mcp、OAuthエンドポイントはルート配下に配置されます。

- 外部にDB、環境変数、管理ポートを公開しない。
- 最大リクエストサイズ、レート制限をプロキシで設定する。
- OAuthの認可コードやstateがクエリに含まれるため、アクセスログにクエリ、Authorization、Cookie、本文、レスポンスを記録しない。
- 1プロセス・1ワーカーで運用する。SQLite DBと暗号鍵のバックアップは分けて暗号化する。
- ChatGPTの社内ワークスペースに限定してプラグインを配布する。Qiitaの認可だけでは「どのChatGPTワークスペースから接続したか」を識別・強制制限できないため、機密データの利用範囲についてはワークスペース設定と社内方針も確認する。

### 2. Qiita Team OAuthアプリを登録する

Qiita公式の[API認証仕様](https://qiita.com/api/v2/docs)に従い、OAuthクライアントを登録し、コールバックURLを `https://<MCPホスト>/qiita/oauth/callback` に設定します（オリジンのみを指定する場合は `/oauth/qiita/callback`）。チームオーナーは[チーム別アクセストークンのOAuth発行を許可](https://teams.qiita.com/help/configure-access-token-for-teams-api/)してください。Qiita Teamの `read_qiita_team` と `write_qiita_team` のみをリクエストします。

### 3. 起動

Python 3.12 を推奨。既存CLIのNode.js環境は変更しません。

```sh
cd mcp
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

以下の環境変数をサービスの秘密情報管理機構から設定してください。秘密をリポジトリに入れたりチャットに貼ったりしないでください。

| 名前 | 内容 |
|---|---|
| QIITA_DOMAIN | example-team.qiita.com のようなチーム固有のホスト名 |
| MCP_PUBLIC_URL | https://mcp.example.com/qiita のようなHTTPSのサービスURL（オリジンのみも可） |
| QIITA_CLIENT_ID / QIITA_CLIENT_SECRET | Qiita登録アプリの資格情報 |
| MCP_CLIENT_ID / MCP_CLIENT_SECRET | ChatGPT側の事前登録OAuthクライアントIDとランダムな秘密（32文字以上） |
| MCP_REDIRECT_URI | ChatGPTのプラグイン設定に表示される正確なコールバックURL |
| TOKEN_ENCRYPTION_KEY | Fernet鍵（下記コマンドで作成、永続化） |
| MCP_DB_FILE | OAuth用SQLite DBの場所。既定: data/oauth.sqlite3 |
| PORT | 既定: 8765 |

鍵生成:

```sh
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
python -c 'import secrets; print(secrets.token_urlsafe(48))'
```

1つ目はTOKEN_ENCRYPTION_KEY、2つ目はMCP_CLIENT_SECRETの生成例です。生成結果を安全に保管してください。

```sh
python server.py
```

### 4. ChatGPTに追加（組織管理者）

[OpenAIの設定ガイド](https://developers.openai.com/api/docs/mcp)を参照し、プラグインのカスタムMCPサーバーに `https://<MCPホスト>/qiita` を追加します（オリジンのみを指定する場合は `/mcp`）。認証方法はOAuthの事前登録クライアント（client_secret_post）を選択し、MCP_CLIENT_ID / MCP_CLIENT_SECRETを設定します。ChatGPTが表示する正確なリダイレクトURIにMCP_REDIRECT_URIを合わせます。動的クライアント登録は行いません。

OAuth discovery: `/.well-known/oauth-authorization-server/qiita` と `/.well-known/oauth-protected-resource/qiita`（上記の共有ホスト構成の場合）。

各社員が自身のChatGPTから接続し、Qiita Teamにログイン・認可した後、`whoami` で本人名義を確認します。まず読み取り、その後、明示的な許可を得てテスト用グループに投稿し、実際の投稿者と公開範囲を確認します。

## テスト

```sh
cd mcp
python -m unittest -v
```

テストはモック上流のみで実行し、実際のQiita記事は読み書きしません。2アカウントの分離、本人名義、第三者記事への更新拒否、更新対象グループ維持、OAuthのPKCE、リダイレクトURI、resource、コードの再利用拒否、リフレッシュと取り消しを確認します。ルートホストと /qiita の両構成で認可・MCP操作を検証し、パス付き構成ではルートの認可エンドポイントを公開しないことも検証します。

## セキュリティ、運用上の制約

- リモートサーバーはアクセストークンをハッシュ化し、Qiita側の資格情報はFernetで暗号化して保存します。記事本文はDBに保存しません。MCPアクセスの有効期限は1時間、認可の絶対期限は30日で、リフレッシュ時にトークンをローテーションします。
- 認可取り消しはMCP側の対応する認可とトークンを失効させます。**Qiita側のアクセストークンは自動失効しない**ので、Qiita Team側でユーザーごとに認可を取り消してください。メンバーを外した場合もQiita側の失効を確認してください。
- Qiitaからの名前や記事本文等は信頼しない入力として扱います。社内情報をChatGPTに転送するため、所属ワークスペースのデータ管理方針を確認してください。
- 本人以外の記事の更新、共同編集者としての更新、添付ファイル、コメントは未対応です。グループ変更も対象外です。
- 更新日時の確認はAPIによる排他的な更新ではないため、確認後に別の編集が開始される競合までは防げません。書き込み失敗時に自動再試行しません。
- 本番での実際のOAuth接続、Qiita Teamでの投稿・権限、ChatGPTプラグイン設定は未検証です。公開運用前にレビューと実テナントでの受け入れ試験が必要です。
