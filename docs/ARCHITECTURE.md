# p2pXiv の設計

論文の PDF は BitTorrent で配布し、論文の検索や転送の操作にはローカルの Web 画面と MCP を使う。通常の BitTorrent クライアントは `.torrent` または magnet リンクだけで参加できる。MCP 接続や p2pXiv 独自の属性は不要とする。

## 処理の分担

- **入口**　Web 画面は FastAPI の HTTP API を呼ぶ。エージェントは公式 Python SDK の `/mcp` にステートレスな Streamable HTTP で接続する。
- **アクセス制御**　両方の入口で接続元をループバックに限定し、`Host` と、送信された場合は `Origin` を検証する。Web API は POST など GET・HEAD 以外のリクエストに `X-P2PXiv: 1` を要求する。`/mcp` では毎回 Bearer トークンを照合する。
- **ブラウザー**　画面のスクリプト、スタイル、API 通信を CSP で同一オリジンに限定する。PDF は専用の制限を維持する。認証や接続元の確認で拒否した場合にも、キャッシュへの保存禁止と同一オリジンへの読み込み制限を適用する。
- **トークン**　起動時に通常ファイルであることとリンク数を検査し、開いたファイルと検査したファイルが一致した場合だけ、上限を設けて読み込む。Unix では所有者とアクセス権も確認する。
- **共通処理**　`api.py` と `mcp_adapter.py` は `paper_commands.py` の論文操作を共有する。入力ファイルの検査、一時コピー、ライブラリ操作のエラー変換は共通処理に置く。HTTP の認証・ヘッダーと MCP のツール登録はそれぞれの入口で扱う。MCP を閉じても SQLite の登録内容は残る。
- **互換性**　論文の題名や著者を管理するために、受け取った torrent の `info` 辞書を書き換えない。書き換えると info hash が変わり、既存の配布元に接続できなくなる。Web API と MCP のアクセス制御は BitTorrent の配布先には適用されない。

## 画面の変更箇所

スクリプトは `static/index.html` の `defer` 順に読み込み、最後の `app.js` で初期化する。画面遷移や表示言語、ライブラリの最新状態はここで管理する。

| 変更したい処理 | 担当するファイル |
| --- | --- |
| 端末の論文一覧、並び替え、絞り込み、転送一覧 | `static/library-view.js` |
| 表紙、ヘッダーの図、アイコン | `static/paper-art.js` |
| 目録の更新、配布範囲の照合、共通の書き込み操作 | `static/catalog.js` |
| 招待・参照の入力検査と表示更新の判定 | `static/catalog-data.js` |
| 購読、複製、候補の表示 | `static/catalog-subscriptions.js` |
| 検索結果、版・引用・検証記録の照会 | `static/catalog-results.js` |
| 発行対象の選択と確認、発行停止 | `static/catalog-publisher.js` |

## 転送の開始と容量判定

- `--mcp-read-only` では目録検索・関係の照会を含む参照用の6ツールを登録した時点で MCP の構築を終える。Web API の権限は変えない。
- Web から追加した論文は一時停止で保存する。確認画面からの要求には表示中の配布範囲を含め、サーバーと食い違う場合は開始しない。
- マグネットの情報取得中は受信ファイルの優先度をゼロに保ち、SQLite の `active` を変更しない。情報がそろったら停止するため、確認前にアプリを再起動しても本体の受信は始まらない。端末内モードでは明示したピアへの再接続の待ち時間を5秒に設定する。
- ノードのロック内で `objects/` の空きと、転送対象の合計サイズから取得済みのバイト数を引いた残量を比較する。情報未取得の項目は別に数える。受信開始時、情報取得時、起動時と受信中の定期確認で判定を行う。停止した受信は利用者が再開する。

## 分散目録

発行者の識別と参照の送受信は `catalog_dht.py`、独立した v1 Torrent の検査と転送は `catalog_transfer.py` が担当する。
`catalog_service.py` は利用者の操作と同期処理を調整する。待機中に配布範囲や購読が変わる可能性があるため、通信中は状態ロックを解放し、取り込み直前に同じ購読が有効かを再確認する。

