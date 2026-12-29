---
intent_id: INT-P2PXIV-WORKFLOW
owner: RNA4219
status: active
last_reviewed_at: 2026-12-29
next_review_due: 2027-03-29
template_version: 1.0.0
---

# p2pXiv の開発案内

[利用手順](README.md)と[設計](docs/ARCHITECTURE.md)を起点に、変更する箇所の契約と試験を選ぶ。
作業を引き継ぐときは、該当するタスクの目的、未解決事項、検証結果を確認する。

## 変更箇所から探す

| 変更対象 | 読む箇所 | 重点的に確認すること |
| --- | --- | --- |
| 起動、保存先、認証 | `p2pxiv.py`、`cli_i18n.py` | 既定の端末内モード、既存トークン、6言語のヘルプ |
| API と MCP | `api.py`、`mcp_adapter.py`、`paper_commands.py` | 同じ目録の検索、利用できる操作、読み取り専用モード |
| ファイルと転送 | `metainfo.py`、`engine.py`、`archive_checks.py` | データの上限、Web Seed、確認後の受信、停止と再開 |
| Web 画面 | [画面の変更箇所](docs/ARCHITECTURE.md#画面の変更箇所)、`static/index.html`、`static/style.css` | 空の一覧、警告、配布範囲、表示言語 |
| 分散目録 | [分散目録タスク](docs/tasks/TASK.distributed-catalog-12-29-2026.md) | 発行者の識別、同期失敗時の扱い、端末内検索 |
| 目録の継続配布 | [複製と試験](docs/tasks/TASK.catalog-field-trial-12-29-2026.md) | 初期候補、署名の維持、差分転送、発行停止後の新規取得、論文間の関係 |
| 依存関係と責務の分離 | [構造整理の記録](docs/tasks/TASK.refactor-12-29-2026.md) | 目録の互換性、再試行と配布の寿命、画面の読込順、循環依存 |
| 開発手順の保守 | [導入タスク](docs/tasks/TASK.workflow-cookbook-12-29-2026.md) | 固定版、文書構成、索引と検収記録 |

## 作業の進め方

1. [対象と契約](BLUEPRINT.md)および[変更時の注意](GUARDRAILS.md)で境界を確認する。
2. [実行手順](RUNBOOK.md)に沿って変更箇所を試験する。
3. [受け入れ基準](EVALUATION.md)と実際の結果を突き合わせる。
   複数段階の作業は [タスク](docs/tasks/) と [検収記録](docs/acceptance/) を同じ `task_id` で結ぶ。

[主要文書の索引](docs/birdseye/hot.json)は、p2pXiv の開発文書をたどるために使う。
索引にないコードや更新後の仕様は原文で確認する。共通ルールの原文は
[Workflow Cookbook の導入契約](workflow-cookbook/ADOPTION.md)から参照できる。
