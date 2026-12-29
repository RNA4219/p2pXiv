---
task_id: 20261229-01
intent_id: INT-P2PXIV-WORKFLOW
owner: Codex
status: done
last_reviewed_at: 2026-12-29
next_review_due: 2027-03-29
---

# p2pXiv に Workflow Cookbook を導入する

## Objective

次の変更を別の作業者が再現できるよう、固定版の共有資料と p2pXiv 専用の検査手順を同じリポジトリに置く。

## Scope

正規 CLI による全体コピー、導入先の Tier 3 文書、タスクと検収票、主要文書の索引、読み取り専用の CI 定義を対象とする。
外部の実行環境、リモート設定、本番配備は変更しない。

## Requirements

入力は RNA4219/workflow-cookbook の固定コミットと p2pXiv の現行仕様。
出力は参照用の固定版、[開発案内](../../HUB.codex.md)、検査器、導入先の作業記録。
既存 README、実行中のサービスやユーザーのライブラリはそのまま保つ。

## Affected Paths

`AGENTS.md`、`workflow-cookbook/`、ルートの開発文書、`tools/check_workflow.py`、
`docs/tasks/`、`docs/acceptance/`、`docs/birdseye/`、`.github/workflows/`、`governance/`、
`tools/check_ci.py`、`docs/ci-config.md`。

## Local Commands

[実行手順](../../RUNBOOK.md)に従って `python -B tools/check_workflow.py` を実行する。
[CI の設定と検査手順](../ci-config.md)に沿ってジョブ、権限、検収一覧を確認する。

## Acceptance Criteria

[AC-20261229-01](../acceptance/AC-20261229-01.md) で固定版の整合性、Tier、確認記録、索引の鮮度と CI の構成を判定する。