- `catalog_jobs.py` は渡された時刻から次の処理と待ち時間を決める。期限に達した処理は自分の発行、複製、購読の順。同じ区分なら期限と公開鍵の順に選ぶ。再告知は元の参照を保ち、手渡しされた購読用の参照は一度だけ使う。
- `catalog_seeding.py` の `Publication` が発行鍵と発行履歴を管理する。新しい配布を開始し、DB に確定してから旧版を解放する。明示的な配信停止とアプリ終了を区別する。`Replica` は照合済みの参照と目録を使って配布する。
- `catalog_format.py` が v1 と v2 の正規化とバイト列の生成を担う。`catalog_store.py` は SQLite の購読記録、版、検索索引を管理する。既存コードの `from catalog_store import build_catalog` も引き続き利用できる。

`catalog_api.py` と `mcp_adapter.py` は同じサービスを呼ぶ。操作と運用上の制約は[分散目録の手引き](CATALOG.md)を参照。

`catalog_snapshot` は発行者ごとに検証済みの最新版のバイト列と署名、取得経路を保持する。索引と同じトランザクションで更新する。
新版の Torrent が示す長さとハッシュに合うピースを前版から再利用する。検証失敗時は索引も複製も旧版を維持する。
`replica_policy` は利用者が明示した発行者とネットワークの組を記録する。再起動時には署名、版、info hash、保存時の SHA-256 を照合し、選択した目録だけを再配布する。
購読解除で複製設定と元のバイト列を削除する。版の巻き戻し防止用の情報と書誌索引は残す。
以前の保存先に署名済みの元データがない場合は、次の同期で同じ版も一度取得する。

`catalog_invite.py` は端末に渡された公開情報だけを候補にする。署名された v2 の論文関係は `catalog_relations.py` で検査し、購読先ごとに出典付きで扱う。
発行者が主張する関係と同じ DOI などによる検索上の集約は独立している。

## ZIPの版と照合記録

地元LLMの Web Seed と単一ファイル名の両方が同じ SHA-256 を示す場合、既存の info hash を版の識別子に使う。
`archive_checks.py` は単一のワーカーでファイルを読み、ノードのロックを保持する呼び出し側で照合記録と論文の配布可否を同時に確定する。SQLite の `archive_checks` に初回成功時刻、最終照合時刻、最新の照合結果を残す。転送を一時停止・再開する判断は `engine.py` に置く。
旧版から引き継いだ受信済みデータは、保存済みの ZIP を起動時に照合し、実際に確認した日時を記録する。
一覧は既存の論文 API から構成し、元サイトへ問い合わせない。照合は1件ずつ別スレッドで行い、ZIP の展開や同梱コードの実行はしない。
手動照合は Web の `POST /api/papers/{id}/recheck` を使う。MCP の読み取り専用モードでは状態の参照だけができる。

## 参考にした実装

地元LLM の `website`（`42d2498e8115`）では、`crates/portal-server/src/mcp.rs` と HTTP 側の入口から、`lib.rs` の `invoke_credential_with_transport` に共通の操作を渡す。p2pXiv でも通信形式の変換を入口で済ませる。単一端末で動かせるよう、ポータルの Rust サーバー、PostgreSQL、会員管理には依存しない。

[agent-protocols v2](https://github.com/RNA4219/agent-protocols/tree/c3d64bc3b8b7e6549bd30d9d176c954ae785039a) の `IntentContract` で[開発意図](intent.json)を記録する。これは開発作業の依頼内容を表す。MCP の通信や torrent の配布には使わない。`requestedCapabilities` は開発に必要な操作の申告であり、権限の付与や公開の承認を意味しない。

同じコミットの [IntentContract と共通スキーマ](agent-protocols/schemas/v2/) を [MIT ライセンス](agent-protocols/LICENSE) とともに同梱した。開発依存関係の導入後、プロジェクト直下で次のコマンドを実行すると、ネットワークを使わずに開発意図の書式を検証できる。

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_contract.py
```
