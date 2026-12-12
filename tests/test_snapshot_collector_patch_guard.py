"""Tests must not patch globals of a protected ``snapshot_v3`` module (issue #377).

Fakes go through the ``SnapshotSources`` seam instead. Later tickets extend
``PROTECTED_MODULES`` (for example #347 adds the pipeline module).
"""

import ast
from pathlib import Path

PROTECTED_MODULES = frozenset({"dk_results.services.snapshot_v3.collector"})

TESTS_DIR = Path(__file__).resolve().parent


def _dotted(node: ast.AST) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _import_aliases(tree: ast.AST) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    root = alias.name.split(".", 1)[0]
                    aliases[root] = root
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


def _resolve(node: ast.AST, aliases: dict[str, str]) -> str | None:
    dotted = _dotted(node)
    if dotted is None:
        return None
    head, _, rest = dotted.partition(".")
    resolved = aliases.get(head, head)
    return f"{resolved}.{rest}" if rest else resolved


def _patch_kind(func: ast.AST) -> str | None:
    """Classify a call target: 'setattr', 'patch' (string target) or 'object'."""
    if isinstance(func, ast.Name):
        return "patch" if func.id == "patch" else None
    if not isinstance(func, ast.Attribute):
        return None
    if func.attr == "setattr":
        return "setattr"
    if func.attr == "patch":
        return "patch"
    if func.attr == "object":
        owner = _dotted(func.value)
        if owner is not None and owner.split(".")[-1] == "patch":
            return "object"
    return None


def _object_name(node: ast.Call) -> str:
    if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
        return str(node.args[1].value)
    return "?"


def _patched_target(node: ast.Call, aliases: dict[str, str], protected: frozenset[str]) -> str | None:
    kind = _patch_kind(node.func)
    if kind is None or not node.args:
        return None
    first = node.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        is_hit = kind != "object" and first.value.rpartition(".")[0] in protected
        return first.value if is_hit else None
    module = _resolve(first, aliases)
    if kind == "patch" or module not in protected:
        return None
    return f"{module}.{_object_name(node)}"


def find_protected_patches(source: str, protected: frozenset[str] = PROTECTED_MODULES) -> list[tuple[int, str]]:
    """Return ``(line, target)`` for each patch aimed at a protected module."""
    tree = ast.parse(source)
    aliases = _import_aliases(tree)
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            target = _patched_target(node, aliases, protected)
            if target is not None:
                hits.append((node.lineno, target))
    return sorted(hits)


COLLECTOR = "dk_results.services.snapshot_v3.collector"


def test_detects_monkeypatch_setattr_on_module_object():
    src = (
        "from dk_results.services.snapshot_v3 import collector as c\n\n"
        "def t(monkeypatch):\n"
        "    monkeypatch.setattr(\n"
        "        c,\n"
        "        'fetch', None)\n"
    )
    assert find_protected_patches(src) == [(4, f"{COLLECTOR}.fetch")]


def test_detects_monkeypatch_setattr_on_plain_import_alias():
    src = f"import {COLLECTOR} as c\n\ndef t(monkeypatch):\n    monkeypatch.setattr(c, 'fetch', None)\n"
    assert find_protected_patches(src) == [(4, f"{COLLECTOR}.fetch")]


def test_detects_monkeypatch_setattr_dotted_string():
    src = f"def t(monkeypatch):\n    monkeypatch.setattr('{COLLECTOR}.fetch', None)\n"
    assert find_protected_patches(src) == [(2, f"{COLLECTOR}.fetch")]


def test_detects_mock_patch_call_decorator_and_context_manager():
    src = (
        "from unittest import mock\n"
        "from unittest.mock import patch\n"
        f"@mock.patch('{COLLECTOR}.a')\n"
        "def t1(): pass\n"
        "def t2():\n"
        f"    with patch('{COLLECTOR}.b'):\n"
        "        pass\n"
        f"    mock.patch('{COLLECTOR}.c')\n"
    )
    assert [target for _, target in find_protected_patches(src)] == [
        f"{COLLECTOR}.a",
        f"{COLLECTOR}.b",
        f"{COLLECTOR}.c",
    ]


def test_detects_patch_object_on_module_object():
    src = (
        "from unittest import mock\n"
        "from unittest.mock import patch\n"
        "from dk_results.services.snapshot_v3 import collector\n"
        "def t():\n"
        "    mock.patch.object(collector, 'x')\n"
        "    patch.object(collector, 'y')\n"
    )
    assert [target for _, target in find_protected_patches(src)] == [f"{COLLECTOR}.x", f"{COLLECTOR}.y"]


def test_ignores_unprotected_module():
    src = (
        "import db_main\n\n"
        "def t(monkeypatch):\n"
        "    monkeypatch.setattr(db_main, 'x', 1)\n"
        "    monkeypatch.setattr('db_main.y', 1)\n"
    )
    assert find_protected_patches(src) == []


def test_ignores_patch_on_fake_object():
    src = (
        "from unittest import mock\n\n"
        "def t(monkeypatch, fake):\n"
        "    monkeypatch.setattr(fake, 'x', 1)\n"
        "    mock.patch.object(fake, 'y')\n"
    )
    assert find_protected_patches(src) == []


def test_ignores_monkeypatch_setenv():
    src = "def t(monkeypatch):\n    monkeypatch.setenv('collector', '1')\n"
    assert find_protected_patches(src) == []


def test_no_test_patches_a_protected_snapshot_module():
    failures: list[str] = []
    for path in sorted(TESTS_DIR.rglob("*.py")):
        if path == Path(__file__).resolve():
            continue
        for line, target in find_protected_patches(path.read_text(encoding="utf-8")):
            failures.append(f"{path.relative_to(TESTS_DIR.parent)}:{line} patches {target}")

    assert failures == [], (
        "Tests must not patch protected snapshot_v3 module globals; inject fakes through SnapshotSources instead:\n"
        + "\n".join(failures)
    )
