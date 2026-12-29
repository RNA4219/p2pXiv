# p2pXiv の開発

日本語で記載する。[開発案内](HUB.codex.md)から変更対象と検証方法を選ぶ。
アプリの試験対象は `tests/`。一時ライブラリと端末内のピアを使い、利用者の保存先を保つ。
共有資料は固定版として扱い、コピーの整合性と導入先文書を `python -B tools/check_workflow.py` で確認する。

<!-- workflow-cookbook:full:v1 -->
## Workflow Cookbook

共有ワークフローは [導入契約](workflow-cookbook/ADOPTION.md) と
[正本HUB](workflow-cookbook/upstream/HUB.codex.md) に従う。
開始時に導入契約を読み、対象作業に必要な原文・実行手順・検証契約を参照する。
上位指示、ユーザーの作業許可、導入先固有の指示を確認し、衝突は根拠付きで扱う。
コピー元の実績を導入先の検証結果として扱わない。
<!-- /workflow-cookbook:full:v1 -->
