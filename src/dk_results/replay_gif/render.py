"""Run dk_dashboard's GIF command: ``node <install dir>/replay-gif.mjs <replay.json> <out.gif>``."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dk_results.services.json_stable import to_compact_json

SCRIPT_NAME = "replay-gif.mjs"
# A GIF takes 16 to 21 s on the Pi 3 B+; this leaves room for a busy one.
TIMEOUT_SECONDS = 120.0
# The command's answer for a valid replay that makes no useful GIF.
NOTHING_TO_DRAW = 3


class RenderError(Exception):
    """The command failed, ran out of time or left no GIF."""


@dataclass(frozen=True)
class Renderer:
    """The installed command. ``node`` is a program name on PATH or a path to it."""

    install_dir: Path
    node: str = "node"
    timeout: float = TIMEOUT_SECONDS

    def missing(self) -> str | None:
        """What stops the command from running at all, or ``None``."""
        if not (self.install_dir / SCRIPT_NAME).is_file():
            return f"{self.install_dir / SCRIPT_NAME} not found"
        if shutil.which(self.node) is None:
            return f"{self.node} not found"
        return None

    def render(self, replay: Mapping[str, Any], work_dir: Path) -> bytes | None:
        """The GIF of ``replay``, drawn at the lowest priority; ``None`` when it makes no useful one."""
        source, output = work_dir / "replay.json", work_dir / "replay.gif"
        source.write_text(to_compact_json(dict(replay)), encoding="utf-8")
        command = ["nice", "-n", "19", self.node, str(self.install_dir / SCRIPT_NAME), str(source), str(output)]
        try:
            done = subprocess.run(
                command, stdin=subprocess.DEVNULL, capture_output=True, timeout=self.timeout, check=False
            )
        except subprocess.TimeoutExpired as error:
            raise RenderError(f"no GIF after {self.timeout:.0f} s") from error
        except OSError as error:
            raise RenderError(str(error)) from error
        if done.returncode == NOTHING_TO_DRAW:
            return None
        if done.returncode != 0:
            lines = done.stderr.decode("utf-8", errors="replace").strip().splitlines()
            raise RenderError(f"exit {done.returncode}: {lines[-1][:300] if lines else 'no message'}")
        if not output.is_file() or output.stat().st_size == 0:
            raise RenderError("exit 0 without a GIF")
        return output.read_bytes()
