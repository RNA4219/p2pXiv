"""p2pXiv の導入契約と文書を、同梱した Workflow Cookbook の検査器で確認する。"""

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COOKBOOK = ROOT / "workflow-cookbook"
UPSTREAM = COOKBOOK / "upstream"
MAP = ROOT / "docs" / "birdseye"
REVISION = "091ef971fba61c430b5e87d3dd513dd143382485"


def run(*args):
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", *args], cwd=UPSTREAM)
    if result.returncode:
        raise SystemExit(result.returncode)


def review(names):
    """指定された原文と要約だけを、内容の照合後に記録する。"""
    sys.path.insert(0, str(UPSTREAM))
    from tools.codemap.source_freshness import source_digest, summary_digest

    index = json.loads((MAP / "index.json").read_text(encoding="utf-8"))
    targets = []
    for name in names:
        node = index["nodes"].get(name)
        if not node or not (ROOT / name).resolve().is_relative_to(ROOT):
            raise SystemExit(f"索引の原文を指定してください。{name}")
        path = (ROOT / node["caps"]).resolve()
        if not path.is_relative_to(MAP / "caps") or path.suffix != ".json":
            raise SystemExit(f"要約の参照先が不正です。{name}")
        targets.append((name, path))

    run("-m", "tools.codemap.update", "--repo-root", ROOT, "--targets",
        "docs/birdseye/index.json,docs/birdseye/hot.json,docs/birdseye/caps", "--emit", "index+caps")
    for name, path in targets:
        cap = json.loads(path.read_text(encoding="utf-8"))
        source = source_digest(ROOT, name)
        if not source or cap.get("id") != name or cap.get("source_sha256") != source:
            raise SystemExit(f"原文と要約の対応を確認してください。{name}")
        cap["review"] = {
            "source_sha256": source,
            "summary_sha256": summary_digest(cap),
            "reviewed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        path.write_text(json.dumps(cap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review", nargs="+", metavar="DOC", help="原文と要約を照合済みの文書だけを記録する")
    args = parser.parse_args()
    manifest = json.loads((COOKBOOK / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("source_commit") != REVISION:
        raise SystemExit("Workflow Cookbook の版が固定コミットと一致しません。")
    run(COOKBOOK / "verify.py", "--repo", ROOT, "--check")
    if args.review:
        review(args.review)
    run("tools/ci/check_adoption_tier.py", "--repo", ROOT, "--min-tier", "3", "--check-drift", "--check")
    run("tools/ci/check_acceptance.py", "--check", ROOT)
    run("tools/ci/check_task_acceptance_bidirectional.py", "--tasks-dir", ROOT / "docs/tasks",
        "--acceptance-dir", ROOT / "docs/acceptance")
    run("tools/ci/check_birdseye_freshness.py", "--repo-root", ROOT,
        "--index-path", MAP / "index.json", "--hot-path", MAP / "hot.json", "--require-reviewed", "--check")


if __name__ == "__main__":
    main()
