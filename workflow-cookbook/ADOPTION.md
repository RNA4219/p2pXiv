# Workflow Cookbookの適用契約

コピー元コミット: 091ef971fba61c430b5e87d3dd513dd143382485

## 使い始める

1. 導入先のREADME、AGENTS、既存仕様を読み、目的・制約・完了条件を確認する。
2. [共有HUB](upstream/HUB.codex.md)、[Guardrails](upstream/GUARDRAILS.md)、
   [Blueprint](upstream/BLUEPRINT.md)、[Runbook](upstream/RUNBOOK.md)、
   [Evaluation](upstream/EVALUATION.md)から対象作業の原文へ進む。
3. [Task Seed](upstream/TASK.codex.md)、[タスク運用](upstream/docs/TASKS.md)、
   [Acceptance](upstream/docs/acceptance/)、[チェックリスト](upstream/CHECKLISTS.md)に従い、
   導入先自身の要求・変更・検証結果を導入先の文書へ記録する。
4. 参照の索引は[Birdseye](upstream/docs/birdseye/index.json)を使う。
   この索引の対象はコピーされた上流資料。導入先コードは通常検索または導入先の索引で調べる。
   鮮度不明・未登録・不適合なら原文へ戻り、生成済みを確認済みとしない。

## 文脈を維持する

[文脈継続契約](upstream/docs/contracts/task-context-continuity.md)、
[取得・観測・再開](upstream/docs/workflow-evolution.md)を参照する。
目的・制約・進捗・決定・未解決事項を保持し、ユーザーの変更を反映する。
agent-taskstateは接続できるときに既存のstate、decision、question、checkpointを使う。
履歴は保存して必要時に参照する。全履歴を毎回プロンプトへ復元する義務は追加しない。
コピー元にその義務を今後の必須改修と読める記載がある場合も、この導入契約では採用しない。
固定の100行/2ファイル制限、ツール呼び出しの本文JSONへの重複出力は要求しない。

## 検証と外部接続

[契約一覧](upstream/docs/CONTRACTS.md)、[CI構成](upstream/docs/ci-config.md)、
[評価identity](upstream/docs/contracts/evaluation-identity-contract.md)を参照する。
HATE/QEG等の接続はコピーしたtools、schemas、examplesと関連契約から構成し、
外部ツール本体・認証・環境パス・測定集合を導入先で確認する。
比較評価ではpreflight/postrunを通し、通常の単体試験をモデル性能測定として報告しない。
CIやブランチ保護、owner、KPI、承認条件は導入先の契約に合わせる。
ユーザーの許可と適用条件を確認せず、一律の追加承認ルールを作らない。
対応runnerのないツールを実行したことにしない。

## コピーの範囲と残る作業

upstreamにはGitの固定コミットにある全ファイルをそのまま収録した。
コードと文書の相対パスを維持するため、上流の過去タスク・評価資料も含む。
これらは上流の記録であり、導入先の完了タスク・実測値・合格証跡には流用しない。
上位指示、ユーザーが許可した作業、導入先固有の指示を確認して共有契約を適用する。
相互に両立しない条件、適用対象外、未接続の外部ツールは理由を記録する。
導入先の仕様・Task/Acceptance・CI・外部接続・実際の受入試験は、対象作業で整える。

upstreamは版を固定した参照領域として保持する。生成物・仮想環境・作業結果は領域外へ置き、
Pythonは-BまたはPYTHONDONTWRITEBYTECODE=1で実行してキャッシュの追加を避ける。
コード実行が必要な場合はupstreamを実行ルートとし、Python依存はpyproject.tomlを参照する。
相対入力の基準を確認し、--repo/--repo-root等に導入先のパスを指定する。
upstreamの.git履歴は収録していない。Git履歴を必要とする操作は導入先のGitルートを指定する。

コピー先の単独検査: python -B workflow-cookbook/verify.py --repo . --check
導入先ルートで実行でき、元checkout・Git・追加Python依存は不要。
公開CLIからも wfc-copy --repo <導入先> --check で同じ検査ができる。
verify.pyは導入時のCLIコードをそのまま同梱し、manifestにhashを記録する。
コピー成功は運用準拠・テスト合格の認定ではない。運用状態はnot_evaluatedのままとする。

## Gitで共有した後の検査

manifest v2は元のSHA-256に加え、統一改行のUTF-8テキストのLF/CRLF版を記録する。
commit/clone後もその完全一致で検査する。本文変更、部分的な改行変更、バイナリ変更は検出する。
AGENTSの管理ブロックもLF版かCRLF版の完全一致で検査し、既存部分やGit設定は変更しない。
filterや文字コード変換、混在改行の変換を同一内容とは認定しない。
旧v1コピーは従来のバイト一致で検査し、自動移行はしない。
