---
intent_id: INT-P2PXIV
owner: RNA4219
status: active
last_reviewed_at: 2026-12-29
next_review_due: 2027-03-29
template_version: 1.0.0
---

# 受け入れ基準

変更した領域に対応する試験を[実行手順](RUNBOOK.md)から選ぶ。失敗や環境依存のスキップは別に記録する。

| 領域 | 確認する挙動 | 主な試験 |
| --- | --- | --- |
| 起動と API | 指定した保存先だけを使い、認証と書き込み条件を維持する | `tests/test_cli_i18n.py`、`tests/test_api.py` |
| MCP | 公式クライアントから操作でき、読み取り専用時は変更操作を提供しない | `tests/test_mcp_live.py` |
| 転送 | 情報取得だけでは本体を受信しない。容量判定、停止、再開、受信結果を検証する | `tests/test_transfer.py`、`tests/test_webseed.py` |
| 画面 | 6言語のキーと差し込み項目が一致し、主要操作を画面から完了できる | `tests/web_i18n.test.mjs`、`tests/web_catalog.test.mjs` と一時ライブラリでの操作 |
| 分散目録 | 検証した版の取り込み、更新拒否、検索と取得の境界を確認する | [目録の検収記録](docs/acceptance/AC-20261229-02.md) |
| 目録の継続配布 | 発行停止後の再告知、差分の再利用、版・引用・記録の出典、公開試験の判定範囲を確認する | [継続配布の検収記録](docs/acceptance/AC-20261229-03.md) |
| 構造整理 | 配布 JSON と識別子、ジョブの優先順と失敗時の状態、共通操作、画面の動作と依存方向を検査する | [構造整理の検収記録](docs/acceptance/AC-20261229-04.md) |
| 開発文書 | 固定版の整合、Tier 3、テンプレートの版、タスクと検収の対応、要約の鮮度を確認する | [導入の検収記録](docs/acceptance/AC-20261229-01.md) |

## 記録する内容

実行環境、試験コマンド、期待した結果、実際の結果、未検証の範囲を記載する。
失敗の修正後は影響する試験を再実行する。公開 DHT の動作や実運用での性能については、実際に測定した範囲だけを記す。
モデル等の比較評価を行う場合は[評価の契約](workflow-cookbook/upstream/docs/contracts/evaluation-identity-contract.md)で、実行前の条件と実行後の記録を確認する。
