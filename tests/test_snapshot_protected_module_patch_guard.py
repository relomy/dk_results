"""Tests must not patch globals of a protected ``snapshot_v3`` module (issue #377).

Fakes go through the ``SnapshotSources`` seam instead. ``PROTECTED_MODULES`` lists
the protected modules: the collector and the pipeline.

Known gap: ``patch.dict`` with a module-object target (``patch.dict(collector.NAME, ...)``)
is not detected; only its string form is.
"""

import ast
import textwrap
from pathlib import Path
from typing import Literal

import pytest

COLLECTOR = "dk_results.services.snapshot_v3.collector"
PIPELINE = "dk_results.services.snapshot_v3.pipeline"
PROTECTED_MODULES = frozenset({COLLECTOR, PIPELINE})

TESTS_DIR = Path(__file__).resolve().parent

PatchKind = Literal["setattr", "patch", "object", "multiple", "dict"]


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
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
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


def _last_name(node: ast.AST, aliases: dict[str, str]) -> str | None:
    """Return the final name ``node`` refers to, following an import alias."""
    if isinstance(node, ast.Attribute):
        return node.attr
    resolved = _resolve(node, aliases)
    return resolved.rpartition(".")[2] if resolved else None


def _patch_kind(func: ast.AST, aliases: dict[str, str]) -> PatchKind | None:
    """Classify the called name as a kind of patch call."""
    name = _last_name(func, aliases)
    if name == "patch":
        return "patch"
    if not isinstance(func, ast.Attribute):
        return None
    if name in ("setattr", "delattr"):
        return "setattr"
    if _last_name(func.value, aliases) != "patch":
        return None
    if name == "object":
        return "object"
    if name == "multiple":
        return "multiple"
    return "dict" if name == "dict" else None


def _argument(node: ast.Call, position: int, *keywords: str) -> ast.expr | None:
    """Return the argument passed at ``position`` or under one of ``keywords``."""
    if len(node.args) > position:
        return node.args[position]
    return next((keyword.value for keyword in node.keywords if keyword.arg in keywords), None)


def _attribute_target(node: ast.Call, module: str) -> str:
    """Name the patched attribute, or just the module when the name is not a literal."""
    attribute = _argument(node, 1, "attribute", "name")
    if isinstance(attribute, ast.Constant):
        return f"{module}.{attribute.value}"
    return module


def _is_protected(name: str, protected: frozenset[str]) -> bool:
    """Return whether ``name`` is a protected module or something inside one."""
    return any(name == module or name.startswith(f"{module}.") for module in protected)


def _protected_target(node: ast.Call, aliases: dict[str, str], protected: frozenset[str]) -> str | None:
    kind = _patch_kind(node.func, aliases)
    target = _argument(node, 0, "target", "in_dict")
    if kind is None or target is None:
        return None
    if isinstance(target, ast.Constant) and isinstance(target.value, str):
        return target.value if _is_protected(target.value, protected) else None
    if kind == "dict":
        return None
    module = _resolve(target, aliases)
    if module is None or not _is_protected(module, protected):
        return None
    return module if kind == "multiple" else _attribute_target(node, module)


def find_protected_patches(source: str, protected: frozenset[str] = PROTECTED_MODULES) -> list[tuple[int, str]]:
    """Return ``(line, target)`` for each patch aimed at a protected module."""
    tree = ast.parse(source)
    aliases = _import_aliases(tree)
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            target = _protected_target(node, aliases, protected)
            if target is not None:
                hits.append((node.lineno, target))
    return sorted(hits)


def assert_no_protected_patches(tests_dir: Path) -> None:
    """Fail, naming each ``file:line`` and target, if a test file patches a protected module."""
    failures: list[str] = []
    for path in sorted(tests_dir.rglob("*.py")):
        for line, target in find_protected_patches(path.read_text(encoding="utf-8")):
            failures.append(f"{path.relative_to(tests_dir.parent)}:{line} patches {target}")

    if failures:
        raise AssertionError(
            "Tests must not patch protected snapshot_v3 module globals; inject fakes through SnapshotSources instead:\n"
            + "\n".join(failures)
        )


def test_detects_monkeypatch_setattr_on_module_object():
    src = textwrap.dedent("""\
        from dk_results.services.snapshot_v3 import collector as c

        def t(monkeypatch):
            monkeypatch.setattr(
                c,
                'fetch', None)
    """)
    assert find_protected_patches(src) == [(4, f"{COLLECTOR}.fetch")]


