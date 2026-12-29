"""p2pXiv 固有の CI 契約を確認する。GitHub API や外部認証は使用しない。"""
import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "workflow-cookbook/upstream"
WORKFLOWS = ROOT / ".github/workflows"
POLICY = ROOT / "governance/policy.yaml"
sys.path.insert(0, str(UPSTREAM))


def load(path):
    import yaml

    # BaseLoader は GitHub Actions の on キーを真偽値として扱わない。
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def check_ci_gate_matrix():
    from tools.ci.check_ci_gate_matrix import LOGICAL_TO_EXPECTED_CHECKS, LOGICAL_TO_WORKFLOW, validate_ci_gate_matrix
    from tools.ci.check_downstream_onboarding import assess_downstream_repo

    result = validate_ci_gate_matrix(repo_root=ROOT, policy_path=POLICY, ci_config_path=ROOT / "docs/ci-config.md")
    result.emit()
    if not result.is_success:
        raise SystemExit(1)
    policy = load(POLICY)["ci"]
    jobs = policy["required_jobs"]
    if not jobs:
        raise SystemExit("必須ジョブがありません。")
    for job in jobs:
        workflow = load(ROOT / LOGICAL_TO_WORKFLOW[job])
        if not {"push", "pull_request"} <= workflow["on"].keys():
            raise SystemExit(f"{job} の実行条件に不足があります。")
        for check in LOGICAL_TO_EXPECTED_CHECKS[job]:
            if not workflow["jobs"].get(check, {}).get("steps"):
                raise SystemExit(f"{job} に {check} の手順がありません。")
    report = assess_downstream_repo(ROOT, min_tier=3)
    if report["status"] != "ready":
        raise SystemExit(" ".join(report["recommendations"]))
    print("必須ジョブと Workflow Cookbook の接続を確認しました。")


def check_security_posture():
    files = sorted(path for path in WORKFLOWS.iterdir() if path.suffix.lower() in {".yml", ".yaml"})
    if not files:
        raise SystemExit("検査対象のワークフローがありません。")
    for path in files:
        definition = load(path)
        if "pull_request_target" in definition["on"]:
            raise SystemExit(f"{path.name} の実行条件を確認してください。")
        for job in definition["jobs"].values():
            permissions = job.get("permissions", definition.get("permissions"))
            if permissions not in ({}, {"contents": "read"}):
                raise SystemExit(f"{path.name} の権限を確認してください。")
            for step in job["steps"]:
                action = step.get("uses")
                if not action:
                    continue
                if not re.fullmatch(r"[^@]+@[0-9a-f]{40}", action):
                    raise SystemExit(f"{path.name} の Action に完全なコミットを指定してください。")
                if action.startswith("actions/checkout@") and step.get("with", {}).get("persist-credentials") != "false":
                    raise SystemExit(f"{path.name} で checkout の認証情報を保持しない設定が必要です。")

    # 内容や実際の鍵ファイルを参照せず、Git の追跡状況と除外規則を調べる。
    forbidden = ["data/**", "data-*/**", "*.sqlite*", "*.token", "*.key", "*.pem", ".env*", "*/.env*"]
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *forbidden], cwd=ROOT)
    if tracked:
        raise SystemExit("鍵、トークン、環境設定またはライブラリのデータが追跡されています。")
    samples = ["data/objects/sample", "data-public/objects/sample", "library.sqlite3", "mcp.token",
               "catalog.key", "sample.pem", ".env.local"]
    ignored = subprocess.run(["git", "check-ignore", "--no-index", "-z", "--stdin"], cwd=ROOT,
                             input=("\0".join(samples) + "\0").encode(), stdout=subprocess.PIPE, check=True)
    if set(ignored.stdout.decode().split("\0")) != {*samples, ""}:
        raise SystemExit("個人用ファイルの Git 除外規則を確認してください。")
    print(f"ワークフロー {len(files)} 件の権限と固定版、個人用ファイルの除外を確認しました。")


def generate_acceptance_index():
    from tools.ci.generate_acceptance_index_standalone import scan_acceptances

    # 上流固有の過去の検収結果を転載せず、導入先の記録だけをジョブ要約に出す。
    records = scan_acceptances(ROOT / "docs/acceptance")
    if not records:
        raise SystemExit("検収票がありません。")
    print("## p2pXiv の検収一覧\n\n| 検収票 | タスク | 状態 |\n| --- | --- | --- |")
    for item in sorted(records, key=lambda record: record.acceptance_id):
        fields = (item.acceptance_id, item.task_id, item.status)
        if not all(re.fullmatch(r"[A-Za-z0-9._-]+", field) for field in fields):
            raise SystemExit("検収番号、タスク番号または状態の書式を確認してください。")
        print("| " + " | ".join(fields) + " |")


if __name__ == "__main__":
    commands = {fn.__name__: fn for fn in (check_ci_gate_matrix, check_security_posture, generate_acceptance_index)}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=commands)
    commands[parser.parse_args().command]()
