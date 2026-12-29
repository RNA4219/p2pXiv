# p2pXiv の継続的インテグレーション

[検査の設定](../governance/policy.yaml)にはプロジェクトで検査するジョブを記載する。
プルリクエストと `main` への push で、次の組み合わせを実行する。

| 検査 | 実行定義 | ジョブと役割 |
| --- | --- | --- |
| `governance-gate` | [.github/workflows/governance-gate.yml](../.github/workflows/governance-gate.yml) | `governance` が固定版と文書、検収、Git の実行属性、下記の構成を検査する |
| `python-ci` | [.github/workflows/test.yml](../.github/workflows/test.yml) | `unit` が環境を準備し、目録変換ツールのビルドと CTest を経て、`tests/` の Python と Node.js の試験を実行する |

## 検査の範囲

- `check_ci_gate_matrix` は必須ジョブと実行定義、本文書の対応を確認する。
- `check_security_posture` はワークフローの読み取り権限、Action のコミット固定、
  checkout 時の認証情報の破棄、個人用データと鍵の Git 除外を確認する。
- `generate_acceptance_index` は導入先の検収票だけを読み、ジョブの要約に一覧を表示する。
- `check_branch_protection` は既定ブランチへの push 時に GitHub の
  [ref_protected](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#github-context)
  を確認する。保護もルールセットも適用されていない場合は警告する。
  各必須ステータスの強制状況や管理者の例外設定までは判定しない。リポジトリの設定は変更しない。

## ローカルで確認する

Python 3.11、Git、PyYAML 6.0.3 を使う。PyYAML は CI 定義を読むときにだけ必要になる。
アプリの依存関係は変えず、必要なら `uv run --no-project --with PyYAML==6.0.3 python -B` で以下の
`python -B` を置き換える。

```powershell
python -B tools/check_workflow.py
python -B tools/check_ci.py check_ci_gate_matrix
python -B tools/check_ci.py check_security_posture
python -B tools/check_ci.py generate_acceptance_index
```

本番の保護状態は GitHub 側の実行で確認する。端末内の検査は[実行手順](../RUNBOOK.md)に従う。
aria2c がない環境では該当する互換性試験がスキップされるので、結果に表示されたスキップ理由も確認する。