def test_detects_monkeypatch_setattr_on_plain_import_alias():
    src = textwrap.dedent(f"""\
        import {COLLECTOR} as c

        def t(monkeypatch):
            monkeypatch.setattr(c, 'fetch', None)
    """)
    assert find_protected_patches(src) == [(4, f"{COLLECTOR}.fetch")]


def test_detects_monkeypatch_setattr_dotted_string():
    src = textwrap.dedent(f"""\
        def t(monkeypatch):
            monkeypatch.setattr('{COLLECTOR}.fetch', None)
    """)
    assert find_protected_patches(src) == [(2, f"{COLLECTOR}.fetch")]


def test_detects_mock_patch_call_decorator_and_context_manager():
    src = textwrap.dedent(f"""\
        from unittest import mock
        from unittest.mock import patch
        @mock.patch('{COLLECTOR}.a')
        def t1(): pass
        def t2():
            with patch('{COLLECTOR}.b'):
                pass
            mock.patch('{COLLECTOR}.c')
    """)
    assert find_protected_patches(src) == [
        (3, f"{COLLECTOR}.a"),
        (6, f"{COLLECTOR}.b"),
        (8, f"{COLLECTOR}.c"),
    ]


def test_detects_patch_object_on_module_object():
    src = textwrap.dedent("""\
        from unittest import mock
        from unittest.mock import patch
        from dk_results.services.snapshot_v3 import collector
        def t():
            mock.patch.object(collector, 'x')
            patch.object(collector, 'y')
    """)
    assert find_protected_patches(src) == [(5, f"{COLLECTOR}.x"), (6, f"{COLLECTOR}.y")]


@pytest.mark.parametrize(
    ("imports", "call"),
    [
        ("from unittest.mock import patch as p", f"p('{COLLECTOR}.x')"),
        ("from unittest.mock import patch as p", "p.object(collector, 'x')"),
        ("import unittest.mock as um", f"um.patch('{COLLECTOR}.x')"),
        ("import unittest.mock as um", "um.patch.object(collector, 'x')"),
        ("from unittest import mock as m", f"m.patch('{COLLECTOR}.x')"),
    ],
)
def test_detects_patch_called_through_an_import_alias(imports, call):
    src = textwrap.dedent(f"""\
        {imports}
        from dk_results.services.snapshot_v3 import collector
        {call}
    """)
    assert find_protected_patches(src) == [(3, f"{COLLECTOR}.x")]


@pytest.mark.parametrize(
    ("call", "target"),
    [
        (f"mock.patch(target='{COLLECTOR}.x')", f"{COLLECTOR}.x"),
        ("mock.patch.object(target=collector, attribute='x')", f"{COLLECTOR}.x"),
        ("mock.patch.object(collector, attribute='x')", f"{COLLECTOR}.x"),
        (f"monkeypatch.setattr(target='{COLLECTOR}.x', name=None)", f"{COLLECTOR}.x"),
        ("monkeypatch.setattr(target=collector, name='x', value=None)", f"{COLLECTOR}.x"),
        ("monkeypatch.setattr(collector, attr_name, None)", COLLECTOR),
    ],
)
def test_detects_patch_with_keyword_or_computed_arguments(call, target):
    src = textwrap.dedent(f"""\
        from unittest import mock
        from dk_results.services.snapshot_v3 import collector
        {call}
    """)
    assert find_protected_patches(src) == [(3, target)]


@pytest.mark.parametrize(
    "call",
    [
        f"mock.patch.multiple('{COLLECTOR}', x=None)",
        f"patch.multiple(target='{COLLECTOR}', x=None)",
        "mock.patch.multiple(collector, x=None)",
        "mock.patch.multiple(collector, name='y')",
        f"p.multiple('{COLLECTOR}', x=None)",
    ],
)
def test_detects_patch_multiple(call):
    src = textwrap.dedent(f"""\
        from unittest import mock
        from unittest.mock import patch, patch as p
        from dk_results.services.snapshot_v3 import collector
        {call}
    """)
    assert find_protected_patches(src) == [(4, COLLECTOR)]


