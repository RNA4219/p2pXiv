# 事例集の更新を検証する

[利用者向けの仕様](../README.md#human-slop-papers-を検索して更新を確認する)と、[検収記録](../docs/acceptance/AC-20261229-06.md)を参照する。
アプリと別の環境に導入する。検証結果は毎回新しいフォルダーへ保存し、過去の合格結果を使い回さない。

## QAツールの準備

PowerShell と Python 3.11 の例。リポジトリの直下から実行する。
[Python用の導入ファイル](requirements.txt)で RanD、HATE、manual-bb の取得元と版を指定している。

```powershell
$qa = Join-Path ([IO.Path]::GetTempPath()) ("p2pxiv-qa-" + [guid]::NewGuid())
uv venv --python 3.11 "$qa/venv"
uv pip install --python "$qa/venv/Scripts/python.exe" -r qa/requirements.txt
$bb = "$qa/venv/Scripts/bb-harness.exe"
$hate = "$qa/venv/Scripts/hate.exe"
& $bb --version
```

静的解析と総合判定には Node.js と Rust を使う。各ツールのライセンスは取得元を確認する。

```powershell
git clone https://github.com/RNA4219/code-to-gate.git "$qa/ctg"
git -C "$qa/ctg" checkout --detach ae8e1bb4210aecb1c2943cfcaea2aa07ad49ae94
npm --prefix "$qa/ctg" ci --ignore-scripts
npm --prefix "$qa/ctg" run build
cargo install --locked --git https://github.com/RNA4219/quality-evidence-graph.git --rev 118ff066547db77dae9751949d16f4f8ef73fc82 --root "$qa/qeg" --bin qeg
```

## 事例集の確認手順

1. 要求の変更時は [RanD](https://github.com/RNA4219/RanD) の監査結果と [受け入れ条件](case-updates/mirror.feature_spec.json) を照合する。必要なら `& $bb import rand --input $packet --feature-id CASE-SYNC --output "$qa/intake"` で schema 2.0 の監査結果を取り込む。実行環境や期待値を確認してからケースを更新する。
2. [Code-to-gate](https://github.com/RNA4219/code-to-gate) の `analyze` と `readiness` で変更対象のコードと試験を調べる。配布用ファイルと検証対象を区別し、対象範囲と指摘の調査結果を記録する。
3. [回帰試験](../RUNBOOK.md)の JUnit、LCOV、静的解析の SARIF、同じビルドの ci-context.json を [HATE](https://github.com/RNA4219/harness-auto-test-evidence) に渡す。`& $hate p0a --input $auto --out "$qa/hate" --source-version 0.3.0` の判定を確認する。OS限定の試験は対応環境で同じテストIDを実行する。
4. [manual-bb](https://github.com/RNA4219/manual-bb-test-harness) の[観点](case-updates/mirror.observation_set.json)、[リスク](case-updates/mirror.risk_register.json)、[モデル](case-updates/mirror.test_model.json)、[ケース](case-updates/mirror.manual_case_set.json)を使用する。実際の画面で確認し、同じビルドに対する観測結果を個別に記録する。
5. [QEG](https://github.com/RNA4219/quality-evidence-graph) の `gate-input.json` に各結果の出典、版、ハッシュ、実行時刻を結ぶ。テスト結果の参照には同じビルドの証跡だけを使う。manual-bb v1 契約へ変換するときも原本を保管する。

## 手動試験と判定

外部通信を模擬し、一時ライブラリで [テスト用の A と B](../tests/test_case_catalog.py) を使う。
ミラーの配布版を B とし、TC-001 → 004 → 002 → 003 → 005 の順で試す。確認時刻はタイムゾーンを含めて照合する。
再利用期間内は前回の結果が表示されるので、状態を切り替えたら5分以上進める。
準備5分、各ケース2分、記録3分、再試行2分の計20分を目安にする。

`$run` に当該ビルドで収集した実行記録を置く。ケースを変更したら `bind-cases` で版を更新し、新しいケースで再実行する。判断に使う結果ファイルは毎回新規作成する。

```powershell
$build = git rev-parse HEAD
& $bb gate --build-id $build `
  --feature qa/case-updates/mirror.feature_spec.json --model qa/case-updates/mirror.test_model.json `
  --observations qa/case-updates/mirror.observation_set.json --risk qa/case-updates/mirror.risk_register.json `
  --cases qa/case-updates/mirror.manual_case_set.json --evidence "$run/execution_evidence" `
  --automation "$run/mirror.automation_evidence.json" --defects "$run/mirror.defect_register.json" `
  --output "$qa/gate.json"
if ($LASTEXITCODE -ne 0 -or (Get-Content "$qa/gate.json" -Raw | ConvertFrom-Json).status -ne "go") { throw "手動試験の判定を確認してください" }
& "$qa/qeg/bin/qeg.exe" gate "$run/qeg"
if ($LASTEXITCODE -ne 0) { throw "QEG の指摘を確認してください" }
& "$qa/qeg/bin/qeg.exe" record "$run/qeg"
```

公開DHTや本番サイトに試験データを送らない。同期失敗を再現するために実サービスを停止しない。
