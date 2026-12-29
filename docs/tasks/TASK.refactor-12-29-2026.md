---
task_id: 20261229-04
intent_id: INT-P2PXIV-REFACTOR
owner: Codex
status: completed
last_reviewed_at: 2026-12-29
next_review_due: 2027-03-29
---

# p2pXiv の目録・転送・画面の責務を整理する

## Objective

目録の形式、同期、配布、検索、画面をそれぞれ独立して変更・確認できるようにする。既存の利用者がデータを変換せず、同じ手順で利用できるようにする。

## Scope

`2baf04f` のアプリと試験を対象とする。機能追加、公開網への参加、サービスや遠隔リポジトリの変更、共有ワークフローの固定版の変更は含めない。

## Requirements

- 署名の参照先である目録のバイト列、Torrent の info hash、SQLite の形式、HTTP・MCP の入出力と認証範囲を保つ。
- 発行・複製・購読の優先順、再試行と明示的な停止を保ち、保存に失敗しても既存の配布を失わない。
- ZIP の照合中に転送を停止した利用者の意思を保つ。
- 本番の読み込み順で6言語の画面を確認し、目録選択や古い非同期応答を取り違えない。
- API と MCP の型参照を含む Python のモジュール間の依存を一方向にする。

## Affected Paths

[設計と担当ファイル](../ARCHITECTURE.md)を参照。Unified Swarm の `DynamicTaskDecomposer` と `JevTaskEvaluator` で、画面・保存・転送・目録サービスを同時に作業できる単位に分け、共通操作の整理と統合検証を後続に置いた。ファイルの所有範囲を分けた3セッションと統合担当で実装し、目録サービスの差分は別担当が確認した。変更範囲の確認には `UnifiedSwarmRuntime.plan_change_impact_tasks` を使い、基点を `2baf04f` に指定した。選択された `root:unit` に加え、画面と端末内3ノードで検収する。

## Local Commands

[回帰試験と文書の検査](../../RUNBOOK.md)を参照。試験では一時保存先を使う。

## Acceptance Criteria

[構造整理の検収記録](../acceptance/AC-20261229-04.md)で互換性、異常時の状態、操作画面、未実施範囲を確認する。
