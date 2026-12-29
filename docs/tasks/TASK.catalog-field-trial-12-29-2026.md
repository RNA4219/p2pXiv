---
task_id: 20261229-03
intent_id: INT-P2PXIV-FIELD
owner: Codex
status: completed
last_reviewed_at: 2026-12-29
next_review_due: 2027-03-29
---

# 発行元の停止に備え、分散目録を複数端末で検証する

## Objective

新しい利用者が発行者の公開鍵を照合して購読し、発行元の停止後も協力者を通じて目録に到達できるようにする。公開回線で試した範囲を区別して記録する。

## Scope

初期購読候補の配布、明示的に許可した目録の自動複製と再告知、転送量の削減、論文の版・引用・査読と検証記録の照会、独立回線の試験用コマンドを対象とする。地元のLLMの公式鍵を決める運用と、同意を得た別回線3〜5台での試験は実施待ち。

## Requirements

- 発行者名と公開鍵を照合し、候補からの購読と複製をそれぞれ利用者が選ぶ。PDF の取得と配布には資料ごとの判断が必要。
- 発行者の秘密鍵を複製先に渡さず、署名を維持する。再起動時は配布範囲を照合し、解除後は再開しない。
- 前版と一致したピースを再利用し、完成した目録を検証してから更新する。失敗時には正常な既存の版を保つ。
- 論文間の関係と記録には発行者を明示する。旧形式の目録を受け取れるようにする。
- 公開試験に参加する端末は明示的に許可されたものだけとする。秘密情報や接続元アドレスを試験記録に残さない。

## Affected Paths

`catalog_invite.py`、`catalog_service.py`、`catalog_dht.py`、`catalog_transfer.py`、`catalog_store.py`、`catalog_relations.py` と各操作画面、API、MCP、`tools/catalog_trial.py`、試験・運用文書。

## Local Commands

[検証手順](../../README.md#検証)と[継続的インテグレーション](../ci-config.md)を参照する。公開通信は通常の回帰試験に含めず、[独立回線での試験](../FIELD-TRIAL.md)に分ける。

## Acceptance Criteria

[継続配布の検収記録](../acceptance/AC-20261229-03.md)で端末内試験、未実施の公開試験、鍵の配布可否を分けて判定する。
