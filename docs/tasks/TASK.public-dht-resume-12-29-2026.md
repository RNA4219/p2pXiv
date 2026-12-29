---
task_id: 20261229-05
intent_id: INT-P2PXIV-DHT-RESUME
owner: Codex
status: completed
last_reviewed_at: 2026-12-29
next_review_due: 2027-03-29
---

# 公開 DHT での初回購読、確認後の転送、取得した書誌の保存を直す

## Objective

新しい保存先から発行者の公開鍵だけで目録を発見し、ファイル情報の確認後に PDF を受信できるようにする。

## Scope

公開モードの初期探索と転送を対象にする。既定の端末内モード、目録の形式、署名の検査、ファイルの検査、容量制限を維持する。
公開試験には同意済みの2台と試験用の鍵、再配布できる同梱 PDF を使う。常設サービスは変更しない。

## Requirements

- 初期ルーターの応答形式に対応し、最初の候補が応答しない場合も探索時間と照会数の上限を守る。
- 接続先、固定ポート、転送方式を手動で指定せずに受信する。追加のピア探索に上限を設ける。
- 情報だけを確認する場合は本体を転送しない。確認後は再接続でき、目録の旧版のピースも再利用できる。
- 取得時に選んだ発行者と書誌をローカルに保持する。購読解除と再起動の後も著者名と DOI で検索できる。
- 検索後に目録が更新された場合は、同じ論文 ID でも登録を止める。Web と MCP で検索時の版番号と目録の info hash を必須とし、再検索した結果から選び直す。

## Affected Paths

初期探索は `catalog_dht.py`、ポートと再告知は `peer_discovery.py`、目録と論文の転送は `catalog_transfer.py` と `engine.py` が担当する。
書誌の選択と版の照合は `catalog_service.py`、論文への登録は `engine.py` が担当する。
検索時の版を渡す入口は `static/catalog-results.js`、`catalog_api.py`、`mcp_adapter.py` にある。

## Local Commands

[実行手順](../../RUNBOOK.md)に従い、Python、Web、ネイティブの試験を実行する。公開試験は通常の CI と分ける。

## Acceptance Criteria

[検収記録](../acceptance/AC-20261229-05.md)で、停止中の受信量、再開後のファイル一致、差分転送と試験環境の撤去を確認する。
