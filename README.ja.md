# Safe Router（安全版AIルーター）

9Routerをテストして見つけた危ない初期設定を全部逆にした、作り直し版。
Python標準ライブラリだけで動く。インストールする依存パッケージはゼロ。

## 9Routerとの違い

| 項目 | 9Router v0.6.3 | Safe Router |
|---|---|---|
| 待受 | 既定 `0.0.0.0`（LAN全体） | **`127.0.0.1` 固定**（変更不可） |
| 初期パスワード | `123456` | ランダム生成トークン、常に必須 |
| モデル一覧 | 未認証でも取得可能 | 認証必須 |
| 接続方式 | サブスクOAuth流用・複数アカウント回転あり | **公式APIキーのみ**（環境変数） |
| テレメトリ | ダッシュボードにGoogle Analytics埋め込み | なし。外部アセットもゼロ |
| クラウド同期 | あり（既定オフ） | 機能自体なし |
| ログ | リクエスト全文ログ機能あり | メタデータのみ。プロンプト本文は記録しない |
| サイズ | 本体74MB＋ランタイム込み131MB | `router.py` 1ファイル（約27KB） |
| メモリ | 約149MB | Python標準のみで数十MB |

## できること（v0.1.0）

- OpenAI互換 `POST /v1/chat/completions`（ストリーミング対応）
- `GET /v1/models`（認証必須）
- コンボ：モデル名1つで複数プロバイダーを順に試す自動フォールバック
- 429（レート制限）時は `Retry-After` を尊重してクールダウンし、次へ回す
- ダッシュボード `http://127.0.0.1:20129/dashboard`（プロバイダー状態・使用状況）
- プリセット：Gemini / Groq / OpenRouter / Cerebras / Ollama / LM Studio
  （OpenAI互換なら `config.json` に足すだけで増やせる）

できないこと（意図的に）：サブスクリプションOAuthの流用、複数アカウント回転、
LAN公開、クラウド同期。Anthropic形式の変換もまだない（OpenAI形式のみ）。

## Windowsでの起動

前提：Python 3.10以上（このPCには3.13導入済み）。

1. このフォルダで `start.bat` をダブルクリック
   （または PowerShell で `py router.py`）
2. ブラウザで `http://127.0.0.1:20129/dashboard` を開く
3. ローカルトークンを表示：PowerShellで `py router.py token`
4. ダッシュボードにトークンを貼って「接続」

### APIキーの渡し方（ファイルに書かない）

キーは環境変数で渡す。PowerShellの場合（そのウィンドウだけ有効）：

```powershell
$env:GEMINI_API_KEY = "（Google AI Studioで作ったキー）"
py router.py
```

キーがないプロバイダーは自動でスキップされる。状態確認は `py router.py check`。

### 設定を変える

```powershell
py router.py init   # config.json を作る
```

`config.json` の `combos` でフォールバック順を決める。例：

```json
"combos": {
  "free-auto": ["gemini/gemini-3-flash-preview", "groq/llama-3.3-70b-versatile", "ollama/llama3.1"]
}
```

モデル名は各プロバイダーの現在の正式名に合わせること（無料枠の条件も変わる）。

## VS Code連携（Cline / Continue等）

OpenAI互換プロバイダーとして設定する：

- Base URL: `http://127.0.0.1:20129/v1`
- API Key: `py router.py token` で表示したローカルトークン
- Model: `free-auto`（コンボ）または `gemini/gemini-3-flash-preview` など

## セキュリティ設計

- 待受は `127.0.0.1` 固定。LANやインターネットからは届かない
- ローカルトークンはランダム生成（`data/token.txt`、権限600）。比較は定数時間
- プロバイダーのAPIキーは環境変数から読むだけ。設定ファイル・ログ・画面に出さない
- リモートプロバイダーへの `http://` は拒否（キー漏えい防止）。httpはlocalhostのみ許可
- クラウドメタデータ宛先（169.254.169.254等）は拒否
- 使用ログ `data/usage.jsonl` は日時・プロバイダー・ステータス・遅延・トークン数のみ

## テスト

```powershell
py -m unittest -v test_router
```

モックプロバイダー2台で、認証必須・429フォールバック＋クールダウン・
ストリーミング・キーなしスキップ・ログに本文が残らないこと等、9件を検証済み。

## 次の候補

- Anthropic形式（Claude Code系ツール）への変換
- プロバイダーごとの月間上限・使用量アラート
- ダッシュボードからのconfig編集
- OpenCode Free / Kiro等の無料枠が「公式に許された接続方法」か確認できたものだけ追加