@pytest.mark.parametrize(
    "call",
    [
        "monkeypatch.setattr(db_main, 'x', 1)",
        "monkeypatch.setattr('db_main.y', 1)",
        "monkeypatch.setattr(fake, 'x', 1)",
        "monkeypatch.setattr(make_fake(), 'x', 1)",
        "monkeypatch.setenv('collector', '1')",
        "mock.patch.object(fake, 'y')",
        "mock.patch.dict('os.environ', {})",
        "registry.object(collector, 'x')",
        "client.patch(url='/contests')",
        "handlers['patch'](collector)",
        f"mock.patch('{COLLECTOR}_helpers.x')",
    ],
)
def test_ignores_calls_that_patch_no_protected_module(call):
    src = textwrap.dedent(f"""\
        from unittest import mock
        import db_main
        from dk_results.services.snapshot_v3 import collector
        {call}
    """)
    assert find_protected_patches(src) == []


@pytest.mark.parametrize(
    ("call", "target"),
    [
        (f"mock.patch('{COLLECTOR}.SomeClass.method')", f"{COLLECTOR}.SomeClass.method"),
        ("mock.patch.object(collector.SomeClass, 'method')", f"{COLLECTOR}.SomeClass.method"),
        (f"mock.patch.multiple('{COLLECTOR}.SomeClass', x=None)", f"{COLLECTOR}.SomeClass"),
    ],
)
def test_detects_patch_of_something_nested_in_a_protected_module(call, target):
    src = textwrap.dedent(f"""\
        from unittest import mock
        from dk_results.services.snapshot_v3 import collector
        {call}
    """)
    assert find_protected_patches(src) == [(3, target)]


@pytest.mark.parametrize(
    "call",
    [
        "monkeypatch.delattr(collector, 'x')",
        f"monkeypatch.delattr('{COLLECTOR}.x')",
    ],
)
def test_detects_monkeypatch_delattr(call):
    src = textwrap.dedent(f"""\
        from dk_results.services.snapshot_v3 import collector
        {call}
    """)
    assert find_protected_patches(src) == [(2, f"{COLLECTOR}.x")]


@pytest.mark.parametrize(
    "call",
    [
        f"mock.patch.dict('{COLLECTOR}.NAME', {{}})",
        f"patch.dict(in_dict='{COLLECTOR}.NAME', values={{}})",
        f"p.dict('{COLLECTOR}.NAME', {{}})",
    ],
)
def test_detects_patch_dict_string_target(call):
    src = textwrap.dedent(f"""\
        from unittest import mock
        from unittest.mock import patch, patch as p
        {call}
    """)
    assert find_protected_patches(src) == [(3, f"{COLLECTOR}.NAME")]


@pytest.mark.parametrize(
    "call",
    [
        "monkeypatch.setattr(pipeline, 'x', None)",
        f"mock.patch('{PIPELINE}.x')",
    ],
)
def test_detects_patch_of_the_pipeline_module(call):
    src = textwrap.dedent(f"""\
        from unittest import mock
        from dk_results.services.snapshot_v3 import pipeline
        {call}
    """)
    assert find_protected_patches(src) == [(3, f"{PIPELINE}.x")]


def test_ignores_relative_import_of_a_same_named_local_package():
    src = textwrap.dedent("""\
        from .dk_results.services.snapshot_v3 import collector

        def t(monkeypatch):
            monkeypatch.setattr(collector, 'x', 1)
    """)
    assert find_protected_patches(src) == []


def test_scan_failure_names_file_line_target_and_the_seam(tmp_path):
    tests_dir = tmp_path / "tests"
    (tests_dir / "services").mkdir(parents=True)
    source = textwrap.dedent(f"""\
        def test_bad(monkeypatch):
            monkeypatch.setattr('{COLLECTOR}.fetch', None)
    """)
    (tests_dir / "services" / "test_bad.py").write_text(source, encoding="utf-8")

    with pytest.raises(AssertionError) as excinfo:
        assert_no_protected_patches(tests_dir)

    assert str(excinfo.value) == (
        "Tests must not patch protected snapshot_v3 module globals; inject fakes through SnapshotSources instead:\n"
        f"tests/services/test_bad.py:2 patches {COLLECTOR}.fetch"
    )


def test_no_test_patches_a_protected_snapshot_module():
    assert_no_protected_patches(TESTS_DIR)
