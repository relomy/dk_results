"""The commit-msg hook enforces the subject rule that docs/WORKFLOW.md states."""

import re
import subprocess
from pathlib import Path

import pytest
from py_standard.commit_subject import TYPES

_ROOT = Path(__file__).resolve().parents[1]


def _run_hook(tmp_path: Path, message: str) -> subprocess.CompletedProcess[str]:
    message_file = tmp_path / "COMMIT_EDITMSG"
    message_file.write_text(message)
    return subprocess.run(
        [_ROOT / ".githooks" / "commit-msg", message_file],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "message",
    [
        "feat(feed): publish recent results\n",
        "chore: ignore the logs folder (#451)\n",
        "build(deps): bump boto3 from 1.45.0 to 1.45.6 in the uv-minor-and-patch group\n",
        "Merge branch 'main' into topic\n",
        'Revert "feat(feed): publish recent results"\n',
        "fixup! fix(cli): handle empty input\n",
        "# comment\ndocs: say how to enable the hooks\n\nBody.\n",
    ],
)
def test_hook_accepts_a_valid_subject(tmp_path: Path, message: str) -> None:
    result = _run_hook(tmp_path, message)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "subject",
    [
        "Unify VIP list loaders",
        "Fix VIP loader task check blockers",
        "Feat(cli): handle empty input",
        "feature(cli): handle empty input",
        "fix(cli): Handle empty input",
        "fix(cli): handle empty input.",
    ],
)
def test_hook_rejects_an_invalid_subject_with_the_rule(tmp_path: Path, subject: str) -> None:
    result = _run_hook(tmp_path, subject + "\n")

    assert result.returncode == 1
    assert f"bad subject {subject!r}" in result.stderr
    assert "type(scope): lowercase summary" in result.stderr


def test_workflow_doc_lists_exactly_the_enforced_types() -> None:
    doc = (_ROOT / "docs" / "WORKFLOW.md").read_text()
    listed = re.search(r"Allowed types:(.*?)\.\n", doc, re.DOTALL)

    assert listed is not None
    assert tuple(re.findall(r"`(\w+)`", listed.group(1))) == TYPES
