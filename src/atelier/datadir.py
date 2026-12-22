"""Where the real data lives: the source registry, the catalogue and the acceptance list.

The public repository holds code and invented demo data only (``demo/``). The user's own data
(``sources.toml``, ``opportunities.toml``, ``known.toml``, ``approvals.toml`` and rosters)
lives in a separate private folder. In order:

1. ``$ATELIER_DATA``, when set: any folder.
2. ``<root>/private-data/``, when it exists (gitignored; its own private git repository).
3. ``<root>`` itself, when it holds a ``sources.toml`` (a fork that keeps its data in the root).
4. ``<root>/demo/``, the invented demo data shipped with the code (``demo_notice`` says so).
5. ``<root>`` (a bare folder: tests and the dry run write their files there).

Generated data (``data/``) and personal settings (``local/``) stay under the root.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

DATA_ENV = "ATELIER_DATA"
PRIVATE_DIR = "private-data"
DEMO_DIR = "demo"

Kind = Literal["env", "private", "root", "demo"]


@dataclass(frozen=True)
class DataDir:
    path: Path
    kind: Kind


def resolve_data(root: Path, environ: Mapping[str, str] | None = None) -> DataDir:
    """The data folder for ``root`` (see the module docstring for the order)."""
    env = os.environ if environ is None else environ
    chosen = env.get(DATA_ENV, "").strip()
    if chosen:
        return DataDir(Path(chosen).expanduser(), "env")
    if (root / PRIVATE_DIR).is_dir():
        return DataDir(root / PRIVATE_DIR, "private")
    if (root / "sources.toml").exists():
        return DataDir(root, "root")
    if (root / DEMO_DIR).is_dir():
        return DataDir(root / DEMO_DIR, "demo")
    return DataDir(root, "root")


def demo_notice(data: DataDir) -> str | None:
    """A one-line notice when the run uses the invented demo data, else None."""
    if data.kind != "demo":
        return None
    return (
        f"using the invented demo data in {data.path}; put your own sources.toml, "
        f"opportunities.toml and known.toml in {PRIVATE_DIR}/ (or set {DATA_ENV})"
    )
