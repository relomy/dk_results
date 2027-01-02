"""The private list of friends the recap is about (``recap_group.yaml``)."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

GROUP_FILE = "recap_group.yaml"
MAX_DISPLAY_NAME = 40
"""Longer display names are ignored, which bounds the length of the post."""


def _member(item: object) -> tuple[str, str] | None:
    """``(username, display name)`` for one list item, or None when it names no one."""
    entry: Mapping[object, object] = item if isinstance(item, Mapping) else {"username": item}
    username = entry.get("username")
    if not isinstance(username, str) or not username.strip():
        return None
    username = username.strip()
    display = entry.get("name")
    display = display.strip() if isinstance(display, str) else ""
    if len(display) > MAX_DISPLAY_NAME:
        logger.warning("%s: a display name is over %d characters; using the username", GROUP_FILE, MAX_DISPLAY_NAME)
        display = ""
    return username, display or username


def load_group(path: Path) -> dict[str, str]:
    """Display name by lower-cased username; empty (and logged) when the file is missing, unreadable or empty."""
    if not path.is_file():
        logger.info("weekly_recap group file not found at %s", path)
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        logger.warning("weekly_recap could not read the group file at %s", path)
        return {}
    items = data if isinstance(data, list) else []
    members = [member for item in items if (member := _member(item))]
    if len(members) < len(items):
        logger.warning("weekly_recap ignored %d items of %s with no username", len(items) - len(members), path)
    if not members:
        logger.info("weekly_recap group file at %s lists no one", path)
    return {username.lower(): display for username, display in members}
