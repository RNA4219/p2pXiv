"""アプリ直下の Python モジュール間の依存を、型注釈用の import も含めて確認する。"""

import ast
from graphlib import TopologicalSorter
from pathlib import Path


def module_imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=path.name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.partition(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module.partition(".")[0]


def test_application_dependencies_are_acyclic():
    root = Path(__file__).resolve().parents[1]
    files = {path.stem: path for path in root.glob("*.py")}
    graph = {name: set(module_imports(path)) & files.keys() for name, path in files.items()}
    # 循環がある場合、CycleError に経路が含まれる。
    TopologicalSorter(graph).prepare()
