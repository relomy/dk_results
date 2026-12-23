"""`domain` must not depend on `analytics` (which already depends on `domain`)."""

import ast
from pathlib import Path

DOMAIN_DIR = Path(__file__).resolve().parents[2] / "src" / "dk_results" / "domain"
FORBIDDEN = "dk_results.analytics"


def _imported_names(node: ast.AST, package: str) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        anchor = package.split(".")[: len(package.split(".")) - (node.level - 1)] if node.level else []
        module = ".".join([*anchor, *([node.module] if node.module else [])])
        return [module] + [f"{module}.{alias.name}" for alias in node.names]
    return []


def _is_analytics(name: str) -> bool:
    return name == FORBIDDEN or name.startswith(FORBIDDEN + ".")


def analytics_imports(source: str, package: str = "dk_results.domain") -> list[int]:
    """Line numbers of imports from dk_results.analytics, in any import form.

    ``package`` is the importing module's package, used to resolve relative imports.
    """
    return [
        getattr(node, "lineno", 0)
        for node in ast.walk(ast.parse(source))
        if any(_is_analytics(name) for name in _imported_names(node, package))
    ]


def _package_of(path: Path) -> str:
    return ".".join(["dk_results", "domain", *path.relative_to(DOMAIN_DIR).parent.parts])


def test_domain_imports_nothing_from_analytics():
    offenders = {
        str(path.relative_to(DOMAIN_DIR)): lines
        for path in DOMAIN_DIR.rglob("*.py")
        if (lines := analytics_imports(path.read_text(), _package_of(path)))
    }
    assert offenders == {}


def test_check_flags_both_import_forms():
    assert analytics_imports("import dk_results.analytics.x") == [1]
    assert analytics_imports("from dk_results.analytics.x import y") == [1]
    assert analytics_imports("from dk_results import analytics") == [1]
    assert analytics_imports("from dk_results.domain import lineup") == []


def test_check_flags_relative_imports():
    assert analytics_imports("from ..analytics import x") == [1]
    assert analytics_imports("from ..analytics.game_status import y") == [1]
    assert analytics_imports("from .. import analytics") == [1]
    assert analytics_imports("from ... import analytics", package="dk_results.domain.sub") == [1]
    assert analytics_imports("from .. import analytics as a, lineup") == [1]
    assert analytics_imports("from .lineup import Lineup") == []
    assert analytics_imports("from .. import domain") == []
    assert analytics_imports("from . import analytics_like") == []
