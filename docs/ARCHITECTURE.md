# p2pXiv の設計

論文の PDF は BitTorrent で配布し、論文の検索や転送の操作にはローカルの Web 画面と MCP を使う。通常の BitTorrent クライアントは `.torrent` または magnet リンクだけで参加できる。MCP 接続や p2pXiv 独自の属性は不要とする。

## 処理の分担

- **入口**　Web 画面は FastAPI の HTTP API を呼ぶ。エージェントは公式 Python SDK の `/mcp` にステートレスな Streamable HTTP で接続する。
- **アクセス制御**　両方の入口で接続元をループバックに限定し、`Host` と、送信された場合は `Origin` を検証する。Web API は POST など GET・HEAD 以外のリクエストに `X-P2PXiv: 1` を要求する。`/mcp` では毎回 Bearer トークンを照合する。
- **共通処理**　API と MCP は同じ論文ライブラリを操作する。SQLite で書誌情報を管理し、BitTorrent のメタデータ処理とピース転送を libtorrent に任せる。MCP のセッションを閉じても、論文の登録内容は SQLite に残る。
- **互換性**　論文の題名や著者を管理するために、受け取った torrent の `info` 辞書を書き換えない。書き換えると info hash が変わり、既存の配布元に接続できなくなる。Web API と MCP のアクセス制御は BitTorrent の配布先には適用されない。

## 参考にした実装

地元LLM の `website`（`42d2498e8115`）では、`crates/portal-server/src/mcp.rs` と HTTP 側の入口から、`lib.rs` の `invoke_credential_with_transport` に共通の操作を渡す。p2pXiv でも通信形式の変換を入口で済ませる。単一端末で動かせるよう、ポータルの Rust サーバー、PostgreSQL、会員管理には依存しない。

[agent-protocols v2](https://github.com/RNA4219/agent-protocols/tree/c3d64bc3b8b7e6549bd30d9d176c954ae785039a) の `IntentContract` で[開発意図](intent.json)を記録する。これは開発作業の依頼内容を表す。MCP の通信や torrent の配布には使わない。`requestedCapabilities` は開発に必要な操作の申告であり、権限の付与や公開の承認を意味しない。

同じコミットの [IntentContract と共通スキーマ](agent-protocols/schemas/v2/) を [MIT ライセンス](agent-protocols/LICENSE) とともに同梱した。開発依存関係の導入後、プロジェクト直下で次のコマンドを実行すると、ネットワークを使わずに開発意図の書式を検証できる。

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_contract.py
```
