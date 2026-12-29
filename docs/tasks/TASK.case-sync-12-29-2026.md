---
task_id: 20261229-06
intent_id: INT-P2PXIV-CASE-SYNC
owner: Codex
status: completed
last_reviewed_at: 2026-12-29
next_review_due: 2027-03-29
---

# ミラーの配布版と元サイトの確認日時を区別する

## Objective

ミラーとの一致が元サイトの最新性を保証するように見える表示を修正する。

## Scope

Human-Slop-Papers の公開モードでの更新確認と、QAツールの検証手順を対象にする。同期サービス、公開範囲、転送開始の条件は変えない。

## Requirements

- 目録との照合結果と、同じ配布版についてミラーが最後に確認に成功した日時を分ける。
- 直近の同期失敗を明示する。時刻が不明でも差分を表示する。
- ユーザー操作時だけミラーに問い合わせ、端末内の比較は通信なしで維持する。

## Affected Paths

`case_catalog.py`、`static/case-updates.js`、Python・Webの試験、利用者向け手順と `qa/`。

## Local Commands

[試験手順](../../qa/README.md)に従い、実際に表示された時刻と比較結果を記録する。

## Acceptance Criteria

[検収記録](../acceptance/AC-20261229-06.md)で同期失敗、復旧、版の相違、照会中の切替、端末内モードを確認する。
