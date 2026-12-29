---
intent_id: INT-P2PXIV-WORKFLOW
owner: RNA4219
status: active
last_reviewed_at: 2026-12-29
next_review_due: 2027-03-29
template_version: 1.0.0
---

# p2pXiv の開発・検証手順

リポジトリ直下で実行する。共有資料の検査には Python 3.11 以降が必要。
アプリは Python 3.11、uv、Web のテストは Node.js を使う。

## 対象を絞った試験

```powershell
uv run --frozen --python 3.11 python -B -m pytest -q tests/test_api.py tests/test_cli_i18n.py tests/test_mcp_live.py
uv run --frozen --python 3.11 python -B -m pytest -q tests/test_transfer.py tests/test_webseed.py
uv run --frozen --python 3.11 python -B -m pytest -q tests/test_catalog_dht.py tests/test_catalog_store.py tests/test_catalog_acceptance.py tests/test_catalog_integration.py
uv run --frozen --python 3.11 python -B -m pytest -q tests/test_catalog_replica.py tests/test_catalog_delta.py tests/test_catalog_trial.py tests/test_catalog_relations.py
uv run --frozen --python 3.11 python -B -m pytest -q tests/test_dependencies.py tests/test_catalog_jobs.py
node --test tests/web_i18n.test.mjs tests/web_catalog.test.mjs
```

[受け入れ基準](EVALUATION.md)に応じて必要な行と、変更した機能の試験を選ぶ。
Python 全体の回帰試験は対象を `tests/` に指定する。別クライアントとの転送試験には aria2c が必要。
実機では未使用の一時フォルダーを `--data` に指定する。端末内で起動し、画面の配布範囲、確認と中止、データの保存結果を確認する。
失敗時は実行した箇所、タイムアウト、スキップ理由を区別して記録する。

既存の事例集との互換性を確認する場合は [ネイティブ版のビルド手順](README.md#human-slop-papers-を検索して更新を確認する)を先に実行する。
目録の継続配布は端末内の3ノードと2つの独立した DHT 保存先を用いて検証する。
[公開回線の試験](docs/FIELD-TRIAL.md)は参加者の同意と試験用の回線が用意された場合にだけ実施する。通常の CI には含めない。

## Workflow Cookbook の検査

```powershell
python -B tools/check_workflow.py
```

固定版のファイル、テンプレートの版、Tier 3、検収票、タスクとの対応、Birdseye の原文と要約を順に検査する。
失敗した場合は表示された対象を修正する。索引対象の文書を変えたときは、原文と
`docs/birdseye/caps/` の該当する要約を読み合わせ、記述や参照関係を直す。
確認した文書だけを指定して更新する。例として開発案内だけを確認した場合は次を使う。

```powershell
python -B tools/check_workflow.py --review HUB.codex.md
```

複数の文書を確認した場合はパスを空白で区切る。引数を付けない検査では確認記録を更新しない。
作業の引き継ぎでは [タスクの書式](workflow-cookbook/upstream/TASK.codex.md) と
[受け入れ記録の書式](workflow-cookbook/upstream/docs/acceptance/README.md) を参照する。
GitHub Actions のジョブや権限、検収一覧の確認方法は [CI の設定と検査手順](docs/ci-config.md) に従う。

## 固定版の更新と復旧

[上流の導入手順](workflow-cookbook/upstream/docs/adoption-guide.md)を確認する。
別の空の作業先に、確認したコミットを `python -B -m tools.adoption --ref <commit> --repo <directory>` で展開する。
差分とライセンスを確認し、参照一式、管理ブロック、検査用の固定コミット、各テンプレートの版を整合させる。
本体の保存先と個人の設定は固定版に含めない。失敗した場合は変更した固定版と該当文書だけを直前の整合した版に戻す。
共有を行う場合は対象をステージした後に `python -B workflow-cookbook/verify.py --repo . --check-git-modes` で Git の実行属性を確認する。
