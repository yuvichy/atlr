"""Private storage helpers: mode-700 folders (never a symlink), mode-600 JSON files written
atomically, and a versioned reader that treats anything damaged as absent."""

import json
import os
import stat
from datetime import datetime
from pathlib import Path
from typing import Any

from atelier.state import atomic_write_json

VERSION = 1


class UnsafePath(ValueError):
    """A storage folder that is a symbolic link or not a folder; nothing is written."""


def private_dir(path: Path) -> Path:
    if path.is_symlink():
        raise UnsafePath(f"{path} is a symbolic link; nothing was written")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not stat.S_ISDIR(path.lstat().st_mode):  # pragma: no cover - a race with a planter
        raise UnsafePath(f"{path} is not a folder")
    os.chmod(path, 0o700)
    return path


def read_json(path: Path) -> dict[str, Any] | None:
    """The version-1 object stored at ``path``; None when missing, damaged or another version."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict) or raw.get("version") != VERSION:
        return None
    return raw


def set_aside(path: Path, now: datetime) -> Path:
    """Move ``path`` to ``<name>.corrupt-<date>-<time>`` beside it (numbered when that is taken)
    and return where it is now."""
    stem = f"{path.name}.corrupt-{now:%Y-%m-%d-%H%M%S}"
    kept = path.with_name(stem)
    n = 0
    while kept.exists():
        n += 1
        kept = path.with_name(f"{stem}.{n}")
    os.replace(path, kept)
    return kept


def write_json(path: Path, payload: dict[str, Any]) -> None:
    """Atomic, mode 600 (the temp file is created private), in a private folder."""
    private_dir(path.parent)
    atomic_write_json(path, payload)
